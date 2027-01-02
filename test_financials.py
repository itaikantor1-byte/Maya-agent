import json
import unittest
from unittest.mock import Mock, patch

import cards
import financials
import main


def ix(name, ctx, value, scale="3", sign="", bs=False, fmt="ixt:num-dot-decimal"):
    ident = "Table_BS_Z_BS_Y_R1_X_C1" if bs else "Table_CF_Z_R1"
    sign = f' sign="{sign}"' if sign else ""
    return (f'<ix:nonFraction id="{ident}" unitRef="uILS" decimals="-3" scale="{scale}" name="ifrs-full:{name}" '
            f'contextRef="{ctx}" format="{fmt}"{sign}>{value}</ix:nonFraction>')


CONTEXTS = """<xbrli:context id="ytd"><xbrli:entity/><xbrli:period><xbrli:startDate>2026-01-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="prior"><xbrli:entity/><xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-09-30</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="year"><xbrli:entity/><xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="now"><xbrli:entity/><xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:context id="seg"><xbrli:entity><xbrli:segment><xbrldi:explicitMember dimension="x">a</xbrldi:explicitMember></xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:unit id="uILS"><xbrli:measure>iso4217:ILS</xbrli:measure></xbrli:unit>"""


def filing():
    facts = [ix("Revenue", "ytd", "900"), ix("Revenue", "prior", "800"), ix("Revenue", "year", "1,100"),
             ix("ProfitLossFromOperatingActivities", "ytd", "90"), ix("ProfitLossFromOperatingActivities", "prior", "80"),
             ix("ProfitLossFromOperatingActivities", "year", "110"),
             ix("AdjustmentsForDepreciationAndAmortisationExpense", "ytd", "30"),
             ix("AdjustmentsForDepreciationAndAmortisationExpense", "prior", "27"),
             ix("AdjustmentsForDepreciationAndAmortisationExpense", "year", "36"),
             ix("CashAndCashEquivalents", "now", "50", bs=True),
             ix("CurrentBondsIssuedAndCurrentPortionOfNoncurrentBondsIssued", "now", "40", bs=True),
             ix("NoncurrentPortionOfNoncurrentBondsIssued", "now", "300", bs=True),
             ix("NoncurrentPortionOfNoncurrentSecuredBankLoansReceived", "now", "-", bs=True, fmt="ixt:fixed-zero"),
             ix("NoncurrentLeaseLiabilities", "now", "20", bs=True),
             ix("NoncurrentPortionOfNoncurrentBondsIssued", "seg", "999", bs=True),  # a segment: not the group
             ix("LoansReceivable", "now", "70", bs=True)]  # an asset, not debt
    return ("<html>" + CONTEXTS + "".join(facts) + "</html>").encode()


CARD = {"name": "חברה", "branch": "תעשייה", "sub_branch": "", "currency": "ILS", "period": "2026-09",
        "period_text": "ספטמבר 2026", "market_cap": 1_000_000_000, "bonds": None, "v": cards.FORMAT,
        "metrics": {"operating": {"label": "רווח תפעולי", "current": 90e6, "prior": 80e6, "annual": 120e6, "basis": "ttm"}}}


