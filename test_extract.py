import base64
import json
import os
import time
import unittest
from unittest.mock import Mock, patch

import extract
import main
import quality

# Trimmed from Maya report 1784922 (Azorim Q3 2026).
XBRL = '''<?xml version="1.0" encoding="utf-8"?>
<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
 xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:ifrs-full="http://xbrl.ifrs.org/taxonomy/2015-03-11/ifrs-full"
 xmlns:ifrs-il="http://xbrl.isa.gov.il/taxonomy/2017-07-15/ifrs-il">
 <context id="Current_AsOf"><entity><identifier scheme="http://www.isa.gov.il">520025990</identifier></entity><period><instant>2026-09-30</instant></period></context>
 <context id="Current_ForPeriod"><entity><identifier scheme="http://www.isa.gov.il">520025990</identifier></entity><period><startDate>2026-07-01</startDate><endDate>2026-09-30</endDate></period></context>
 <context id="Seg"><entity><identifier scheme="http://www.isa.gov.il">520025990</identifier></entity><period><instant>2026-09-30</instant></period><scenario><xbrldi:typedMember dimension="x">1</xbrldi:typedMember></scenario></context>
 <unit id="ILS"><measure>iso4217:ILS</measure></unit>
 <unit id="ILS_Per_Share"><divide><unitNumerator><measure>iso4217:ILS</measure></unitNumerator><unitDenominator><measure>shares</measure></unitDenominator></divide></unit>
 <ifrs-full:Assets contextRef="Current_AsOf" unitRef="ILS" decimals="-3">9583589000</ifrs-full:Assets>
 <ifrs-full:Equity contextRef="Current_AsOf" unitRef="ILS" decimals="-3">2663684000</ifrs-full:Equity>
 <ifrs-full:Equity contextRef="Seg" unitRef="ILS" decimals="-3">1</ifrs-full:Equity>
 <ifrs-full:Revenue contextRef="Current_ForPeriod" unitRef="ILS" decimals="-3">400944000</ifrs-full:Revenue>
 <ifrs-full:GrossProfit contextRef="Current_ForPeriod" unitRef="ILS" decimals="-3">99715000</ifrs-full:GrossProfit>
 <ifrs-full:ProfitLoss contextRef="Current_ForPeriod" unitRef="ILS" decimals="-3">56036000</ifrs-full:ProfitLoss>
 <ifrs-full:BasicEarningsLossPerShare contextRef="Current_ForPeriod" unitRef="ILS_Per_Share" decimals="2">0.26</ifrs-full:BasicEarningsLossPerShare>
 <ifrs-il:ShortNameAtTelAvivStockExchangeOfReportingEntity contextRef="Current_AsOf">אזורים </ifrs-il:ShortNameAtTelAvivStockExchangeOfReportingEntity>
 <ifrs-il:InterimFinancialStatementsForPeriod contextRef="Current_ForPeriod">2026-07-01 - 2026-09-30</ifrs-il:InterimFinancialStatementsForPeriod>
</xbrl>'''.encode()
SRC = "https://mayafiles.tase.co.il/xbrl/1784001-1785000/X1784922.xbrl"


def fake_pdf(pages):
    return {"inlineData": {"mimeType": "application/pdf", "data": base64.b64encode(json.dumps(pages).encode()).decode()}}


class SectorTests(unittest.TestCase):
    def test_playbook_in_instructions_and_schema(self):
        self.assertIn("חנויות זהות", main.SYSTEM)
        self.assertIn("NIM", main.SYSTEM)
        self.assertIn("3300", main.SYSTEM)
        for kpi in ("LCR", "משכנתאות", "צבירות נטו", "יעד הדירקטוריון", "חיים, בריאות, כללי"):
            self.assertIn(kpi, main.SYSTEM)
        self.assertIn("sector", main.FIELDS)

    def test_alert_shows_sector_and_hides_empty_missing(self):
        a = {"decision": "material", "company": "שופרסל", "title": "דוח רבעון 3", "reported_at": "30/11/2026",
             "summary": "צמיחה בחנויות זהות של 4%", "importance": "שיפור ברווחיות הגולמית", "impact": "חיובי",
             "confidence": "גבוהה", "missing": "", "sector": "קמעונאות ומזון"}
        text = main.alert_text(a, "https://maya.tase.co.il/reports/details/1", [])
        self.assertIn("🏷️ סקטור: קמעונאות ומזון", text)
        self.assertNotIn("מידע חסר", text)

    def test_missing_sector_is_accepted(self):
        a = {k: "" for k in main.FIELDS if k != "sector"}
        a.update(decision="not_material")
        main.validate_analysis(a, {})
        self.assertEqual(a["sector"], "")

    def test_sector_kpi_pages_are_kept(self):
        self.assertTrue(extract.KEY_TERMS.search("צמיחה בחנויות זהות"))
        self.assertTrue(extract.KEY_TERMS.search("ARPU"))
        self.assertTrue(extract.KEY_TERMS.search("צבירה נטו בפנסיה"))


