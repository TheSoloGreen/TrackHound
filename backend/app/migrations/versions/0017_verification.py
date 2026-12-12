"""Keep measured tags separate from user-reviewed language evidence."""
from alembic import op
import sqlalchemy as sa

revision = "0017_verification"
down_revision = "0016_profiles"


def upgrade():
    op.add_column("media_files", sa.Column("source_identity", sa.JSON(none_as_null=True)))
    op.add_column("media_files", sa.Column("language_reviews", sa.JSON(none_as_null=True)))
    op.add_column("audio_tracks", sa.Column("verified_language", sa.String(16)))


def downgrade():
    op.drop_column("audio_tracks", "verified_language")
    op.drop_column("media_files", "language_reviews")
    op.drop_column("media_files", "source_identity")
