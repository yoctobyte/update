import json
from datetime import datetime, timedelta, timezone

from app.config import Config
from app.extensions import db
from app.models import ArticleHold, ContactMessage, RemovalRequest, TakedownRule
from app.models.opinion import Opinion
from app.services import retention
from tests.test_removal import Base

NOW = datetime.now(timezone.utc).replace(tzinfo=None)


class Retention(Base):
    def test_only_what_is_past_its_period(self):
        a = self.article()
        for days in (1, 729, 731):
            at = NOW - timedelta(days=days)
            req = RemovalRequest(request_type="tip", description=str(days), created_at=at)
            db.session.add(req)
            db.session.flush()
            db.session.add(ArticleHold(article_id=a.id, request_id=req.id, ended="shown"))
        for days in (364, 366):
            db.session.add(ContactMessage(name="x", message=str(days), created_at=NOW - timedelta(days=days)))
        for days, status in ((89, "pending"), (91, "pending"), (91, "rejected"), (900, "published")):
            db.session.add(Opinion(pen_name="x", title=f"{days} {status}", body="x", status=status, token=f"{days}{status}",
                                   created_at=NOW - timedelta(days=days)))
        db.session.add(TakedownRule(kind="url", pattern="krant.test/1", created_at=NOW - timedelta(days=2000)))
        db.session.commit()
        folder = Config.town_config_path().parent
        (folder / "takedowns").mkdir()
        for days in (729, 731):
            (folder / "takedowns" / f"{days}-{NOW - timedelta(days=days):%Y%m%dT%H%M%S}.json").write_text("{}")
        log = folder / "privacy-cleanup.jsonl"
        log.write_text("".join(json.dumps({"at": (NOW - timedelta(days=d)).isoformat(timespec="seconds"), "id": d}) + "\n"
                               for d in (731, 729)))
        count = retention.purge_old_records(self.app)
        db.session.expire_all()
        self.assertEqual(list(count.values()), [1, 2, 1, 1, 1])
        self.assertEqual([r.description for r in RemovalRequest.query], ["1", "729"])
        self.assertEqual(ArticleHold.query.count(), 3)
        self.assertEqual([m.message for m in ContactMessage.query], ["364"])
        self.assertEqual({o.title for o in Opinion.query}, {"89 pending", "900 published"})
        self.assertEqual(TakedownRule.query.count(), 1)
        self.assertEqual([p.name[:3] for p in (folder / "takedowns").iterdir()], ["729"])
        self.assertEqual([json.loads(x)["id"] for x in log.read_text().splitlines()], [729])
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sum(retention.purge_old_records(self.app).values()), 0)

    def test_nothing_there_yet(self):
        self.assertEqual(sum(retention.purge_old_records(self.app).values()), 0)
