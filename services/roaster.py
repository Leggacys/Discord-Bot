import asyncio
import random

import discord

from database.repositories.roast_repository import (
    get_recent_roasts,
    save_roast,
)
from services.roast_service import write_roast

ANGLES = {
    "game": "Fă mișto de ceva specific jocului pe care îl joacă.",
    "notebook": "Citește verdictul ca pe o notă din carnețelul tău.",
    "furniture": "Povestește din perspectiva scaunului, mouse-ului sau PC-ului.",
    "documentary": "Comentează ca într-un documentar despre natură.",
    "future": "Imaginează-ți cum povestește asta nepoților peste 40 de ani.",
    "official": "Formulează ca un act oficial absurd de la primărie.",
    "useful": "Compară timpul jucat cu ceva util, dar banal, de făcut.",
}

# Offered only when the data supports them.
SPECIAL_ANGLES = {
    "compare": "Compară cu cât a jucat în ziua precedentă.",
    "streak": "Leagă-te de numărul de zile la rând în care a jucat.",
    "late": "Leagă-te de cât de târziu în noapte joacă.",
    "limit": (
        "Leagă-te de limita zilnică pe care singur și-a pus-o "
        "și a încălcat-o."
    ),
}

CALLBACK = (
    "Fă o trimitere scurtă la una dintre glumele tale recente, "
    "ca un unchi care nu uită, dar cu o poantă nouă."
)

COMPLIMENT = (
    "Azi ești neobișnuit de mândru: fă-i un compliment, "
    "dar otrăvește-l la final."
)

SOFTNESS = ["soft", "normal", "brutal"]


def ping_only(user_ids) -> discord.AllowedMentions:
    """Let a message notify these users and nobody else."""
    return discord.AllowedMentions(
        everyone=False,
        roles=False,
        users=[discord.Object(id=user_id) for user_id in user_ids],
    )


def softest_level(levels) -> str:
    """A group is roasted only as hard as its most sensitive member."""
    return min(levels, key=SOFTNESS.index)


def pick_angle(
    special: set[str],
    recent: list[tuple[str | None, str]],
) -> tuple[str, str]:
    if random.random() < 0.05:
        return "compliment", COMPLIMENT

    options = dict(ANGLES)
    options.update(
        {name: SPECIAL_ANGLES[name] for name in sorted(special)}
    )

    if len(recent) >= 3:
        options["callback"] = CALLBACK

    used = {angle for angle, _ in recent[:4]}
    fresh = [name for name in options if name not in used]
    name = random.choice(fresh)

    return name, options[name]


async def create_roast(
    *,
    kind: str,
    task: str,
    facts: list[str],
    user_ids: list[int],
    level: str,
    fallback: str,
    special_angles: set[str] | None = None,
    log_ids: dict[int, int] | None = None,
) -> str:
    """Write a roast that avoids recent ones. Never raises."""
    try:
        recent = get_recent_roasts(user_ids)
    except Exception as exc:
        print(
            f"Roast memory unavailable: {type(exc).__name__}",
            flush=True,
        )
        recent = []

    angle_name, angle = pick_angle(special_angles or set(), recent)

    try:
        text = await asyncio.to_thread(
            write_roast,
            task=task,
            facts=facts,
            level=level,
            angle=angle,
            previous=[content for _, content in recent],
        )
    except Exception as exc:
        print(
            f"Failed to generate {kind} roast: {exc!r}",
            flush=True,
        )
        return fallback

    try:
        for user_id in user_ids:
            save_roast(
                user_id=user_id,
                kind=kind,
                angle=angle_name,
                content=text,
                log_id=(log_ids or {}).get(user_id),
            )
    except Exception as exc:
        print(
            f"Roast not saved to memory: {type(exc).__name__}",
            flush=True,
        )

    return text
