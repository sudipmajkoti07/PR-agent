"""add review_jobs.run_after and pull_requests unique constraint

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    job_cols = {c["name"] for c in inspector.get_columns("review_jobs")}
    if "run_after" not in job_cols:
        op.add_column("review_jobs", sa.Column("run_after", TS, nullable=True))

    uq_names = {u["name"] for u in inspector.get_unique_constraints("pull_requests")}
    if "uq_pull_requests_repo_pr" not in uq_names:
        with op.batch_alter_table("pull_requests") as batch_op:
            batch_op.create_unique_constraint("uq_pull_requests_repo_pr", ["repo_name", "pr_number"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    uq_names = {u["name"] for u in inspector.get_unique_constraints("pull_requests")}
    if "uq_pull_requests_repo_pr" in uq_names:
        with op.batch_alter_table("pull_requests") as batch_op:
            batch_op.drop_constraint("uq_pull_requests_repo_pr", type_="unique")

    job_cols = {c["name"] for c in inspector.get_columns("review_jobs")}
    if "run_after" in job_cols:
        op.drop_column("review_jobs", "run_after")
