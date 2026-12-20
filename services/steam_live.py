"""What Steam shows people playing, for games Discord does not show."""

from datetime import datetime, timedelta, timezone

from services.game_names import normalize_game_name

# How long the last answer is trusted while Steam does not respond.
MAX_AGE = timedelta(minutes=5)

# Steam adds playtime in blocks of about 30 minutes, also for people who
# hide what they play. A new block means they played until just now.
BLOCK_AGE = timedelta(minutes=6)

_enabled = False
_updated_at: datetime | None = None
_playing: dict[int, str] = {}
_blocks: dict[int, tuple[str, datetime]] = {}


def enable() -> None:
    global _enabled
    _enabled = True


def reset() -> None:
    global _enabled, _updated_at
    _enabled = False
    _updated_at = None
    _playing.clear()
    _blocks.clear()


def set_playing(playing: dict[int, str]) -> None:
    global _updated_at
    _updated_at = datetime.now(timezone.utc)
    _playing.clear()
    _playing.update(playing)


def add_block(user_id: int, game_name: str) -> None:
    _blocks[user_id] = (game_name, datetime.now(timezone.utc))


def is_fresh() -> bool:
    return (
        _updated_at is not None
        and datetime.now(timezone.utc) - _updated_at <= MAX_AGE
    )


def is_ready() -> bool:
    """False while Steam is used but its current answer is unknown."""
    return not _enabled or is_fresh()


def add_live_game(user_id: int, games: set[str]) -> set[str]:
    """Add the game Steam shows, unless Discord already shows it."""
    game = _playing.get(user_id) if is_fresh() else None

    if game is None or normalize_game_name(game) in {
        normalize_game_name(name) for name in games
    }:
        return games

    return games | {game}


def get_block_games(user_id: int) -> set[str]:
    game, added_at = _blocks.get(user_id, (None, None))

    if game and datetime.now(timezone.utc) - added_at <= BLOCK_AGE:
        return {game}

    return set()
