"""Nightly: rewrite published crime and court texts from before the privacy rules.

Newest first, a limited number per night, only on the hosted model and only when the
queue of new articles is (nearly) empty. What is left to do follows from the texts
themselves; only failures are remembered, so a text is tried at most MAX_TRIES times.
"""
import json
import logging
import os
import re
from datetime import datetime
from urllib.parse import unquote, urlparse

from ..config import Config
from ..extensions import db
from ..models import Article, SiteSetting, Story
from . import llm, privacy

logger = logging.getLogger(__name__)

SETTING = "privacy_cleanup_tries"
MAX_TRIES = 3
MAX_QUEUE = 200


def _needs_rewrite(source: str | None, title: str | None, text: str | None) -> bool:
    draft = f"{title}\n{text}"
    return bool(privacy.is_sensitive("", draft) and privacy.problems(source or "", draft))


def _original_headline(url: str | None) -> str:
    """The outlet's headline as far as its URL shows it. Ours replaced it in the database,
    and ours is no evidence: an invented verdict in it would confirm itself."""
    path = unquote(urlparse(url or "").path)
    longest = max(path.split("/"), key=lambda part: part.count("-"), default="")
    return re.sub(r"[-_~]+", " ", longest).strip() if longest.count("-") >= 2 else ""


def _source(url: str | None, text: str | None) -> str:
    return f"{_original_headline(url)}\n{text or ''}"


def article_ids() -> list[int]:
    rows = (db.session.query(Article.id, Article.title, Article.summary, Article.extracted_text, Article.url)
            .filter(Article.summary.isnot(None), Article.extracted_text.isnot(None))
            .order_by(Article.id.desc()).yield_per(500))
    return [r.id for r in rows if _needs_rewrite(_source(r.url, r.extracted_text), r.title, r.summary)]


def _story_source(story: Story) -> str:
    return "\n".join(f"{a.title}\n{a.summary}" for a in story.articles if a.summary)


def story_ids() -> list[int]:
    rows = (db.session.query(Story.id, Story.title, Story.description)
            .filter(Story.status == "active", Story.description.isnot(None)).order_by(Story.id.desc()).all())
    # First a cheap look at the text itself, then against the member articles.
    return [r.id for r in rows if _needs_rewrite("", r.title, r.description)
            and _needs_rewrite(_story_source(db.session.get(Story, r.id)), r.title, r.description)]


def _log_old(kind: str, obj, text: str) -> None:
    """Private log (0600) of replaced texts, to undo a mistake."""
    path = Config.town_config_path().parent / "privacy-cleanup.jsonl"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "kind": kind, "id": obj.id,
                            "title": obj.title, "text": text}, ensure_ascii=False) + "\n")


def _rewrite_article(article: Article, done: dict) -> bool:
    key = _source(article.url, article.extracted_text)
    if key not in done:
        model = llm.choose_writing_model()
        result = llm.rewrite_article(_original_headline(article.url), article.extracted_text, Config.geo_context(), None, model=model)
        if not result:
            return False
        done[key] = (result[0], result[1], model)
    _log_old("article", article, article.summary)
    # Scope, topics and place in the listings stay as they are.
    article.title, article.summary, article.summary_model = done[key]
    db.session.commit()
    return True


def _rewrite_story(story: Story) -> bool:
    from .clustering import generate_story_description
    old = (story.title, story.description)
    _log_old("story", story, story.description)
    if generate_story_description(story):
        return True
    members = [a for a in story.articles if a.summary]
    if llm.last_call_unreachable() or not members or len({a.url for a in members}) >= 2:
        return (story.title, story.description) != old
    story.title, story.description = members[0].title, None  # one article left: nothing to combine
    db.session.commit()
    return True


def rewrite_old_texts(app, limit: int = 500, until_hour: int | None = 6) -> dict:
    """One night's work; returns counts. until_hour=None: no time limit."""
    count = {"rewritten": 0, "failed": 0, "left": 0}
    with app.app_context():
        queue = Article.query.filter(Article.summary.is_(None), Article.skip_extraction == False,  # noqa: E712
                                     Article.extracted_text.isnot(None)).count()
        if queue > MAX_QUEUE or not (llm.cloud_model() and llm.llm_reachable()):
            logger.info("Privacy cleanup: not now (%d new articles waiting, or no hosted model)", queue)
            return count
        tries = json.loads(SiteSetting.get(SETTING, "{}"))
        done: dict = {}
        # Stories last: their text is made from the articles.
        for kind, find in (("a", article_ids), ("s", story_ids)):
            todo = [i for i in find() if tries.get(f"{kind}{i}", 0) < MAX_TRIES]
            for position, obj_id in enumerate(todo):
                if (count["rewritten"] + count["failed"] >= limit or not llm.cloud_model()
                        or (until_hour is not None and datetime.now().hour >= until_hour)):
                    count["left"] += len(todo) - position
                    break
                obj = db.session.get(Article if kind == "a" else Story, obj_id)
                if obj is None:
                    continue
                if _rewrite_article(obj, done) if kind == "a" else _rewrite_story(obj):
                    count["rewritten"] += 1
                elif not llm.last_call_unreachable():
                    count["failed"] += 1
                    tries[f"{kind}{obj_id}"] = tries.get(f"{kind}{obj_id}", 0) + 1
                    SiteSetting.set(SETTING, json.dumps(tries))
        given_up = sum(1 for n in tries.values() if n >= MAX_TRIES)
        logger.info("Privacy cleanup: %d rewritten, %d failed, %d left, %d given up",
                    count["rewritten"], count["failed"], count["left"], given_up)
    return count
