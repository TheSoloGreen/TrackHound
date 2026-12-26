"""Add account language coverage without rewriting prior rules or scan history."""
from alembic import op
import sqlalchemy as sa

revision = "0026_viewing_rules"
down_revision = "0025_manager_settings"


def upgrade():
    op.create_table("media_coverage",
        sa.Column("media_file_id", sa.Integer(), sa.ForeignKey("media_files.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String(24), primary_key=True),
        sa.Column("language", sa.String(8), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False))
    op.create_index("ix_coverage_lookup", "media_coverage", ["kind", "language", "status", "media_file_id"])
    op.add_column("media_files", sa.Column("legacy_rule", sa.JSON(none_as_null=True)))
    op.add_column("media_files", sa.Column("information", sa.JSON(none_as_null=True)))
    op.add_column("edit_records", sa.Column("past_jobs", sa.JSON(none_as_null=True)))
    op.add_column("scan_outcomes", sa.Column("audio_added", sa.JSON(none_as_null=True)))
    # Even an existing user with no saved settings should land on the familiar overview.
    op.execute("INSERT INTO user_preferences (user_id, key, value) SELECT id, 'viewing_setup', 'true' FROM users")


def downgrade():
    op.execute("DELETE FROM user_preferences WHERE key IN ('viewing_setup', 'viewing_rules')")
    op.drop_column("edit_records", "past_jobs")
    op.drop_column("scan_outcomes", "audio_added")
    op.drop_column("media_files", "information")
    op.drop_column("media_files", "legacy_rule")
    op.drop_table("media_coverage")
