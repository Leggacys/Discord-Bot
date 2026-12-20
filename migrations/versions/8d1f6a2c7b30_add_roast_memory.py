"""add roast memory and settings

Revision ID: 8d1f6a2c7b30
Revises: 4c2290137572
Create Date: 2026-12-20 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '8d1f6a2c7b30'
down_revision: Union[str, Sequence[str], None] = '4c2290137572'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'roast_settings',
        sa.Column('discord_user_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('level', sa.String(length=10), nullable=False),
        sa.PrimaryKeyConstraint('discord_user_id'),
    )
    op.create_table(
        'roast_logs',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('discord_user_id', sa.BigInteger(), nullable=True),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('event_key', sa.String(length=120), nullable=True),
        sa.Column('angle', sa.String(length=40), nullable=True),
        sa.Column('content', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('event_key'),
    )
    op.create_index(
        op.f('ix_roast_logs_discord_user_id'),
        'roast_logs',
        ['discord_user_id'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_roast_logs_discord_user_id'), table_name='roast_logs')
    op.drop_table('roast_logs')
    op.drop_table('roast_settings')
