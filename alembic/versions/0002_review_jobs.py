"""review_jobs queue table

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "review_jobs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("repo_name", sa.String(255)),
        sa.Column("pr_number", sa.Integer),
        sa.Column("action", sa.String(50)),
        sa.Column("payload", sa.Text, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text),
        sa.Column("created_at", TS),
        sa.Column("locked_at", TS),
        sa.Column("finished_at", TS),
    )
    op.create_index("ix_review_jobs_repo_name", "review_jobs", ["repo_name"])
    op.create_index("ix_review_jobs_status", "review_jobs", ["status"])


def downgrade() -> None:
    op.drop_table("review_jobs")
