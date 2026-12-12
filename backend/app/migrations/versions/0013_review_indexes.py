"""Index track predicates and ownership-scoped review paths."""

from alembic import op

revision = "0013_review_indexes"
down_revision = "0012_anime"


def upgrade():
    op.create_index("ix_audio_file_track", "audio_tracks", ["media_file_id", "track_index"])
    op.create_index("ix_files_owner_show", "media_files", ["user_id", "show_id"])
    op.create_index("ix_files_season", "media_files", ["season_id"])


def downgrade():
    op.drop_index("ix_files_season", table_name="media_files")
    op.drop_index("ix_files_owner_show", table_name="media_files")
    op.drop_index("ix_audio_file_track", table_name="audio_tracks")
