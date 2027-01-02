"""Fixed offline regressions. All financial fixtures are synthetic unless labelled.

Observed failure classes: Qualitau 1791547 (strategic context/netting), Nayax
1791534 (unsupported percent), Hagag 1791489 (partial source). These tests do
not replay those reports or measure the model's population accuracy.
"""
import json
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

import cards
import main
import quality

SOURCE = "https://mayafiles.tase.co.il/quality-fixture.htm"
QUOTE = 'צבר הזמנות מאוחד ליום 30.9.2026 הוא 900 מיליון ש"ח.'
FACT = dict(metric="צבר הזמנות", value='900 מיליון ש"ח', period="30.9.2026",
            scope="מאוחד", source=SOURCE, page="HTML", quote=QUOTE)
EXPLANATION = "חדש: התקבלה הזמנה; ביחס לחברה: נתון בסיס חסר; השפעה: הרחבת הפעילות בעתיד; תנאים: כפוף למועד אספקה"
ANSWER = dict(decision="material", duplicate_of="", company="חברה", title="כותרת", reported_at="",
              summary="התקבלה הזמנה חדשה", importance=EXPLANATION, impact="חיובי", confidence="בינונית",
              missing="", sector="תעשייה", facts=[], impacts=[])


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.index = {(SOURCE, "HTML"): QUOTE}

    def test_exact_fact_and_zero_are_distinct_from_missing(self):
        self.assertEqual(quality.verify_facts([FACT], self.index), [FACT])
        zero = {**FACT, "value": '0 מיליון ש"ח', "quote": QUOTE.replace("900", "0")}
        self.assertEqual(quality.verify_facts([zero], {(SOURCE, "HTML"): zero["quote"]}), [zero])
        self.assertEqual(quality.verify_facts([{**FACT, "value": ""}], self.index), [])

    def test_wrong_period_scope_currency_page_and_quote_rejected(self):
        for key, value in (("period", "30.9.2025"), ("scope", "פרויקט אלפא"),
                           ("value", "900 מיליון דולר"), ("page", "7"),
                           ("quote", QUOTE.replace("900", "901")), ("value", '899 מיליון ש"ח')):
            with self.subTest(key=key, value=value):
                self.assertEqual(quality.verify_facts([{**FACT, key:value}], self.index), [])

    def test_source_index_keeps_pdf_page_and_excludes_untrusted_hosts(self):
        pdf = SOURCE.replace(".htm", ".pdf")
        parts = [{"text":"מקור: "+pdf}, {"text":"עמוד 12\n"+QUOTE},
                 {"text":"מקור: https://evil.test/a.htm"}, {"text":QUOTE}]
        self.assertEqual(list(quality.pages(parts)), [(pdf,"12")])
        for url in (SOURCE+"?secret=1", SOURCE.replace("https:","http:"), "https://mayafiles.tase.co.il:bad/a.pdf"):
            self.assertFalse(quality.official(url))

    def test_quantity_scale_sign_and_power_are_not_interchangeable(self):
        q = quality.quantities
        self.assertTrue(quality.contains_quantity(q("900 מיליון דולר")[0], q("900,000,000 USD"), exact=True))
        self.assertFalse(quality.contains_quantity(q("900 מיליון דולר")[0], q('900 מיליון ש"ח')))
        self.assertFalse(quality.contains_quantity(q("-900 מיליון דולר")[0], q("900 מיליון דולר")))
        self.assertFalse(quality.contains_quantity(q("900 MW")[0], q("900 MWh")))
        self.assertTrue(quality.contains_quantity(q("1 GW")[0], q("1000 MW"), exact=True))

    def test_nayax_failure_class_rejects_unsupported_percent(self):
        a = dict(ANSWER, summary='סכום 900 מיליון ש"ח מהווה 4.6% מהחברה')
        self.assertIn("unsupported_quantity", quality.issues(a, [FACT]))
        self.assertNotIn("unsupported_quantity", quality.issues(dict(ANSWER, summary='סכום 900 מיליון ש"ח'), [FACT]))

    def test_hebrew_approximation_joiner_is_not_a_negative_sign(self):
        # Nofar 1791977 failure class; numeric fragments only, no job/model replay.
        for prefix in ('כ-', 'כ־', 'לכ-', 'בכ-', 'מכ-', 'וכ-', 'ובכ-', 'ולכ-', 'ומכ-', 'כ\u200f-'):
            for value in ('57 מיליון אירו', '18.86%', '753 מיליון אירו'):
                with self.subTest(prefix=prefix, value=value):
                    self.assertEqual(quality.quantities(prefix + value), quality.quantities(value))

    def test_approximation_normalization_preserves_actual_negative_numbers(self):
        for text in ('-57 מיליון אירו', '−57 מיליון אירו', 'כ−57 מיליון אירו',
                     'כ-−57 מיליון אירו', 'כ -57 מיליון אירו', 'בערך -57 מיליון אירו'):
            with self.subTest(text=text):
                self.assertEqual(quality.quantities(text), quality.quantities('-57 מיליון אירו'))
                self.assertFalse(quality.contains_quantity(
                    quality.quantities(text)[0], quality.quantities('57 מיליון אירו')))

    def test_hebrew_preposition_and_conjunction_joiners(self):
        # Numeric fragments observed in 1792141/1792266; no historical job replay.
        pairs = [('מ-2,742 מניות ל-2,740 מניות', '2,742 מניות; 2,740 מניות'),
                 ('46,754 מניות ו-14,037 מניות', '46,754 מניות; 14,037 מניות'),
                 ('ב-100%', '100%')]
        for source, expected in pairs:
            with self.subTest(source=source):
                self.assertEqual(quality.quantities(source), quality.quantities(expected))
        for prefix in ('ו-', 'ב-', 'ל-', 'מ-', 'וב-', 'ול-', 'ומ-'):
            for joiner in ('-', '־'):
                self.assertEqual(quality.quantities(prefix.replace('-', joiner) + '14,037 מניות'),
                                 quality.quantities('14,037 מניות'))
        for text in ('ב−100%', 'ב -100%', 'ב-−100%', 'ו--100%', 'שינוי-100%'):
            self.assertEqual(quality.quantities(text), quality.quantities('-100%'))

    def test_joiner_fix_does_not_bypass_source_value_unit_or_sign(self):
        source = '14,037 מניות; 100%; 37.5 מיליון ש"ח'
        answer = dict(ANSWER, summary='ו-14,037 מניות וב-100%; תמורה של 37.5 מיליון ש"ח')
        self.assertEqual(quality.issues(answer, [], filing_text=source), [])
        for wrong in ('ו-14,038 מניות', 'ו-14,037 דירות', '-14,037 מניות',
                      'ב-99%', '37.5 מיליון דולר', '37.5 מיליארד ש"ח'):
            self.assertIn('unsupported_quantity', quality.issues(
                dict(ANSWER, summary=wrong), [], filing_text=source))

    def test_relative_clause_joiner_in_hagag_source(self):
        source = 'הד מאסטר בע"מ, ש-50% מהונה מוחזקים על ידי החברה הבת'
        self.assertEqual(quality.quantities(source), quality.quantities('50%'))
        self.assertEqual(quality.unsupported_quantities({'summary':'החזקה של 50%'}, [], filing_text=source), [])
        for value in ('-50%', '49%', '50 מיליון ש"ח'):
            self.assertTrue(quality.unsupported_quantities({'summary':value}, [], filing_text=source))
        for value in ('ש -50%', 'ש-−50%', 'שינוי-50%'):
            self.assertEqual(quality.quantities(value), quality.quantities('-50%'))

    def test_rtl_prefix_percent_has_exact_unit_and_sign(self):
        for source, expected in [('%23.99', '23.99%'), ('% 0', '0%'),
                                 ('%\u200f 100', '100%'), ('%-2.5', '-2.5%'),
                                 ('-%2.5', '-2.5%')]:
            self.assertEqual(quality.quantities(source), quality.quantities(expected))
        source = 'החזקה %23.99; הון %0; זכויות %100'
        self.assertEqual(quality.issues(dict(ANSWER, summary='החזקה 23.99%; הון 0%; זכויות 100%'),
                                        [], filing_text=source), [])
        for wrong in ('24.99%', '-23.99%', '23.99 דולר'):
            self.assertIn('unsupported_quantity', quality.issues(
                dict(ANSWER, summary=wrong), [], filing_text=source))
        self.assertEqual(quality.quantities('%12 USD'), [])
        self.assertEqual(quality.quantities('10% 20 מיליון ש"ח'),
                         quality.quantities('10%; 20 מיליון ש"ח'))

    def test_fact_input_diagnostics_distinguish_absent_invalid_and_filtered(self):
        for raw, present, field in [([], False, 'missing'), ([], True, 'array'), ('[]', True, 'invalid_type')]:
            accepted, stats = quality.clean_fact_candidates(raw, {SOURCE}, present=present)
            self.assertEqual(accepted, [])
            self.assertEqual(stats['field'], field)
        raw = [FACT, dict(FACT, quote=''), dict(FACT, source='https://untrusted.test/secret'),
               dict(FACT, value=900), 'private arbitrary prose']
        accepted, stats = quality.clean_fact_candidates(raw, {SOURCE})
        self.assertEqual(accepted, [FACT])
        self.assertEqual(stats, dict(field='array', raw=5, candidates=1, invalid_shape=3,
                                     unknown_source=1, over_limit=0))
        self.assertNotIn('secret', json.dumps(stats))
        self.assertNotIn('private', json.dumps(stats))

    def test_fact_verification_diagnostics_keep_strict_evidence_requirements(self):
        variants = [dict(FACT, page='7'), dict(FACT, quote=QUOTE.replace('900','901')),
                    dict(FACT, metric='הכנסות'), dict(FACT, value='900 מיליון דולר'),
                    dict(FACT, period='2025'), dict(FACT, scope='פרויקט אלפא')]
        stats = {}
        self.assertEqual(quality.verify_facts(variants + [FACT], self.index, stats), [FACT])
        self.assertEqual(stats, dict(source_page_missing=1, quote_mismatch=1, metric_mismatch=1,
                                     value_or_unit_mismatch=1, period_mismatch=1, scope_mismatch=1, accepted=1))

    def test_checked_result_retains_raw_counts_but_cannot_accept_model_counters(self):
        raw = dict(ANSWER, facts=[dict(FACT), dict(FACT, quote='')],
                   _fact_diagnostics={'raw':999, 'arbitrary':'must not be logged'})
        result = main.checked_result(raw, [{'text':'מקור: '+SOURCE}, {'text':QUOTE}], {})
        self.assertEqual(result['facts'], [FACT])
        self.assertEqual(result['_fact_diagnostics']['raw'], 2)
        self.assertEqual(result['_fact_diagnostics']['invalid_shape'], 1)
        self.assertNotIn('arbitrary', result['_fact_diagnostics'])

    def test_approximate_output_requires_matching_value_currency_and_scale(self):
        source = '57 מיליון אירו; 18.86%; 753 מיליון אירו'
        self.assertNotIn('unsupported_quantity', quality.issues(
            dict(ANSWER, summary='רווח של כ-57 מיליון אירו; החזקה של כ-18.86%; שווי כ-753 מיליון אירו'),
            [], filing_text=source))
        for wrong in ('כ-58 מיליון אירו', 'כ-57 מיליון דולר', 'כ-57 מיליארד אירו', '-57 מיליון אירו'):
            with self.subTest(wrong=wrong):
                self.assertIn('unsupported_quantity', quality.issues(
                    dict(ANSWER, summary=wrong), [], filing_text=source))

    def test_approximate_source_fact_keeps_exact_quote_requirement(self):
        quote = 'רווח הון מאוחד בשנת 2026 צפוי להיות כ-57 מיליון אירו.'
        fact = dict(FACT, metric='רווח הון', value='57 מיליון אירו', period='2026',
                    scope='מאוחד', quote=quote)
        index = {(SOURCE, 'HTML'): quote}
        self.assertEqual(quality.verify_facts([fact], index), [fact])
        self.assertEqual(quality.verify_facts([dict(fact, quote=quote.replace('כ-57', '57'))], index), [])
        self.assertEqual(quality.verify_facts([dict(fact, value='-57 מיליון אירו')], index), [])

    def test_reported_english_prefix_amounts_support_hebrew_output(self):
        # Public source: SEC 1901279/000117891326005899/exhibit_99-1.htm,
        # 28 Dec 2026. Numeric parser fixture only; no past-job/model replay.
        source = 'NIS 300 million; NIS 295 million (approximately $88.7 million).'
        result = dict(ANSWER, summary='גיוס 300 מיליון ש"ח, נטו 295 מיליון ש"ח (88.7 מיליון דולר)')
        self.assertNotIn('unsupported_quantity', quality.issues(result, [], filing_text=source))
        for wrong in ('295 מיליון דולר', '88.7 מיליארד דולר', '-88.7 מיליון דולר', '88.7%'):
            with self.subTest(wrong=wrong):
                self.assertIn('unsupported_quantity', quality.issues(
                    dict(ANSWER, summary=wrong), [], filing_text=source))

    def test_prefix_aliases_signs_and_scales_match_exact_suffix_values(self):
        for source, output in [('US$1,250.50', '1250.50 דולר'), ('usd 1.5 billion', '1500 מיליון דולר'),
                               ('NIS 295 million', '295 מיליון ש"ח'), ('295 million NIS', '295 מיליון ש"ח'),
                               ('€12.5 thousand', '12500 אירו'), ('GBP 2 million', '2000000 GBP'),
                               ('-$12.50', '-12.50 דולר'), ('USD -12.50', '-12.50 דולר')]:
            with self.subTest(source=source):
                self.assertTrue(quality.contains_quantity(
                    quality.quantities(output)[0], quality.quantities(source), exact=True))

    def test_prefix_does_not_infer_bare_table_units_or_foreign_dollar_symbols(self):
        for source in ('CAD$12.50', 'HK$12.50', 'AUD 12.50', 'Amounts in USD: 12.50',
                       '$12m', '$12.50%'):
            with self.subTest(source=source):
                self.assertEqual(quality.quantities(source), [])

    def test_prefix_suffix_conflicts_are_not_currency_evidence(self):
        self.assertEqual(quality.quantities('$12 EUR'), [])
        self.assertEqual(quality.quantities('NIS 12 USD'), [])
        self.assertEqual(len(quality.quantities('USD 12 dollars')), 1)
        self.assertEqual(len(quality.quantities('USD 12 USD')), 1)

    def test_prefix_output_still_requires_matching_numeric_evidence(self):
        for output in ('$13 million', 'NIS 12 million'):
            self.assertIn('unsupported_quantity', quality.issues(
                dict(ANSWER, summary=output), [], filing_text='$12 million'))
        quote = 'Backlog consolidated 2026: USD 12 million.'
        fact = dict(FACT, metric='Backlog', value='12 מיליון דולר', period='2026',
                    scope='consolidated', quote=quote)
        self.assertEqual(quality.verify_facts([fact], {(SOURCE, 'HTML'): quote}), [fact])
        self.assertEqual(quality.verify_facts([dict(fact, quote=quote.replace('12', '13'))],
                                            {(SOURCE, 'HTML'): quote}), [])

    def test_retry_identifies_only_unmatched_values_without_changing_gate(self):
        a = dict(ANSWER, summary='סכום 900 מיליון ש"ח מהווה 4.6% מהחברה. שוב 4.6%.')
        unmatched = quality.unsupported_quantities(a, [FACT])
        self.assertEqual([(str(v), u) for v, u, _ in unmatched], [('4.6', '%')])
        feedback = quality.review_feedback(quality.issues(a, [FACT]), unmatched)
        self.assertIn('4.6', feedback)
        self.assertNotIn('900', feedback)
        self.assertNotIn('מהחברה', feedback)
        self.assertIn('unsupported_quantity', feedback)

    def test_spaced_hebrew_joiners_without_layout_remain_signed(self):
        for source in ('כ -80 מיליון ש"ח', '-80 מיליון ש"ח', 'כ - -80 מיליון ש"ח', 'כ −80 מיליון ש"ח', 'הפסד -80 מיליון ש"ח'):
            self.assertTrue(quality.unsupported_quantities({'summary':'80 מיליון ש"ח'}, [], filing_text=source))

    def test_prefix_currency_sentence_comma_is_not_part_of_scale(self):
        source = 'Total AUM: NIS 486.4 billion, an increase of 18.9%.'
        self.assertEqual(quality.unsupported_quantities({'summary':'486.4 מיליארד ש"ח'}, [], filing_text=source), [])
        for wrong in ('486.8 מיליארד ש"ח', '486.4 מיליון ש"ח', '486.4 מיליארד דולר'):
            self.assertTrue(quality.unsupported_quantities({'summary':wrong}, [], filing_text=source))
        for source in ('NIS 486.4 billion2', 'NIS 486.4 billion,2', 'NIS 486.4 billion.2'):
            self.assertTrue(quality.unsupported_quantities({'summary':'486.4 מיליארד ש"ח'}, [], filing_text=source))

    def test_enlight_currency_prefixed_range_uses_scale_on_both_endpoints(self):
        # Exact numeric notation from 1792765, page 2; no job/model replay.
        for source, expected in [('€72-76 million', '72 מיליון אירו; 76 מיליון אירו'),
                                 ('€585-625 million', '585 מיליון אירו; 625 מיליון אירו'),
                                 ('USD 1.2–1.4 billion', '1200 מיליון דולר; 1400 מיליון דולר')]:
            available = quality.quantities(source)
            for value in quality.quantities(expected):
                self.assertTrue(quality.contains_quantity(value, available, exact=True))
        self.assertEqual(quality.unsupported_quantities(
            {'summary':'EBITDA של 72–76 מיליון אירו'}, [], filing_text='€72-76 million'), [])

    def test_range_does_not_accept_wrong_unit_sign_scale_or_interior_estimate(self):
        for output in ('76 מיליון דולר', '-76 מיליון אירו', '76 אירו', '74 מיליון אירו', '77 מיליון אירו'):
            self.assertTrue(quality.unsupported_quantities({'summary':output}, [], filing_text='€72-76 million'))
        for source in ('-€72-76 million', '€76-72 million', '€72-76 million USD', '-76 million EUR'):
            self.assertTrue(quality.unsupported_quantities({'summary':'76 מיליון אירו'}, [], filing_text=source))
        self.assertTrue(quality.contains_quantity(quality.quantities('-76 מיליון אירו')[0],
                                                 quality.quantities('-€76 million'), exact=True))

    def test_base_prompt_does_not_request_arithmetic_the_gate_rejects(self):
        for forbidden in ('חשב 100 ×', 'מותר לחשב מכפלה', 'ציין איזו הגדרה חישבת',
                          'אפשר לציין צמצום בהיקף ההפסד', 'נסיון חישוב',
                          'חשב אחוזים רק ממכנים מאומתים'):
            self.assertNotIn(forbidden, main.SYSTEM)
        self.assertIn('הקוד מאמת ומחשב השוואות', main.SYSTEM)
        self.assertIn('אין לקבוע not_material רק משום שחסר מכנה', main.SYSTEM)

    def test_bond_completion_requires_stage_and_cash_timing_comparison(self):
        # Regression for observed draft 1791931: equal issue size alone was
        # treated as a duplicate of a conditional offer. No model/live-job replay.
        self.assertIn('היקף וריבית שלא השתנו אינם לבדם ראיה לכפילות', main.SYSTEM)
        self.assertIn('מועד סליקה עתידי אינו ראיה לקבלת מזומן', main.SYSTEM)
        self.assertIn('אל תקבע שכל השלמה מהותית אוטומטית', main.SYSTEM)
        self.assertIn('האיסור על התראות תוצאות גיוס הון מניות אינו חל על אג״ח', main.SYSTEM)

    def test_current_amount_does_not_require_an_invented_financial_period(self):
        source = 'התקבלה הזמנה בסכום 1.36 מיליון דולר עבור מערכת חדשה.'
        a = dict(ANSWER, summary='התקבלה הזמנה בסכום 1.36 מיליון דולר')
        self.assertNotIn('unsupported_quantity', quality.issues(a, [], filing_text=source))
        self.assertIn('unsupported_quantity', quality.issues(
            dict(a, summary='הזמנה בסכום 13.6 מיליון דולר'), [], filing_text=source))
        self.assertEqual(quality.verify_facts([
            dict(FACT, value='1.36 מיליון דולר', quote=source)], {(SOURCE,'HTML'):source}), [])

    def test_qualitau_failure_class_requires_strategic_assessment(self):
        # Public filing topic only; no provider call or past-job reprocessing.
        source = "הסכם פיתוח משותף למערכת פוטוניקס חדשה. סכום מקביל יושקע מחדש לאורך ארבע שנים."
        a = dict(ANSWER, decision="not_material", importance="הזמנה קטנה יחסית לפעילות")
        self.assertIn("strategic_context_missing", quality.issues(a, [], filing_text=source))
        a["economic_assessment"] = "שינוי: הרחבת פיתוח; מנגנון: אפשרות מסחור טכנולוגיה; היקף: הזמנה ראשונית; תנאים: אין בלעדיות או התחייבות להזמנות נוספות"
        self.assertNotIn("strategic_context_missing", quality.issues(a, [], filing_text=source))
        a["importance"] = "ההשפעה התזרימית והרווחית נטו מנוטרלת ברובה"
        self.assertIn("unsupported_cash_profit_netting", quality.issues(a, [], filing_text=source))

    def test_hagag_failure_class_partial_source_is_not_negative_evidence(self):
        self.assertIn("partial_source_before_rejection", quality.issues(dict(ANSWER, decision="not_material"), [], partial=True))
        self.assertNotIn("partial_source_before_rejection", quality.issues(ANSWER, [], partial=True))

    def test_material_needs_company_specific_explanation(self):
        self.assertEqual(quality.issues(ANSWER, []), [])
        self.assertIn("company_explanation_incomplete", quality.issues(dict(ANSWER, importance="עסקה משמעותית"), []))

    def test_seed_old_facts_requires_reread_and_never_fabricates(self):
        old = {k:v for k,v in FACT.items() if k != "quote"}
        self.assertEqual(quality.seed_facts([old], {}), [])
        self.assertEqual(len(quality.seed_facts([old], self.index)), 1)
        self.assertEqual(quality.seed_facts([], {(SOURCE,"HTML"):'צבר הזמנות 900 מיליון ש"ח'}), [])

    def test_project_backlog_cannot_be_a_company_denominator(self):
        for scope in ("פרויקט אלפא", "חברת בת", "מגזר תעשייה", "לא ידוע", "פרויקט של הקבוצה"):
            self.assertNotIn("backlog",cards.fact_bases([{**FACT,"scope":scope}],{"ILS":1}))
            state = main.State(':memory:')
            try:
                self.assertEqual(cards.save_kpis(state.db, '1', '1', 'דוח רבעון 3 לשנת 2026',
                    [{**FACT,'scope':scope}], QUOTE), [])
            finally:
                state.db.close()
        self.assertIn("backlog",cards.fact_bases([FACT],{"ILS":1}))


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(":memory:")
        self.addCleanup(self.state.db.close)

    def test_migration_is_additive_idempotent_and_does_not_requeue(self):
        db = self.state.db
        db.execute("INSERT INTO jobs(id,status) VALUES ('1','done')")
        quality.init(db); quality.init(db)
        self.assertEqual(db.execute("SELECT id,status FROM jobs").fetchall(), [("1","done")])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)

    def test_history_is_company_and_report_scoped(self):
        db = self.state.db
        for issuer,rid in (("1","10"),("2","11"),("1","20")):
            quality.remember(db, issuer, rid, [{**FACT,"value":rid+' מיליון ש"ח'}])
        self.assertEqual([f["value"] for f in quality.history_facts(db,"1","15")], ['10 מיליון ש"ח'])
        self.assertIn("חסר נתון מאומת",quality.context(db,"3"))

    def test_event_stages_require_named_achieved_source_evidence(self):
        quote = "החברה השלימה את רכישת פרויקט אלפא"
        e = dict(name="פרויקט אלפא", stage="completed", previous_report="",source=SOURCE,page="HTML",quote=quote)
        self.assertEqual(quality.verify_event(e,{(SOURCE,"HTML"):quote}),e)
        for bad in ("טרם הושלמה רכישת פרויקט אלפא", "רכישת פרויקט אלפא צפויה להיות מושלמת", "בכפוף לאישור תושלם רכישת פרויקט אלפא"):
            self.assertIsNone(quality.verify_event({**e,"quote":bad},{(SOURCE,"HTML"):bad}))
        self.assertIsNone(quality.verify_event({**e,"name":"הפרויקט"},{(SOURCE,"HTML"):quote}))
        db = self.state.db
        quality.remember_event(db,"1","10","2026-01-01",e)
        quality.remember_event(db,"2","11","2026-01-02",{**e,"previous_report":"10"})
        payload=db.execute("SELECT payload FROM company_event_stages WHERE issuer='2'").fetchone()[0]
        self.assertEqual(json.loads(payload)["previous_report"],"")
        self.assertNotIn("דיווח 11", quality.event_context(db,"1","12"))
        self.assertIn("אין בכך אישור מסירה",quality.event_context(db,"1","12"))

    def test_idle_enrichment_does_not_analyze_or_change_completed_jobs(self):
        db = self.state.db
        db.execute("INSERT INTO jobs(id,status,subject) VALUES ('10','done','חברה-דוח רבעון 3 לשנת 2026')")
        db.execute("INSERT INTO company_reports VALUES ('10','1',?,'not_material','תקציר')",(json.dumps([FACT]),))
        with patch.object(main,"analyze_with_backup",side_effect=AssertionError("no AI")), patch.object(main,"queue_alert",side_effect=AssertionError("no delivery")):
            reader=Mock(return_value={(SOURCE,"HTML"):QUOTE})
            cards.enrich_one(self.state,reader)
            cards.enrich_one(self.state,reader)
        self.assertEqual(reader.call_count,1)
        self.assertEqual(quality.status(db)["verified_facts"],1)
        self.assertEqual(db.execute("SELECT status FROM jobs").fetchone()[0],"done")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],0)

    def test_new_input_precedes_enrichment_and_failures_back_off(self):
        db=self.state.db
        db.execute("INSERT INTO jobs(id,status,subject) VALUES ('10','done','חברה-דוח רבעון 3 לשנת 2026')")
        db.execute("INSERT INTO company_reports VALUES ('10','1','[]','not_material','תקציר')")
        db.execute("INSERT INTO jobs(id,status) VALUES ('11','pending')")
        reader=Mock(side_effect=ValueError("fixture"))
        cards.enrich_one(self.state,reader); reader.assert_not_called()
        db.execute("UPDATE jobs SET status='done' WHERE id='11'")
        cards.enrich_one(self.state,reader); cards.enrich_one(self.state,reader)
        self.assertEqual(reader.call_count,1)
        self.assertEqual(quality.status(db)["enriched_reports"],0)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.state=main.State(":memory:")
        self.addCleanup(self.state.db.close)
        self.state.db.execute("INSERT INTO jobs(id,subject) VALUES ('50','חברה-אירועים ועסקאות')")
        self.state.db.execute("INSERT INTO timing(id,received) VALUES ('50',?)",(time.time(),))
        cached=dict(docs=[SOURCE],parts=[{"text":"מקור: "+SOURCE},{"text":QUOTE}],context={},compacted=True)
        self.state.db.execute("INSERT INTO document_cache VALUES ('50',?)",(json.dumps(cached),))
        self.state.db.commit()

    def test_clean_output_needs_one_call_and_no_delivery_from_evaluate(self):
        with patch.object(main,"analyze_with_backup",return_value=dict(ANSWER)) as model:
            a,_,_=main.evaluate(self.state,"50","unused","fixture","fixture")
        self.assertEqual(model.call_count,1)
        self.assertEqual(a["decision"],"material")
        self.assertEqual(quality.status(self.state.db)["checks"],1)
        self.assertEqual(self.state.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],0)

    def test_new_joiner_report_reaches_queue_once_without_network_or_historical_replay(self):
        source = 'הון: %100; תמורה של 37.5 מיליון ש"ח; הקצאה של 14,037 מניות.'
        parts = [{'text':'מקור: '+SOURCE}, {'text':source}]
        cache = dict(docs=[SOURCE], parts=parts, context={}, compacted=True)
        self.state.db.execute("UPDATE document_cache SET payload=? WHERE id='50'", (json.dumps(cache),))
        self.state.db.execute("INSERT INTO jobs(id,subject,status) VALUES ('49','ישן','unverified')")
        self.state.db.commit()
        draft = dict(ANSWER, summary='החברה מחזיקה ב-100%; תמורה של 37.5 מיליון ש"ח ו-14,037 מניות')
        def response(*args):
            return main.checked_result(dict(draft), parts, {})
        with patch.object(main, 'analyze_with_backup', side_effect=response) as model:
            main.process(self.state, 'fixture', 'fixture')
            main.process(self.state, 'fixture', 'fixture')
        self.assertEqual(model.call_count, 1)
        self.assertEqual(self.state.db.execute("SELECT status FROM jobs WHERE id='50'").fetchone()[0], 'done')
        self.assertEqual(self.state.db.execute("SELECT status FROM jobs WHERE id='49'").fetchone()[0], 'unverified')
        self.assertEqual(self.state.db.execute("SELECT COUNT(*) FROM outbox WHERE id='50'").fetchone()[0], 1)
        self.assertIsNone(self.state.get('quality_review:50'))
        saved = self.state.db.execute("SELECT analysis FROM jobs WHERE id='50'").fetchone()[0]
        self.assertNotIn('_fact_diagnostics', saved)

    def test_failed_check_gets_one_review_then_material_alert_with_warning(self):
        bad=dict(ANSWER,summary="הזמנה של 700 מיליון דולר")
        with patch.object(main,"analyze_with_backup",side_effect=lambda *a:dict(bad)) as model:
            main.process(self.state,"fixture","fixture")
            self.state.db.execute("UPDATE jobs SET due=0 WHERE id='50'")
            self.state.db.commit()
            main.process(self.state,"fixture","fixture")
            main.process(self.state,"fixture","fixture")
        self.assertEqual(model.call_count,2)
        self.assertEqual(self.state.db.execute("SELECT status FROM jobs").fetchone()[0],"done")
        text=self.state.db.execute("SELECT text FROM outbox").fetchone()[0]
        self.assertIn("⚠️ מספרים שלא נמצאו במסמך ויש לבדוק ידנית: 700 מיליון $",text)

    def test_corrected_response_passes_after_one_review(self):
        corrected = dict(ANSWER, summary=QUOTE, facts=[FACT], economic_assessment=
            'שינוי: עדכון בצבר ההזמנות; מנגנון: אספקה עתידית ללקוחות; היקף: צבר של 900 מיליון ש"ח; תנאים: כפוף לביצוע ההזמנות')
        wrong = dict(ANSWER, summary=QUOTE.replace('900', '700'))
        with patch.object(main,"analyze_with_backup",side_effect=[wrong, corrected]):
            with self.assertRaises(main.WorkDeferred):main.evaluate(self.state,"50","unused","f","f")
            self.assertEqual(main.evaluate(self.state,"50","unused","f","f")[0]["decision"],"material")

    def test_review_receives_specific_number_and_legacy_feedback_still_works(self):
        with patch.object(main, 'analyze_with_backup', side_effect=[
                dict(ANSWER, summary='הזמנה של 700 מיליון דולר'), dict(ANSWER)]) as model:
            with self.assertRaises(main.WorkDeferred):
                main.evaluate(self.state, '50', 'unused', 'f', 'f')
            feedback = self.state.get('quality_review:50')
            self.assertIn('700000000', feedback)
            self.assertIn('USD', feedback)
            main.evaluate(self.state, '50', 'unused', 'f', 'f')
            self.assertIn(feedback, '\n'.join(p.get('text', '') for p in model.call_args.args[1]))
        self.state.set('quality_review:50', 'unsupported_quantity')
        with patch.object(main, 'analyze_with_backup', return_value=dict(ANSWER)):
            self.assertEqual(main.evaluate(self.state, '50', 'unused', 'f', 'f')[0]['decision'], 'material')

    def test_insurer_title_alone_never_promotes_to_material(self):
        row = self.state.db.execute("SELECT payload FROM document_cache WHERE id='50'").fetchone()
        cached = json.loads(row[0])
        cached['context']['title'] = 'החלה להיות בעלת עניין-הפניקס'
        self.state.db.execute("UPDATE document_cache SET payload=? WHERE id='50'", (json.dumps(cached),))
        a = dict(ANSWER, decision='not_material', importance='אין בטקסט שנקרא ראיה לשינוי במעמד')
        with patch.object(main, 'analyze_with_backup', side_effect=lambda *args:dict(a)):
            with self.assertRaises(main.WorkDeferred):
                main.evaluate(self.state,'50','unused','f','f')
            result = main.evaluate(self.state,'50','unused','f','f')[0]
        self.assertEqual(result['decision'], 'unknown')
        self.assertTrue(result['quality_unresolved'])

    def test_transport_wrapper_is_mocked_without_spawning(self):
        completed=Mock(returncode=0,stdout=json.dumps({"status":200,"body":"{}"}))
        with patch.object(main.subprocess,"run",return_value=completed) as run:
            r=main.bounded_analysis_post("https://openrouter.ai/api/v1/chat/completions",headers={"Authorization":"Bearer fixture"},timeout=(10,180),json={"test":True})
        self.assertEqual(r.status_code,200)
        self.assertEqual(run.call_args.kwargs["timeout"],240)
        self.assertNotIn("fixture",str(run.call_args.args))
        with patch.object(main.subprocess,"run",side_effect=subprocess.TimeoutExpired("fixture",240)):
            with self.assertRaises(main.requests.Timeout):
                main.bounded_analysis_post("https://openrouter.ai/api/v1/chat/completions",headers={},timeout=(10,180),json={})


