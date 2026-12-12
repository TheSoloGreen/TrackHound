"""Preserve multiple episodes and the source of their numbering."""
from alembic import op
import sqlalchemy as sa

revision = "0014_episodes"
down_revision = "0013_review_indexes"


def upgrade():
    op.add_column("media_files", sa.Column("episode_end", sa.Integer()))
    op.add_column("media_files", sa.Column("episode_source", sa.String(16)))
    op.add_column("media_files", sa.Column("episode_review", sa.String(255)))


def downgrade():
    for name in ("episode_review", "episode_source", "episode_end"):
        op.drop_column("media_files", name)
