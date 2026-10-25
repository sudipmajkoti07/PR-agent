"""telemetry columns on pr_reviews and review_findings

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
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
    _add_column_if_missing("pr_reviews", sa.Column("elapsed_seconds", sa.Float(), nullable=True))
    _add_column_if_missing("pr_reviews", sa.Column("llm_calls", sa.Integer(), nullable=True))
    _add_column_if_missing("pr_reviews", sa.Column("input_tokens", sa.Integer(), nullable=True))
    _add_column_if_missing("pr_reviews", sa.Column("output_tokens", sa.Integer(), nullable=True))

    _add_column_if_missing("review_findings", sa.Column("confidence", sa.Float(), nullable=True))
    _add_column_if_missing(
        "review_findings",
        sa.Column("needs_human_review", sa.Boolean(), nullable=True, server_default=sa.text("false")),
    )


def downgrade() -> None:
    _drop_column_if_exists("review_findings", "needs_human_review")
    _drop_column_if_exists("review_findings", "confidence")
    _drop_column_if_exists("pr_reviews", "output_tokens")
    _drop_column_if_exists("pr_reviews", "input_tokens")
    _drop_column_if_exists("pr_reviews", "llm_calls")
    _drop_column_if_exists("pr_reviews", "elapsed_seconds")
