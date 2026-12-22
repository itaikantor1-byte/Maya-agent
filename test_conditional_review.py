"""Offline regression coverage for conditional non-material review."""
import unittest
import economics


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


if __name__ == "__main__":
    unittest.main()
