"""Per-library consent and durable manager request reservations."""
from alembic import op
import sqlalchemy as sa

revision = "0024_replacements"
down_revision = "0023_catalog_backups"


def connection():
    return sa.Column("connection_id", sa.Integer(), sa.ForeignKey("manager_connections.id", ondelete="CASCADE"),
                     primary_key=True)


def upgrade():
    op.create_table("replacement_plans", connection(),
        sa.Column("generation", sa.String(32), nullable=False),
        sa.Column("folder", sa.Text(), nullable=False),
        sa.Column("include_dubs", sa.Boolean(), nullable=False),
        sa.Column("after_id", sa.Integer(), nullable=False),
        sa.Column("next_run", sa.DateTime(), nullable=False, index=True))
    op.create_table("replacement_attempts", connection(),
        sa.Column("file_id", sa.Integer(), primary_key=True),
        sa.Column("source", sa.JSON(), nullable=False),
        sa.Column("target", sa.JSON()),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("searches", sa.Integer(), nullable=False),
        sa.Column("due", sa.DateTime(), nullable=False, index=True),
        sa.Column("expires", sa.DateTime(), nullable=False))


def downgrade():
    op.drop_table("replacement_attempts")
    op.drop_table("replacement_plans")
