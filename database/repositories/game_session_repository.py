from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select

from database.database import SessionLocal
from database import models
from database.models.game_session_model import GameSession
from database.models.user_model import User
from services.game_names import normalize_game_name


# How long a game may go unseen before its session is closed.
STOPPED_GRACE = timedelta(minutes=2)

# Longest bot downtime bridged when the same game is still running.
MAX_BRIDGED_GAP = timedelta(minutes=15)

# Sessions from before progress was saved have no last-seen time.
MAX_UNSAVED_AGE = timedelta(hours=12)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def ensure_user(
    discord_user_id: int,
    username: str,
    display_name: str | None,
):
    with SessionLocal() as session:
        user = session.get(
            User,
            discord_user_id,
        )

        if user is None:
            user = User(
                discord_user_id=discord_user_id,
                username=username,
                display_name=display_name,
            )

            session.add(user)

        else:
            user.username = username
            user.display_name = display_name

        session.commit()


def start_session(
    discord_user_id: int,
    game_name: str,
):
    with SessionLocal() as session:
        existing = session.scalar(
            select(GameSession)
            .where(
                GameSession.discord_user_id == discord_user_id,
                GameSession.game_name == game_name,
                GameSession.ended_at.is_(None),
            )
            .limit(1)
        )

        if existing:
            return

        game_session = GameSession(
            discord_user_id=discord_user_id,
            game_name=game_name,
            started_at=datetime.now(timezone.utc),
            duration_seconds=0,
        )

        session.add(game_session)
        session.commit()


def stop_session(
    discord_user_id: int,
    game_name: str,
) -> int | None:
    with SessionLocal() as session:
        game_session = session.scalar(
            select(GameSession)
            .where(
                GameSession.discord_user_id == discord_user_id,
                GameSession.game_name == game_name,
                GameSession.ended_at.is_(None),
            )
            .order_by(
                GameSession.started_at.desc()
            )
            .limit(1)
        )

        if game_session is None:
            return None

        now = datetime.now(timezone.utc)

        game_session.ended_at = now
        game_session.duration_seconds = max(
            0,
            int(
                (
                    now - as_utc(game_session.started_at)
                ).total_seconds()
            ),
        )

        session.commit()

        return game_session.duration_seconds


def sync_open_sessions(
    playing: dict[int, set[str]],
    now: datetime | None = None,
) -> list[tuple[int, str]]:
    """
    Save progress on open sessions and close the ones that ended unseen.

    While a session is open, duration_seconds holds the playtime confirmed
    so far. Returns (user id, game) pairs that still need a session.
    """
    now = now or datetime.now(timezone.utc)
    tracked = set()

    with SessionLocal() as session:
        open_sessions = session.scalars(
            select(GameSession)
            .where(
                GameSession.ended_at.is_(None),
            )
            .order_by(
                GameSession.started_at.desc()
            )
        ).all()

        for item in open_sessions:
            key = (item.discord_user_id, item.game_name)
            started_at = as_utc(item.started_at)
            saved = item.duration_seconds

            last_seen = started_at + timedelta(
                seconds=saved or 0
            )
            gap = now - last_seen

            is_playing = item.game_name in playing.get(
                item.discord_user_id,
                (),
            )

            if is_playing and key not in tracked:
                max_gap = (
                    MAX_UNSAVED_AGE
                    if saved is None
                    else MAX_BRIDGED_GAP
                )

                if gap <= max_gap:
                    item.duration_seconds = max(
                        0,
                        int((now - started_at).total_seconds()),
                    )
                    tracked.add(key)
                    continue

            elif not is_playing and gap <= STOPPED_GRACE:
                # The normal stop event is probably about to arrive.
                continue

            item.ended_at = last_seen
            item.duration_seconds = saved or 0

        session.commit()

    return [
        (user_id, game_name)
        for user_id, games in playing.items()
        for game_name in games
        if (user_id, game_name) not in tracked
    ]


def get_sessions_between(
    discord_user_id: int,
    start: datetime,
    end: datetime,
):
    with SessionLocal() as session:
        sessions = session.scalars(
            select(GameSession)
            .where(
                GameSession.discord_user_id == discord_user_id,

                GameSession.started_at < end,

                or_(
                    GameSession.ended_at.is_(None),
                    GameSession.ended_at > start,
                ),
            )
            .order_by(
                GameSession.started_at.desc()
            )
        ).all()

        return list(sessions)


def get_all_sessions_between(
    start: datetime,
    end: datetime,
):
    with SessionLocal() as session:
        sessions = session.scalars(
            select(GameSession)
            .where(
                GameSession.started_at < end,
                or_(
                    GameSession.ended_at.is_(None),
                    GameSession.ended_at > start,
                ),
            )
            .order_by(
                GameSession.started_at.desc()
            )
        ).all()

        return list(sessions)
    
def create_steam_session(
    *,
    discord_user_id: int,
    game_name: str,
    duration_seconds: int,
) -> None:
    if duration_seconds <= 0:
        return

    now = datetime.now(timezone.utc)

    started_at = now - timedelta(
        seconds=duration_seconds
    )

    with SessionLocal() as session:
        # Steam can report playtime late. If Discord saw the same game end
        # inside this block, the block belongs to that session.
        ended_at = now

        recent = session.scalars(
            select(GameSession)
            .where(
                GameSession.discord_user_id == discord_user_id,
                GameSession.source == "discord",
                or_(
                    GameSession.ended_at.is_(None),
                    GameSession.ended_at > started_at,
                ),
            )
        ).all()

        matching = [
            item
            for item in recent
            if normalize_game_name(item.game_name)
            == normalize_game_name(game_name)
        ]

        if matching and all(item.ended_at for item in matching):
            ended_at = min(
                now,
                max(as_utc(item.ended_at) for item in matching),
            )
            started_at = ended_at - timedelta(
                seconds=duration_seconds
            )

        game_session = GameSession(
            discord_user_id=discord_user_id,
            game_name=game_name,
            started_at=started_at,
            ended_at=ended_at,
            duration_seconds=duration_seconds,
            source="steam",
        )

        session.add(game_session)
        session.commit()
