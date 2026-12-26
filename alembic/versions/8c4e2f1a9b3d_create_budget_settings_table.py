"""create budget_settings table

Revision ID: 8c4e2f1a9b3d
Revises: f24548dd61cc
Create Date: 2026-12-26 13:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8c4e2f1a9b3d'
down_revision: Union[str, Sequence[str], None] = 'f24548dd61cc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'budget_settings',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('period', sa.String(length=10), nullable=False),
        sa.Column('spend_limit', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('budget_settings')
