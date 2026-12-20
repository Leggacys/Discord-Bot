import discord

from database.repositories.roast_repository import (
    MAX_FACTS,
    add_roast_fact,
    get_roast_levels,
    list_roast_facts,
    remove_roast_fact,
)


async def handle_fact_add(
    interaction: discord.Interaction,
    member: discord.Member,
    text: str,
) -> None:
    text = " ".join(text.split())

    if member.bot:
        message = "❌ Bots have no feelings to hurt."

    elif get_roast_levels([member.id])[member.id] == "off":
        message = f"❌ {member.display_name} has roasts turned off."

    elif add_roast_fact(
        user_id=member.id,
        added_by=interaction.user.id,
        fact=text,
    ):
        message = (
            f"✅ Noted about **{member.display_name}**: {text}\n"
            "They can see and remove it with `/roast fact list`."
        )

    else:
        message = (
            f"❌ {member.display_name} already has {MAX_FACTS} facts. "
            "Remove one first."
        )

    await interaction.response.send_message(
        message,
        ephemeral=True,
    )


async def handle_fact_list(
    interaction: discord.Interaction,
    member: discord.Member | None,
) -> None:
    viewer_id = interaction.user.id
    target = member or interaction.user

    # People see everything about themselves, and only their own
    # contributions about others.
    facts = [
        fact
        for fact in list_roast_facts(target.id)
        if viewer_id in (target.id, fact.added_by)
    ]

    if not facts:
        await interaction.response.send_message(
            "No facts to show.",
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title=f"📓 Notebook: {target.display_name}"[:256],
        description="\n".join(
            f"`{fact.id}` {fact.fact} (from <@{fact.added_by}>)"
            for fact in facts
        ),
        colour=discord.Colour.dark_gold(),
    )

    embed.set_footer(
        text="Remove one with /roast fact remove and its number."
    )

    await interaction.response.send_message(
        embed=embed,
        ephemeral=True,
    )


async def handle_fact_remove(
    interaction: discord.Interaction,
    number: int,
) -> None:
    removed = remove_roast_fact(
        fact_id=number,
        requested_by=interaction.user.id,
    )

    await interaction.response.send_message(
        (
            "✅ Fact removed."
            if removed
            else "❌ You can only remove facts about you or added by you."
        ),
        ephemeral=True,
    )
