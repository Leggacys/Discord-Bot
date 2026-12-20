from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RoastSetting(Base):
    """How hard a user wants to be roasted."""

    __tablename__ = "roast_settings"

    discord_user_id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=False,
    )

    level: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )


class RoastFact(Base):
    """Something true about a user that roasts may use."""

    __tablename__ = "roast_facts"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )

    discord_user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        index=True,
    )

    added_by: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    fact: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )


class RoastLog(Base):
    """Past roasts, used as memory and to never send an event twice."""

    __tablename__ = "roast_logs"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )

    discord_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        index=True,
    )

    kind: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    event_key: Mapped[str | None] = mapped_column(
        String(120),
        unique=True,
        nullable=True,
    )

    angle: Mapped[str | None] = mapped_column(
        String(40),
        nullable=True,
    )

    content: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
