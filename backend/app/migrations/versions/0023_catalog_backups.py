"""Opt-in catalog backup policy and a registry of verified snapshots."""
from alembic import op
import sqlalchemy as sa

revision = "0023_catalog_backups"
down_revision = "0022_schedules"


def upgrade():
    op.create_table("backup_plan",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("interval_days", sa.Integer()),
        sa.Column("retention", sa.Integer(), nullable=False),
        sa.Column("next_run", sa.DateTime()),
        sa.CheckConstraint("id = 1", name="ck_backup_singleton"))
    op.create_table("catalog_backups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("filename", sa.String(128), nullable=False, unique=True),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False))


def downgrade():
    op.drop_table("catalog_backups")
    op.drop_table("backup_plan")
