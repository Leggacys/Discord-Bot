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

    medals = [
        "🥇",
        "🥈",
        "🥉",
    ]

    leaderboard_lines = []

    for index, (
        user_id,
        seconds,
    ) in enumerate(
        ranking[:10]
    ):
        member = None

        if interaction.guild:
            member = (
                interaction.guild
                .get_member(
                    user_id
                )
            )

        if member:
            display_name = (
                member.display_name
            )
        else:
            display_name = (
                f"<@{user_id}>"
            )

        if index < len(medals):
            position = medals[
                index
            ]
        else:
            position = (
                f"`{index + 1}.`"
            )

        leaderboard_lines.append(
            f"{position} "
            f"**{display_name}** — "
            f"{format_duration(seconds)}"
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

    winner_games = (
        user_game_totals[
            winner_id
        ]
    )

    (
        winner_top_game,
        winner_top_game_seconds,
    ) = max(
        winner_games.items(),
        key=lambda item: item[1],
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
        title=(
            f"🏆 Gaming Top — {title}"
        ),
        colour=(
            discord.Colour.orange()
        ),
    )

    embed.description = "\n".join(
        leaderboard_lines
    )

    embed.add_field(
        name=award_title,
        value=(
            f"**{winner_name}**\n"
            f"🎮 "
            f"{format_duration(winner_seconds)}\n"
            f"🏆 {winner_top_game} — "
            f"{format_duration(winner_top_game_seconds)}"
        ),
        inline=False,
    )

    embed.add_field(
        name="🍺 Verdict",
        value=roast,
        inline=False,
    )

    embed.set_footer(
        text=(
            "Ieși afară. "
            "Grafica e incredibilă."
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