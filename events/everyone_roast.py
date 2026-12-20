import os
import time
from datetime import datetime, timezone

import discord
from discord.ext import commands

from database.repositories.roast_repository import get_roast_levels
from services.periods import get_period
from services.roast_facts import build_player_facts, weekly_fact
from services.roaster import create_roast


WATCH_CHANNEL_ID = int(
    os.getenv("ROAST_CHANNEL_ID") or "0"
)

COOLDOWN_SECONDS = 60

cooldowns: dict[int, float] = {}


def get_play_facts(
    user_id: int,
    name: str,
) -> tuple[list[str], set[str]]:
    """Today's and this week's playtime. The roast works without them."""
    try:
        now = datetime.now(timezone.utc)
        start, end, _ = get_period("today", now)

        facts = build_player_facts(
            user_id=user_id,
            name=name,
            start=start,
            end=end,
            now=now,
        )

        return (
            [
                "Datele de mai jos sunt pentru AZI, dacă nu scrie altfel.",
                *facts.lines,
                weekly_fact(user_id, now),
            ],
            facts.angles,
        )
    except Exception as exc:
        print(
            f"Playtime unavailable for @everyone roast: {exc!r}",
            flush=True,
        )

        return [f"Nume: {name}"], set()


class EveryoneRoastListener(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
    ):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(
        self,
        message: discord.Message,
    ):
        # Ignore bots
        if message.author.bot:
            return

        # Only watch configured channel
        if (
            WATCH_CHANNEL_ID
            and message.channel.id
            != WATCH_CHANNEL_ID
        ):
            return

        # Only @everyone
        # Does not trigger for @here
        if "@everyone" not in message.content:
            return

        now = time.monotonic()

        last_roast = cooldowns.get(
            message.author.id,
            0,
        )

        if (
            now - last_roast
            < COOLDOWN_SECONDS
        ):
            return

        level = get_roast_levels(
            [message.author.id]
        )[message.author.id]

        if level == "off":
            return

        cooldowns[
            message.author.id
        ] = now

        play_facts, angles = get_play_facts(
            message.author.id,
            message.author.display_name,
        )

        roast = await create_roast(
            kind="everyone",
            task=(
                "Persoana din date a dat @everyone ca să cheme lumea la "
                "joacă. Pune-i în față orele deja jucate, mai ales cele de "
                "săptămâna asta, și miră-te că tot ea strigă la joc. Spune "
                "ce ar trebui să facă în loc, din contextul personal dacă "
                "există, sau să-i cheme pe ceilalți și la așa ceva. "
                "Agață-te de cuvintele din mesajul trimis. Dacă are puține "
                "ore, nu inventa altele: ia-o de invitație. "
                "Maximum 2 propoziții scurte. Energie, nu de copiat: «36 de "
                "ore săptămâna asta și tot tu strigi hai la Dota? Cheamă-i "
                "și la muncă.»"
            ),
            facts=[
                *play_facts,
                f"Mesajul trimis: {message.content!r}",
            ],
            players={message.author.id: message.author.display_name},
            level=level,
            fallback=(
                "Iar strigi lumea la joc? "
                "Cheamă-i o dată și la muncă, șefule."
            ),
            special_angles=angles,
        )

        await message.reply(
            roast,
            mention_author=True,
        )


async def setup(
    bot: commands.Bot,
):
    await bot.add_cog(
        EveryoneRoastListener(bot)
    )