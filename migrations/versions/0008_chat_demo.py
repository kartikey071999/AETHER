"""Chat-driven development: chat threads, objective reference URLs, and the per-objective,
read-only web research grants the user gives by pasting a URL.

Revision ID: 0008_chat_demo
Revises: 0007_skills_workflows
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_chat_demo"
down_revision = "0007_skills_workflows"
branch_labels = None
depends_on = None

JSON_DOCUMENT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
EMPTY_LIST = sa.text("'[]'")


def upgrade() -> None:
    with op.batch_alter_table("objectives") as batch_op:
        batch_op.add_column(
            sa.Column("reference_urls", JSON_DOCUMENT, nullable=False, server_default=EMPTY_LIST)
        )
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
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=12), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_chat_messages_thread_created", "chat_messages", ["thread_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_chat_messages_thread_created", table_name="chat_messages")
    op.drop_table("chat_messages")
    op.drop_index("ix_user_web_grants_objective", table_name="user_web_grants")
    op.drop_table("user_web_grants")
    with op.batch_alter_table("objectives") as batch_op:
        batch_op.drop_column("reference_urls")