class UnitCommaTests(unittest.TestCase):
    def test_layout_corroborates_displaced_share_comma(self):
        plain = '255,000  ,מניות שתנבענה ממימוש אופציות'
        for layout in ('תוינמ                 255,000', '255,000  מניות'):
            fixed = extract.restore_displaced_unit_commas(plain, layout)
            self.assertEqual(fixed, '255,000 מניות שתנבענה ממימוש אופציות')
            self.assertEqual(quality.quantities(fixed)[0][:2], (255000, 'מניות'))

    def test_missing_wrong_or_ambiguous_layout_preserves_evidence(self):
        plain = '255,000  ,מניות שתנבענה ממימוש אופציות'
        for layout in ('', 'תוינמ 255,001', 'תוריד 255,000', 'תוינמ\n255,000',
                       'תוינמ 255,000\nתוינמ 255,000', 'תוינמ -255,000',
                       'תוינמ 1,255,000', 'תוינמ 255,000.5'):
            self.assertEqual(extract.restore_displaced_unit_commas(plain, layout), plain)

    def test_signed_count_and_normal_comma_unchanged(self):
        self.assertEqual(extract.restore_displaced_unit_commas('-255,000 ,מניות', 'תוינמ -255,000'),
                         '-255,000 מניות')
        for plain in ('255,000 מניות', '255,000,מניות', '255,000 ,מיליון ש"ח'):
            self.assertEqual(extract.restore_displaced_unit_commas(plain, 'תוינמ 255,000'), plain)

    def test_pdf_compaction_and_numeric_gate_keep_confirmed_count(self):
        source = 'https://mayafiles.tase.co.il/reports/1792001-1793000/E1792269.pdf'
        plain = '255,000  ,מניות שתנבענה ממימוש אופציות (לא רשומות) שתוקצינה לנאמן עבור מנכ"ל החברה.'
        page = Mock()
        page.extract_text.side_effect = lambda **kw: 'תוינמ 255,000' if kw else plain
        reader = Mock(pages=[page])
        with patch('pypdf.PdfReader', return_value=reader):
            parts, note = extract.compact_parts([{'text': 'מקור: ' + source}, fake_pdf(['test'])])
        index = quality.pages(parts)
        self.assertIn('255,000 מניות', index[source, '1'])
        self.assertEqual(quality.unsupported_quantities({'summary':'יוקצו 255,000 מניות'}, [],
                         filing_text=index[source, '1']), [])
        self.assertTrue(quality.unsupported_quantities({'summary':'יוקצו 255,001 מניות'}, [],
                        filing_text=index[source, '1']))

    def test_layout_failure_keeps_plain_text(self):
        plain = '255,000  ,מניות שתנבענה ממימוש אופציות עבור מנכ"ל החברה בתנאים המפורטים בדוח.'
        page = Mock()
        page.extract_text.side_effect = [plain, ValueError('layout unavailable')]
        with patch('pypdf.PdfReader', return_value=Mock(pages=[page])):
            self.assertEqual(extract.pdf_pages(fake_pdf(['test'])), [plain])


