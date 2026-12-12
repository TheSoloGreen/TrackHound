"""Scope managed title evidence and encrypted keys to the linked catalog."""
from alembic import op
import sqlalchemy as sa

revision = "0021_managers"
down_revision = "0020_plex_selection"


def upgrade():
    op.create_table("manager_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("scan_locations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("service", sa.String(8), nullable=False),
        sa.Column("endpoint_digest", sa.String(64), nullable=False),
        sa.Column("credential", sa.Text(), nullable=False),
        sa.Column("root", sa.Text(), nullable=False),
        sa.UniqueConstraint("user_id", "service", name="uq_manager_owner_service"))
    op.create_table("managed_titles",
        sa.Column("show_id", sa.Integer(), sa.ForeignKey("shows.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("connection_id", sa.Integer(), sa.ForeignKey("manager_connections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("remote_id", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.Integer()),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("refreshed", sa.DateTime(), nullable=False))
    op.create_index("ix_managed_titles_connection_id", "managed_titles", ["connection_id"])


def downgrade():
    op.drop_table("managed_titles")
    op.drop_table("manager_connections")
