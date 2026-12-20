"""add roast facts

Revision ID: a3c5e7f91b24
Revises: 8d1f6a2c7b30
Create Date: 2026-12-20 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a3c5e7f91b24'
down_revision: Union[str, Sequence[str], None] = '8d1f6a2c7b30'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'roast_facts',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('discord_user_id', sa.BigInteger(), nullable=False),
        sa.Column('added_by', sa.BigInteger(), nullable=False),
        sa.Column('fact', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_roast_facts_discord_user_id'),
        'roast_facts',
        ['discord_user_id'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_roast_facts_discord_user_id'), table_name='roast_facts')
    op.drop_table('roast_facts')
