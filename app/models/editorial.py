"""Independent multi-label categories for the unlisted newspaper edition."""
from ..extensions import db


class ArticleCategory(db.Model):
    __tablename__ = 'article_categories'
    article_id = db.Column(db.Integer, db.ForeignKey('articles.id'), primary_key=True)
    category = db.Column(db.String(32), primary_key=True)
    __table_args__ = (db.Index('ix_article_categories_category_article', 'category', 'article_id'),)
    article = db.relationship('Article', back_populates='edition_categories')


class EditorialClassification(db.Model):
    __tablename__ = 'editorial_classifications'
    article_id = db.Column(db.Integer, db.ForeignKey('articles.id'), primary_key=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    classified_at = db.Column(db.DateTime, nullable=True)
    model = db.Column(db.String(32), nullable=True)


article_edition_topics = db.Table('article_edition_topics',
    db.Column('article_id', db.Integer, db.ForeignKey('articles.id', ondelete='CASCADE'), primary_key=True),
    db.Column('topic_id', db.Integer, db.ForeignKey('edition_topics.id', ondelete='CASCADE'), primary_key=True),
    db.Index('ix_article_edition_topics_topic_article', 'topic_id', 'article_id'))


class EditionTopic(db.Model):
    __tablename__ = 'edition_topics'
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(80), nullable=False, unique=True)
    label = db.Column(db.String(80), nullable=False)
    articles = db.relationship('Article', secondary=article_edition_topics, back_populates='edition_topics')
