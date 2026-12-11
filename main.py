import asyncio
import re
import sqlite3
from contextlib import suppress
from datetime import datetime, timedelta, timezone

from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star, StarTools, register


TRIGGER_WORDS = ("🦌", "撸", "录", "卢", "🐍", "设", "射", "炉")
STAT_TIMEZONE = timezone(timedelta(hours=8))


@register("helloworld", "HSsevenfour", "xxf", "1.2.0")
class MyPlugin(Star):
    def __init__(self, context: Context):
        super().__init__(context)
        self._db = None
        self._reset_task = None

    async def initialize(self):
        self._db = sqlite3.connect(StarTools.get_data_dir() / "daily_counts.sqlite3")
        with self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS daily_counts ("
                "day TEXT NOT NULL, platform TEXT NOT NULL, group_id TEXT NOT NULL, "
                "user_id TEXT NOT NULL, name TEXT NOT NULL, count INTEGER NOT NULL, "
                "PRIMARY KEY (platform, group_id, user_id))"
            )
            self._db.execute(
                "DELETE FROM daily_counts WHERE day != ?",
                (datetime.now(STAT_TIMEZONE).date().isoformat(),),
            )
        self._reset_task = asyncio.create_task(self._reset_daily_counts())

    async def _reset_daily_counts(self):
        """Clear expired counts at midnight in the statistics timezone.

        Returns:
            None when the task is cancelled during plugin shutdown.
        """
        while True:
            now = datetime.now(STAT_TIMEZONE)
            midnight = (now + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            await asyncio.sleep((midnight - now).total_seconds())
            with self._db:
                self._db.execute(
                    "DELETE FROM daily_counts WHERE day != ?",
                    (datetime.now(STAT_TIMEZONE).date().isoformat(),),
                )

    @filter.event_message_type(filter.EventMessageType.ALL, priority=999)
    async def chulai(self, event: AstrMessageEvent):
        msg = event.message_str.strip()
        if msg == "一键出来" or msg == "出来":
            yield event.plain_result("出来了")
            event.stop_event()

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE, priority=1000)
    async def qunluguan(self, event: AstrMessageEvent):
        msg = event.message_str.strip()
        if msg != "/卢关排行" and not any(word in msg for word in TRIGGER_WORDS):
            return
        group_id = str(event.get_group_id() or "")
        user_id = str(event.get_sender_id() or "")
        if not group_id or not user_id or user_id == str(event.get_self_id()):
            return
        platform = str(event.get_platform_id())
        today = datetime.now(STAT_TIMEZONE).date().isoformat()
        # Keep date rollover and increments synchronous within one transaction.
        with self._db:
            self._db.execute("DELETE FROM daily_counts WHERE day != ?", (today,))
            if msg != "/卢关排行":
                self._db.execute(
                    "INSERT INTO daily_counts VALUES (?, ?, ?, ?, ?, 1) "
                    "ON CONFLICT(platform, group_id, user_id) DO UPDATE SET "
                    "name = excluded.name, count = daily_counts.count + 1",
                    (
                        today,
                        platform,
                        group_id,
                        user_id,
                        event.get_sender_name() or user_id,
                    ),
                )
                yield event.plain_result("卢关成功")
        if msg == "/卢关排行":
            rows = self._db.execute(
                "SELECT user_id, name, count FROM daily_counts "
                "WHERE platform = ? AND group_id = ? AND day = ? "
                "ORDER BY count DESC, user_id ASC",
                (platform, group_id, today),
            ).fetchall()
            lines = [f"今日卢关排行榜（{today}）"]
            lines.extend(
                f"第{rank}名 {name}（{uid}）：🦌了{count}次"
                for rank, (uid, name, count) in enumerate(rows, 1)
            )
            if not rows:
                lines.append("今天还没有群友发送特定消息。")
            event.stop_event()
            yield event.plain_result("\n".join(lines))
    
    @filter.command("哈哈哈")
    async def hahaha(self, event: AstrMessageEvent):
        return event.plain_result("CXY钢辰说哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈哈")

    @filter.regex(r"^出来(\d+)次$")
    async def chulai_loop(self, event: AstrMessageEvent):
        raw_text = event.message_str
        match = re.match(r"^出来(\d+)次$", raw_text)
        if not match:
            yield event.plain_result("格式错误！正确示例：出来x次")
            return
        
        try:
            send_times = int(match.group(1))
        except ValueError:
            yield event.plain_result("请输入数字！如 出来10次")
            return

        # Limit repeated replies.
        if send_times <= 0 or send_times > 10:
            yield event.plain_result("次数范围 1~10！")
            return
        
        # Send independent messages.
        for _ in range(send_times):
            yield event.plain_result("出来了")
            await asyncio.sleep(0.4)

    async def terminate(self):
        if self._reset_task is not None:
            self._reset_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._reset_task
        if self._db is not None:
            self._db.close()
