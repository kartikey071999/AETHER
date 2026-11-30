"""Record whether an objective's completion criteria were written by the user.

Revision ID: 0009_criteria_from_user
Revises: 0008_chat_demo
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_criteria_from_user"
down_revision = "0008_chat_demo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("objectives") as batch_op:
        batch_op.add_column(
            sa.Column("criteria_from_user", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("objectives") as batch_op:
        batch_op.drop_column("criteria_from_user")
