"""Retain bounded, job-owned scan outcomes."""
from alembic import op
import sqlalchemy as sa

revision = "0018_scan_history"
down_revision = "0017_verification"


def upgrade():
    op.create_table("scan_outcomes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("new_issues", sa.JSON(), nullable=False),
        sa.Column("resolved", sa.JSON(), nullable=False),
        sa.Column("new_count", sa.Integer(), nullable=False),
        sa.Column("resolved_count", sa.Integer(), nullable=False),
        sa.Column("dub_arrived", sa.Boolean(), nullable=False))
    op.create_index("ix_scan_outcomes_job_state_id", "scan_outcomes", ["job_id", "state", "id"])
    op.create_index("ix_scan_outcomes_job_id", "scan_outcomes", ["job_id", "id"])


def downgrade():
    op.drop_table("scan_outcomes")
