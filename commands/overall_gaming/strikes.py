import discord

from database.repositories.roast_repository import (
    count_strikes,
    get_last_weekly_winner,
    get_roast_levels,
)


async def handle_strikes(interaction: discord.Interaction):
    strikes = count_strikes()
    levels = get_roast_levels(strikes)
    holder = get_last_weekly_winner()

    lines = [
        f"{'👑' if user_id == holder else '▫️'} <@{user_id}> · "
        f"**{count}** {'❌' * min(count, 10)}"
        for user_id, count in sorted(
            strikes.items(),
            key=lambda item: item[1],
            reverse=True,
        )
        if levels[user_id] != "off"
    ]

    if not lines:
        await interaction.response.send_message(
            "Nobody has a strike yet. The first one is given on Monday "
            "at 12:00, to last week's top player."
        )
        return

    embed = discord.Embed(
        title="❌ Degeneratul săptămânii — strikes",
        description="\n".join(lines[:25]),
        colour=discord.Colour.dark_red(),
    )
    embed.set_footer(
        text="👑 = are rolul acum. Un strike pentru fiecare săptămână pe locul 1."
    )

    await interaction.response.send_message(embed=embed)
