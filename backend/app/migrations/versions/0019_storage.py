"""Opt-in, invalidatable exact duplicate analysis."""
from alembic import op
import sqlalchemy as sa

revision = "0019_storage"
down_revision = "0018_scan_history"


def upgrade():
    op.add_column("media_files", sa.Column("content_sha256", sa.String(64)))
    op.add_column("media_files", sa.Column("hash_identity", sa.JSON(none_as_null=True)))
    op.create_index("ix_files_storage", "media_files", ["user_id", "file_size", "content_sha256"])


def downgrade():
    op.drop_index("ix_files_storage", table_name="media_files")
    op.drop_column("media_files", "hash_identity")
    op.drop_column("media_files", "content_sha256")
