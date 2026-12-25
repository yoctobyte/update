import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from app.blueprints.main import bp as main_bp
from app.config import Config
from app.extensions import db
from app.models import Article, SiteSetting, Source, Story
from app.services import cleanup, clustering, llm

TEXT = "Voor de rechtbank stond Testnaam K. terecht. De rechter heeft hem veroordeeld."
NEW = ("Man veroordeeld", "✶ Een man is veroordeeld.", "national", ["Nieuw"])


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patch.object(Config, "town_config_path", return_value=self.tmp / "config.json").start()
        patch.object(Config, "geo_context", return_value={}).start()
        self.cloud = patch.object(llm, "cloud_model", return_value="haiku").start()
        patch.object(llm, "llm_reachable", return_value=True).start()
        patch.object(llm, "choose_writing_model", return_value="haiku").start()
        patch.object(llm, "last_call_unreachable", return_value=False).start()
        self.rewrite = patch.object(llm, "rewrite_article", return_value=NEW).start()
        self.app = Flask(__name__)
        self.app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", SQLALCHEMY_TRACK_MODIFICATIONS=False)
        db.init_app(self.app)
        self.app.register_blueprint(main_bp)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        db.session.add(Source(id=1, name="S", base_url="https://s.test", type="rss", active=True))
        self.bad = self.article(1, "Testnaam K. veroordeeld", "✦ Testnaam K. kreeg celstraf.")
        self.good = self.article(2, "Man veroordeeld tot celstraf", "✦ Een man kreeg celstraf.")
        self.other = self.article(3, "Danny C. wint quiz", "✦ Een leuke avond.")

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def article(self, n, title, summary, text=TEXT):
        a = Article(id=n, source_id=1, url=f"https://s.test/{n}", title=title, summary=summary, extracted_text=text,
                    summary_model="jan", geo_scope="region", hash=f"{n:064x}")
        db.session.add(a)
        db.session.commit()
        return a

    def run_job(self, **kw):
        result = cleanup.rewrite_old_texts(self.app, until_hour=None, **kw)
        db.session.expire_all()
        return result

    def test_only_offending_texts_are_rewritten_and_the_old_one_is_logged(self):
        self.assertEqual(self.run_job()["rewritten"], 1)
        self.assertEqual((self.bad.title, self.bad.summary, self.bad.summary_model, self.bad.geo_scope),
                         ("Man veroordeeld", "✶ Een man is veroordeeld.", "haiku", "region"))
        self.assertEqual((self.good.summary_model, self.other.summary_model), ("jan", "jan"))
        log = self.tmp / "privacy-cleanup.jsonl"
        self.assertEqual(json.loads(log.read_text())["title"], "Testnaam K. veroordeeld")
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_job()["rewritten"], 0)

    def test_same_source_text_is_rewritten_once(self):
        self.article(4, "Testnaam K. veroordeeld", "✦ Testnaam K. kreeg celstraf.")
        self.assertEqual(self.run_job()["rewritten"], 2)   # no headline in these URLs
        self.assertEqual(self.rewrite.call_count, 1)

    def test_our_own_headline_is_no_evidence(self):
        text = "Voor de rechtbank stond een man terecht. De eis is 20 maanden."
        wrong = self.article(5, "Man veroordeeld voor brand", "✦ Een man staat terecht.", text)
        right = self.article(6, "Man veroordeeld voor brand", "✦ Een man is schuldig.", text)
        right.url = "https://s.test/nieuws/6/man-veroordeeld-voor-brand-in-school"
        db.session.commit()
        self.assertEqual(cleanup.article_ids(), [5, 1])
        self.run_job()
        self.assertEqual([c.args[0] for c in self.rewrite.call_args_list], ["", ""])
        self.assertEqual(cleanup._original_headline(right.url), "man veroordeeld voor brand in school")

    def test_limit(self):
        self.article(4, "Testnaam K. veroordeeld", "✦ Celstraf.")
        self.assertEqual(self.run_job(limit=1), {"rewritten": 1, "failed": 0, "left": 1})
        self.assertEqual(self.bad.summary_model, "jan")   # newest first

    def test_failures_stop_after_three_nights_and_keep_the_text(self):
        self.rewrite.return_value = None
        for _ in range(5):
            self.run_job()
        self.assertEqual(self.rewrite.call_count, 3)
        self.assertEqual(self.bad.title, "Testnaam K. veroordeeld")
        self.assertEqual(json.loads(SiteSetting.get(cleanup.SETTING)), {"a1": 3})

    def test_waits_for_new_articles_and_the_hosted_model(self):
        with patch.object(cleanup, "MAX_QUEUE", -1):
            self.run_job()
        self.cloud.return_value = None
        self.run_job()
        self.rewrite.assert_not_called()

    def test_story_is_rewritten_from_its_articles(self):
        story = Story(title="Zaak Testnaam K.", description="✦ Testnaam K. kreeg celstraf.", status="active")
        story.articles = [self.bad, self.good]
        db.session.add(story)
        db.session.commit()
        with patch.object(llm, "describe_story", return_value=("Man krijgt celstraf", "✶ Tekst.")) as describe:
            self.assertEqual(self.run_job()["rewritten"], 2)
        self.assertNotIn("Testnaam", str(describe.call_args))
        self.assertEqual((story.title, story.description), ("Man krijgt celstraf", "✶ Tekst."))

    def test_old_address_redirects_to_the_new_headline(self):
        self.run_job()
        response = self.app.test_client().get("/nieuws/1/testnaam-k-veroordeeld")
        self.assertEqual((response.status_code, response.location), (301, "/nieuws/1/man-veroordeeld"))


if __name__ == "__main__":
    unittest.main()