class NumericLayoutTests(unittest.TestCase):
    def test_spaced_approximation_requires_layout_joiner_not_negative_sign(self):
        for plain, layout, expected in [
            ('כ -80 מיליוני ש"ח', 'ח"ש ינוילימ 80- כ', '80 מיליון ש"ח'),
            ('לכ -90%', '90%- כל', '90%'),
            ('בכ -40 מיליוני ש"ח', 'ח"ש ינוילימ 40- כב', '40 מיליון ש"ח')]:
            fixed = extract.restore_pdf_numeric_layout(plain, layout)
            self.assertEqual(quality.unsupported_quantities({'summary':expected}, [], filing_text=fixed), [])
        plain = 'כ -80 מיליוני ש"ח'
        for layout in ('', 'ח"ש ינוילימ -80', '80- ב', '80- כ\n80', '80\n- כ', '80.5- כ'):
            self.assertEqual(extract.restore_pdf_numeric_layout(plain, layout), plain)

    def test_meshek_attached_joiner_keeps_positive_percentage(self):
        plain = 'והחברהב-2.5% מהון המניות שלה'
        fixed = extract.restore_pdf_numeric_layout(plain, 'הלש תוינמה ןוהמ 2.5% -ב הרבחהו')
        self.assertEqual(fixed, 'והחברה ב-2.5% מהון המניות שלה')
        self.assertEqual(quality.quantities(fixed)[0][0], 2.5)
        for layout in ('', '-2.5% הרבחהו', '2.5% -מ הרבחהו', '2.6% -ב הרבחהו',
                       '2.5% -ב הרבחהו\n2.5%', '2.5%\n-ב הרבחהו'):
            self.assertEqual(extract.restore_pdf_numeric_layout(plain, layout), plain)

    def test_displaced_currency_punctuation_needs_exact_layout(self):
        cases = [
            ('7.5 .מיליון ש"ח', '.ח"ש ןוילימ 7.5', '7.5 מיליון ש"ח'),
            ('כ-25 .מיליוני ש״ח', '.ח״ש ינוילימ 25-כ', 'כ-25 מיליוני ש״ח'),
            ('של100 .מיליון ש"ח', 'ח"ש ןוילימ 100 לש', 'של100 מיליון ש"ח'),
            ('כ-440 " :מיליון ש"ח', 'ןלהל( ח"ש ןוילימ 440 -כ', 'כ-440 מיליון ש"ח'),
            ('-7.5 .מיליון ש"ח', 'ח"ש ןוילימ -7.5', '-7.5 מיליון ש"ח')]
        for plain, layout, expected in cases:
            with self.subTest(plain=plain):
                fixed = extract.restore_pdf_numeric_layout(plain, layout)
                self.assertEqual(fixed, expected)
                self.assertTrue(quality.quantities(fixed))

    def test_amount_corroboration_rejects_wrong_value_currency_sign_and_row(self):
        plain = '7.5 .מיליון ש"ח'
        for layout in ('', 'ח"ש ןוילימ 7.6', 'רלוד ןוילימ 7.5', 'ח"ש ףלא 7.5',
                       'ח"ש ןוילימ -7.5', 'ח"ש ןוילימ\n7.5', 'ח"ש ןוילימ 17.5',
                       'ח"ש ןוילימ 7.50', 'ח"ש ןוילימ 7.5\n7.5', 'ח"ש ןוילימ 7.5.3'):
            self.assertEqual(extract.restore_pdf_numeric_layout(plain, layout), plain)
        for plain in ('7.5 מיליון ש"ח', '7.5.מיליון ש"ח', '7.5 מיליוני', 'הפסד-7.5%'):
            self.assertEqual(extract.restore_pdf_numeric_layout(plain, 'ח"ש ןוילימ 7.5'), plain)

    def test_pdf_pipeline_preserves_supported_amount_and_rejects_wrong_one(self):
        plain = 'חלקה הישיר של החברה לא יעלה על 7.5 .מיליון ש"ח בשנת 2027; זהו סכום מרבי.'
        page = Mock()
        page.extract_text.side_effect = lambda **kw: 'ח"ש ןוילימ 7.5' if kw else plain
        with patch('pypdf.PdfReader', return_value=Mock(pages=[page])):
            text = extract.pdf_pages(fake_pdf(['test']))[0]
        self.assertEqual(quality.unsupported_quantities({'summary':'7.5 מיליון ש"ח'}, [], filing_text=text), [])
        for wrong in ('-7.5 מיליון ש"ח', '7.5 מיליון דולר', '75 מיליון ש"ח'):
            self.assertTrue(quality.unsupported_quantities({'summary':wrong}, [], filing_text=text))


