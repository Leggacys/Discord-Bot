import discord
from discord import app_commands
from discord.ext import commands

from commands.roast.facts import (
    handle_fact_add,
    handle_fact_list,
    handle_fact_remove,
)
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
        description="Roast settings and material.",
    )

    fact = app_commands.Group(
        name="fact",
        description="True things the bot can use in roasts.",
        parent=roast,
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
            app_commands.Choice(
                name="Shame (always personal, from the first game of the day)",
                value="shame",
            ),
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

    @fact.command(
        name="add",
        description="Give the bot something true to roast a friend with.",
    )
    @app_commands.describe(
        member="Who it is about",
        text="Habits, famous fails. Start with 'Scop:' for what they want from life",
    )
    async def fact_add(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        text: app_commands.Range[str, 3, 200],
    ):
        await handle_fact_add(
            interaction,
            member,
            text,
        )

    @fact.command(
        name="list",
        description="Show facts about you, or the ones you added.",
    )
    @app_commands.describe(
        member="Leave empty to see facts about you",
    )
    async def fact_list(
        self,
        interaction: discord.Interaction,
        member: discord.Member | None = None,
    ):
        await handle_fact_list(
            interaction,
            member,
        )

    @fact.command(
        name="remove",
        description="Remove a fact about you or added by you.",
    )
    @app_commands.describe(
        number="Number shown by /roast fact list",
    )
    async def fact_remove(
        self,
        interaction: discord.Interaction,
        number: int,
    ):
        await handle_fact_remove(
            interaction,
            number,
        )

    async def cog_app_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ):
        print(
            f"Roast command failed: {error!r}",
            flush=True,
        )

        if not interaction.response.is_done():
            await interaction.response.send_message(
                "❌ Something went wrong. Nothing was changed.",
                ephemeral=True,
            )


async def setup(
    bot: commands.Bot,
):
    await bot.add_cog(
        RoastCommand(bot)
    )
