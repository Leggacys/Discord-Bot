import os
import time

import discord
from discord.ext import commands

from database.repositories.roast_repository import get_roast_levels
from services.roaster import create_roast


WATCH_CHANNEL_ID = int(
    os.getenv("ROAST_CHANNEL_ID") or "0"
)

COOLDOWN_SECONDS = 60

cooldowns: dict[int, float] = {}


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

        roast = await create_roast(
            kind="everyone",
            task=(
                "Persoana din date a deranjat TOT serverul cu @everyone. "
                "Fă mișto de cât de important a crezut că e mesajul."
            ),
            facts=[
                f"Nume: {message.author.display_name}",
                f"Mesajul trimis: {message.content!r}",
            ],
            players={message.author.id: message.author.display_name},
            level=level,
            fallback=(
                "Ai dat @everyone pentru asta? "
                "Fă ceva cu viața ta, șefule."
            ),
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