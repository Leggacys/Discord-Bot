import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from commands.overall_gaming.intervals import build_play_intervals
from commands.overall_gaming.today import format_duration
from database.repositories.game_session_repository import (
    get_sessions_between,
)
from database.repositories.user_repository import get_daily_gaming_limit
from services.periods import LOCAL_TZ, get_period, split_by_local_hour

STREAK_DAYS = 14

# Approximate hours needed: EU minimum for basic medical training, usual
# estimate for B2 English, EASA minimum for a private pilot licence, and
# practical lessons for a Romanian category B driving licence.
LONG_GOALS = [
    (5500, "cele 5.500 de ore minime de pregătire ale unui medic"),
    (600, "cele aproximativ 600 de ore pentru engleză la nivel B2"),
    (45, "cele 45 de ore minime de zbor pentru licența de pilot privat"),
    (30, "cele 30 de ore de condus de la școala de șoferi"),
]

# The doctor joke is the favourite, so it comes up more often.
GOAL_WEIGHTS = [3, 1, 1, 1]

USEFUL_THINGS = {
    1: [
        "o alergare de 5 km și un duș",
        "o ciorbă făcută de la zero",
        "curățenie în toată camera",
        "un telefon dat bunicilor și încă 40 de minute libere",
    ],
    2: [
        "un film întreg, cu tot cu generic",
        "un antrenament la sală, cu drum dus-întors",
        "CV-ul actualizat și trimis în zece locuri",
    ],
    4: [
        "un drum de la București la Brașov și o plimbare acolo",
        "jumătate dintr-o zi de muncă, plătită",
        "mai bine de jumătate dintr-o carte de 300 de pagini",
    ],
}


@dataclass
class PlayerFacts:
    seconds: float
    lines: list[str]
    angles: set[str] = field(default_factory=set)


def ro_count(number: int, one: str, many: str) -> str:
    """Romanian counting: 'un an', '4 ani', '20 de ani'."""
    if number == 1:
        return one

    needs_de = number % 100 == 0 or number % 100 >= 20

    return f"{number}{' de' if needs_de else ''} {many}"


def time_to_goal(goal_hours: float, hours_per_day: float) -> str:
    days = goal_hours / hours_per_day

    if days < 60:
        return ro_count(max(1, round(days)), "o zi", "zile")

    if days < 700:
        return ro_count(round(days / 30.4), "o lună", "luni")

    return ro_count(round(days / 365), "un an", "ani")


def describe_goal(seconds: float) -> str:
    goal_hours, label = random.choices(
        LONG_GOALS,
        weights=GOAL_WEIGHTS,
    )[0]

    return (
        "Dacă ar investi zilnic atâta timp cât a jucat, "
        f"ar strânge {label} în aproximativ "
        f"{time_to_goal(goal_hours, seconds / 3600)}"
    )


def play_intervals(
    user_id: int,
    start: datetime,
    end: datetime,
    now: datetime,
) -> list[dict]:
    return build_play_intervals(
        get_sessions_between(user_id, start, end),
        start,
        end,
        now,
    )


def total_seconds(intervals: list[dict]) -> float:
    return sum(
        (item["end"] - item["start"]).total_seconds()
        for item in intervals
    )


def count_streak(
    user_id: int,
    start: datetime,
    end: datetime,
    now: datetime,
) -> int:
    first = start - timedelta(days=STREAK_DAYS - 1)

    played = {
        local.date()
        for item in play_intervals(user_id, first, end, now)
        for local, _ in split_by_local_hour(
            item["start"],
            item["end"],
        )
    }

    day = start.astimezone(LOCAL_TZ).date()
    streak = 0

    while day in played and streak < STREAK_DAYS:
        streak += 1
        day -= timedelta(days=1)

    return streak


def weekly_fact(user_id: int, now: datetime) -> str:
    start, end, _ = get_period("week", now)
    seconds = total_seconds(
        play_intervals(user_id, start, end, now)
    )

    return f"Total jucat săptămâna asta: {format_duration(seconds)}"


def build_player_facts(
    *,
    user_id: int,
    name: str,
    start: datetime,
    end: datetime,
    now: datetime,
) -> PlayerFacts:
    """Collect true, joke-worthy details about one day of playing."""
    intervals = play_intervals(user_id, start, end, now)
    seconds = total_seconds(intervals)

    games = defaultdict(float)
    late_seconds = 0.0

    for item in intervals:
        games[item["game_name"]] += total_seconds([item])

        late_seconds += sum(
            chunk
            for local, chunk in split_by_local_hour(
                item["start"],
                item["end"],
            )
            if local.hour < 5
        )

    facts = PlayerFacts(
        seconds=seconds,
        lines=[
            f"Nume: {name}",
            f"Timp jucat: {format_duration(seconds)}",
        ],
    )

    top_games = sorted(
        games.items(),
        key=lambda item: item[1],
        reverse=True,
    )[:3]

    if top_games:
        facts.lines.append(
            "Jocuri: "
            + ", ".join(
                f"{game} ({format_duration(played)})"
                for game, played in top_games
            )
        )

    if late_seconds >= 15 * 60:
        facts.lines.append(
            "A jucat între miezul nopții și 5 dimineața: "
            f"{format_duration(late_seconds)}"
        )
        facts.angles.add("late")

    previous_seconds = total_seconds(
        play_intervals(
            user_id,
            start - timedelta(days=1),
            start,
            now,
        )
    )

    if previous_seconds >= 15 * 60:
        facts.lines.append(
            f"În ziua precedentă: {format_duration(previous_seconds)}"
        )
        facts.angles.add("compare")

    streak = count_streak(user_id, start, end, now)

    if streak >= 3:
        at_least = "cel puțin " if streak >= STREAK_DAYS else ""

        facts.lines.append(
            "Zile la rând cu gaming: "
            f"{at_least}{ro_count(streak, 'o zi', 'zile')}"
        )
        facts.angles.add("streak")

    limit = get_daily_gaming_limit(user_id)

    if limit and seconds > limit * 60:
        facts.lines.append(
            "Și-a pus singur o limită zilnică de "
            f"{format_duration(limit * 60)} și a depășit-o"
        )
        facts.angles.add("limit")

    return facts
