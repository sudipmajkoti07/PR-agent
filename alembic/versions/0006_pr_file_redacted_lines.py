"""add pr_files.redacted_lines

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    cols = {c["name"] for c in inspector.get_columns("pr_files")}
    if "redacted_lines" not in cols:
        op.add_column("pr_files", sa.Column("redacted_lines", sa.Text(), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    cols = {c["name"] for c in inspector.get_columns("pr_files")}
    if "redacted_lines" in cols:
        op.drop_column("pr_files", "redacted_lines")
