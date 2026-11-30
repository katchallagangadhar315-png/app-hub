"""widen_user_app_icon

Revision ID: 9a4b2c3d5e61
Revises: 8f3a1c2d4e50
Create Date: 2026-11-30 12:25:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9a4b2c3d5e61"
down_revision: Union[str, None] = "8f3a1c2d4e50"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("user_apps", schema=None) as batch_op:
        batch_op.alter_column(
            "icon",
            existing_type=sa.String(length=255),
            type_=sa.Text(),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("user_apps", schema=None) as batch_op:
        batch_op.alter_column(
            "icon",
            existing_type=sa.Text(),
            type_=sa.String(length=255),
            existing_nullable=False,
        )
