"""Legal holds: data that must be kept past its normal period.

Revision ID: 0030
Revises: 0029
"""
from alembic import op
import sqlalchemy as sa

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "legal_holds",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("object_id", sa.Integer, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("review_on", sa.Date, nullable=False),
        sa.Column("reminded_at", sa.DateTime),
        sa.Column("created_at", sa.DateTime),
        sa.Column("ended_at", sa.DateTime),
    )


def downgrade():
    op.drop_table("legal_holds")
