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
