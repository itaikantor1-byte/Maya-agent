import unittest
from decimal import Decimal as D

import extract
import quality


class HebrewPdfRepairTests(unittest.TestCase):
    def test_reversed_visual_line_becomes_reading_order(self):
        visual = ".ח״ש יðוילימ 660 לש ךסב םכתסמ טקייורפב ללוכה תודובעה ףקיהש ךכ ,ח״ש יðוילימ 100 -כ"
        self.assertTrue(extract.hebrew_order_score(extract.repair_hebrew(visual)) < 0)
        fixed = extract.repair_hebrew(extract.logical_hebrew(visual))
        self.assertIn("100 מיליוני ש״ח", fixed)
        self.assertIn("660 מיליוני ש״ח", fixed)
        self.assertGreater(extract.hebrew_order_score(fixed), 0)

    def test_normal_text_is_unchanged(self):
        text = "החברה קיבלה הזמנה בהיקף של 100 מיליון ש״ח"
        self.assertEqual(extract.repair_hebrew(text), text)
        self.assertFalse(extract.visual_hebrew(text))

    def test_misread_nun_is_restored_only_in_hebrew(self):
        self.assertEqual(extract.repair_hebrew("ðכון"), "נכון")
        self.assertEqual(extract.repair_hebrew("Reykjavík ð"), "Reykjavík ð")


class DerivedNumberTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(quality.FX)
        quality.FX.clear()

    def tearDown(self):
        quality.FX.clear()
        quality.FX.update(self.saved)

    def check(self, summary, source):
        return quality.unsupported_quantities({"summary": summary, "importance": ""}, [], filing_text=source)

    def test_difference_and_sum_of_source_amounts(self):
        source = 'עבודות נוספות בהיקף של כ-100 מיליוני ש"ח, היקף כולל של 660 מיליוני ש"ח'
        self.assertEqual(self.check('היקף קודם של 560 מיליון ש"ח', source), [])
        self.assertEqual(self.check('ביחד 760 מיליון ש"ח', source), [])

    def test_percentage_point_gap(self):
        source = "הריבית ירדה ל-EUROBOR+3.5% חלף EUROBOR+6.5%"
        self.assertEqual(self.check("ירידה של 3% בריבית", source), [])

    def test_currency_conversion_at_current_rate(self):
        quality.FX.update({"EUR": 3.82})
        source = "מסגרת אשראי בסך של 55 מיליון אירו"
        self.assertEqual(self.check('כ-210 מיליון ש"ח', source), [])

    def test_no_conversion_without_rates(self):
        source = "מסגרת אשראי בסך של 55 מיליון אירו"
        self.assertTrue(self.check('כ-210 מיליון ש"ח', source))

    def test_full_ownership_is_one_hundred_percent(self):
        self.assertEqual(self.check("חברה בת (100%)", "מיזוג עם חברה בבעלותה המלאה"), [])
        self.assertTrue(self.check("חברה בת (100%)", "מיזוג עם חברה קשורה"))

    def test_invented_number_still_flagged(self):
        source = 'היקף כולל של 660 מיליוני ש"ח'
        self.assertTrue(self.check('הכנסות שנתיות של 2.5 מיליארד ש"ח', source))

    def test_display(self):
        self.assertEqual(quality.display_quantity((D(210000000), "ILS", D(0))), "210 מיליון ₪")
        self.assertEqual(quality.display_quantity((D(3), "%", D(0))), "3%")
        self.assertEqual(quality.display_quantity((D(2500000000), "ILS", D(0))), "2.5 מיליארד ₪")


if __name__ == "__main__":
    unittest.main()
