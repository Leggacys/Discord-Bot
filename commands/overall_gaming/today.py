from collections import defaultdict
from datetime import datetime, timedelta, timezone

import discord

from commands.overall_gaming.intervals import build_play_intervals
from database.repositories.game_session_repository import (
    get_sessions_between,
)


def format_duration(seconds: int | float) -> str:
    seconds = int(seconds)

    hours = seconds // 3600
    minutes = (seconds % 3600) // 60

    if hours:
        return f"{hours}h {minutes}m"

    return f"{minutes}m"


def build_summary(
    rows,
    start: datetime,
    end: datetime,
) -> tuple[list[str], int]:
    totals = defaultdict(int)
    total_seconds = 0

    now = datetime.now(
        timezone.utc
    )

    for interval in build_play_intervals(
        rows,
        start,
        end,
        now,
    ):
        seconds = int(
            (
                interval["end"]
                - interval["start"]
            ).total_seconds()
        )

        totals[
            interval["game_name"]
        ] += seconds

        total_seconds += seconds

    sorted_games = sorted(
        totals.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    lines = [
        (
            f"🎮 **{game}** — "
            f"{format_duration(seconds)}"
        )
        for game, seconds in sorted_games
    ]

    return lines, total_seconds


async def handle_today(
    interaction: discord.Interaction,
):
    await interaction.response.defer()

    now = datetime.now(
        timezone.utc
    )

    start = now.replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )

    end = (
        start
        + timedelta(days=1)
    )

    rows = get_sessions_between(
        interaction.user.id,
        start,
        end,
    )

    if not rows:
        await interaction.followup.send(
            "🎮 No gaming sessions recorded today."
        )
        return

    lines, total = build_summary(
        rows,
        start,
        end,
    )

    if total <= 0:
        await interaction.followup.send(
            "🎮 No gaming time recorded today."
        )
        return

    message = (
        "## 🎮 Gaming today\n\n"
        + "\n".join(lines)
        + "\n\n"
        + f"**Total: {format_duration(total)}**"
    )

    await interaction.followup.send(
        message
    )