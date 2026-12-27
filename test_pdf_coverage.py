import os, unittest
from unittest import mock
import main


class BudgetTests(unittest.TestCase):
    def test_financial_report_gets_larger_budget(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANALYSIS_MAX_CHARS", None); os.environ.pop("FINANCIAL_MAX_CHARS", None)
            self.assertEqual(main.analysis_budget({"title": "דוח רבעון 3 לשנת 2026 - דוח iXBRL"}), 150000)
            self.assertEqual(main.analysis_budget({"title": "דיבידנד"}), 60000)
            self.assertEqual(main.analysis_budget(None), 60000)


class OversizeTests(unittest.TestCase):
    def test_one_huge_attachment_is_skipped(self):
        docs = {"https://mayafiles.tase.co.il/rpdf/1-2/P1-00.pdf", "https://mayafiles.tase.co.il/rpdf/1-2/P1-01.pdf"}
        def fake_download(url):
            if url.endswith("01.pdf"):
                raise main.DocumentTooLarge("document exceeds byte limit")
            return {"text": "דיווח מיידי על עסקה בהיקף 100 מיליון ש\"ח " * 10}
        with mock.patch.object(main, "api_documents", return_value=docs), \
                mock.patch.object(main, "download", side_effect=fake_download):
            urls, parts = main.collect_documents("https://maya.tase.co.il/reports/details/1", {})
        joined = "\n".join(p.get("text", "") for p in parts)
        self.assertIn("גדולים מדי ולא נקראו", joined)
        self.assertIn("P1-01.pdf", joined)
        self.assertIn("עסקה", joined)

    def test_all_attachments_too_large_fails(self):
        with mock.patch.object(main, "api_documents", return_value={"https://mayafiles.tase.co.il/rpdf/1-2/P1-00.pdf"}), \
                mock.patch.object(main, "download", side_effect=main.DocumentTooLarge("x")):
            with self.assertRaises(main.Retryable):
                main.collect_documents("https://maya.tase.co.il/reports/details/1", {})


if __name__ == "__main__":
    unittest.main()
