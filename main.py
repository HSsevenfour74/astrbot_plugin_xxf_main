import asyncio
import re
import sqlite3
from contextlib import suppress
from datetime import datetime, timedelta, timezone

from astrbot.api import logger
from astrbot.api.event import filter, AstrMessageEvent, MessageChain
from astrbot.api.star import Context, Star, StarTools, register


TRIGGER_WORDS = ("🦌", "撸", "录", "卢", "🐍", "设", "射", "炉", "飞机")
STAT_TIMEZONE = timezone(timedelta(hours=8))


@register("helloworld", "HSsevenfour", "xxf", "1.2.0")
class MyPlugin(Star):
    def __init__(self, context: Context):
        super().__init__(context)
        self._context = context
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
                "CREATE TABLE IF NOT EXISTS total_counts ("
                "platform TEXT, group_id TEXT, user_id TEXT, name TEXT, count INTEGER, "
                "PRIMARY KEY (platform, group_id, user_id))"
            )
            # Seed existing daily records once; earlier deleted days cannot be recovered.
            self._db.execute(
                "INSERT OR IGNORE INTO total_counts "
                "SELECT platform, group_id, user_id, name, count FROM daily_counts"
            )
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS group_routes ("
                "platform TEXT, group_id TEXT, origin TEXT, "
                "PRIMARY KEY (platform, group_id))"
            )
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS pending_rankings ("
                "day TEXT, platform TEXT, group_id TEXT, origin TEXT, message TEXT, "
                "PRIMARY KEY (day, platform, group_id))"
            )
        self._reset_task = asyncio.create_task(self._reset_daily_counts())

    def _settle_expired_counts(self, today):
        """Queue completed daily rankings and clear their daily counts atomically.

        Args:
            today: Current ISO date in the statistics timezone.
        """
        with self._db:
            groups = self._db.execute(
                "SELECT DISTINCT day, platform, group_id FROM daily_counts WHERE day < ?",
                (today,),
            ).fetchall()
            for day, platform, group_id in groups:
                route = self._db.execute(
                    "SELECT origin FROM group_routes WHERE platform = ? AND group_id = ?",
                    (platform, group_id),
                ).fetchone()
                # Older installations have no saved route until a group event arrives.
                if route is None:
                    continue
                rows = self._db.execute(
                    "SELECT d.user_id, d.name, d.count, t.count FROM daily_counts d "
                    "JOIN total_counts t USING (platform, group_id, user_id) "
                    "WHERE d.day = ? AND d.platform = ? AND d.group_id = ? "
                    "ORDER BY d.count DESC, d.user_id ASC",
                    (day, platform, group_id),
                ).fetchall()
                lines = [f"每日卢关结算排行榜（{day}）"]
                lines.extend(
                    f"第{rank}名 {name}（{uid}）：当日{count}次，累计{total}次"
                    for rank, (uid, name, count, total) in enumerate(rows, 1)
                )
                self._db.execute(
                    "INSERT OR IGNORE INTO pending_rankings VALUES (?, ?, ?, ?, ?)",
                    (day, platform, group_id, route[0], "\n".join(lines)),
                )
                self._db.execute(
                    "DELETE FROM daily_counts WHERE day = ? AND platform = ? AND group_id = ?",
                    (day, platform, group_id),
                )

    async def _reset_daily_counts(self):
        """Settle at midnight and retry queued rankings after sending failures.

        Returns:
            None when cancelled during plugin shutdown.
        """
        while True:
            self._settle_expired_counts(datetime.now(STAT_TIMEZONE).date().isoformat())
            pending = self._db.execute("SELECT * FROM pending_rankings").fetchall()
            for day, platform, group_id, origin, message in pending:
                try:
                    sent = await self._context.send_message(
                        origin, MessageChain().message(message)
                    )
                    if not sent:
                        logger.warning("No platform available for daily ranking: %s", origin)
                        continue
                except Exception:
                    logger.exception("Failed to send daily ranking to %s", origin)
                    continue
                with self._db:
                    self._db.execute(
                        "DELETE FROM pending_rankings WHERE day = ? AND platform = ? AND group_id = ?",
                        (day, platform, group_id),
                    )
            now = datetime.now(STAT_TIMEZONE)
            midnight = (now + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            await asyncio.sleep(min(60, (midnight - now).total_seconds()))

    @filter.event_message_type(filter.EventMessageType.ALL, priority=999)
    async def chulai(self, event: AstrMessageEvent):
        msg = event.message_str.strip()
        if msg == "一键出来" or msg == "出来":
            yield event.plain_result("出来了")
            event.stop_event()

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE, priority=1000)
    async def qunluguan(self, event: AstrMessageEvent):
        msg = event.message_str.strip()
        daily_commands = ("/卢关排行", "卢关排行")
        total_commands = ("/累计卢关排行", "累计卢关排行")
        is_ranking = msg in daily_commands + total_commands
        if not is_ranking and not any(word in msg for word in TRIGGER_WORDS):
            return
        group_id = str(event.get_group_id() or "")
        user_id = str(event.get_sender_id() or "")
        if not group_id or not user_id or user_id == str(event.get_self_id()):
            return
        platform = str(event.get_platform_id())
        today = datetime.now(STAT_TIMEZONE).date().isoformat()
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO group_routes VALUES (?, ?, ?)",
                (platform, group_id, event.unified_msg_origin),
            )
        self._settle_expired_counts(today)
        with self._db:
            if not is_ranking:
                self._db.execute(
                    "INSERT INTO daily_counts VALUES (?, ?, ?, ?, ?, 1) "
                    "ON CONFLICT(platform, group_id, user_id) DO UPDATE SET "
                    "day = excluded.day, name = excluded.name, "
                    "count = CASE WHEN daily_counts.day = excluded.day "
                    "THEN daily_counts.count + 1 ELSE 1 END",
                    (
                        today,
                        platform,
                        group_id,
                        user_id,
                        event.get_sender_name() or user_id,
                    ),
                )
                self._db.execute(
                    "INSERT INTO total_counts VALUES (?, ?, ?, ?, 1) "
                    "ON CONFLICT(platform, group_id, user_id) DO UPDATE SET "
                    "name = excluded.name, count = total_counts.count + 1",
                    (platform, group_id, user_id, event.get_sender_name() or user_id),
                )
                total = self._db.execute(
                    "SELECT count FROM total_counts WHERE platform = ? AND group_id = ? AND user_id = ?",
                    (platform, group_id, user_id),
                ).fetchone()[0]
                count = self._db.execute(
                    "SELECT count FROM daily_counts "
                    "WHERE platform = ? AND group_id = ? AND user_id = ? AND day = ?",
                    (platform, group_id, user_id, today),
                ).fetchone()[0]
        if not is_ranking:
            yield event.plain_result(f"卢关成功，今日{count}次，累计{total}次")
            return
        total_ranking = msg in total_commands
        rows = self._db.execute(
            "SELECT t.user_id, t.name, COALESCE(d.count, 0), t.count "
            "FROM total_counts t LEFT JOIN daily_counts d "
            "ON t.platform = d.platform AND t.group_id = d.group_id "
            "AND t.user_id = d.user_id AND d.day = ? "
            "WHERE t.platform = ? AND t.group_id = ? "
            + ("" if total_ranking else "AND COALESCE(d.count, 0) > 0 ")
            + ("ORDER BY t.count DESC, t.user_id ASC" if total_ranking
               else "ORDER BY d.count DESC, t.user_id ASC"),
            (today, platform, group_id),
        ).fetchall()
        title = "累计卢关排行榜" if total_ranking else f"今日卢关排行榜（{today}）"
        lines = [f"{title}"]
        lines.extend(
            f"第{rank}名 {name}（{uid}）：今日{count}次，累计{total}次"
            for rank, (uid, name, count, total) in enumerate(rows, 1)
        )
        if not rows:
            lines.append("暂无撸管记录。")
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
