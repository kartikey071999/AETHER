"""Per-objective, read-only web research grants the user gives by pasting a URL in the chat.

Revision ID: 0008_user_web_grants
Revises: 0007_skills_workflows
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_user_web_grants"
down_revision = "0007_skills_workflows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_web_grants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "objective_id",
            sa.Uuid(),
            sa.ForeignKey("objectives.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("host", sa.String(length=253), nullable=False),
        sa.Column("granted_by", sa.String(length=24), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("objective_id", "host", name="uq_user_web_grants_objective_host"),
    )
    op.create_index("ix_user_web_grants_objective", "user_web_grants", ["objective_id"])


def downgrade() -> None:
    op.drop_index("ix_user_web_grants_objective", table_name="user_web_grants")
    op.drop_table("user_web_grants")
