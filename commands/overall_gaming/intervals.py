from datetime import datetime


def normalize_game_name(name: str) -> str:
    """Match names that differ only by case, spacing or trademark signs."""
    for symbol in "™®©":
        name = name.replace(symbol, "")

    return " ".join(name.split()).casefold()


def build_play_intervals(
    rows,
    start: datetime,
    end: datetime,
    now: datetime,
) -> list[dict]:
    """
    Turn session rows into non-overlapping play intervals.

    Rows are clipped to the requested period. Discord and Steam can both
    record the same playtime, so overlapping rows for the same user and
    game are combined and counted only once.
    """
    grouped: dict[tuple, list[dict]] = {}

    for row in rows:
        interval_start = max(row.started_at, start)
        interval_end = min(row.ended_at or now, end, now)

        if interval_end <= interval_start:
            continue

        key = (
            row.discord_user_id,
            normalize_game_name(row.game_name),
        )

        grouped.setdefault(key, []).append(
            {
                "discord_user_id": row.discord_user_id,
                "game_name": row.game_name,
                "start": interval_start,
                "end": interval_end,
                "source": row.source or "discord",
            }
        )

    result = []

    for intervals in grouped.values():
        intervals.sort(key=lambda item: item["start"])

        # One name per game, so totals are not split by source.
        game_name = next(
            (
                item["game_name"]
                for item in intervals
                if item["source"] == "discord"
            ),
            intervals[0]["game_name"],
        )

        merged: list[dict] = []

        for interval in intervals:
            interval["game_name"] = game_name

            if merged and interval["start"] < merged[-1]["end"]:
                previous = merged[-1]
                previous["end"] = max(
                    previous["end"],
                    interval["end"],
                )

                if interval["source"] == "discord":
                    previous["source"] = "discord"
            else:
                merged.append(interval)

        result.extend(merged)

    return sorted(result, key=lambda item: item["start"])
