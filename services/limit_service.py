from datetime import datetime, timezone

import discord
from discord.ext import tasks

from commands.overall_gaming.intervals import build_play_intervals
from commands.overall_gaming.today import format_duration
from database.repositories.game_session_repository import (
    get_sessions_between,
)
from database.repositories.user_repository import (
    get_users_with_gaming_limits,
)
from services.periods import get_period


class DailyLimitPoller:
    """Send one DM per day to users who reach their daily gaming limit."""

    def __init__(self, bot: discord.Client):
        self.bot = bot
        self.notified: set[tuple] = set()

    def start(self) -> None:
        self.poll.start()

    @tasks.loop(minutes=5)
    async def poll(self) -> None:
        # An exception escaping this method stops the loop permanently.
        try:
            users = get_users_with_gaming_limits()
        except Exception as exc:
            print(
                f"Limit check failed to load users: {exc!r}",
                flush=True,
            )
            return

        for user in users:
            try:
                await self.check_user(
                    user["discord_user_id"],
                    user["daily_gaming_limit_minutes"],
                )
            except Exception as exc:
                print(
                    f"Limit check failed for {user['username']}: {exc!r}",
                    flush=True,
                )

    @poll.before_loop
    async def before_poll(self) -> None:
        await self.bot.wait_until_ready()

    async def check_user(
        self,
        user_id: int,
        limit_minutes: int,
    ) -> None:
        now = datetime.now(timezone.utc)
        start, end, _ = get_period("today", now)
        key = (user_id, start, limit_minutes)

        # Forget previous days.
        self.notified = {
            item for item in self.notified if item[1] == start
        }

        if key in self.notified:
            return

        played_seconds = sum(
            (item["end"] - item["start"]).total_seconds()
            for item in build_play_intervals(
                get_sessions_between(user_id, start, end),
                start,
                end,
                now,
            )
        )

        if played_seconds < limit_minutes * 60:
            return

        warning = (
            "⏰ You've reached your daily gaming limit of "
            f"**{format_duration(limit_minutes * 60)}**."
        )

        try:
            user = (
                self.bot.get_user(user_id)
                or await self.bot.fetch_user(user_id)
            )
            channel = user.dm_channel or await user.create_dm()

            # The DM history survives restarts, unlike self.notified.
            async for message in channel.history(after=start):
                if (
                    message.author.id == self.bot.user.id
                    and message.content.startswith(warning)
                ):
                    break
            else:
                await channel.send(
                    f"{warning} "
                    f"Played today: **{format_duration(played_seconds)}**."
                )
        except discord.Forbidden:
            print(
                f"Limit warning not delivered, DMs are closed: {user_id}",
                flush=True,
            )

        self.notified.add(key)
