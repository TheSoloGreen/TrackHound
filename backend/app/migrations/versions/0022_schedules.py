"""Durable opt-in folder schedules and pending alerts."""
from alembic import op
import sqlalchemy as sa

revision = "0022_schedules"
down_revision = "0021_managers"


def upgrade():
    op.create_table("scan_schedules",
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("scan_locations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("interval_hours", sa.Integer(), nullable=False),
        sa.Column("incremental", sa.Boolean(), nullable=False),
        sa.Column("next_run", sa.DateTime(), nullable=False))
    op.create_index("ix_scan_schedules_next_run", "scan_schedules", ["next_run"])
    op.create_table("scan_alerts",
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("channel", sa.String(8), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("due", sa.DateTime(), nullable=False))
    op.create_index("ix_scan_alerts_due", "scan_alerts", ["due"])


def downgrade():
    op.drop_table("scan_alerts")
    op.drop_table("scan_schedules")
