"""Nullable read-only subtitle evidence. NULL means not inventoried."""
from alembic import op
import sqlalchemy as sa

revision = "0015_subtitles"
down_revision = "0014_episodes"


def upgrade():
    op.add_column("media_files", sa.Column("subtitle_tracks", sa.JSON(none_as_null=True)))


def downgrade():
    op.drop_column("media_files", "subtitle_tracks")