class ParseTests(unittest.TestCase):
    def test_profile_from_inline_xbrl(self):
        facts, currency = financials.parse(filing())
        p = financials.profile(facts, currency)
        self.assertEqual((currency, p["report_date"], p["months"]), ("ILS", "2026-09-30", 9))
        self.assertEqual(p["da"], {"ytd": 30e3, "ttm": 39e3, "prior_ytd": 27e3})
        self.assertEqual(p["ebitda"]["ttm"], 120e3 + 39e3)  # operating 110+90-80, D&A 36+30-27
        self.assertEqual((p["cash"], p["debt"], p["leases"], p["net_debt"]), (50e3, 340e3, 20e3, 290e3))

    def test_measures_ev_and_multiples(self):
        facts, currency = financials.parse(filing())
        p = financials.profile(facts, currency)
        m = financials.measures(p, CARD, {"ILS": 1.0})
        self.assertAlmostEqual(m["ev"], 1_000_000_000 + 290e3)
        self.assertAlmostEqual(m["ev_ebitda"], m["ev"] / 159e3)
        lines = "\n".join(financials.text_lines(p, CARD, {"ILS": 1.0}, cards.money))
        self.assertIn("EV/EBITDA", lines)
        self.assertIn("חוב פיננסי נטו", lines)

    def test_ev_adds_minority_interests_and_removes_associates(self):
        data = filing().replace(b"</html>", (ix("NoncontrollingInterests", "now", "100", bs=True)
                                              + ix("InvestmentsAccountedForUsingEquityMethod", "now", "60", bs=True)
                                              + "</html>").encode())
        p = financials.profile(*financials.parse(data))
        self.assertEqual((p["nci"], p["associates"]), (100e3, 60e3))
        m = financials.measures(p, CARD, {"ILS": 1.0})
        self.assertAlmostEqual(m["ev"], 1_000_000_000 + 290e3 + 100e3 - 60e3)
        text = "\n".join(financials.text_lines(p, CARD, {"ILS": 1.0}, cards.money))
        self.assertIn("EV = שווי שוק + חוב נטו + זכויות שאינן מקנות שליטה − השקעות בחברות כלולות", text)

    def test_minority_interests_from_maya_when_the_report_lacks_them(self):
        p = financials.profile(*financials.parse(filing()))
        card = dict(CARD, metrics={**CARD["metrics"], "nci": {"label": "nci", "current": 5e6}})
        self.assertAlmostEqual(financials.measures(p, card, {"ILS": 1.0})["ev"], 1_000_000_000 + 290e3 + 5e6)

    def test_no_ebitda_or_ev_for_banks_and_no_ebitda_for_real_estate(self):
        facts, currency = financials.parse(filing())
        p = financials.profile(facts, currency)
        self.assertEqual(financials.measures(p, dict(CARD, branch="בנקים"), {"ILS": 1.0}), {})
        estate = financials.measures(p, dict(CARD, branch='נדל"ן ובינוי'), {"ILS": 1.0})
        self.assertNotIn("ebitda", estate)
        self.assertIn("net_debt", estate)

    def test_only_inline_xbrl_is_used(self):
        self.assertIsNone(financials.structured_url([{"fileType": "xbrl", "url": "xbrl/1/X1.xbrl"}]))
        self.assertEqual(financials.structured_url([{"fileType": "pdf1", "url": "a.pdf"}, {"fileType": "ixbrl", "url": "ixbrl/1/X1.htm"}]),
                         "https://mayafiles.tase.co.il/ixbrl/1/X1.htm")


class PdfFiguresTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(":memory:")
        self.addCleanup(self.state.db.close)

    def test_figures_read_in_a_pdf_report_build_the_profile(self):
        source = "https://mayafiles.tase.co.il/r.pdf"
        text = 'אלפי ש"ח\nפחת והפחתות 30,000 27,000 36,000\nמזומנים ושווי מזומנים 50,000\nאגרות חוב 300,000\nחלויות שוטפות של אגרות חוב 40,000\nהתחייבויות חכירה 20,000'
        facts = [dict(metric="פחת והפחתות", value='30,000 אלפי ש"ח', period="1.1.2026-30.9.2026", scope="מאוחד", source=source),
                 dict(metric="פחת והפחתות", value='27,000 אלפי ש"ח', period="1.1.2025-30.9.2025", scope="מאוחד", source=source),
                 dict(metric="פחת והפחתות", value='36,000 אלפי ש"ח', period="1.1.2025-31.12.2025", scope="מאוחד", source=source),
                 dict(metric="מזומנים ושווי מזומנים", value='50,000 אלפי ש"ח', period="30.9.2026", scope="מאוחד", source=source),
                 dict(metric="אגרות חוב", value='300,000 אלפי ש"ח', period="30.9.2026", scope="מאוחד", source=source),
                 dict(metric="אגרות חוב שוטפות", value='40,000 אלפי ש"ח', period="30.9.2026", scope="מאוחד", source=source),
                 dict(metric="התחייבויות חכירה", value='20,000 אלפי ש"ח', period="30.9.2026", scope="מאוחד", source=source)]
        saved = cards.save_kpis(self.state.db, "7", "99", "דוח רבעון 3 לשנת 2026", facts, text)
        self.assertEqual(set(saved), {"da", "cash", "bonds", "leases"})
        p = cards.profile(self.state.db, dict(CARD, issuer="7"), {"ILS": 1.0})
        self.assertEqual(p["da"]["ttm"], 39e6)
        self.assertEqual(p["ebitda"]["ttm"], 120e6 + 39e6)
        self.assertEqual((p["cash"], p["debt"], p["net_debt"]), (50e6, 340e6, 290e6))
        self.assertNotIn("da", cards.kpis(self.state.db, "7"))  # profile figures are not percentage bases

    def test_claims_are_listed_on_the_card(self):
        self.state.db.execute("INSERT INTO company_reports VALUES ('5','7',?,'material','s')", (json.dumps(
            [{"metric": "תביעה: ייצוגית נגד החברה בגין עמלות", "value": "120 מיליון ש\"ח", "period": "אושרה כייצוגית"}],
            ensure_ascii=False),))
        text = cards.card_text(self.state.db, "7", CARD)
        self.assertIn("תביעות והליכים שדווחו", text)
        self.assertIn("ייצוגית נגד החברה", text)


