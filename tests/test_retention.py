import json
from datetime import date, datetime, timedelta, timezone

from app.config import Config
from app.extensions import db
from app.models import ArticleHold, ContactMessage, LegalHold, RemovalRequest, TakedownRule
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
        log.write_text("".join(json.dumps({"at": (NOW - timedelta(days=d)).isoformat(timespec="seconds"), "kind": "article", "id": d}) + "\n"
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

    def old_case(self):
        """A request of three years ago with its article, copy and replaced text."""
        at = NOW - timedelta(days=1100)
        a = self.article()
        req = RemovalRequest(request_type="tip", description="x", created_at=at)
        db.session.add(req)
        db.session.flush()
        db.session.add(ArticleHold(article_id=a.id, request_id=req.id, ended="removed"))
        db.session.commit()
        folder = Config.town_config_path().parent
        (folder / "takedowns").mkdir(exist_ok=True)
        copy = folder / "takedowns" / f"{a.id}-{at:%Y%m%dT%H%M%S}.json"
        copy.write_text("{}")
        log = folder / "privacy-cleanup.jsonl"
        log.write_text("".join(json.dumps({"at": at.isoformat(timespec="seconds"), "kind": k, "id": a.id}) + "\n"
                               for k in ("article", "story")))
        return req.id, a.id, copy, log

    def login(self):
        with self.client.session_transaction() as s:
            s["admin_logged_in"] = True

    def post(self, path="", **data):
        r = self.client.post("/admin/verwijdering/bewaren" + path, data=data, follow_redirects=True)
        db.session.expire_all()
        return r.text

    def test_kept_request_keeps_its_copies_until_it_ends(self):
        req, article, copy, log = self.old_case()
        self.login()
        self.assertIn("Vul een reden", self.post(kind="request", object_id=req, action="bewaren"))
        self.assertIn("Bevel", self.post(kind="request", object_id=req, action="bewaren", reason="Bevel", review_on="2020-01-01"))
        retention.purge_old_records(self.app)
        retention.purge_old_records(self.app)
        self.assertEqual((RemovalRequest.query.count(), copy.exists()), (1, True))
        self.assertEqual([json.loads(x)["kind"] for x in log.read_text().splitlines()], ["article"])
        self.assertEqual([m[1] for m in self.sent], ["Langer bewaren: opnieuw bekijken"])  # one reminder
        self.assertNotIn("Bevel", self.sent[0][2])
        self.assertIn("Niet gewist", self.post(kind="request", object_id=req, action="wissen"))
        self.assertIn("Niet gewist", self.post(kind="article", object_id=article, action="wissen"))
        hold = LegalHold.query.one().id
        self.post(f"/{hold}/verlengen", review_on="2099-01-01")
        self.assertEqual(db.session.get(LegalHold, hold).review_on, date(2099, 1, 1))
        self.post(f"/{hold}/beeindigen")
        retention.purge_old_records(self.app)
        self.assertEqual((RemovalRequest.query.count(), copy.exists(), log.read_text()), (0, False, ""))

    def test_each_kind_can_be_kept(self):
        old = NOW - timedelta(days=3000)
        c = ContactMessage(name="x", message="x", created_at=old)
        o = Opinion(pen_name="x", title="x", body="x", status="pending", token="t", created_at=old)
        db.session.add_all([c, o])
        db.session.flush()
        for kind, i in (("contact", c.id), ("opinion", o.id)):
            db.session.add(LegalHold(kind=kind, object_id=i, reason="x", review_on=date(2099, 1, 1)))
        db.session.commit()
        retention.purge_old_records(self.app)
        self.assertEqual((ContactMessage.query.count(), Opinion.query.count(), self.sent), (1, 1, []))

    def test_erase_sooner_takes_only_that(self):
        req, article, copy, log = self.old_case()
        other = copy.with_name(f"{article}1-20260101T000000.json")
        other.write_text("{}")
        self.assertEqual(self.client.post("/admin/verwijdering/bewaren", data={
            "kind": "article", "object_id": article, "action": "wissen"}).status_code, 302)
        self.assertTrue(copy.exists())  # not logged in
        self.login()
        self.assertIn("2 item(s) gewist", self.post(kind="article", object_id=article, action="wissen"))
        self.assertEqual((copy.exists(), other.exists(), RemovalRequest.query.count()), (False, True, 1))
        self.assertEqual([json.loads(x)["kind"] for x in log.read_text().splitlines()], ["story"])
        self.assertIn("1 item(s) gewist", self.post(kind="request", object_id=req, action="wissen"))
        self.assertIn("Niets gevonden", self.post(kind="request", object_id=req, action="wissen"))
        self.assertIn("Kies een soort", self.post(kind="user", object_id=1, action="wissen"))
