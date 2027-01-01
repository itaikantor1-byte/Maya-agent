"""Offline counterexamples from observed failure classes; never replay a report."""
import unittest
import cards
import extract
import quality
from test_cards import FOOD, DETAILS, FX, impact


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.card = cards.build(FOOD, DETAILS)
        self.source = ('חברה המוחזקת בשיעור של 50% בידי חברת הבת בבעלותה המלאה של החברה '
                       'התקשרה למכירת מלוא מניות חברת הפרויקט בתמורה לכ-63 מיליון אירו. '
                       'התזרים החופשי הצפוי מהמכירה עומד על כ-32.5 מיליון אירו לאחר פירעון הלוואות לשותפים.')

    def quantify(self, **changes):
        row = impact(metric='deal_value', amount='63', amount_high='', currency='EUR', **changes)
        return cards.quantify(self.card, [row], self.source, [], FX)

    def test_blank_share_never_means_whole_partially_owned_project(self):
        self.assertEqual(self.quantify(), [])
        self.assertEqual(self.quantify(scope='unknown'), [])
        self.assertEqual(self.quantify(scope='company', scope_quote=self.source), [])

    def test_verified_project_share_halves_the_comparison(self):
        items = self.quantify(scope='project', share='50', scope_quote=self.source)
        self.assertEqual(len(items), 1)
        self.assertAlmostEqual(items[0]['pct'], round(31.5e6 * FX['EUR'] / self.card['market_cap'] * 100, 2))
        self.assertIn('חלק החברה 50%', items[0]['notes'])

    def test_forged_or_unrelated_share_evidence_is_rejected(self):
        for share, quote in [('40', self.source), ('50', self.source.replace('50%', '40%')),
                             ('50', 'תמורה של 63 מיליון אירו')]:
            self.assertEqual(self.quantify(scope='project', share=share, scope_quote=quote), [])
        self.source = 'פרויקט משותף, שיעור רווח 50%, תמורה 63 מיליון אירו.'
        self.assertEqual(self.quantify(scope='project', share='50', scope_quote=self.source), [])

    def test_company_proceeds_are_not_scaled_twice(self):
        self.source = 'החברה מחזיקה 50% בפרויקט. חלק החברה בתמורה הוא 63 מיליון אירו.'
        items = self.quantify(scope='company', scope_quote='חלק החברה בתמורה הוא 63 מיליון אירו.')
        self.assertEqual(len(items), 1)
        self.assertAlmostEqual(items[0]['pct'], round(63e6 * FX['EUR'] / self.card['market_cap'] * 100, 2))
        self.assertEqual(self.quantify(scope='company', share='50', scope_quote=self.source), [])

    def test_declared_cash_attribution_uncertainty_suppresses_only_ratios(self):
        row = impact(metric='cash_flow', amount='32.5', amount_high='', currency='EUR', scope='project',
                     share='50', scope_quote=self.source)
        result = cards.quantify(self.card, [row], self.source, [], FX,
                                missing='חלוקת התזרים בין החברה לשותף אינה ברורה')
        self.assertEqual(result, [])
        self.assertEqual(quality.issues({'decision':'not_material', 'summary':self.source}, [], filing_text=self.source), [])


class BoundTests(unittest.TestCase):
    source = 'הוגשה תובענה ייצוגית. הנזק הנטען לשתי הנתבעות נאמד בלמעלה מ-2.5 מיליון ש"ח. לא ניתן להעריך את סיכוייה.'

    def check(self, text, source=None):
        return quality.issues({'decision':'not_material', 'importance':text}, [], filing_text=source or self.source)

    def test_floor_is_not_a_small_maximum_exposure(self):
        for text in ('הנזק הנטען הוא למעלה מ-2.5 מיליון ש"ח בלבד, סכום זניח לחלוטין.',
                     'החשיפה המרבית היא 2.5 מיליון ש"ח.', 'תקרת החשיפה היא 2.5 מיליון ש"ח.'):
            self.assertIn('lower_bound_as_exposure_cap', self.check(text))

    def test_unknown_exposure_is_not_automatically_material_or_rejected(self):
        for text in ('הנזק הנטען מעל 2.5 מיליון ש"ח; החשיפה הסופית אינה ניתנת לאמידה.',
                     'אין לקבוע ש-2.5 מיליון ש"ח הוא סכום זניח.',
                     'דווח גבול תחתון בלבד; לא נמסר אומדן חשיפה כולל.'):
            self.assertNotIn('lower_bound_as_exposure_cap', self.check(text))
        source = self.source.replace('בלמעלה מ-', 'בסך ')
        self.assertNotIn('lower_bound_as_exposure_cap', self.check('הנזק הוא 2.5 מיליון ש"ח בלבד.', source))

    def test_review_explains_the_specific_bound_problem(self):
        feedback = quality.review_feedback(['lower_bound_as_exposure_cap'])
        self.assertIn('גבול תחתון', feedback)
        self.assertIn('בלי לקבוע מהותיות אוטומטית', feedback)


class EncodedUnitTests(unittest.TestCase):
    raw = 'סך שלðמיליו660   .י ש״חðמיליו '
    layout = '.ח״ש יðוילימ 660 לש ךסב'

    def test_complete_garbled_million_unit_with_layout(self):
        fixed = extract.restore_encoded_millions(self.raw, self.layout)
        self.assertEqual(quality.unsupported_quantities({'summary':'660 מיליון ש"ח'}, [], filing_text=fixed), [])
        self.assertTrue(quality.unsupported_quantities({'summary':'560 מיליון ש"ח'}, [], filing_text=fixed))
        self.assertIn('שלðמיליו', fixed)  # Do not rewrite unrelated source prose.

    def test_no_guess_without_unique_matching_number_currency_and_unit(self):
        for layout in ('', self.layout.replace('660', '560'), self.layout + ' 660',
                       self.layout.replace('ח״ש', 'וריא'), self.layout.replace('יðוילימ', 'יפלא'),
                       self.layout.replace(' 660', '\n660'), self.layout.replace('660', '-660')):
            self.assertEqual(extract.restore_encoded_millions(self.raw, layout), self.raw)

    def test_negative_values_stay_negative(self):
        raw, layout = self.raw.replace('660', '-660'), self.layout.replace('660', '-660')
        fixed = extract.restore_encoded_millions(raw, layout)
        self.assertFalse(quality.unsupported_quantities({'summary':'-660 מיליון ש"ח'}, [], filing_text=fixed))
        self.assertTrue(quality.unsupported_quantities({'summary':'660 מיליון ש"ח'}, [], filing_text=fixed))


if __name__ == '__main__':
    unittest.main()
