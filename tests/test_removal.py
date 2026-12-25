import json
import re
import smtplib
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Article, ArticleHold, FrontpageItem, RemovalRequest, Source, Story, TakedownRule
from app.services import fetcher, hold, llm, mailer, removal

URL = "https://krant.test/leven/1324317/jan-test-vertelt"


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "dorp").mkdir()
        (root / "dorp" / "config.json").write_text(json.dumps(
            {"site_name": "De Testkrant", "contact": {"email": "redactie@krant.example"}}))
        for key, value in {"DATA_ROOT": root, "SITE_URL": "https://de.krant.example", "SMTP_USER": "u",
                           "SMTP_PASSWORD": "p", "MAIL_FROM": "", "LLM_REVIEW_MODEL": "sonnet"}.items():
            patch.object(Config, key, value).start()
        patch.dict("os.environ", {"FLASK_SECRET_KEY": "x" * 40, "SCHEDULER": "off"}).start()
        self.app = create_app("dorp")
        self.app.config["WTF_CSRF_ENABLED"] = False
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        self.addCleanup(db.session.remove)
        db.create_all()
        for table in ("article_embeddings", "article_embeddings_norm"):
            db.session.execute(db.text(f"CREATE TABLE IF NOT EXISTS {table} (article_id INTEGER, embedding BLOB)"))
        self.sources = [Source(name=n, base_url=f"https://krant.test/{n}", type="rss", active=True) for n in "ab"]
        db.session.add_all(self.sources)
        db.session.commit()
        self.sent = []
        patch.object(mailer, "send", side_effect=lambda *a: self.sent.append(a) or True).start()
        self.refresh = patch.object(hold, "refresh_public_page").start()
        self.cloud = patch.object(llm, "cloud_model", return_value="haiku").start()
        self.call = patch.object(llm, "_call", return_value='{"verdict": "hide", "reason": "privé"}').start()
        self.client = self.app.test_client()

    def article(self, url=URL, source=0, title="Jan Test vertelt", stories=None):
        a = Article(source_id=self.sources[source].id, url=url, title=title, extracted_text="Bron", summary="Jan Test zegt",
                    geo_scope="local", hash=fetcher._url_hash(url, self.sources[source].id))
        a.stories = stories if stories is not None else [Story(title=title, description="Over Jan Test", status="active")]
        db.session.add(a)
        db.session.flush()
        db.session.add(FrontpageItem(article_id=a.id, added_at=a.created_at))
        db.session.commit()
        return a

    def request(self, **kw):
        kw = {"request_type": "url", "target": URL, "description": "Dit gaat over mij, graag weg.",
              "contact_name": "Jan Test", "email": "jan@mail.example", **kw}
        req = RemovalRequest(**kw)
        db.session.add(req)
        db.session.commit()
        return req

    def handle(self):
        removal.handle_requests(self.app)
        db.session.expire_all()  # it works in its own session

    def status(self, path):
        return self.client.get(path).status_code


class Hold(Base):
    def test_hide_and_show_again_restores_everything(self):
        a, copy = self.article(), self.article(source=1)
        before = [(x.title, x.summary, x.skip_extraction, x.stories[0].title, x.stories[0].description,
                   x.stories[0].status) for x in (a, copy)]
        story = a.stories[0].id
        self.assertEqual(hold.hide(a), 2)
        db.session.commit()
        for path in (f"/nieuws/{a.id}", f"/nieuws/{a.id}/jan-test-vertelt", f"/nieuws/{copy.id}/x",
                     f"/frontpage/nieuws/{a.id}/x", f"/redactie/verhaal/{story}"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 404, path)
            self.assertNotIn("Jan Test", r.text)
        for path in ("/", "/alles", "/sitemap.xml", "/dorp"):
            self.assertNotRegex(self.client.get(path).text, "(?i)jan.test", path)
        self.assertEqual(FrontpageItem.query.count(), 0)
        self.assertEqual(hold.show_again(a), 2)
        db.session.commit()
        self.assertEqual(before, [(x.title, x.summary, x.skip_extraction, x.stories[0].title, x.stories[0].description,
                                   x.stories[0].status) for x in (a, copy)])
        self.assertEqual(self.status(f"/nieuws/{a.id}/jan-test-vertelt"), 200)
        self.assertTrue(all(h.saved is None for h in ArticleHold.query))

    def test_shared_story_keeps_the_other_article(self):
        story = Story(title="Jan Test", description="Over Jan Test", status="active")
        a = self.article(stories=[story])
        self.article(url="https://krant.test/9999/anders", title="Anders", stories=[story])
        hold.hide(a)
        self.assertEqual((story.title, story.description, story.status), ("Anders", None, "active"))
        story.description = "Nieuwe tekst"
        hold.show_again(a)
        self.assertEqual((story.title, story.description), ("Anders", "Nieuwe tekst"))

    def test_remove_after_hold(self):
        a, copy = self.article(), self.article(source=1)
        hold.hide(a)
        db.session.commit()
        self.assertEqual(hold.remove(a, "verzoek 1"), 2)
        db.session.commit()
        self.assertEqual((self.status(f"/nieuws/{a.id}"), self.status(f"/nieuws/{copy.id}/x")), (410, 410))
        self.assertEqual(TakedownRule.query.one().pattern, "krant.test/leven/1324317/")
        saved = [json.loads(p.read_text()) for p in (Path(Config.DATA_ROOT) / "dorp" / "takedowns").iterdir()]
        self.assertEqual({s["summary"] for s in saved}, {"Jan Test zegt"})  # the original, not the hidden version

    def test_block_pattern(self):
        for url, want in {
            "https://www.krant.test/nieuws/123456/kop?x=1": "krant.test/nieuws/123456/",
            "https://krant.test/nieuws/123456": "krant.test/nieuws/123456",
            "https://krant.test/2026/12/kop": "krant.test/2026/12/kop",
            "https://krant.test/?p=123": "krant.test/?p=123",
        }.items():
            self.assertEqual(hold.block_pattern(url), want)
        with self.assertRaises(ValueError):
            hold.block_pattern("https://krant.test/")


