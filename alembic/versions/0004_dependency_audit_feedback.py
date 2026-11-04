"""add dependency_audit_feedback to pr_reviews

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _add_column_if_missing(table: str, column: sa.Column) -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {c["name"] for c in inspector.get_columns(table)}
    if column.name not in existing:
        op.add_column(table, column)


def _drop_column_if_exists(table: str, name: str) -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {c["name"] for c in inspector.get_columns(table)}
    if name in existing:
        op.drop_column(table, name)


def upgrade() -> None:
    _add_column_if_missing("pr_reviews", sa.Column("dependency_audit_feedback", sa.Text(), nullable=True))


def downgrade() -> None:
    _drop_column_if_exists("pr_reviews", "dependency_audit_feedback")
