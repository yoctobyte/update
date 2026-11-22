"""Independent categories for the unlisted newspaper edition.

Revision ID: 0025
Revises: 0024
"""
from alembic import op
import sqlalchemy as sa

revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None


def upgrade():
    # Add two small tables; do not copy/alter the existing large articles table.
    op.create_table('article_categories',
        sa.Column('article_id', sa.Integer(), sa.ForeignKey('articles.id'), primary_key=True),
        sa.Column('category', sa.String(32), primary_key=True))
    op.create_index('ix_article_categories_category_article', 'article_categories', ['category', 'article_id'])
    op.create_table('editorial_classifications',
        sa.Column('article_id', sa.Integer(), sa.ForeignKey('articles.id'), primary_key=True),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('classified_at', sa.DateTime(), nullable=True),
        sa.Column('model', sa.String(32), nullable=True))


def downgrade():
    op.drop_table('editorial_classifications')
    op.drop_index('ix_article_categories_category_article', table_name='article_categories')
    op.drop_table('article_categories')
