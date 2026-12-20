from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from database.database import SessionLocal, engine
from database.models.roast_model import RoastLog, RoastSetting

DEFAULT_LEVEL = "normal"


def roast_tables_exist() -> bool:
    tables = inspect(engine).get_table_names()

    return {"roast_settings", "roast_logs"} <= set(tables)


def get_roast_levels(user_ids) -> dict[int, str]:
    """Return a level for every given user."""
    levels = {user_id: DEFAULT_LEVEL for user_id in user_ids}

    try:
        with SessionLocal() as session:
            rows = session.scalars(
                select(RoastSetting)
                .where(
                    RoastSetting.discord_user_id.in_(list(levels))
                )
            ).all()

            levels.update(
                {row.discord_user_id: row.level for row in rows}
            )
    except SQLAlchemyError as exc:
        # Older roasts must keep working before the migration has run.
        print(
            f"Roast levels unavailable: {type(exc).__name__}",
            flush=True,
        )

    return levels


def set_roast_level(user_id: int, level: str) -> None:
    with SessionLocal() as session:
        session.merge(
            RoastSetting(
                discord_user_id=user_id,
                level=level,
            )
        )
        session.commit()


def claim_event(
    event_key: str,
    kind: str,
    user_id: int | None = None,
) -> int | None:
    """Reserve an event. Returns None if it was already handled."""
    with SessionLocal() as session:
        log = RoastLog(
            discord_user_id=user_id,
            kind=kind,
            event_key=event_key,
        )
        session.add(log)

        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return None

        return log.id


def save_roast(
    *,
    user_id: int,
    kind: str,
    angle: str,
    content: str,
    log_id: int | None = None,
) -> None:
    with SessionLocal() as session:
        log = session.get(RoastLog, log_id) if log_id else None

        if log is None:
            log = RoastLog(
                discord_user_id=user_id,
                kind=kind,
            )
            session.add(log)

        log.angle = angle
        log.content = content
        session.commit()


def get_recent_roasts(
    user_ids,
    limit: int = 6,
) -> list[tuple[str | None, str]]:
    """Return (angle, text) pairs, newest first."""
    with SessionLocal() as session:
        rows = session.execute(
            select(RoastLog.angle, RoastLog.content)
            .where(
                RoastLog.discord_user_id.in_(list(user_ids)),
                RoastLog.content.is_not(None),
            )
            .order_by(RoastLog.id.desc())
            # Group roasts are stored once per player.
            .limit(limit * 3)
        ).all()

    unique = dict.fromkeys(
        (angle, content) for angle, content in rows
    )

    return list(unique)[:limit]