class XbrlTests(unittest.TestCase):
    def test_key_figures_and_margins(self):
        x = extract.parse_xbrl(XBRL, SRC)
        facts = {f["metric"]: f for f in x["facts"]}
        self.assertEqual(x["company"], "אזורים")
        self.assertEqual(facts["הכנסות"]["value"], "400.9 מיליון ₪")
        self.assertEqual(facts["הכנסות"]["period"], "2026-07-01 עד 2026-09-30")
        self.assertEqual(facts["סך מאזן"]["value"], "9.58 מיליארד ₪")
        self.assertEqual(facts["הון עצמי"]["value"], "2.66 מיליארד ₪")  # segment context ignored
        self.assertEqual(facts["שיעור רווח גולמי"]["value"], "24.9%")
        self.assertEqual(facts["שיעור רווח נקי"]["value"], "14.0%")
        self.assertIn("0.26", facts["רווח למניה (בסיסי)"]["value"])
        self.assertTrue(all(f["source"] == SRC for f in x["facts"]))

    def test_invalid_xbrl(self):
        self.assertIsNone(extract.parse_xbrl(b"<not-xml", SRC))
        self.assertIsNone(extract.parse_xbrl(b"<xbrl xmlns='http://www.xbrl.org/2003/instance'/>", SRC))


class CompactTests(unittest.TestCase):
    def pages(self, part):
        return json.loads(base64.b64decode(part["inlineData"]["data"]))

    def test_small_documents_unchanged(self):
        parts = [{"text": "מקור: a"}, {"text": "טופס קצר"}]
        with patch.object(extract, "pdf_pages", side_effect=self.pages):
            out, note = extract.compact_parts(parts, budget=10000)
        self.assertEqual(out, parts)
        self.assertEqual(note, "")

    def test_large_pdf_keeps_opening_and_key_pages(self):
        pages = ["פתיחה " * 50] * 4 + ["טבלת נספחים " * 200] * 60 + ["תחזית הכנסות ורווח גולמי EBITDA " * 20]
        parts = [{"text": "מקור: b.pdf"}, fake_pdf(pages)]
        with patch.object(extract, "pdf_pages", side_effect=self.pages):
            out, note = extract.compact_parts(parts, budget=12000)
        text = "\n".join(p["text"] for p in out)
        self.assertIn("מקור: b.pdf", text)
        self.assertIn("עמוד 1\n", text)
        self.assertIn("עמוד 65\n", text)   # the guidance page wins over appendix tables
        self.assertLess(len(text), 14000)
        self.assertIn("הוצגו", note)


    def test_offer_sections_outrank_repetitive_boilerplate(self):
        for heading in ("12. תמורת ההנפקה", "היתרים ואישורים",
                        "משקיעים מסווגים", "ניירות הערך המוצעים",
                        "\u200f12. תמורת  ההנפקה\u200e"):
            with self.subTest(heading=heading):
                pages = ["פתיחה"] * 4 + ["הכנסות מימון " * 100] * 20 + [
                    heading + "\nסכום 2,353,588,223"]
                with patch.object(extract, "pdf_pages", return_value=pages):
                    out, note = extract.compact_parts(
                        [{"text": "מקור: offer.pdf"}, fake_pdf(pages)], budget=len(pages[4]) + sum(map(len, pages[:4])))
                text = "\n".join(p["text"] for p in out)
                self.assertIn("עמוד 25\n", text)
                self.assertIn("2,353,588,223", text)
                self.assertIn("מקור: offer.pdf", text)
                self.assertLess(len(text), 1500)
                self.assertTrue(note)

    def test_scanned_pdf_goes_as_reduced_pdf(self):
        parts = [{"text": "מקור: c.pdf"}, fake_pdf(["x"])]
        with patch.object(extract, "pdf_pages", return_value=None), \
                patch.object(extract, "first_pages_pdf", return_value={"inlineData": {"data": "small"}}):
            out, note = extract.compact_parts(parts)
        self.assertEqual(out, [{"text": "מקור: c.pdf"}, {"inlineData": {"data": "small"}}])
        self.assertIn("סרוקים", note)


class PipelineAdditionsTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(':memory:')
        self.network = patch('requests.sessions.Session.request', side_effect=AssertionError('network forbidden'))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.state.db.close()

    def add_job(self, rid, subject, age):
        self.state.db.execute("INSERT INTO jobs(id,subject,url) VALUES (?,?,?)", (rid, subject, "u" + rid))
        self.state.db.execute("INSERT INTO timing(id,received) VALUES (?,?)", (rid, time.time() - age))
        self.state.db.commit()

    def test_stale_reports_not_analyzed(self):
        self.add_job('1', 'חברה-עסקה מהותית', 3 * 86400)
        self.add_job('2', 'חברה-עסקה מהותית', 60)
        with patch.object(main, 'evaluate', side_effect=main.WorkDeferred(60)) as evaluate:
            main.process(self.state, 'model', 'key')
        self.assertEqual(evaluate.call_args.args[1], '2')
        self.assertEqual(self.state.db.execute("SELECT status FROM jobs WHERE id='1'").fetchone()[0], 'skipped_stale')

    def test_early_numeric_alert_when_model_is_late(self):
        self.add_job('3', 'אזורים-דוח רבעון 3 לשנת 2026', 15 * 60)
        context = {"title": "דוח רבעון 3 לשנת 2026", "xbrl": extract.parse_xbrl(XBRL, SRC)}
        self.state.db.execute("INSERT INTO document_cache VALUES ('3',?)",
                              (json.dumps({"docs": [], "parts": [], "context": context}, ensure_ascii=False),))
        self.state.db.commit()
        with patch.object(main, 'evaluate', side_effect=main.WorkDeferred(60)), self.assertLogs(main.LOG, 'INFO') as logs:
            main.process(self.state, 'model', 'key')
            main.process(self.state, 'model', 'key')
        rows = self.state.db.execute("SELECT id,text FROM outbox").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], 'early:3')
        self.assertIn('הכנסות: 400.9 מיליון ₪', rows[0][1])
        self.assertIn('ללא עיבוד AI', rows[0][1])
        self.assertTrue(any('Alert early:3 queued text=' in line for line in logs.output))

    def test_no_early_alert_before_threshold(self):
        self.add_job('4', 'אזורים-דוח רבעון 3 לשנת 2026', 60)
        context = {"xbrl": extract.parse_xbrl(XBRL, SRC)}
        self.state.db.execute("INSERT INTO document_cache VALUES ('4',?)", (json.dumps({"context": context}),))
        wait = main.early_alert(self.state, '4', 'u4')
        self.assertEqual(self.state.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)
        self.assertAlmostEqual(wait, main.EARLY_ALERT_AFTER - 60, delta=5)

    def test_long_provider_wait_still_returns_for_early_alert(self):
        self.add_job('5', 'אזורים-דוח רבעון 3 לשנת 2026', 60)
        self.state.db.execute("INSERT INTO document_cache VALUES ('5',?)",
                              (json.dumps({"context": {"xbrl": extract.parse_xbrl(XBRL, SRC)}}),))
        self.state.db.commit()
        with patch.object(main, 'evaluate', side_effect=main.WorkDeferred(6 * 3600)):
            main.process(self.state, 'model', 'key')
        due = self.state.db.execute("SELECT due FROM jobs WHERE id='5'").fetchone()[0]
        self.assertLess(due - time.time(), main.EARLY_ALERT_AFTER)

    def test_legacy_cached_pdf_is_compacted_before_analysis(self):
        self.add_job('6', 'חברה-עסקה מהותית', 60)
        big = {"inlineData": {"mimeType": "application/pdf", "data": "A" * 400000}}
        self.state.db.execute("INSERT INTO document_cache VALUES ('6',?)", (json.dumps(
            {"docs": ["d"], "parts": [{"text": "מקור: d"}, big], "context": {"title": "t"}}),))
        self.state.db.commit()
        with patch.object(extract, 'pdf_pages', return_value=["עמוד טקסט " * 30]), \
                patch.object(main, 'analyze_with_backup', return_value={'decision': 'not_material'}) as model:
            main.evaluate(self.state, '6', 'u6', 'model', 'key')
        sent = model.call_args.args[1]
        self.assertFalse(any("inlineData" in p for p in sent))
        cached = self.state.db.execute("SELECT payload FROM document_cache WHERE id='6'").fetchone()[0]
        self.assertLess(len(cached), 10000)

    def test_mistral_refuses_scanned_pdf_without_network(self):
        with self.assertRaises(ValueError):
            main.analyze_mistral([{"inlineData": {"data": "x"}}], {}, 'fake')

    def test_routes_drop_groq_and_openai(self):
        env = {'GEMINI_MODELS': 'a,b', 'MISTRAL_API_KEY': 'm', 'OPENROUTER_API_KEY': 'o',
               'GROQ_API_KEY': 'g', 'OPENAI_API_KEY': 'p'}
        with patch.dict(os.environ, env):
            names = [p for p, _ in main.provider_routes('a', 'k')]
        self.assertEqual(names, ['gemini:a', 'gemini:b', 'openrouter'])


if __name__ == '__main__':
    unittest.main()
