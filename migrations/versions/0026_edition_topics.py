"""Dynamic edition topics, separate from fixed rubrics and legacy topics.

Revision ID: 0026
Revises: 0025
"""
from alembic import op
import sqlalchemy as sa

revision = '0026'
down_revision = '0025'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('edition_topics',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('slug', sa.String(80), nullable=False, unique=True),
        sa.Column('label', sa.String(80), nullable=False))
    op.create_table('article_edition_topics',
        sa.Column('article_id', sa.Integer(), sa.ForeignKey('articles.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('topic_id', sa.Integer(), sa.ForeignKey('edition_topics.id', ondelete='CASCADE'), primary_key=True))
    op.create_index('ix_article_edition_topics_topic_article', 'article_edition_topics', ['topic_id', 'article_id'])


def downgrade():
    op.drop_table('article_edition_topics')
    op.drop_table('edition_topics')
