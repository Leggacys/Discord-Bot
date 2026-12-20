import re
from collections import defaultdict
from datetime import datetime, timezone

import discord

from commands.overall_gaming.intervals import build_play_intervals
from commands.overall_gaming.today import format_duration
from database.repositories.game_session_repository import (
    get_all_sessions_between,
)
from database.repositories.roast_repository import get_roast_levels
from services.periods import get_period
from services.roast_service import PERIOD_LABELS
from services.roaster import create_roast, ping_only


AWARD_TITLES = {
    "today": "💀 Degenerate of the Day",
    "week": "💀 Degenerate of the Week",
    "month": "💀 Degenerate of the Month",
}


MEDALS = ["🥇", "🥈", "🥉"]

BAR_LENGTH = 12


def build_bar(seconds: float, longest: float) -> str:
    """Bar relative to first place. Anyone who played gets one block."""
    filled = max(1, round(BAR_LENGTH * seconds / longest))

    return "█" * filled + "░" * (BAR_LENGTH - filled)


def split_sentences(text: str) -> str:
    """Put every sentence in its own paragraph, so it is easy to read."""
    sentences = re.split(
        r"(?<=[.!?…])\s+(?=[^\W\d_a-zăâîșț]|[„«\"])|\n+",
        text.strip(),
    )

    return "\n\n".join(
        sentence.strip() for sentence in sentences if sentence.strip()
    )


def get_top_game(games: dict[str, float]) -> tuple[str, float]:
    return max(games.items(), key=lambda item: item[1])


async def handle_top(
    interaction: discord.Interaction,
    period: str,
):
    await interaction.response.defer()

    now = datetime.now(
        timezone.utc
    )

    # --------------------------------------
    # Period
    # --------------------------------------

    start, end, title = get_period(
        period,
        now,
    )

    award_title = AWARD_TITLES[period]

    # --------------------------------------
    # Fetch sessions
    # --------------------------------------

    rows = get_all_sessions_between(
        start,
        end,
    )

    if not rows:
        await interaction.followup.send(
            f"🎮 No gaming sessions recorded "
            f"for {title.lower()}."
        )
        return

    # --------------------------------------
    # Calculate totals
    # --------------------------------------

    user_totals = defaultdict(float)

    user_game_totals = defaultdict(
        lambda: defaultdict(float)
    )

    for interval in build_play_intervals(
        rows,
        start,
        end,
        now,
    ):
        duration = (
            interval["end"]
            - interval["start"]
        ).total_seconds()

        user_id = (
            interval["discord_user_id"]
        )

        user_totals[
            user_id
        ] += duration

        user_game_totals[
            user_id
        ][
            interval["game_name"]
        ] += duration

    if not user_totals:
        await interaction.followup.send(
            "🎮 No gaming time found."
        )
        return

    # --------------------------------------
    # Ranking
    # --------------------------------------

    ranking = sorted(
        user_totals.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    leaderboard_lines = []

    for index, (user_id, seconds) in enumerate(ranking[:10]):
        member = (
            interaction.guild.get_member(user_id)
            if interaction.guild
            else None
        )
        name = member.display_name if member else f"<@{user_id}>"
        position = (
            MEDALS[index]
            if index < len(MEDALS)
            else f"`{index + 1}.`"
        )
        game, _ = get_top_game(user_game_totals[user_id])

        leaderboard_lines.append(
            f"{position} **{name}** · {format_duration(seconds)}\n"
            f"`{build_bar(seconds, ranking[0][1])}` {game}"
        )

    # --------------------------------------
    # Winner
    # --------------------------------------

    winner_id, winner_seconds = (
        ranking[0]
    )

    winner_member = None

    if interaction.guild:
        winner_member = (
            interaction.guild
            .get_member(
                winner_id
            )
        )

    if winner_member:
        winner_name = (
            winner_member.display_name
        )
    else:
        winner_name = (
            f"<@{winner_id}>"
        )

    # --------------------------------------
    # Winner's most played game
    # --------------------------------------

    winner_top_game, winner_top_game_seconds = get_top_game(
        user_game_totals[winner_id]
    )

    # --------------------------------------
    # Generate roast
    # --------------------------------------

    winner_level = get_roast_levels(
        [winner_id]
    )[winner_id]

    if winner_level == "off":
        roast = "Carnețelul e închis pentru acest jucător."
    else:
        roast = await create_roast(
            kind="top",
            task=(
                "Jucătorul din date e pe LOCUL 1 în clasamentul pentru "
                f"{PERIOD_LABELS[period]}. Înmânează-i premiul rușinii."
            ),
            facts=[
                f"Nume: {winner_name}",
                f"Timp jucat {PERIOD_LABELS[period]}: "
                f"{format_duration(winner_seconds)}",
                f"Cel mai jucat joc: {winner_top_game}",
            ],
            players={winner_id: winner_name},
            level=winner_level,
            fallback=(
                "Ai băgat program complet la gaming "
                "și tot n-ai pontat la un job adevărat."
            ),
        )

    # --------------------------------------
    # Embed
    # --------------------------------------

    embed = discord.Embed(
        title=f"🏆 Gaming Top — {title}",
        description="\n\n".join(leaderboard_lines),
        colour=discord.Colour.gold(),
    )

    if winner_member:
        embed.set_thumbnail(
            url=winner_member.display_avatar.url
        )

    share = round(100 * winner_top_game_seconds / winner_seconds)

    embed.add_field(
        name=f"{award_title}: {winner_name}" if winner_member else award_title,
        value=f"{share}% {winner_top_game}",
        inline=False,
    )

    embed.add_field(
        name="🍺 Verdict",
        value=split_sentences(roast)[:1024],
        inline=False,
    )

    group_seconds = sum(user_totals.values())

    embed.set_footer(
        text=(
            f"Total grup: {format_duration(group_seconds)} · "
            "Ieși afară. Grafica e incredibilă."
        )
    )

    if winner_level == "off":
        await interaction.followup.send(
            embed=embed,
        )
        return

    # Mentions inside an embed do not notify anyone.
    await interaction.followup.send(
        f"<@{winner_id}>",
        embed=embed,
        allowed_mentions=ping_only([winner_id]),
    )