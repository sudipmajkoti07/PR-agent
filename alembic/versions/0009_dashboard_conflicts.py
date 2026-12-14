"""merge conflict state on reviews, PR installation id, conflict_resolutions table

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    pr_cols = {c["name"] for c in inspector.get_columns("pull_requests")}
    if "installation_id" not in pr_cols:
        op.add_column("pull_requests", sa.Column("installation_id", sa.BigInteger(), nullable=True))

    review_cols = {c["name"] for c in inspector.get_columns("pr_reviews")}
    if "has_merge_conflict" not in review_cols:
        op.add_column("pr_reviews", sa.Column("has_merge_conflict", sa.Boolean(), nullable=True))
    if "conflict_analysis" not in review_cols:
        op.add_column("pr_reviews", sa.Column("conflict_analysis", sa.Text(), nullable=True))

    if "conflict_resolutions" not in set(inspector.get_table_names()):
        op.create_table(
            "conflict_resolutions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("repo_name", sa.String(255), nullable=False),
            sa.Column("pr_number", sa.Integer(), nullable=False),
            sa.Column("source", sa.String(20), nullable=False, server_default="comment"),
            sa.Column("requested_by", sa.String(255), nullable=True),
            sa.Column("mode", sa.String(20), nullable=True),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("message", sa.Text(), nullable=True),
            sa.Column("branch", sa.String(255), nullable=True),
            sa.Column("commit_sha", sa.String(100), nullable=True),
            sa.Column("resolution_pr_url", sa.String(500), nullable=True),
            sa.Column("conflict_analysis", sa.Text(), nullable=True),
            sa.Column("created_at", TS, nullable=True),
        )
        op.create_index("ix_conflict_resolutions_repo_name", "conflict_resolutions", ["repo_name"])
        op.create_index("ix_conflict_resolutions_pr_number", "conflict_resolutions", ["pr_number"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if "conflict_resolutions" in set(inspector.get_table_names()):
        op.drop_table("conflict_resolutions")

    review_cols = {c["name"] for c in inspector.get_columns("pr_reviews")}
    for col in ("conflict_analysis", "has_merge_conflict"):
        if col in review_cols:
            op.drop_column("pr_reviews", col)

    pr_cols = {c["name"] for c in inspector.get_columns("pull_requests")}
    if "installation_id" in pr_cols:
        op.drop_column("pull_requests", "installation_id")
