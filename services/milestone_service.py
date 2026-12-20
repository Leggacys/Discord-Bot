import random
from datetime import datetime, timezone

import discord
from discord.ext import tasks

from commands.overall_gaming.today import format_duration
from database.repositories.roast_repository import (
    claim_event,
    get_roast_levels,
)
from services.periods import LOCAL_TZ, get_period
from services.roast_facts import (
    USEFUL_THINGS,
    build_player_facts,
    play_intervals,
    total_seconds,
)
from services.roaster import create_roast, ping_only, softest_level
from services.session_sync_service import get_games

MILESTONE_HOURS = [1, 2, 4]

# Friends this close to the same milestone share one message.
GROUP_SECONDS = 10 * 60

TONES = {
    1: "Ton ușor: abia a început, dar tu deja ai scos carnețelul.",
    2: "Ton dezamăgit: te așteptai la asta, dar tot doare.",
    4: "Ton dramatic: e o tragedie în mai multe acte.",
}


def reached_milestone(seconds: float) -> int | None:
    reached = [
        hours
        for hours in MILESTONE_HOURS
        if seconds >= hours * 3600
    ]

    return max(reached, default=None)


class MilestonePoller:
    """Roast people while they play, after 1, 2 and 4 hours in a day."""

    def __init__(self, bot: discord.Client, channel_id: int):
        self.bot = bot
        self.channel_id = channel_id
        self.handled: set[str] = set()

    def start(self) -> None:
        self.poll.start()

    @tasks.loop(minutes=1)
    async def poll(self) -> None:
        # An exception escaping this method stops the loop permanently.
        try:
            await self.check()
        except Exception as exc:
            print(
                f"Milestone check failed: {exc!r}",
                flush=True,
            )

    @poll.before_loop
    async def before_poll(self) -> None:
        await self.bot.wait_until_ready()

    def claim(self, user_id: int, day, hours: int) -> int | None:
        key = f"milestone:{day}:{user_id}:{hours}"

        if key in self.handled:
            return None

        log_id = claim_event(key, "milestone", user_id)
        self.handled.add(key)

        return log_id

    async def check(self) -> None:
        channel = self.bot.get_channel(self.channel_id)

        if channel is None:
            return

        playing = {
            member: games
            for member in channel.guild.members
            if not member.bot and (games := get_games(member))
        }

        if not playing:
            return

        now = datetime.now(timezone.utc)
        start, end, _ = get_period("today", now)
        day = start.astimezone(LOCAL_TZ).date()

        # Forget previous days.
        self.handled = {
            key for key in self.handled if f":{day}:" in key
        }

        levels = get_roast_levels(
            [member.id for member in playing]
        )

        played = {
            member: total_seconds(
                play_intervals(member.id, start, end, now)
            )
            for member in playing
            if levels[member.id] != "off"
        }

        for member, seconds in played.items():
            hours = reached_milestone(seconds)

            if hours is None:
                continue

            log_id = self.claim(member.id, day, hours)

            if log_id is None:
                continue

            group = {member: log_id}

            for friend, friend_seconds in played.items():
                if (
                    friend is not member
                    and playing[friend] & playing[member]
                    and reached_milestone(
                        friend_seconds + GROUP_SECONDS
                    ) == hours
                ):
                    friend_log_id = self.claim(friend.id, day, hours)

                    if friend_log_id is not None:
                        group[friend] = friend_log_id

            await self.announce(
                channel=channel,
                group=group,
                hours=hours,
                level=softest_level(
                    levels[item.id] for item in group
                ),
                start=start,
                end=end,
                now=now,
            )

    async def announce(
        self,
        *,
        channel,
        group: dict,
        hours: int,
        level: str,
        start: datetime,
        end: datetime,
        now: datetime,
    ) -> None:
        lines = [
            f"Ora locală acum: {now.astimezone(LOCAL_TZ):%H:%M}",
            "Ce se putea face util în timpul ăsta: "
            + random.choice(USEFUL_THINGS[hours]),
        ]
        angles = set()
        headers = []

        for member in group:
            facts = build_player_facts(
                user_id=member.id,
                name=member.display_name,
                start=start,
                end=end,
                now=now,
            )
            lines.extend(facts.lines)
            angles |= facts.angles
            headers.append(
                f"{member.mention} "
                f"({format_duration(facts.seconds)})"
            )

        target = (
            "Jucătorii din date joacă același joc CHIAR ACUM. "
            "Adresează-te grupului."
            if len(group) > 1
            else "Jucătorul din date joacă CHIAR ACUM."
        )

        roast = await create_roast(
            kind="milestone",
            task=(
                f"{target} S-a trecut de pragul de {hours}h de joc azi. "
                "Întrerupe jocul și amintește că putea ieși ceva util din "
                f"timpul ăsta. {TONES[hours]}"
            ),
            facts=lines,
            players={
                member.id: member.display_name
                for member in group
            },
            level=level,
            fallback=(
                "Am notat în carnețel. Puteai face ceva util, "
                "dar văd că avem alte priorități."
            ),
            special_angles=angles,
            log_ids={
                member.id: log_id
                for member, log_id in group.items()
            },
        )

        header = "⏰ " + ", ".join(headers)

        await channel.send(
            f"{header[:900]}\n{roast}",
            allowed_mentions=ping_only(
                member.id for member in group
            ),
        )
