"""Keep Plex identity scoped to the server that supplied the metadata."""
from alembic import op
import sqlalchemy as sa

revision = "0020_plex_selection"
down_revision = "0019_storage"


def upgrade():
    op.add_column("shows", sa.Column("plex_server_id", sa.String(128)))
    op.add_column("media_files", sa.Column("plex_match", sa.JSON(none_as_null=True)))


def downgrade():
    op.drop_column("media_files", "plex_match")
    op.drop_column("shows", "plex_server_id")
