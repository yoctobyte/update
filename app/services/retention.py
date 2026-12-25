"""Keep personal data as long as there is a legal reason, then delete it by itself.

The periods are promised in /privacy and docs/verwerkingsregister.md: change them together.

    contact messages                     1 year    follow-up
    opinions, unpublished or rejected    90 days   editorial review
    removal requests                     2 years   show how they were handled
    private copies of removed articles   2 years   same: legal claims, undo a mistake
    old texts replaced by the cleanup    2 years   same

Not deleted: takedown rules, needed as long as something must stay away, and published
opinions. Backups can hold data longer. Server logs: logrotate.
"""
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

from ..config import Config
from ..extensions import db
from ..models import ArticleHold, ContactMessage, RemovalRequest
from ..models.opinion import Opinion

logger = logging.getLogger(__name__)

CONTACT = timedelta(days=365)
OPINION = timedelta(days=90)
LEGAL = timedelta(days=730)


def _purge_copies(cutoff: datetime) -> int:
    n = 0
    for path in (Config.town_config_path().parent / "takedowns").glob("*.json"):
        stamp = re.search(r"-(\d{8}T\d{6})\.json$", path.name)
        if stamp and datetime.strptime(stamp.group(1), "%Y%m%dT%H%M%S") < cutoff:
            path.unlink()
            n += 1
    return n


def _purge_replaced_texts(cutoff: datetime) -> int:
    path = Config.town_config_path().parent / "privacy-cleanup.jsonl"
    if not path.exists():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    keep = [line for line in lines if datetime.fromisoformat(json.loads(line)["at"]) >= cutoff]
    if len(keep) < len(lines):
        new = path.with_suffix(".new")
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.writelines(keep)
        new.replace(path)
    return len(lines) - len(keep)


def purge_old_records(app) -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with app.app_context():
        old_requests = db.select(RemovalRequest.id).where(RemovalRequest.created_at < now - LEGAL)
        ArticleHold.query.filter(ArticleHold.request_id.in_(old_requests)).update(
            {"request_id": None}, synchronize_session=False)
        count = {
            "contact messages": ContactMessage.query.filter(
                ContactMessage.created_at < now - CONTACT).delete(synchronize_session=False),
            "opinions": Opinion.query.filter(
                Opinion.status.in_(["pending", "rejected"]),
                Opinion.created_at < now - OPINION).delete(synchronize_session=False),
            "removal requests": RemovalRequest.query.filter(
                RemovalRequest.created_at < now - LEGAL).delete(synchronize_session=False),
        }
        db.session.commit()
    count["copies of removed articles"] = _purge_copies(now - LEGAL)
    count["replaced texts"] = _purge_replaced_texts(now - LEGAL)
    logger.info("PURGE: %s", ", ".join(f"{n} {what}" for what, n in count.items()))
    return count