class ExplicitUnitRegressionTests(unittest.TestCase):
    def test_perion_ordinary_share_count_is_bilingual(self):
        source = '17,147,867 ordinary shares, representing approximately 53% of shares'
        self.assertEqual(quality.unsupported_quantities({'summary':'17,147,867 מניות'}, [], filing_text=source), [])
        for wrong in ('17,147,868 מניות', '17,147,867 דולר', '-17,147,867 מניות'):
            self.assertTrue(quality.unsupported_quantities({'summary':wrong}, [], filing_text=source))
        self.assertEqual(quality.quantities('2 million ORDINARY\nSHARES'), quality.quantities('2 מיליון מניות'))
        for source in ('17 ordinary shareholders', '17 ordinary sharesecurities', '17 options'):
            self.assertEqual(quality.quantities(source), [])

    def test_priortech_positive_suffix_preserves_share_unit_and_sign(self):
        self.assertEqual(quality.quantities('521+ מניות רגילות'), quality.quantities('521 מניות'))
        for source in ('521- מניות', '-521+ מניות', '521++ מניות', '521+ דולר'):
            self.assertFalse(quality.contains_quantity(quality.quantities('521 מניות')[0], quality.quantities(source)))

    def test_explicit_maya_currency_field_does_not_cross_missing_values(self):
        for source, expected in [('שער העסקה ב\nשקל חדש\n:\n1.14', '1.14 ש"ח'),
                                 ('התמורה המחושבת ב שקל חדש : 798,000', '798,000 ש"ח'),
                                 ('שקל חדש : -798,000', '-798,000 ש"ח')]:
            self.assertEqual(quality.quantities(source), quality.quantities(expected))
        for source in ('שקל חדש : חסר 798,000', 'שקל חדש : דולר 798,000', 'שקל חדש : 798,000.3.2'):
            self.assertEqual(quality.quantities(source), [])


if __name__ == "__main__":
    unittest.main()
