"""Leave existing accounts on their own preferences until a profile is assigned."""
from alembic import op
import sqlalchemy as sa

revision = "0016_profiles"
down_revision = "0015_subtitles"


def upgrade():
    op.add_column("media_files", sa.Column("profile_snapshot", sa.JSON(none_as_null=True)))
    op.create_table("review_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("rules", sa.JSON(), nullable=False))
    op.create_table("profile_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("review_profiles.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("show_id", sa.Integer(), sa.ForeignKey("shows.id", ondelete="CASCADE"), unique=True),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("scan_locations.id", ondelete="CASCADE"), unique=True),
        sa.CheckConstraint("(show_id IS NULL AND location_id IS NOT NULL) OR (show_id IS NOT NULL AND location_id IS NULL)",
                           name="ck_profile_one_target"))


def downgrade():
    op.drop_table("profile_assignments")
    op.drop_table("review_profiles")
    op.drop_column("media_files", "profile_snapshot")
