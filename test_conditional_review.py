"""Offline regression coverage for conditional non-material review."""
import unittest
import json
import sqlite3
from unittest.mock import patch
import economics
import cards
import main


class ConditionalReviewTests(unittest.TestCase):
    def check_review(self, importance, decision="not_material", context=True):
        return economics.needs_review(
            {"decision": decision, "importance": importance, "missing": ""},
            [{"text": economics.MARKER}] if context else [])

    def test_report_1790233_rejection_requires_review(self):
        reason = "גודל ההנפקה משמעותי ביחס לפעילות החברה, אך עדיין לא אושר ותלוי באישור דירקטוריון, בורסה ו בתנאי השוק, וכן באפשרות השלמת הגיוס."
        self.assertTrue(self.check_review(reason))

    def test_pending_approval_variants(self):
        for text in ["העסקה תלויה באישור", "התנאים תלויים באישור", "ההצעות תלויות באישור"]:
            with self.subTest(text=text):
                self.assertTrue(self.check_review(text))

    def test_resolved_approval_does_not_request_review(self):
        self.assertFalse(self.check_review("העסקה אושרה והושלמה; השינוי שגרתי וזניח לפי הנתונים."))

    def test_other_decisions_and_absent_context_are_unchanged(self):
        for decision in ["material", "unknown", "duplicate"]:
            self.assertFalse(self.check_review("עדיין לא אושר", decision=decision))
        self.assertFalse(self.check_review("עדיין לא אושר", context=False))

    def test_existing_uncertainty_still_requests_review(self):
        self.assertTrue(self.check_review("אין ודאות שהעסקה תושלם"))

    def test_emission_permit_source_enters_review_context(self):
        source = "https://mayafiles.tase.co.il/rpdf/1793001-1794000/P1793379-00.pdf"
        # Minimal source wording; no model request or historical job replay.
        body = "טרם התקבלה עמדת המשרד להגנת הסביבה לעדכון היתר הפליטה להפעלת היחידות הקיטוריות החל מיום 1 בינואר 2027."
        original = [{"text": "מקור: " + source}, {"text": body}]
        records = economics.excerpts(original, lambda part: [])
        self.assertEqual(records[0]["topic"], "regulation")
        self.assertEqual(records[0]["source"], source)
        self.assertIn(body, records[0]["text"])
        db = sqlite3.connect(":memory:")
        try:
            additions, sources = economics.context(db, "synthetic", "9999981", "דיווח מיידי", original, records, "2027-01-01")
            self.assertIn(source, sources)
            self.assertTrue(economics.needs_review({"decision": "not_material", "importance": "טרם התקבלה החלטה בעניין ההיתר"}, additions))
        finally:
            db.close()

    def test_operating_permit_and_generation_licence_aliases(self):
        for title in ("היתר הפליטה", "היתרי פליטה", "היתר הפעלה", "רישיון ייצור", "רישיונות ה ייצור", "emission permit", "operating licence"):
            with self.subTest(title=title):
                self.assertIn("regulation", economics.topics(title))

    def test_pending_regulator_position_variants(self):
        for reason in ("טרם התקבלה החלטה", "טרם התקבלה עמדת המשרד", "טרם התקבל היתר"):
            with self.subTest(reason=reason):
                self.assertTrue(self.check_review(reason))

    def test_technical_extension_is_not_automatically_material(self):
        self.assertFalse(self.check_review("ההיתר הוארך ללא שינוי בתנאים או בהיקף הפעילות."))
        for decision in ("material", "unknown", "duplicate"):
            self.assertFalse(self.check_review("טרם התקבל היתר", decision=decision))

    def test_permit_review_is_bounded_and_never_delivers(self):
        state = main.State(":memory:")
        rid = "9999981"
        source = "https://mayafiles.tase.co.il/rpdf/1793001-1794000/P1793379-00.pdf"
        cached = {"docs": [source], "parts": [{"text": "טרם התקבלה החלטה לגבי היתר הפליטה"}],
                  "context": {"issuer": "synthetic", "title": "דיווח מיידי", "published": "2027-01-01"}, "compacted": True}
        state.db.execute("INSERT INTO document_cache VALUES (?,?)", (rid, json.dumps(cached)))
        state.db.execute("INSERT INTO jobs(id,subject) VALUES (?,?)", (rid, "חברה לדוגמה - דיווח מיידי"))
        state.db.commit()
        result = {"decision": "not_material", "importance": "טרם התקבלה החלטה בנושא ההיתר", "missing": "", "facts": []}
        try:
            with patch.object(cards, "ensure", return_value=None), patch.object(main, "analyze_with_backup", side_effect=lambda *a: dict(result)) as ai, patch.object(main, "download", side_effect=AssertionError("no downloads")):
                with self.assertRaises(main.WorkDeferred):
                    main.evaluate(state, rid, "unused", "mock", "mock")
                self.assertEqual(main.evaluate(state, rid, "unused", "mock", "mock")[0]["decision"], "unknown")
                self.assertEqual(ai.call_count, 2)
                result["economic_assessment"] = "שינוי: הארכת מועד בלבד; מנגנון: תנאי הפעילות ללא שינוי; היקף: זהה למקור הקודם; תנאים: יתר התנאים נותרו זהים"
                self.assertEqual(main.evaluate(state, rid, "unused", "mock", "mock")[0]["decision"], "not_material")
            self.assertEqual(state.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)
            self.assertEqual(state.db.execute("SELECT COUNT(*) FROM review").fetchone()[0], 0)
            self.assertEqual(json.loads(state.db.execute("SELECT payload FROM document_cache").fetchone()[0]), cached)
        finally:
            state.db.close()


if __name__ == "__main__":
    unittest.main()
