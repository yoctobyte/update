"""Unlisted, read-only edition. The existing site's routes/layout are untouched."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

from flask import abort, render_template, request, url_for, current_app
from sqlalchemy.orm import joinedload, selectinload

from . import bp
from ...models import Article, EditionTopic
from ...services.editorial import RUBRICS, RUBRIC_NAMES, AREAS, recent_articles, balanced_frontpage, active_topics
from ...services.takedown import is_blocked
from ..main.views import slugify

MONTHS = ('januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus', 'september', 'oktober', 'november', 'december')
DAYS = ('maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag', 'zondag')


def edition_date(value, full=False):
    if value is None:
        return ''
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    value = value.astimezone(ZoneInfo('Europe/Amsterdam'))
    if full:
        return f'{DAYS[value.weekday()]} {value.day} {MONTHS[value.month - 1]} {value.year}'
    return f'{value.day} {MONTHS[value.month - 1][:3]} · {value:%H:%M}'


def section_url(section='frontpage', **kwargs):
    return url_for('edition.' + section, **kwargs)


def article_url(article):
    return url_for('edition.article', article_id=article.id, slug=slugify(article.title))


def topic_url(topic, **kwargs):
    return url_for('edition.topic', slug=topic.slug, **kwargs)


def listing_url(**kwargs):
    return url_for(request.endpoint, **(request.view_args or {}), **kwargs)


@bp.context_processor
def edition_context():
    return dict(rubrics=RUBRICS, rubric_names=RUBRIC_NAMES, area_options=AREAS,
                section_url=section_url, edition_article_url=article_url, edition_date=edition_date,
                topic_url=topic_url, listing_url=listing_url, edition_topics_enabled=True,
                edition_today=edition_date(datetime.now(timezone.utc), full=True),
                edition_css_version=Path(current_app.static_folder, "css/edition.css").stat().st_mtime_ns)


@bp.after_request
def unlisted(response):
    response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return response


def section_view(section='frontpage'):
    area = request.args.get('gebied', 'alles')
    if area not in AREAS:
        abort(400)
    try:
        page = int(request.args.get('pagina', 1))
    except ValueError:
        abort(400)
    if not 1 <= page <= 15:
        abort(404)
    articles = recent_articles(category=None if section == 'frontpage' else section, area=area)
    if section == 'frontpage':
        page_items = balanced_frontpage(articles, limit=24)
        bands = [(slug, label, [a for a in articles if any(c.category == slug for c in a.edition_categories)][:3])
                 for slug, label, _ in RUBRICS]
        bands = [b for b in bands if b[2]]
    else:
        page_items = articles[(page - 1) * 24:page * 24]
        bands = []
    latest = articles[:8]
    return render_template('edition/section.html', active_section=section,
                           section_title='Voorpagina' if section == 'frontpage' else RUBRIC_NAMES[section],
                           active_area=area, page_items=page_items, latest=latest, bands=bands,
                           page=page, has_next=section != 'frontpage' and len(articles) > page * 24)


bp.add_url_rule('/frontpage', endpoint='frontpage', view_func=section_view)
def _rubric_view(section):
    def view():
        return section_view(section)
    view.__name__ = section
    view.__qualname__ = 'edition_' + section
    return view


for _slug, _label, _description in RUBRICS:
    bp.add_url_rule('/' + _slug, endpoint=_slug, view_func=_rubric_view(_slug))


@bp.route('/actueel')
def actueel():
    return render_template('edition/actueel.html', active_section='actueel', active_area='alles',
                           section_title='Actueel', current_topics=active_topics())


@bp.route('/actueel/<slug>')
def topic(slug):
    topic = EditionTopic.query.filter_by(slug=slug).first_or_404()
    area = request.args.get('gebied', 'alles')
    if area not in AREAS:
        abort(400)
    try:
        page = int(request.args.get('pagina', 1))
    except ValueError:
        abort(400)
    if not 1 <= page <= 15:
        abort(404)
    articles = recent_articles(topic=topic, area=area)
    return render_template('edition/section.html', active_section='actueel', section_title=topic.label,
        active_area=area, page_items=articles[(page-1)*24:page*24], latest=articles[:8], bands=[],
        page=page, has_next=len(articles)>page*24)


@bp.route('/frontpage/nieuws/<int:article_id>/<slug>')
def article(article_id, slug):
    article = (Article.query.options(joinedload(Article.source), selectinload(Article.edition_categories), selectinload(Article.edition_topics))
               .filter(Article.id == article_id, Article.summary.isnot(None)).first_or_404())
    if is_blocked(article):
        return render_template("main/article_410.html"), 410
    # Source links and every internal story link retain the new edition shell.
    categories = [c.category for c in article.edition_categories]
    related = recent_articles(category=categories[0] if categories else None, limit=48)
    related = [a for a in related if a.id != article.id and a.url != article.url][:4]
    return render_template('edition/article.html', article=article, related=related,
                           active_section=categories[0] if categories else 'frontpage', active_area='alles')
