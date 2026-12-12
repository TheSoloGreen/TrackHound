"""Cache local dub and subtitle evidence."""

from itertools import groupby

from alembic import op
import sqlalchemy as sa

from app.core.anime import dub_status

revision = "0012_anime"
down_revision = "0011_edit_sessions"

columns = ("dub_status", "english_subtitles", "external_subtitles")


def upgrade():
    for column in columns:
        op.add_column("media_files", sa.Column(column, sa.String(16), nullable=True))
    db = op.get_bind()
    rows = db.execute(sa.text(
        "SELECT media_file_id, language, language_raw, title FROM audio_tracks ORDER BY media_file_id"
    )).mappings()
    update = sa.text("UPDATE media_files SET dub_status=:status WHERE id=:file_id")
    batch = []
    for file_id, tracks in groupby(rows, key=lambda t: t["media_file_id"]):
        batch.append(dict(file_id=file_id, status=dub_status(tracks)))
        if len(batch) == 500:
            db.execute(update, batch)
            batch = []
    if batch:
        db.execute(update, batch)


def downgrade():
    for column in columns:
        op.drop_column("media_files", column)