class Requests(Base):
    def test_reasonable_request_hides_confirms_and_notifies(self):
        a = self.article()
        req = self.request()
        self.handle()
        self.handle()  # nothing twice
        self.assertEqual((req.triage, a.summary), ("hide", None))
        self.assertTrue(ArticleHold.query.one().automatic)
        self.refresh.assert_called_once_with(a.id, "jan-test-vertelt")
        self.assertEqual([m[0] for m in self.sent], ["jan@mail.example", "redactie@krant.example"])
        self.assertIn("tijdelijk niet zichtbaar", self.sent[0][2])
        for _, subject, body in self.sent:  # no text or name from the sender in any mail
            self.assertNotRegex(subject + body, "Jan|graag weg")
        prompt = self.call.call_args.args[0][0]["content"]
        self.assertNotIn("jan@mail.example", prompt)

    def test_not_hidden(self):
        a = self.article()
        for kw in ({"email": None}, {"request_type": "source"}, {"target": "https://krant.test/onbekend"}):
            req = self.request(**kw)
            self.handle()
            self.assertEqual((req.triage, bool(a.summary)), ("human", True), kw)
        for answer, want in (('{"verdict":"human","reason":"x"}', "human"), ('{"verdict":"spam","reason":"x"}', "spam")):
            self.call.return_value = answer
            req = self.request()
            self.handle()
            self.assertEqual((req.triage, bool(a.summary)), (want, True))

    def test_spam_gets_no_mail(self):
        self.call.return_value = '{"verdict":"spam","reason":"x"}'
        self.request()
        self.handle()
        self.assertEqual(self.sent, [])

    def test_not_again_after_the_editors_put_it_back(self):
        a = self.article()
        self.request()
        self.handle()
        hold.show_again(a)
        db.session.commit()
        req = self.request()
        self.handle()
        self.assertEqual(req.triage, "human")
        self.assertTrue(a.summary)

    def test_daily_limit(self):
        for i in range(removal.MAX_HOLDS_PER_DAY + 1):
            url = f"https://krant.test/{10000 + i}/x"
            self.article(url=url)
            self.request(target=url, email=f"p{i}@mail.example")
        self.handle()
        self.assertEqual(ArticleHold.query.count(), removal.MAX_HOLDS_PER_DAY)
        self.assertEqual(len(self.sent), 2 * (removal.MAX_HOLDS_PER_DAY + 1))

    def test_one_address_is_not_flooded(self):
        for _ in range(5):
            self.request(target="https://krant.test/x")
        self.handle()
        self.assertEqual(sum(m[0] == "jan@mail.example" for m in self.sent), removal.MAX_CONFIRMATIONS_PER_ADDRESS)

    def test_model_down_then_mail_without_judgement(self):
        self.article()
        self.cloud.return_value = None
        req = self.request()
        self.handle()
        self.assertEqual((req.triage, self.sent), (None, []))
        req.created_at -= timedelta(hours=1)
        db.session.commit()
        self.handle()
        self.assertEqual((req.triage, len(self.sent), ArticleHold.query.count()), ("unknown", 2, 0))

    def test_mail_off_or_failing_is_retried(self):
        self.article()
        req = self.request()
        with patch.object(Config, "SMTP_PASSWORD", ""):
            self.handle()
        self.assertEqual((req.triage, req.notified_at), ("hide", None))
        with patch.object(mailer, "send", return_value=False):
            self.handle()
        self.assertIsNone(req.notified_at)
        self.handle()
        self.assertTrue(req.notified_at and req.confirmed_at)

    def test_old_request_gets_no_late_confirmation(self):
        req = self.request()
        req.created_at -= timedelta(days=10)
        db.session.commit()
        self.handle()
        self.assertEqual([m[0] for m in self.sent], ["redactie@krant.example"])

    def test_address_and_article_from_free_text(self):
        a = self.article()
        r = self.request(target=f"#{a.id}", email=None, contact_name="Jan — jan@werk.example")
        self.assertEqual((removal.sender_address(r), removal.find_article(r)), ("jan@werk.example", a))
        r = self.request(target=None, email=None, contact_name=None,
                         description=f"Zie https://de.krant.example/nieuws/{a.id}/kop , mail jan@x.example")
        self.assertEqual((removal.sender_address(r), removal.find_article(r)), ("jan@x.example", a))
        r = self.request(target="#1 en #2", email=None, contact_name="", description="a@b.example en c@d.example")
        self.assertEqual((removal.sender_address(r), removal.find_article(r)), (None, None))


