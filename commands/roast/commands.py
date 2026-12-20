import discord
from discord import app_commands
from discord.ext import commands

from database.repositories.roast_repository import set_roast_level


async def save_level(
    interaction: discord.Interaction,
    level: str,
    message: str,
) -> None:
    try:
        set_roast_level(interaction.user.id, level)
    except Exception as exc:
        print(
            f"Failed to save roast level: {exc!r}",
            flush=True,
        )
        message = "❌ I couldn't save your roast setting."

    await interaction.response.send_message(
        message,
        ephemeral=True,
    )


class RoastCommand(commands.Cog):
    roast = app_commands.Group(
        name="roast",
        description="Choose how hard the bot roasts you.",
    )

    def __init__(
        self,
        bot: commands.Bot,
    ):
        self.bot = bot

    @roast.command(
        name="off",
        description="Stop the bot from roasting you.",
    )
    async def off(
        self,
        interaction: discord.Interaction,
    ):
        await save_level(
            interaction,
            "off",
            "✅ No more roasts. Use `/roast level` to turn them back on.",
        )

    @roast.command(
        name="level",
        description="Set how hard the bot roasts you.",
    )
    @app_commands.describe(
        level="Roast intensity",
    )
    @app_commands.choices(
        level=[
            app_commands.Choice(name="Soft", value="soft"),
            app_commands.Choice(name="Normal", value="normal"),
            app_commands.Choice(name="Brutal", value="brutal"),
        ]
    )
    async def level(
        self,
        interaction: discord.Interaction,
        level: app_commands.Choice[str],
    ):
        await save_level(
            interaction,
            level.value,
            f"✅ Roast level set to **{level.name}**.",
        )


async def setup(
    bot: commands.Bot,
):
    await bot.add_cog(
        RoastCommand(bot)
    )
