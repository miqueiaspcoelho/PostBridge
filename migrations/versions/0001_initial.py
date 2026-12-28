"""Create the MVP schema."""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("drafts", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("text", sa.Text(), nullable=False), sa.Column("version", sa.Integer(), nullable=False), sa.Column("status", sa.String(20), nullable=False), sa.Column("approved_text", sa.Text()), sa.Column("approved_version", sa.Integer()), sa.Column("approved_subject", sa.String(255)), sa.Column("external_id", sa.String(512)))
    op.create_table("connections", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("subject", sa.String(255), nullable=False), sa.Column("name", sa.String(255), nullable=False), sa.Column("encrypted_token", sa.Text(), nullable=False), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("attempts", sa.Column("key", sa.String(128), primary_key=True), sa.Column("draft_id", sa.Integer(), sa.ForeignKey("drafts.id"), nullable=False), sa.Column("status", sa.String(20), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("events", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("draft_id", sa.Integer(), sa.ForeignKey("drafts.id"), nullable=False), sa.Column("action", sa.String(80), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table("events")
    op.drop_table("attempts")
    op.drop_table("connections")
    op.drop_table("drafts")
