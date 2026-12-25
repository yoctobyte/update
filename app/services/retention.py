"""Keep personal data as long as there is a legal reason, then delete it by itself.

The periods are promised in /privacy and docs/verwerkingsregister.md: change them together.

    contact messages                     1 year    follow-up
    opinions, unpublished or rejected    90 days   editorial review
    removal requests                     2 years   show how they were handled
    private copies of removed articles   2 years   same: legal claims, undo a mistake
    old texts replaced by the cleanup    2 years   same

It can go both ways. A LegalHold (court order, running claim, or the person asks us to
keep it) stops the deletion until an editor ends it; `erase` deletes one thing sooner.

Not deleted: takedown rules, needed as long as something must stay away, and published
opinions. Backups can hold data longer. Server logs: logrotate.
"""
import json
import logging
import os
import re
from datetime import date, datetime, timedelta, timezone

from ..config import Config
from ..extensions import db
from ..models import ArticleHold, ContactMessage, LegalHold, RemovalRequest
from ..models.opinion import Opinion
from . import mailer

logger = logging.getLogger(__name__)

CONTACT = timedelta(days=365)
OPINION = timedelta(days=90)
LEGAL = timedelta(days=730)
_MODELS = {"request": RemovalRequest, "contact": ContactMessage, "opinion": Opinion}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def held(kind: str) -> set[int]:
    """Ids that must be kept. A kept request keeps the copies of its articles too."""
    ids = {h.object_id for h in LegalHold.query.filter_by(kind=kind, ended_at=None)}
    if kind == "article":
        ids |= {h.article_id for h in ArticleHold.query.filter(ArticleHold.request_id.in_(held("request")))}
    return ids


def _delete_rows(kind: str, *conditions) -> int:
    model = _MODELS[kind]
    ids = [i for (i,) in db.session.query(model.id).filter(*conditions)]
    if kind == "request":
        ArticleHold.query.filter(ArticleHold.request_id.in_(ids)).update({"request_id": None}, synchronize_session=False)
    return model.query.filter(model.id.in_(ids)).delete(synchronize_session=False)


def _delete_copies(match) -> int:
    """Private originals of removed articles; match(article id, time of removal)."""
    n = 0
    for path in (Config.town_config_path().parent / "takedowns").glob("*.json"):
        m = re.fullmatch(r"(\d+)-(\d{8}T\d{6})\.json", path.name)
        if m and match(int(m.group(1)), datetime.strptime(m.group(2), "%Y%m%dT%H%M%S")):
            path.unlink()
            n += 1
    return n


def _delete_replaced_texts(match) -> int:
    """Lines in the log of rewritten texts; match(kind, id, time of rewriting)."""
    path = Config.town_config_path().parent / "privacy-cleanup.jsonl"
    if not path.exists():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    keep = []
    for line in lines:
        d = json.loads(line)
        if not match(d["kind"], d["id"], datetime.fromisoformat(d["at"])):
            keep.append(line)
    if len(keep) < len(lines):
        new = path.with_suffix(".new")
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.writelines(keep)
        new.replace(path)
    return len(lines) - len(keep)


def erase(kind: str, object_id: int) -> int:
    """Delete one thing now, before its period ends. Returns how many items went."""
    if object_id in held(kind):
        raise ValueError("dit moet om een juridische reden bewaard blijven; beëindig dat eerst")
    if kind in ("article", "story"):
        n = _delete_copies(lambda i, _at: i == object_id) if kind == "article" else 0
        n += _delete_replaced_texts(lambda k, i, _at: (k, i) == (kind, object_id))
    else:
        n = _delete_rows(kind, _MODELS[kind].id == object_id)
        db.session.commit()
    logger.info("Erased early: %s %d (%d item(s))", kind, object_id, n)
    return n


def _remind() -> None:
    """One mail when a hold is due for review: nobody opens a list by himself."""
    due = LegalHold.query.filter(LegalHold.ended_at.is_(None), LegalHold.reminded_at.is_(None),
                                 LegalHold.review_on <= date.today()).all()
    if due and mailer.send(
            mailer.editors(), "Langer bewaren: opnieuw bekijken",
            f"Van {len(due)} item(s) die wij om een juridische reden langer bewaren, is de controledatum bereikt.\n"
            f"Bestaat de reden nog? Zo niet, beëindig het bewaren.\n\n{Config.SITE_URL}/admin/verwijdering#bewaren\n"):
        for hold in due:
            hold.reminded_at = _now()
        db.session.commit()


def purge_old_records(app) -> dict:
    now = _now()
    with app.app_context():
        articles, stories = held("article"), held("story")  # before the links to requests go
        count = {
            "contact messages": _delete_rows(
                "contact", ContactMessage.created_at < now - CONTACT, ~ContactMessage.id.in_(held("contact"))),
            "opinions": _delete_rows(
                "opinion", Opinion.status.in_(["pending", "rejected"]), Opinion.created_at < now - OPINION,
                ~Opinion.id.in_(held("opinion"))),
            "removal requests": _delete_rows(
                "request", RemovalRequest.created_at < now - LEGAL, ~RemovalRequest.id.in_(held("request"))),
        }
        db.session.commit()
        cutoff = now - LEGAL
        count["copies of removed articles"] = _delete_copies(lambda i, at: at < cutoff and i not in articles)
        count["replaced texts"] = _delete_replaced_texts(
            lambda kind, i, at: at < cutoff and i not in (articles if kind == "article" else stories))
        logger.info("PURGE: %s", ", ".join(f"{n} {what}" for what, n in count.items()))
        _remind()
    return count
