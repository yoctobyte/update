"""Article rewrite-input hash, for reusing the summary of identical articles.

Revision ID: 0027
Revises: 0026
"""
from alembic import op
import sqlalchemy as sa

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    # Native SQLite ADD COLUMN, no backfill: summarised rows no longer hold their
    # original title, so their input can't be reconstructed. Only new work is hashed.
    op.add_column("articles", sa.Column("input_hash", sa.String(64), nullable=True))
    op.create_index("ix_articles_input_hash", "articles", ["input_hash"])


def downgrade():
    op.drop_index("ix_articles_input_hash", table_name="articles")
    op.drop_column("articles", "input_hash")
