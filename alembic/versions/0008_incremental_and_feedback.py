"""add pr_reviews.reviewed_files and finding_feedback table

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    pr_cols = {c["name"] for c in inspector.get_columns("pr_reviews")}
    if "reviewed_files" not in pr_cols:
        op.add_column("pr_reviews", sa.Column("reviewed_files", sa.Text(), nullable=True))

    if "finding_feedback" not in set(inspector.get_table_names()):
        op.create_table(
            "finding_feedback",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("repo_name", sa.String(255), nullable=False),
            sa.Column("pr_number", sa.Integer(), nullable=True),
            sa.Column("comment_id", sa.BigInteger(), nullable=False),
            sa.Column("finding_index", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("category", sa.String(100), nullable=True),
            sa.Column("tool_ref", sa.String(500), nullable=True),
            sa.Column("severity", sa.String(20), nullable=True),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("upvotes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("downvotes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("dismissed", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", TS, nullable=True),
            sa.Column("updated_at", TS, nullable=True),
            sa.UniqueConstraint("comment_id", "finding_index", name="uq_finding_feedback_comment_idx"),
        )
        op.create_index("ix_finding_feedback_repo_name", "finding_feedback", ["repo_name"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if "finding_feedback" in set(inspector.get_table_names()):
        op.drop_table("finding_feedback")

    pr_cols = {c["name"] for c in inspector.get_columns("pr_reviews")}
    if "reviewed_files" in pr_cols:
        op.drop_column("pr_reviews", "reviewed_files")
