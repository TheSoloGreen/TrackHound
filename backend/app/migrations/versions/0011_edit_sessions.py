"""Keep edit recovery history and scoped session revocations."""
from alembic import op
import sqlalchemy as sa

revision = "0011_edit_sessions"
down_revision = "0010_cached_evaluation"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("revoked_sessions",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("expires", sa.BigInteger(), nullable=False, index=True))
    op.create_table("edit_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False))


def downgrade():
    op.drop_table("edit_records")
    op.drop_table("revoked_sessions")
