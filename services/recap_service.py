from datetime import datetime, timedelta, timezone

import discord
from discord.ext import tasks

from commands.overall_gaming.intervals import build_play_intervals
from commands.overall_gaming.today import format_duration
from database.repositories.game_session_repository import (
    get_all_sessions_between,
)
from database.repositories.roast_repository import (
    claim_event,
    get_roast_levels,
)
from services.periods import LOCAL_TZ, local_time
from services.roast_facts import build_player_facts, describe_goal
from services.roaster import create_roast, has_goal, ping_only

# The recap covers 05:00 to 05:00, so a late night belongs to its evening.
DAY_START_HOUR = 5

# Post from 10:00. After 14:00 yesterday is old news.
POST_HOURS = range(10, 14)

MIN_SECONDS = 30 * 60
MAX_ROASTED = 5
MAX_LISTED = 15


class RecapPoller:
    """Post yesterday's playtime and what it could have become."""

    def __init__(self, bot: discord.Client, channel_id: int):
        self.bot = bot
        self.channel_id = channel_id
        self.last_day = None

    def start(self) -> None:
        self.poll.start()

    @tasks.loop(minutes=5)
    async def poll(self) -> None:
        # An exception escaping this method stops the loop permanently.
        try:
            await self.check()
        except Exception as exc:
            print(
                f"Daily recap failed: {exc!r}",
                flush=True,
            )

    @poll.before_loop
    async def before_poll(self) -> None:
        await self.bot.wait_until_ready()

    async def check(self) -> None:
        now = datetime.now(timezone.utc)
        local = now.astimezone(LOCAL_TZ)
        day = local.date() - timedelta(days=1)

        if local.hour not in POST_HOURS or self.last_day == day:
            return

        channel = self.bot.get_channel(self.channel_id)

        if channel is None:
            return

        claimed = claim_event(f"recap:{day}", "recap")
        self.last_day = day

        if claimed is None:
            return

        start = local_time(day, DAY_START_HOUR)
        end = local_time(local.date(), DAY_START_HOUR)

        totals = {}

        for item in build_play_intervals(
            get_all_sessions_between(start, end),
            start,
            end,
            now,
        ):
            user_id = item["discord_user_id"]

            totals[user_id] = totals.get(user_id, 0) + (
                item["end"] - item["start"]
            ).total_seconds()

        levels = get_roast_levels(totals)

        players = [
            (member, seconds)
            for user_id, seconds in sorted(
                totals.items(),
                key=lambda item: item[1],
                reverse=True,
            )
            if seconds >= MIN_SECONDS
            and levels[user_id] != "off"
            and (member := channel.guild.get_member(user_id))
        ]

        if not players:
            return

        embed = discord.Embed(
            title="📓 Caietul de datorii al lui Vasile — consumația de ieri",
            colour=discord.Colour.dark_gold(),
        )

        for member, seconds in players[:MAX_ROASTED]:
            facts = build_player_facts(
                user_id=member.id,
                name=member.display_name,
                start=start,
                end=end,
                now=now,
            )
            own_goal = has_goal(member.id)
            goal = describe_goal(seconds)

            roast = await create_roast(
                kind="recap",
                task=(
                    "Scrie verdictul pentru ziua de IERI a jucătorului. "
                    + (
                        "Construiește gluma în jurul scopului lui în viață: "
                        "cât s-a apropiat de el ieri, față de cât a jucat."
                        if own_goal
                        else "Construiește gluma în jurul calculului din "
                        "date: ce ar fi putut învăța cu timpul ăsta, față "
                        "de ce a făcut de fapt."
                    )
                ),
                facts=[
                    *facts.lines,
                    *([] if own_goal else [f"Calcul gata făcut: {goal}"]),
                ],
                players={member.id: member.display_name},
                level=levels[member.id],
                fallback=f"{goal}. Dar a fost mai important meciul.",
                special_angles=facts.angles,
            )

            embed.add_field(
                name=(
                    f"{member.display_name} — {format_duration(seconds)}"
                ),
                value=roast,
                inline=False,
            )

        others = players[MAX_ROASTED:MAX_LISTED]

        if others:
            embed.add_field(
                name="Au scăpat de data asta",
                value=", ".join(
                    f"{member.display_name} ({format_duration(seconds)})"
                    for member, seconds in others
                ),
                inline=False,
            )

        embed.set_footer(
            text="Între 05:00 și 05:00. Nu vrei pe caiet? /roast off"
        )

        # Mentions inside an embed do not notify anyone.
        roasted = [member for member, _ in players[:MAX_ROASTED]]

        await channel.send(
            " ".join(member.mention for member in roasted),
            embed=embed,
            allowed_mentions=ping_only(
                member.id for member in roasted
            ),
        )
