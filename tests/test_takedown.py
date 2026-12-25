import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask

from app.blueprints.edition import bp as edition_bp
from app.blueprints.main import bp as main_bp
from app.config import Config
from app.extensions import db
from app.models import Article, FrontpageItem, Source, Story, TakedownRule
from app.services import extractor, fetcher, takedown

URL = "https://omroep.test/nieuws/123/oude-kop"


class Takedown(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patch.object(Config, "town_config_path", return_value=self.tmp / "config.json").start()
        self.app = Flask(__name__)
        self.app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", SQLALCHEMY_TRACK_MODIFICATIONS=False)
        db.init_app(self.app)
        for bp in (main_bp, edition_bp):
            self.app.register_blueprint(bp)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        for table in ("article_embeddings", "article_embeddings_norm"):
            db.session.execute(db.text(f"CREATE TABLE {table} (article_id INTEGER, embedding BLOB)"))
        self.source = Source(name="Omroep", base_url="https://omroep.test/rss", type="rss", active=True)
        db.session.add(self.source)
        db.session.commit()
        self.render = patch("app.blueprints.main.views.render_template", side_effect=lambda t, **k: t).start()
        patch("app.blueprints.edition.views.render_template", side_effect=lambda t, **k: t).start()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def article(self, url=URL, title="Zaak Testnaam", text="Testnaam uit Dorpstad"):
        a = Article(source_id=self.source.id, url=url, title=title, extracted_text=text, short_text=text,
                    summary="S " + text, embedding=b"1234", hash=fetcher._url_hash(url, self.source.id))
        a.stories = [Story(title=title, status="suggested")]
        db.session.add(a)
        db.session.flush()
        db.session.add(FrontpageItem(article_id=a.id, added_at=a.created_at))
        db.session.execute(db.text("INSERT INTO article_embeddings_norm VALUES (:i, x'00')"), {"i": a.id})
        db.session.commit()
        return a

    def fetch(self, *entries):
        feed = SimpleNamespace(entries=[SimpleNamespace(link=u, title=t, summary=s) for u, t, s in entries])
        with patch.object(fetcher.feedparser, "parse", return_value=feed):
            return fetcher._fetch_rss(self.source)

    def test_takedown_empties_the_article_and_what_was_derived_from_it(self):
        a = self.article()
        takedown.add_rule("url", "omroep.test/nieuws/123/")
        takedown.take_down(a)
        db.session.commit()
        self.assertEqual((a.title, a.summary, a.extracted_text, a.short_text, a.embedding, a.skip_extraction),
                         ("Verwijderd", None, None, None, None, True))
        self.assertEqual((Story.query.count(), FrontpageItem.query.count()), (0, 0))
        self.assertEqual(db.session.execute(db.text("SELECT count(*) FROM article_embeddings_norm")).scalar(), 0)
        saved = list((self.tmp / "takedowns").iterdir())
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].stat().st_mode & 0o777, 0o600)
        self.assertIn("Testnaam", saved[0].read_text())

    def test_shared_story_survives_without_the_removed_title_and_description(self):
        a, b = self.article(), self.article(url="https://omroep.test/nieuws/9/b", title="Ander", text="Iets anders")
        story = a.stories[0]
        story.description = "Over Testnaam"
        b.stories = [story]
        db.session.commit()
        takedown.take_down(a)
        db.session.commit()
        self.assertEqual((story.title, story.description, story.articles), ("Ander", None, [b]))

    def test_same_item_under_a_new_slug_is_not_fetched_again(self):
        takedown.add_rule("url", "omroep.test/nieuws/123/")
        self.assertEqual(self.fetch((URL.replace("oude", "nieuwe"), "Nieuwe kop", "tekst"),
                                    ("https://omroep.test/nieuws/1234/x", "Ander nieuws", "tekst")), 1)
        self.assertEqual(Article.query.one().title, "Ander nieuws")

    def test_words_rule_needs_all_words_as_whole_words(self):
        takedown.add_rule("words", "Testnaam Dorpstad")
        blocked = lambda t: takedown.matching_rule("https://elders.test/1", t) is not None
        self.assertTrue(blocked("In DORPSTAD staat testnaam terecht"))
        self.assertFalse(blocked("Testnaam in een andere stad"))
        self.assertFalse(blocked("Testnaamsen uit Dorpstad"))
        self.assertEqual(self.fetch(("https://elders.test/1", "Kop", "Testnaam uit Dorpstad")), 0)

    def test_initials_with_dots_match(self):
        takedown.add_rule("words", "X.Y. Dorpschool")
        self.assertIsNotNone(takedown.matching_rule("", "Volgens de rechter is X.Y. schuldig, zegt Dorpschool."))

    def test_queued_article_that_matches_is_never_summarised(self):
        a = self.article()
        a.summary = None
        takedown.add_rule("words", "Testnaam Dorpstad")
        db.session.commit()
        with patch.object(extractor, "rewrite_article") as rewrite:
            self.assertFalse(extractor.extract_article(a))
        rewrite.assert_not_called()
        self.assertTrue(a.skip_extraction)

    def test_blocked_text_cannot_be_stored_by_any_code(self):
        a = self.article(title="Kop", text="Gewone tekst")
        story = a.stories[0]
        takedown.add_rule("words", "Testnaam")
        db.session.commit()
        a.summary = "Testnaam is terug"
        story.description, story.status = "Over Testnaam", "active"
        db.session.commit()
        self.assertEqual((a.summary, a.skip_extraction), (None, True))
        self.assertEqual((story.title, story.description, story.status), ("Verhaal", None, "suggested"))

    def test_story_page_shows_our_headline_and_never_the_raw_text(self):
        a = self.article(title="Onze kop", text="Ruwe brontekst")
        a.stories[0].title = "Kop van de omroep"
        db.session.commit()
        client, sid = self.app.test_client(), a.stories[0].id
        with patch("app.services.clustering.find_similar_articles", return_value=[]):
            self.assertEqual(client.get(f"/redactie/verhaal/{sid}").status_code, 200)
        self.assertEqual(self.render.call_args.kwargs["story_title"], "Onze kop")
        a.summary = None
        db.session.commit()
        self.assertEqual(client.get(f"/redactie/verhaal/{sid}").status_code, 404)
        self.assertTrue(client.get(f"/nieuws/{a.id}").location.endswith("/artikel"))

    def test_pages_answer_410(self):
        a = self.article()
        takedown.add_rule("url", "omroep.test/nieuws/123/")
        db.session.commit()
        client = self.app.test_client()
        for path in (f"/nieuws/{a.id}", f"/nieuws/{a.id}/zaak-testnaam", f"/frontpage/nieuws/{a.id}/x"):
            response = client.get(path)
            self.assertEqual((path, response.status_code, response.data), (path, 410, b"main/article_410.html"))

    def test_short_patterns_are_refused(self):
        with self.assertRaises(ValueError):
            takedown.add_rule("url", "/")
        self.assertEqual(TakedownRule.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