class DealMultipleTests(unittest.TestCase):
    def test_deal_price_and_annual_ebitda_give_a_multiple_next_to_the_company(self):
        card = dict(CARD, fin={"currency": "ILS", "ebitda": {"ttm": 200e6}, "net_debt": 500e6, "report_date": "2026-09-30", "months": 9})
        text = "החברה תרכוש פרויקט בתמורה ל-400 מיליון ש\"ח. ה-EBITDA השנתי הצפוי של הפרויקט 50 מיליון ש\"ח."
        impacts = [dict(what="רכישת פרויקט", metric="deal_value", amount="400", scale="million", currency="ILS",
                        direction="positive", timing="one_time", status="actual", scope="company",
                        scope_quote="החברה תרכוש פרויקט בתמורה ל-400 מיליון ש\"ח"),
                   dict(what="EBITDA הפרויקט", metric="ebitda", amount="50", scale="million", currency="ILS",
                        direction="positive", timing="annual", status="forecast", scope="company",
                        scope_quote="ה-EBITDA השנתי הצפוי של הפרויקט 50 מיליון ש\"ח")]
        items = cards.quantify(card, impacts, text, [], {"ILS": 1.0})
        deal = next(i for i in items if i["metric"] == "deal_value")
        self.assertIn("מכפיל העסקה ≈ 8.0 EBITDA שנתי, לעומת EV/EBITDA של החברה 7.5", deal["notes"])
        self.assertEqual(deal["ratios"][0]["label"], "משווי הפעילות (EV)")


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(":memory:")
        self.addCleanup(self.state.db.close)
        self.state.db.execute("INSERT INTO company_cards VALUES ('7','חברה',1,1,?)", (json.dumps(CARD),))

    def test_waits_for_the_queue_then_saves_one_profile(self):
        self.state.db.execute("INSERT INTO jobs(id,status) VALUES ('1','pending')")
        with patch.object(financials, "latest_report", side_effect=AssertionError("queue first")):
            financials.refresh_one(self.state)
        self.state.db.execute("UPDATE jobs SET status='done'")
        with patch.object(financials, "latest_report", return_value=("99", "https://mayafiles.tase.co.il/ixbrl/X99.htm")), \
                patch.object(financials, "download", return_value=filing()):
            financials.refresh_one(self.state)
        self.assertEqual(financials.load(self.state.db, "7")["net_debt"], 290e3)
        with patch.object(financials, "latest_report", side_effect=AssertionError("fresh profile")):
            financials.refresh_one(self.state)

    def test_failure_backs_off_a_day(self):
        with patch.object(financials, "latest_report", side_effect=ValueError("403")):
            financials.refresh_one(self.state)
        with patch.object(financials, "latest_report", side_effect=AssertionError("backoff")):
            financials.refresh_one(self.state)


if __name__ == "__main__":
    unittest.main()
