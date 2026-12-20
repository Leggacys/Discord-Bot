from collections import defaultdict
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import tasks

from commands.overall_gaming.intervals import build_play_intervals
from commands.overall_gaming.today import format_duration
from commands.overall_gaming.top import get_top_game, split_sentences
from database.repositories.game_session_repository import (
    get_all_sessions_between,
)
from database.repositories.roast_repository import (
    WEEKLY_KIND,
    claim_event,
    count_strikes,
    get_last_weekly_winner,
    get_roast_levels,
)
from services.periods import LOCAL_TZ, get_period
from services.roast_facts import ro_count
from services.roaster import create_roast, ping_only

ROLE_NAME = "Degeneratul săptămânii"

# Last week is judged on Monday from 12:00, after the daily recap. If the bot
# was down, Tuesday still counts. Later than that the week is skipped.
POST_AFTER = timedelta(hours=12)
POST_BEFORE = timedelta(hours=48)


class WeeklyPoller:
    """Give a role to last week's top player and count their strikes."""

    def __init__(self, bot: discord.Client, channel_id: int):
        self.bot = bot
        self.channel_id = channel_id
        self.last_week = None
        self.last_problem: str | None = None

    def start(self) -> None:
        self.poll.start()

    @tasks.loop(minutes=5)
    async def poll(self) -> None:
        # An exception escaping this method stops the loop permanently.
        try:
            await self.check()
        except Exception as exc:
            print(
                f"Weekly title failed: {exc!r}",
                flush=True,
            )

    @poll.before_loop
    async def before_poll(self) -> None:
        await self.bot.wait_until_ready()

    async def check(self) -> None:
        channel = self.bot.get_channel(self.channel_id)

        if channel is None:
            return

        now = datetime.now(timezone.utc)
        this_week, _, _ = get_period("week", now)

        if (
            POST_AFTER <= now - this_week < POST_BEFORE
            and self.last_week != this_week
        ):
            await self.judge_week(channel, this_week, now)
            self.last_week = this_week

        # Runs every time, so the role is fixed as soon as a missing
        # permission is granted.
        await self.sync_role(channel.guild)

    async def judge_week(
        self,
        channel,
        end: datetime,
        now: datetime,
    ) -> None:
        # One minute before this week is always inside the previous one.
        start, _, _ = get_period("week", end - timedelta(minutes=1))

        games = defaultdict(lambda: defaultdict(float))

        for item in build_play_intervals(
            get_all_sessions_between(start, end),
            start,
            end,
            now,
        ):
            games[item["discord_user_id"]][item["game_name"]] += (
                item["end"] - item["start"]
            ).total_seconds()

        levels = get_roast_levels(games)

        winner = next(
            (
                member
                for user_id in sorted(
                    games,
                    key=lambda user_id: sum(games[user_id].values()),
                    reverse=True,
                )
                if levels[user_id] != "off"
                and (member := channel.guild.get_member(user_id))
            ),
            None,
        )

        if winner is None:
            return

        day = start.astimezone(LOCAL_TZ).date()
        log_id = claim_event(
            f"{WEEKLY_KIND}:{day}",
            WEEKLY_KIND,
            winner.id,
        )

        if log_id is None:
            return

        problem = await self.sync_role(channel.guild)
        strikes = count_strikes()[winner.id]
        seconds = sum(games[winner.id].values())
        top_game, _ = get_top_game(games[winner.id])

        roast = await create_roast(
            kind=WEEKLY_KIND,
            task=(
                "Jucătorul din date a jucat cel mai mult SĂPTĂMÂNA TRECUTĂ "
                f"și primește rolul «{ROLE_NAME}» pentru toată săptămâna. "
                "Înmânează-i-l solemn și umilitor. Dacă are mai multe "
                "strike-uri, folosește numărul lor."
            ),
            facts=[
                f"Nume: {winner.display_name}",
                f"Timp jucat săptămâna trecută: {format_duration(seconds)}",
                f"Cel mai jucat joc: {top_game}",
                "De câte ori a luat titlul, cu tot cu acum: "
                f"{ro_count(strikes, 'dată', 'ori')}",
            ],
            players={winner.id: winner.display_name},
            level=levels[winner.id],
            fallback="Poartă rolul cu rușine. L-ai muncit oră cu oră.",
            log_ids={winner.id: log_id},
        )

        embed = discord.Embed(
            title=f"👑 {ROLE_NAME}: {winner.display_name}",
            description=(
                f"**{format_duration(seconds)}** · {top_game}\n"
                f"**Strike {strikes}** {'❌' * min(strikes, 10)}"
            ),
            colour=discord.Colour.dark_red(),
        )
        embed.set_thumbnail(url=winner.display_avatar.url)
        embed.add_field(
            name="🍺 Verdict",
            value=split_sentences(roast)[:1024],
            inline=False,
        )
        embed.set_footer(
            text=(
                f"⚠️ Nu am putut da rolul: {problem}"
                if problem
                else "Rolul rămâne până lunea viitoare. /gaming strikes"
            )
        )

        # Mentions inside an embed do not notify anyone.
        await channel.send(
            winner.mention,
            embed=embed,
            allowed_mentions=ping_only([winner.id]),
        )

    async def sync_role(self, guild) -> str | None:
        """Give the role to the current winner only. Returns a problem."""
        problem = None

        if not guild.me.guild_permissions.manage_roles:
            problem = "îmi lipsește permisiunea Manage Roles"
        else:
            try:
                await self.move_role(guild)
            except discord.Forbidden:
                problem = "rolul e deasupra rolului meu"
            except discord.HTTPException as exc:
                problem = f"eroare Discord {exc.status}"

        if problem and problem != self.last_problem:
            print(f"Weekly role not assigned: {problem}", flush=True)

        self.last_problem = problem

        return problem

    async def move_role(self, guild) -> None:
        winner_id = get_last_weekly_winner()
        role = discord.utils.get(guild.roles, name=ROLE_NAME)

        if (
            winner_id is not None
            and get_roast_levels([winner_id])[winner_id] == "off"
        ):
            winner_id = None

        for member in list(role.members) if role else []:
            if member.id != winner_id:
                await member.remove_roles(role)

        winner = guild.get_member(winner_id) if winner_id else None

        if winner is None:
            return

        if role is None:
            role = await guild.create_role(
                name=ROLE_NAME,
                colour=discord.Colour.dark_red(),
                # Shown as a separate group in the member list.
                hoist=True,
            )

        if role not in winner.roles:
            await winner.add_roles(role)