class Pages(Base):
    def post(self, **kw):
        return self.client.post("/verzoek-verwijdering", data={
            "request_type": "tip", "description": "Klopt niet", **kw}, headers={"CF-Connecting-IP": kw.pop("ip", "1.1.1.1")})

    def test_form(self):
        self.assertIn("ontvangen", self.post(website="http://spam").text)
        self.assertEqual(RemovalRequest.query.count(), 0)
        self.assertIn("klopt niet", self.post(email="x@y").text)
        self.assertIn("te lang", self.post(description="a" * 5001).text)
        self.assertEqual(RemovalRequest.query.count(), 0)
        self.post(email="a@b.example")
        self.assertEqual(RemovalRequest.query.one().email, "a@b.example")

    def test_admin(self):
        self.assertEqual(self.client.get("/admin/verwijdering").status_code, 302)
        a = self.article()
        self.assertEqual(self.client.post(f"/admin/verwijdering/artikel/{a.id}/verbergen").status_code, 302)
        self.assertTrue(a.summary)  # not logged in
        with self.client.session_transaction() as s:
            s["admin_logged_in"] = True
        req = self.request()
        page = self.client.get("/admin/verwijdering").text
        self.assertIn(f"/admin/verwijdering/artikel/{a.id}/verbergen", page)
        self.handle()
        page = self.client.get("/admin/verwijdering").text
        self.assertIn("Tijdelijk verborgen (1)", page)
        self.assertIn("Jan Test vertelt", page)
        self.client.post(f"/admin/verwijdering/artikel/{a.id}/terugzetten")
        db.session.expire_all()
        self.assertEqual(a.summary, "Jan Test zegt")
        self.client.post(f"/admin/verwijdering/artikel/{a.id}/verwijderen", data={"request_id": req.id})
        self.assertEqual(self.status(f"/nieuws/{a.id}"), 410)
        self.assertEqual(self.client.get("/admin/verwijdering").status_code, 200)


class Mail(unittest.TestCase):
    def test_send(self):
        for key, value in {"SMTP_USER": "u", "SMTP_PASSWORD": "p", "MAIL_FROM": "redactie@krant.example"}.items():
            p = patch.object(Config, key, value)
            p.start()
            self.addCleanup(p.stop)
        with patch.object(mailer, "_town", return_value={"site_name": "Krant"}), patch("smtplib.SMTP") as smtp:
            server = smtp.return_value.__enter__.return_value = MagicMock()
            self.assertTrue(mailer.send("a@b.example", "Onderwerp", "Tekst"))
            names = [c[0] for c in server.method_calls]
            self.assertEqual(names, ["starttls", "login", "send_message"])  # never a login without TLS
            msg = server.send_message.call_args.args[0]
            self.assertEqual((msg["To"], msg["Auto-Submitted"]), ("a@b.example", "auto-generated"))
            self.assertRegex(msg["From"], re.escape("redactie@krant.example"))
            server.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
            self.assertFalse(mailer.send("a@b.example", "x", "y"))
        for bad in ("a@b", "a@b.nl\nBcc: x@y.nl", "a@b.nl, c@d.nl", "", None):
            self.assertFalse(mailer.valid(bad))


if __name__ == "__main__":
    unittest.main()
