"""Offline synthetic regressions for the observed publication-number failures."""
import copy
import json
import time
import unittest
from unittest.mock import patch

import main
import numeric_review as nr
import quality

SOURCE = 'https://mayafiles.tase.co.il/numeric-fixture.htm'
QUOTE = 'מסגרת אשראי לחברת אלפא בשנת 2026 בסך 55 מיליון אירו, בהחזקה של 52%.'
FACT = dict(metric='מסגרת אשראי', value='55 מיליון אירו', period='2026',
            scope='חברת אלפא', source=SOURCE, page='HTML', quote=QUOTE)
ASSESSMENT = 'שינוי: עודכנו תנאי המימון; מנגנון: מימון המשך הפעילות; היקף: מסגרת אשראי של 55 מיליון אירו; תנאים: כפוף לתנאי הבנק'
ANSWER = dict(decision='material', duplicate_of='', company='חברה', title='עדכון מימון',
              reported_at='', summary=QUOTE,
              importance='חדש: עודכנו תנאי המימון; ביחס לחברה: מסגרת לפרויקט; השפעה: אפשרות להמשך פיתוח; תנאים: כפוף לתנאי הבנק',
              impact='חיובי', confidence='בינונית', missing='', sector='אנרגיה', facts=[], impacts=[])


class NumericEvidenceTests(unittest.TestCase):
    def test_solaer_failure_class_omits_only_redundant_fx(self):
        summary = 'מסגרת אשראי של 55 מיליון אירו.'
        draft = dict(ANSWER, summary=summary.replace('55 מיליון אירו', '55 מיליון אירו (כ-210 מיליון ש"ח)'))
        snapshot = copy.deepcopy(draft)
        result, changed = nr.strip_optional(draft, [], filing_text=QUOTE)
        self.assertEqual(result['summary'], summary)
        self.assertEqual(result['importance'], draft['importance'])
        self.assertEqual(result['decision'], 'material')
        self.assertIn('המרת מטבע', result['missing'])
        self.assertEqual(changed, ['summary'])
        self.assertEqual(draft, snapshot)
        self.assertEqual(quality.unsupported_quantities(result, [], filing_text=QUOTE), [])

    def test_essential_claims_and_conditions_are_never_stripped(self):
        cases = [
            '56 מיליון אירו (210 מיליון ש"ח)',
            '55 מיליון דולר (210 מיליון ש"ח)',
            '-55 מיליון אירו (210 מיליון ש"ח)',
            '55 מיליון אירו (-210 מיליון ש"ח)',
            '55 מיליון אירו (56 מיליון אירו)',
            '55 מיליון אירו (100%)',
            '55 מיליון אירו (בכפוף לתשלום 210 מיליון ש"ח)',
            '55 מיליון אירו (לעומת 210 מיליון ש"ח)',
            '55 מיליון אירו (בשנת 2027)',
            '55 מיליון אירו (210 MWh)',
            '55 מיליון אירו, תמורה מותנית (210 מיליון ש"ח)',
        ]
        for text in cases:
            with self.subTest(text=text):
                result, changed = nr.strip_optional(dict(ANSWER, summary=text), [], filing_text=QUOTE)
                self.assertEqual(result['summary'], text)
                self.assertEqual(changed, [])

    def test_conversion_used_elsewhere_and_historical_principal_do_not_qualify(self):
        text = '55 מיליון אירו (210 מיליון ש"ח)'
        a = dict(ANSWER, summary=text, importance='ההשקעה היא 210 מיליון ש"ח')
        self.assertEqual(nr.strip_optional(a, [], filing_text=QUOTE)[1], [])
        self.assertEqual(nr.strip_optional(dict(ANSWER, summary=text), [], [FACT])[1], [])

    def test_other_unsupported_numbers_still_block_after_omission(self):
        a = dict(ANSWER, summary='55 מיליון אירו (210 מיליון ש"ח)\nהדיווח כולל הספק של 4.6 MW')
        result, changed = nr.strip_optional(a, [], filing_text=QUOTE)
        self.assertTrue(changed)
        self.assertTrue(quality.unsupported_quantities(result, [], filing_text=QUOTE))

    def test_solaer_comparison_failure_class_keeps_materiality_argument_blocked(self):
        text = 'מסגרת האשראי בסך 55 מיליון אירו (כ-210 מיליון ש"ח) מהווה נתח מהותי בהשוואה להון העצמי שלה (524.3 מיליון ש"ח).'
        result, changed = nr.strip_optional(dict(ANSWER, importance=text), [], filing_text=QUOTE)
        self.assertEqual(changed, [])
        self.assertEqual(result['importance'], text)

    def test_ledger_keeps_source_page_and_distinguishes_units_signs(self):
        pdf = SOURCE.replace('.htm', '.pdf')
        index = {(pdf, '12'): 'כ-55 מיליון אירו; -5 מיליון ש"ח; 100 MW; 200 MWh',
                 ('https://evil.test/a', 'HTML'): '999 מיליון דולר'}
        rows = nr.ledger(index)
        self.assertEqual({r['unit'] for r in rows}, {'EUR', 'ILS', 'MW', 'MWH'})
        self.assertIn('-5000000', [r['value'] for r in rows])
        self.assertTrue(all(r['source'] == pdf and r['page'] == '12' for r in rows))
        self.assertTrue(all(r['period'] == 'יש לאמת בהקשר' for r in rows))
        self.assertLessEqual(sum(len(json.dumps(r, ensure_ascii=False)) for r in rows), 8000)

    def test_targeted_context_searches_beyond_first_pages_without_whole_pdf(self):
        pdf = SOURCE.replace('.htm', '.pdf')
        index = {(pdf, str(i)): f'נתון שגרתי {i} מיליון דולר.' for i in range(1, 100)}
        index[pdf, '100'] = QUOTE
        draft = dict(ANSWER, _numeric_targets=['summary'])
        parts = nr.repair_parts(draft, index, [{'text': 'X' * 100000}], main.FIELDS)
        text = '\n'.join(p['text'] for p in parts)
        self.assertIn('עמוד 100', text)
        self.assertIn(QUOTE, text)
        self.assertNotIn('X' * 1000, text)
        self.assertLess(len(text), 24000)

    def test_source_backed_atomic_patch_preserves_decision_and_non_numeric_prose(self):
        draft = dict(ANSWER, summary=QUOTE.replace('55', '56'), _numeric_targets=['summary'], quant='old ratio')
        candidate = dict(ANSWER, facts=[FACT], economic_assessment=ASSESSMENT)
        result, status = nr.merge_repair(draft, candidate, {(SOURCE, 'HTML'): QUOTE}, filing_text=QUOTE)
        self.assertEqual(status, 'verified_patch')
        self.assertEqual(result['summary'], QUOTE)
        self.assertEqual(result['importance'], draft['importance'])
        self.assertEqual(result['facts'], [FACT])
        self.assertNotIn('quant', result)

    def test_missing_or_mismatched_evidence_fails_closed(self):
        draft = dict(ANSWER, summary=QUOTE.replace('55', '56'), _numeric_targets=['summary'])
        valid = dict(ANSWER, facts=[FACT], economic_assessment=ASSESSMENT)
        cases = [dict(valid, facts=[]), dict(valid, economic_assessment=''),
                 dict(valid, decision='not_material'), dict(valid, summary=QUOTE.replace('אלפא', 'בטא')),
                 dict(valid, summary=QUOTE.replace('2026', '2027')),
                 dict(valid, summary=QUOTE.replace('52%', '51%'))]
        for key, value in [('scope', 'חברת בטא'), ('period', '2025'), ('page', '2'),
                           ('value', '55 מיליון דולר'), ('quote', QUOTE.replace('55', '56'))]:
            cases.append(dict(valid, facts=[dict(FACT, **{key:value})]))
        for candidate in cases:
            with self.subTest(candidate=candidate):
                result, status = nr.merge_repair(draft, candidate, {(SOURCE, 'HTML'): QUOTE}, filing_text=QUOTE)
                self.assertNotEqual(status, 'verified_patch')
                self.assertEqual(result['summary'], draft['summary'])
                self.assertTrue(quality.unsupported_quantities(result, [], filing_text=QUOTE))

    def test_same_year_wrong_quarter_cannot_support_correction(self):
        quote = QUOTE.replace('בשנת 2026', 'ברבעון 3 לשנת 2026')
        other = quote.replace('רבעון 3', 'רבעון 2')
        fact = dict(FACT, period='רבעון 2 לשנת 2026', quote=other)
        draft = dict(ANSWER, summary=quote.replace('55', '56'), _numeric_targets=['summary'])
        candidate = dict(ANSWER, summary=quote, facts=[fact], economic_assessment=ASSESSMENT)
        result, status = nr.merge_repair(draft, candidate, {(SOURCE, 'HTML'): other}, filing_text=other)
        self.assertEqual(status, 'essential_evidence_missing')
        self.assertEqual(result['summary'], draft['summary'])

    def test_unrelated_amount_in_same_quote_does_not_correct_a_different_metric(self):
        quote = QUOTE + ' השקעה צפויה בשנת 2026 של חברת אלפא היא 12 מיליון אירו.'
        wrong = 'השקעה צפויה בשנת 2026 של חברת אלפא היא 56 מיליון אירו.'
        candidate = dict(ANSWER, summary=wrong.replace('56', '55'),
                         facts=[dict(FACT, metric='השקעה צפויה', quote=quote)], economic_assessment=ASSESSMENT)
        draft = dict(ANSWER, summary=wrong, _numeric_targets=['summary'])
        result, status = nr.merge_repair(draft, candidate, {(SOURCE, 'HTML'): quote}, filing_text=quote)
        self.assertEqual(status, 'essential_evidence_missing')
        self.assertEqual(result['summary'], wrong)

    def test_later_field_rejection_rolls_back_earlier_patch(self):
        draft = dict(ANSWER, summary=QUOTE.replace('55', '56'), importance=QUOTE.replace('55', '57'),
                     _numeric_targets=['summary', 'importance'])
        candidate = dict(ANSWER, importance='אין מידע מספיק', facts=[FACT], economic_assessment=ASSESSMENT)
        result, status = nr.merge_repair(draft, candidate, {(SOURCE, 'HTML'): QUOTE}, filing_text=QUOTE)
        self.assertNotEqual(status, 'verified_patch')
        self.assertEqual(result['summary'], draft['summary'])
        self.assertEqual(result['importance'], draft['importance'])


class NumericPipelineTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(':memory:')
        self.addCleanup(self.state.db.close)
        self.state.db.execute("INSERT INTO jobs(id,subject) VALUES ('50','חברה-עדכון מימון')")
        self.state.db.execute("INSERT INTO jobs(id,subject,status) VALUES ('49','ישן','unverified')")
        self.state.db.execute("INSERT INTO timing(id,received) VALUES ('50',?)", (time.time(),))
        self.parts = [{'text':'מקור: '+SOURCE}, {'text':QUOTE + '\n' + 'רקע כללי ללא מספרים. ' * 4000}]
        cache = dict(docs=[SOURCE], parts=self.parts, context={}, compacted=True)
        self.state.db.execute("INSERT INTO document_cache VALUES ('50',?)", (json.dumps(cache),))
        self.state.db.commit()

    def test_optional_fx_passes_one_call_no_send_or_history_replay(self):
        summary = 'מסגרת אשראי של 55 מיליון אירו.'
        response = dict(ANSWER, summary=summary.replace('55 מיליון אירו', '55 מיליון אירו (כ-210 מיליון ש"ח)'))
        with patch.object(main, 'analyze_with_backup', return_value=response) as model:
            result = main.evaluate(self.state, '50', 'unused', 'fixture', 'fixture')[0]
        self.assertEqual(model.call_count, 1)
        self.assertEqual(result['summary'], summary)
        self.assertEqual(result['decision'], 'material')
        self.assertTrue(any('טבלת מספרים' in p.get('text', '') for p in model.call_args.args[1]))
        self.assertIsNone(self.state.get('quality_review:50'))
        self.assertEqual(self.state.db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0], 0)
        self.assertEqual(self.state.db.execute("SELECT status FROM jobs WHERE id='49'").fetchone()[0], 'unverified')

    def test_principal_repair_is_bounded_and_unrelated_model_edits_are_ignored(self):
        wrong = dict(ANSWER, summary=QUOTE.replace('55', '56'))
        fixed = dict(ANSWER, facts=[FACT], economic_assessment=ASSESSMENT, company='חברה זרה',
                     importance='שינוי לא מורשה בנימוק')
        def response(*args):
            if model.call_count == 1:
                return copy.deepcopy(wrong)
            return main.checked_result(copy.deepcopy(fixed), args[1], args[2])
        with patch.object(main, 'analyze_with_backup', side_effect=response) as model:
            with self.assertRaises(main.WorkDeferred):
                main.evaluate(self.state, '50', 'unused', 'fixture', 'fixture')
            result = main.evaluate(self.state, '50', 'unused', 'fixture', 'fixture')[0]
        self.assertEqual(model.call_count, 2)
        self.assertEqual(result['decision'], 'material')
        self.assertEqual(result['summary'], QUOTE)
        self.assertEqual(result['importance'], ANSWER['importance'])
        self.assertEqual(result['company'], 'חברה')
        self.assertLess(len(json.dumps(model.call_args.args[1])), len(json.dumps(self.parts)) / 2)
        self.assertIsNone(self.state.get('numeric_review:50'))
        self.assertEqual(self.state.db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0], 0)

    def test_essential_amount_cannot_be_deleted_to_pass_or_trigger_third_attempt(self):
        wrong = dict(ANSWER, summary=QUOTE.replace('55', '56'))
        erased = dict(ANSWER, summary='עודכנה מסגרת אשראי')
        with patch.object(main, 'analyze_with_backup', side_effect=[wrong, erased]) as model:
            main.process(self.state, 'fixture', 'fixture')
            self.state.db.execute("UPDATE jobs SET due=0 WHERE id='50'")
            self.state.db.commit()
            main.process(self.state, 'fixture', 'fixture')
            main.process(self.state, 'fixture', 'fixture')
        self.assertEqual(model.call_count, 2)
        # The erased draft is not accepted; the material report is still sent,
        # with the unmatched amount named for manual checking.
        self.assertEqual(self.state.db.execute("SELECT status FROM jobs WHERE id='50'").fetchone()[0], 'done')
        text = self.state.db.execute('SELECT text FROM outbox').fetchone()[0]
        self.assertIn('⚠️ מספרים שלא נמצאו במסמך ויש לבדוק ידנית: 56 מיליון €', text)
        self.assertIsNone(self.state.get('numeric_review:50'))


if __name__ == '__main__':
    unittest.main()
