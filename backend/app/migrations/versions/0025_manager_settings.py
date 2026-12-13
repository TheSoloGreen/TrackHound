"""Keep existing per-folder IDs, title evidence and replacement reservations."""
from alembic import op
import sqlalchemy as sa

revision = "0025_manager_settings"
down_revision = "0024_replacements"


def upgrade():
    with op.batch_alter_table("manager_connections") as table:
        table.drop_constraint("uq_manager_owner_service", type_="unique")
        table.create_unique_constraint("uq_manager_folder", ["user_id", "service", "location_id"])
        table.add_column(sa.Column("server_url", sa.Text()))
        table.add_column(sa.Column("server_name", sa.String(80)))
        table.add_column(sa.Column("allow_requests", sa.Boolean()))


def downgrade():
    # Reject a downgrade with multiple folders instead of silently discarding mappings.
    with op.batch_alter_table("manager_connections") as table:
        table.drop_constraint("uq_manager_folder", type_="unique")
        table.create_unique_constraint("uq_manager_owner_service", ["user_id", "service"])
        for column in ("server_url", "server_name", "allow_requests"):
            table.drop_column(column)
