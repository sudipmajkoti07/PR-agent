"""baseline schema

Creates the original tables. Tables that already exist (databases created earlier by
`Base.metadata.create_all`) are skipped, so this is safe to run on an existing database.

Revision ID: 0001
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def _create(name, *cols):
    if not sa.inspect(op.get_bind()).has_table(name):
        op.create_table(name, *cols)


def upgrade() -> None:
    _create(
        "pull_requests",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("repo_name", sa.String(255), nullable=False),
        sa.Column("pr_number", sa.Integer, nullable=False),
        sa.Column("title", sa.String(500)),
        sa.Column("author", sa.String(255)),
        sa.Column("pr_url", sa.String(500)),
        sa.Column("created_at", TS),
        sa.Column("updated_at", TS),
    )
    _create(
        "pr_reviews",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("pull_request_id", sa.Integer, sa.ForeignKey("pull_requests.id", ondelete="CASCADE")),
        sa.Column("repo_name", sa.String(255), nullable=False),
        sa.Column("pr_number", sa.Integer, nullable=False),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column("commit_sha", sa.String(100)),
        sa.Column("code_quality_feedback", sa.Text),
        sa.Column("bug_logic_feedback", sa.Text),
        sa.Column("security_feedback", sa.Text),
        sa.Column("summary_report", sa.Text, nullable=False),
        sa.Column("status", sa.String(50)),
        sa.Column("created_at", TS),
    )
    _create(
        "review_findings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("review_id", sa.Integer, sa.ForeignKey("pr_reviews.id", ondelete="CASCADE"), nullable=False),
        sa.Column("file", sa.String(1000), nullable=False),
        sa.Column("line", sa.Integer),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("category", sa.String(100)),
        sa.Column("agent", sa.String(50)),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("suggestion", sa.Text),
        sa.Column("tool_ref", sa.String(500)),
        sa.Column("resolution_note", sa.Text),
        sa.Column("posted_inline", sa.Boolean),
        sa.Column("created_at", TS),
    )
    _create(
        "pr_files",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("pull_request_id", sa.Integer, sa.ForeignKey("pull_requests.id", ondelete="CASCADE")),
        sa.Column("repo_name", sa.String(255), nullable=False),
        sa.Column("pr_number", sa.Integer, nullable=False),
        sa.Column("commit_sha", sa.String(100)),
        sa.Column("filename", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(50)),
        sa.Column("patch", sa.Text),
        sa.Column("content", sa.Text),
        sa.Column("created_at", TS),
    )
    _create(
        "static_analysis_results",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("pull_request_id", sa.Integer, sa.ForeignKey("pull_requests.id", ondelete="CASCADE")),
        sa.Column("repo_name", sa.String(255), nullable=False),
        sa.Column("pr_number", sa.Integer, nullable=False),
        sa.Column("commit_sha", sa.String(100)),
        sa.Column("tool", sa.String(50), nullable=False),
        sa.Column("output", sa.Text),
        sa.Column("created_at", TS),
    )

    inspector = sa.inspect(op.get_bind())

    def _index(table, cols):
        existing = {tuple(i["column_names"]) for i in inspector.get_indexes(table)}
        if tuple(cols) not in existing:
            op.create_index(f"ix_{table}_{'_'.join(cols)}", table, cols)

    for col in ("repo_name", "pr_number"):
        _index("pull_requests", [col])
        _index("pr_reviews", [col])
        _index("pr_files", [col])
        _index("static_analysis_results", [col])
    _index("pr_reviews", ["pull_request_id"])
    _index("review_findings", ["review_id"])
    _index("pr_files", ["pull_request_id"])
    _index("pr_files", ["commit_sha"])
    _index("static_analysis_results", ["pull_request_id"])
    _index("static_analysis_results", ["commit_sha"])


def downgrade() -> None:
    for name in ("static_analysis_results", "pr_files", "review_findings", "pr_reviews", "pull_requests"):
        op.drop_table(name)
