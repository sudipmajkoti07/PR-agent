"""add review_jobs.delivery_id for webhook deduplication

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    cols = {c["name"] for c in inspector.get_columns("review_jobs")}
    if "delivery_id" not in cols:
        op.add_column("review_jobs", sa.Column("delivery_id", sa.String(100), nullable=True))
    idx_names = {i["name"] for i in inspector.get_indexes("review_jobs")}
    if "ix_review_jobs_delivery_id" not in idx_names:
        op.create_index("ix_review_jobs_delivery_id", "review_jobs", ["delivery_id"], unique=True)


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    idx_names = {i["name"] for i in inspector.get_indexes("review_jobs")}
    if "ix_review_jobs_delivery_id" in idx_names:
        op.drop_index("ix_review_jobs_delivery_id", table_name="review_jobs")
    cols = {c["name"] for c in inspector.get_columns("review_jobs")}
    if "delivery_id" in cols:
        op.drop_column("review_jobs", "delivery_id")
