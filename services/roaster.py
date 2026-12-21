import asyncio
import random

import discord

from database.repositories.roast_repository import (
    get_recent_roasts,
    list_roast_facts,
    save_roast,
)
from services.roast_service import write_roast

ANGLES = {
    "game": "Fă mișto de ceva specific jocului pe care îl joacă.",
    "tab": "Fă-i nota de plată: orele jucate sunt consumația lui de azi.",
    "last_round": (
        "Ia-l peste picior cu «ultima și plec», ca pe clientul care zice "
        "asta de la prânz."
    ),
    "drunk": (
        "Compară-l cu bețivul din colțul crâșmei, care iese mai bine la "
        "comparație."
    ),
    "banc": (
        "Spune-o ca pe un banc scurt de crâșmă, inventat acum, în care "
        "personajul e el și poanta e viața lui."
    ),
    "proverb": (
        "Strică un proverb sau o vorbă românească știută de toți, ca să i "
        "se potrivească."
    ),
    "closing": "E ora închiderii: dă-l afară din crâșmă și trimite-l la treabă.",
    "applause": (
        "Prefă-te uimit și felicită-l ironic pentru încă niște ore jucate, "
        "apoi «ce surpriză» că nimic altceva nu s-a schimbat."
    ),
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
    "ca un barman care ține minte tot, dar cu o poantă nouă."
)

COMPLIMENT = (
    "Azi ești neobișnuit de mândru de clientul tău: fă-i un compliment, "
    "dar otrăvește-l la final."
)

PERSONAL = (
    "Lovește unde doare: construiește toată gluma în jurul contextului "
    "personal și leagă-l de ce a jucat. Cât mai specific, ca o glumă pe "
    "care o înțelege doar gașca. Dacă are un scop în viață, arată-i cât de "
    "departe îl ține jocul de el."
)

# A fact starting with this is what the person wants from life.
GOAL_PREFIX = "scop:"

# How often a joke is built around a personal fact, when there is one.
PERSONAL_CHANCE = 0.6

# One is picked at random, otherwise every joke opens the same way.
SHAME_STYLES = [
    "Începe cu «Uau, încă...» și orele, apoi «Ce surpriză că...» și ce "
    "nu a realizat.",
    "Începe cu orele, sec, apoi întreabă-l cum se simte să fie tot sărac.",
    "Începe cu «Stai, lasă-mă să ghicesc» și ghicește ce n-a făcut azi.",
    "Prefă-te impresionat de programul lui, apoi enumeră scurt ce are "
    "de arătat pentru el: nimic.",
    "Pune-l față în față cu ce-și spune singur că vrea și arată-i că "
    "minte. Termină cu cât de sărac rămâne așa.",
    "Vorbește ca și cum ai fi renunțat la el și nici nu te mai miri.",
    "Citește-i din caietul de datorii: orele de joc într-o parte, ce a "
    "realizat în cealaltă. Coloana a doua e goală.",
    "Compară-l cu bețivii crâșmei: până și ei s-au dus azi la muncă.",
    "Felicită-l ironic pentru recordul de ore, apoi spune-i cine îl "
    "depășește între timp: toți ceilalți.",
]

SOFTNESS = ["soft", "normal", "brutal", "shame"]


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
    personal: bool = False,
    level: str = "normal",
) -> tuple[str, str]:
    # People who asked to be shamed always get the personal version.
    if personal and level == "shame":
        return "personal", f"{PERSONAL} {random.choice(SHAME_STYLES)}"

    last_angle = recent[0][0] if recent else None

    if (
        personal
        and last_angle != "personal"
        and random.random() < PERSONAL_CHANCE
    ):
        return "personal", PERSONAL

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


def split_goals(user_id: int) -> tuple[list[str], list[str]]:
    """Return (life goals, other facts) of a user."""
    goals, others = [], []

    for item in list_roast_facts(user_id):
        if item.fact.lower().startswith(GOAL_PREFIX):
            goals.append(item.fact[len(GOAL_PREFIX):].strip())
        else:
            others.append(item.fact)

    return goals, others


def has_goal(user_id: int) -> bool:
    try:
        return bool(split_goals(user_id)[0])
    except Exception as exc:
        print(
            f"Roast facts unavailable: {type(exc).__name__}",
            flush=True,
        )
        return False


def pick_personal_facts(players: dict[int, str]) -> list[str]:
    """
    A few random facts, so the same one is not used every time.

    One person's life goal is always included. In a group everyone gets a
    single line, or the joke has too much to say.
    """
    lines = []

    try:
        for user_id, name in players.items():
            goals, others = split_goals(user_id)
            goal_lines = [
                f"Scopul în viață al lui {name}: {goal}" for goal in goals
            ]
            other_lines = [
                f"Context personal adevărat despre {name}: {fact}"
                for fact in others
            ]

            if len(players) > 1:
                options = goal_lines + other_lines
                lines.extend(random.sample(options, min(1, len(options))))
                continue

            lines.extend(random.sample(goal_lines, min(1, len(goal_lines))))
            lines.extend(
                random.sample(
                    other_lines,
                    min(1 if goal_lines else 2, len(other_lines)),
                )
            )
    except Exception as exc:
        print(
            f"Roast facts unavailable: {type(exc).__name__}",
            flush=True,
        )

    return lines


async def create_roast(
    *,
    kind: str,
    task: str,
    facts: list[str],
    players: dict[int, str],
    level: str,
    fallback: str,
    special_angles: set[str] | None = None,
    log_ids: dict[int, int] | None = None,
) -> str:
    """
    Write a roast that avoids recent ones. Never raises.

    players maps the Discord ids of the roasted people to their names.
    """
    try:
        recent = get_recent_roasts(players)
    except Exception as exc:
        print(
            f"Roast memory unavailable: {type(exc).__name__}",
            flush=True,
        )
        recent = []

    personal_facts = pick_personal_facts(players)

    angle_name, angle = pick_angle(
        special_angles or set(),
        recent,
        personal=bool(personal_facts),
        level=level,
    )

    try:
        text = await asyncio.to_thread(
            write_roast,
            task=task,
            facts=[*facts, *personal_facts],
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
        for user_id in players:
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
