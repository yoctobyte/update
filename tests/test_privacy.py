import json
import unittest
from unittest.mock import patch

from app.config import Config
from app.services import llm, privacy

TRIAL = ("Voor de rechtbank stond Testnaam K. (23) uit Dorpstad terecht voor een brand. Volgens de officier van "
         "justitie is hij schuldbewust. Ze eist dat hij een celstraf van 20 maanden krijgt. Uitspraak volgt later.")


class Rules(unittest.TestCase):
    def test_court_notation_is_found(self):
        for text in ("Danny C. staat terecht", "Danny C. Volgens justitie", "Pepijn van der S. zweeg", "verdachte A.K. zweeg",
                     "T. G. kreeg straf", "de zaak tegen Jan-Peter B.", "Corn\u00e9 H. (30)"):
            self.assertTrue(privacy.problems("", text), text)

    def test_ordinary_text_is_left_alone(self):
        for text in ("George W. Bush sprak", "J.K. Rowling schreef", "een tekort aan Vitamine C. Hij", "de N.V. Nederlandse Spoorwegen",
                     "een 23-jarige man uit Dorpstad", "Groep B. De loting", "Bakkerij Jansen B.V. is failliet",
                     "de chauffeur van Peter R. de Vries", "rapper Ali B. in hoger beroep", "burgemeester Jansen"):
            self.assertEqual(privacy.problems("", text), [], text)

    def test_first_name_from_the_source_is_found_on_its_own(self):
        self.assertTrue(privacy.problems(TRIAL, "Testnaam heeft spijt"))
        self.assertTrue(privacy.problems(TRIAL, "Testnaams telefoon"))
        self.assertEqual(privacy.problems(TRIAL, "De verdachte heeft spijt"), [])

    def test_conviction_needs_a_verdict_in_the_source(self):
        self.assertTrue(privacy.problems(TRIAL, "Man veroordeeld voor brand"))
        self.assertEqual(privacy.problems("De rechter heeft hem veroordeeld", "Man veroordeeld voor brand"), [])

    def test_other_words_for_a_verdict(self):
        for source in ("Man krijgt acht jaar celstraf na inbraak", "Hij moet 30 maanden de cel in"):
            self.assertEqual(privacy.problems(source, "Man veroordeeld voor inbraak"), [], source)

    def test_condemning_is_not_a_conviction(self):
        for text in ("Minister veroordeelt aanval op agenten", "De burgemeester heeft het geweld veroordeeld"):
            self.assertEqual(privacy.problems(TRIAL, text), [], text)

    def test_sensitive(self):
        self.assertTrue(privacy.is_sensitive(TRIAL))
        self.assertTrue(privacy.is_sensitive("", "Man aangehouden na inbraak"))
        self.assertFalse(privacy.is_sensitive("De gemeenteraad bespreekt de woningbouw", "Raad praat over huizen"))


class Review(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(Config, "LLM_BASE_URL", "").start()

    def rewrite(self, *answers, text=TRIAL):
        with patch.object(llm, "_call", side_effect=[a if a is None else json.dumps(a) for a in answers]) as call:
            result = llm.rewrite_article("Kop", text, {"town": "Dorpstad"})
        return result, call

    DRAFT = {"title": "Man veroordeeld voor brand", "summary": "Testnaam K. kreeg straf.", "geo_scope": "region", "topics": []}
    BAD = {"title": "Man terecht voor brand", "text": "Testnaam staat terecht."}
    GOOD = {"title": "Man terecht voor brand", "text": "Een 23-jarige man staat terecht."}

    def test_sensitive_draft_is_corrected_before_it_is_returned(self):
        result, call = self.rewrite(self.DRAFT, self.GOOD)
        self.assertEqual(result[:2], (self.GOOD["title"], self.GOOD["text"]))
        self.assertIn("Testnaam K.", call.call_args.args[0][0]["content"])

    def test_clean_sensitive_draft_is_still_reviewed(self):
        _, call = self.rewrite(dict(self.DRAFT, title="Man terecht", summary="Een man staat terecht."), self.GOOD)
        self.assertEqual(call.call_count, 2)

    def test_second_correction_then_held_back(self):
        self.assertIsNotNone(self.rewrite(self.DRAFT, self.BAD, self.GOOD)[0])
        self.assertIsNone(self.rewrite(self.DRAFT, self.BAD, self.BAD)[0])

    def test_no_review_means_no_publication(self):
        self.assertIsNone(self.rewrite(self.DRAFT, None)[0])
        self.assertIsNone(self.rewrite(self.DRAFT, {"title": "x"})[0])

    def test_ordinary_article_costs_one_call(self):
        draft = {"title": "Raad praat over huizen", "summary": "Woningbouw.", "geo_scope": "local", "topics": []}
        result, call = self.rewrite(draft, text="De gemeenteraad bespreekt woningbouw.")
        self.assertEqual((result[0], call.call_count), ("Raad praat over huizen", 1))

    def reviewers(self, title, text, *answers):
        with patch.object(llm, "cloud_model", return_value="haiku"), \
                patch.object(Config, "LLM_REVIEW_MODEL", "sonnet"), \
                patch.object(llm, "_call", side_effect=[json.dumps(a) for a in answers]) as call:
            result = llm.review_sensitive(TRIAL, title, text, model="haiku")
        return result, [c.kwargs["model"] for c in call.call_args_list]

    def test_stronger_model_only_when_in_doubt(self):
        clean, ok = ("Man terecht", "Een man staat terecht."), (self.GOOD["title"], self.GOOD["text"])
        self.assertEqual(self.reviewers(*clean, dict(self.GOOD, doubt=False)), (ok, ["haiku"]))
        self.assertEqual(self.reviewers(*clean, dict(self.GOOD, doubt=True), self.GOOD), (ok, ["haiku", "sonnet"]))
        self.assertEqual(self.reviewers("Kop", "Testnaam K. zweeg", dict(self.GOOD, doubt=True)), (ok, ["sonnet"]))
        self.assertEqual(self.reviewers(*clean, self.BAD, self.BAD, self.BAD), (None, ["haiku", "sonnet", "sonnet"]))

    def test_story_description_is_reviewed_too(self):
        with patch.object(llm, "_call", side_effect=[json.dumps({"title": "Kop", "description": "Testnaam K. zweeg."}),
                                                     json.dumps(self.BAD), json.dumps(self.BAD)]):
            self.assertIsNone(llm.describe_story([TRIAL, TRIAL]))


if __name__ == "__main__":
    unittest.main()
