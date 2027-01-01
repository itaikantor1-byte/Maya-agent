import json
import time
import unittest
from unittest.mock import Mock, patch

import cards
import main
import subscribers


def field(code, name, current, prior, annual):
    return {"fieldCode": code, "fieldName": name, "valueCurrPeriod": current, "valuePrevPeriod": prior, "valuePrevYear": annual}


def financials(fields, now="ספטמבר 2026", before="ספטמבר 2025", year="שנתי 2025", currency='אלפי ש"ח'):
    return {"headline": {"currPeriodHeadLine": now, "prevPeriodHeadLine": before, "prevYearHeadLine": year,
                         "currencyName": currency}, "financials": fields}


FOOD = financials([
    field("800", "סך מאזן", "9399000.00", "8886000.00", "8816000.00"),
    field("910", 'סה"כ הון', "3866000.00", "3573000.00", "3623000.00"),
    field("600", 'סה"כ הכנסות', "5722000.00", "5816000.00", "7823000.00"),
    field("635", "רווח תפעולי", "1026000.00", "617000.00", "837000.00"),
    field("690", "רווח נקי", "754000.00", "352000.00", "497000.00"),
    field("691", "רווח נקי מיוחס לבעלי מניות", "671000.00", "277000.00", "404000.00"),
    field("1430", "מזומנים נטו מפעילות שוטפת", "639000.00", "92000.00", "461000.00")])
DETAILS = {"name": "שטראוס גרופ", "branch": "תעשיה", "subBranch": "מזון", "marketValue": 13181931,
           "secrities": [{"securityType": "מניה רגילה", "marketCap": 13181.9},
                         {"securityType": 'אג"ח קונצרני', "marketCap": 120.2},
                         {"securityType": 'אג"ח קונצרני', "marketCap": 879.8}]}
FX = {"ILS": 1.0, "USD": 3.309, "EUR": 3.5368, "date": "2026-12-24"}


def impact(**changes):
    return {"what": "רווח הון צפוי", "metric": "net_profit", "amount": "630", "amount_high": "650", "scale": "million",
            "currency": "ILS", "direction": "positive", "timing": "one_time", "years": "", "share": "",
            "status": "forecast", **changes}


class CardTests(unittest.TestCase):
    def setUp(self):
        self.card = cards.build(FOOD, DETAILS)

    def one(self, text, **changes):
        items = cards.quantify(self.card, [impact(**changes)], text, [], FX)
        return items[0] if items else None

    def test_last_twelve_months_and_balance(self):
        m = self.card["metrics"]
        self.assertEqual(m["revenue"]["annual"], (7823000 + 5722000 - 5816000) * 1000)
        self.assertEqual(m["net"]["annual"], 798_000_000)
        self.assertEqual(m["equity"]["current"], 3_866_000_000)
        self.assertEqual((self.card["period"], self.card["market_cap"], self.card["bonds"]), ("2026-09", 13_181_931_000, 1e9))

    def test_full_year_report_is_not_added_to_itself(self):
        card = cards.build(financials(FOOD["financials"], "שנתי 2026", "שנתי 2025", "שנתי 2025"), DETAILS)
        self.assertEqual(card["period"], "2026-12")
        self.assertEqual(card["metrics"]["net"]["annual"], 671_000_000)

    def test_bank_and_insurer_layouts(self):
        bank = cards.build(financials([
            field("1000", "סך מאזן", "842006000", "768062000", "766665000"),
            field("1150", "הון עצמי מיוחס לבעלי המניות", "67530000", "63745000", "64677000"),
            field("1220", "הכנסות ריבית, נטו", "13712000", "13900000", "18103000"),
            field("1240", "סך הכנסות שאינן מריבית", "4560000", "4936000", "6453000"),
            field("1290", "רווח נקי מיוחס לבעלי המניות", "6976000", "7724000", "9802000")]), {})
        self.assertEqual(bank["metrics"]["revenue"]["annual"], (24556000 + 18272000 - 18836000) * 1000)
        self.assertEqual(bank["metrics"]["net"]["annual"], 9_054_000_000)
        insurer = cards.build(financials([field("635", "הכנסות מדמי ניהול", "1", "1", "1"),
                                          field("691", "רווח נקי מיוחס לבעלי מניות", "5", "4", "6")]), {})
        self.assertNotIn("operating", insurer["metrics"])
        bank["metrics"]["pretax"] = {"current": 11.7e9, "annual": 14.8e9, "basis": "ttm"}
        self.assertEqual(cards.baselines(bank, [], FX)["operating"], (14.8e9, "מהרווח לפני מס ב-12 חודשים"))
        self.assertNotIn("operating", cards.baselines(insurer, [], FX))

    def test_reporting_company_in_a_joint_filing(self):
        issuers = {"1": "ישראל קנדה", "2": "ישראל קנדה מלונ"}
        self.assertEqual(cards.match_issuer(issuers, "ישראל קנדה מלונ-השלמת מכירה"), "2")
        self.assertEqual(cards.match_issuer(issuers, "ישראל קנדה-השלמת מכירה"), "1")
        self.assertEqual(cards.match_issuer(issuers, "אחרת-עסקה"), "")
        self.assertEqual(cards.match_issuer(None, "x"), "")

    def test_unknown_layout_is_refused(self):
        for head in ({"now": "רבעון אחר"}, {"currency": "מיליוני ש\"ח"}, {"currency": "אלפי ין"}):
            with self.assertRaises(ValueError):
                cards.build(financials([], **head), {})

    def test_gain_is_measured_against_profit_and_equity(self):
        item = self.one('החברה צפויה לרשום רווח הון המוערך בכ-630-650 מיליון ש"ח בגין מדידה מחדש')
        self.assertEqual([r["base"] for r in item["ratios"]], ["net", "equity"])
        self.assertAlmostEqual(item["pct"], 640 / 798 * 100, places=1)
        text = cards.impact_text([item], self.card, FX)
        for piece in ("630–650 מיליון ₪", "80% מהרווח הנקי ב-12 חודשים", "17% מההון העצמי", "רווח חד-פעמי אינו רווח ליבה", "ספטמבר 2026"):
            self.assertIn(piece, text)
        self.assertNotIn("שער יציג", text)

    def test_amount_scale_and_currency_must_match_the_filing(self):
        gain = 'רווח הון של 640 מיליון ש"ח'
        self.assertIsNotNone(self.one(gain, amount="640", amount_high=""))
        self.assertIsNone(self.one(gain, amount="650", amount_high=""))
        self.assertIsNone(self.one(gain, amount="640", amount_high="", scale="billion"))
        self.assertIsNone(self.one(gain, amount="640", amount_high="", scale="thousand"))
        self.assertIsNone(self.one(gain, amount="640", amount_high="", currency="USD"))
        self.assertIsNone(self.one(gain, amount="64", amount_high=""))
        self.assertIsNone(self.one(gain, amount="640", amount_high="", currency="JPY"))

    def test_full_figures_tables_and_bidi_marks(self):
        self.assertIsNotNone(self.one('סך הדיבידנד: 530,000,000 ש"ח', metric="dividend", amount="530", amount_high=""))
        self.assertIsNotNone(self.one('במיליוני דולר ארה"ב\nתמורה 125', metric="deal_value", amount="125", amount_high="", currency="USD"))
        table = 'במיליוני דולר ארה"ב\n' + "שורה " * 20 + '\nהכנסות PPA 9.8\nמועד 12'
        self.assertIsNotNone(self.one(table, metric="revenue", amount="9.8", amount_high="", currency="USD"))
        self.assertIsNone(self.one(table, metric="revenue", amount="12", amount_high="", currency="USD"))
        self.assertIsNotNone(self.one('\u202bבסך של \u202a640\u202c מיליון ש"ח\u202c', amount="640", amount_high=""))

    def test_foreign_amount_is_converted_with_a_dated_rate(self):
        item = self.one("תמורה של 100 מיליון דולר", metric="deal_value", amount="100", amount_high="", currency="USD")
        self.assertAlmostEqual(item["pct"], 330.9 / 13181.931 * 100, places=1)
        self.assertIn("שער יציג 24.12.2026", cards.impact_text([item], self.card, FX))
        self.assertEqual(cards.quantify(self.card, [impact(metric="deal_value", amount="100", currency="USD")],
                                        "100 מיליון דולר", [], {"ILS": 1.0}), [])

    def test_long_contract_is_spread_and_share_applied(self):
        text = 'הסכם בהיקף של 1,000 מיליון ש"ח לתקופה של 10 שנים; חלק החברה 50%'
        item = self.one(text, metric="revenue", amount="1000", amount_high="", timing="total", years="10", share="50",
                        scope="project", scope_quote=text)
        self.assertAlmostEqual(item["pct"], 50 / 7729 * 100, places=1)
        self.assertIsNone(self.one(text, metric="revenue", amount="1000", amount_high="", share="40"))

    def test_loss_or_tiny_profit_is_not_a_denominator(self):
        fields = [dict(f) for f in FOOD["financials"]]
        for f in fields:
            if f["fieldCode"] == "691":
                f.update(valueCurrPeriod="-50000", valuePrevPeriod="10000", valuePrevYear="20000")
        items = cards.quantify(cards.build(financials(fields), DETAILS), [impact(amount_high="")], '630 מיליון ש"ח', [], FX)
        self.assertEqual([r["base"] for r in items[0]["ratios"]], ["equity"])

    def test_spelled_duration_uses_average_not_total_against_annual_revenue(self):
        # Meshek 1792353: the PDF states the duration in Hebrew words.
        text = 'תקופת האספקה תימשך שבע שנים. ההכנסה לאורך כל תקופת ההסכם נאמדת בכ-84 מיליון ש"ח.'
        item = self.one(text, metric='revenue', amount='84', amount_high='', timing='total', years='7')
        self.assertAlmostEqual(item['pct'], 12 / 7729 * 100, places=2)
        self.assertIn('ממוצע חשבוני לשנה 12 מיליון ₪ על פני 7 שנים; לא תחזית שנתית', item['notes'])
        self.assertIn('84 מיליון ₪', item['amount'])

    def test_multi_year_flow_without_proven_year_unit_has_no_ratio(self):
        for suffix in ('סעיף 7', 'ביום 7 בינואר', 'מחיר 7 ש"ח', 'לשש שנים', ''):
            self.assertIsNone(self.one('84 מיליון ש"ח ' + suffix, metric='revenue', amount='84',
                                      amount_high='', timing='total', years='7'))
        self.assertIsNone(self.one('84 מיליון ש"ח לשבע שנים', metric='revenue', amount='84',
                                  amount_high='', timing='total', years=''))

    def test_duration_units_numbers_and_boundaries(self):
        for years, text in ((7, '7 שנים'), (7, 'שבע שנים'), (2, 'שנתיים'), (10, '10 years')):
            self.assertTrue(cards.verified_years(years, text))
        for years, text in ((7, '17 שנים'), (7, '0.7 שנים'), (7, '-7 שנים'), (7, '7 חודשים'), (None, '7 שנים')):
            self.assertFalse(cards.verified_years(years, text))

    def test_cited_facts_give_ebitda_and_capacity(self):
        facts = [{"metric": "EBITDA", "value": '900 מיליון ש"ח', "period": "תחזית 2027", "scope": "מאוחד"},
                 {"metric": "EBITDA", "value": '200 מיליון ש"ח', "period": "רבעון 3 2026", "scope": "מאוחד"},
                 {"metric": "EBITDA", "value": '1,000 מיליון ש"ח', "period": "2025", "scope": "מאוחד"},
                 {"metric": "הספק מחובר", "value": "2,000 MW", "period": "30.9.2026", "scope": "קבוצה"}]
        bases = cards.fact_bases(facts, FX)
        self.assertEqual(bases["ebitda"][0], 1e9)
        item = cards.quantify(self.card, [impact(metric="capacity_mw", amount="376", amount_high="", scale="one", currency="")],
                              "פרויקט בהספק של כ-376 MW", facts, FX)[0]
        self.assertAlmostEqual(item["pct"], 18.8, places=1)

    def test_report_period_from_title(self):
        for title, period in (("דוח רבעון 2 לשנת 2026 - דוח iXBRL", "2026-06"), ("דוח חצי שנתי לשנת 2026", "2026-06"),
                              ("עדכון הדוח החציוני של החברה ליום 30.6.26", "2026-06"), ("דוח תקופתי ושנתי לשנת 2025", "2025-12"),
                              ("זימון אסיפה", ""), (None, "")):
            self.assertEqual(cards.report_period(title), period)

    def test_revaluation_gains_do_not_distort_expenses(self):
        def bases(gross, operating, branch=""):
            card = cards.build(financials([field("600", "הכנסות", "100000", "90000", "120000"), field("620", "רווח גולמי", gross, "50000", "70000"),
                                           field("635", "רווח תפעולי", operating, "30000", "40000")]), {"branch": branch})
            return card["metrics"], cards.baselines(card, [], FX)["expenses"]
        metrics, base = bases("60000", "95000")
        self.assertNotIn("expenses", metrics)
        self.assertEqual(base, (50e6, "מעלות המכר ב-12 חודשים"))
        self.assertNotIn("expenses", bases("60000", "35000", 'נדל"ן ובינוי')[0])
        self.assertEqual(bases("60000", "35000")[1], (85e6, "מההוצאות התפעוליות ב-12 חודשים"))
        insurer = cards.build(financials([field("635", "הכנסות מדמי ניהול", "1", "1", "1"), field("636", "הוצאות תפעוליות אחרות", "15", "13", "18")]), {})
        self.assertEqual(insurer["metrics"]["expenses"]["annual"], 20000)

    def test_half_year_reports_are_financial_reports(self):
        for title in ("דוח חצי שנתי לשנת 2026", "עדכון הדוח החציוני של החברה ליום 30.6.26", "דוח רבעון 2 לשנת 2026"):
            self.assertEqual(main.event_kind(title), "financial")

    def test_cost_is_measured_against_expenses(self):
        item = self.one('עלות שנתית של 65 מיליון ש"ח', metric="expense", amount="65", amount_high="", timing="annual", direction="negative")
        annual = (7823 - 837) + (5722 - 1026) - (5816 - 617)
        self.assertEqual([r["base"] for r in item["ratios"]], ["expenses", "operating"])
        self.assertAlmostEqual(item["ratios"][0]["pct"], 65 / annual * 100, places=1)
        bank = cards.build(financials([field("1250", "הוצאות תפעוליות ואחרות", "4758000", "4950000", "6648000")]), {})
        self.assertEqual(bank["metrics"]["expenses"]["annual"], 6_456_000_000)

    def test_token_amount_is_dropped_and_cash_falls_back_to_assets(self):
        text = 'תמורה של 1 מיליון ש"ח, רווח של 640 מיליון ש"ח, תקבול של 100 מיליון ש"ח'
        items = cards.quantify(self.card, [impact(metric="deal_value", amount="1", amount_high=""), impact(amount="640", amount_high="")], text, [], FX)
        self.assertEqual([i["metric"] for i in items], ["net_profit"])
        card = {**self.card, "metrics": {k: v for k, v in self.card["metrics"].items() if k != "cfo"}}
        item = cards.quantify(card, [impact(metric="cash_flow", amount="100", amount_high="")], text, [], FX)[0]
        self.assertEqual((item["ratios"][0]["base"], round(item["pct"], 1)), ("assets", 1.1))

    def test_malformed_impacts_are_ignored(self):
        for bad in (None, "x", [1], [{}], [impact(metric="hype")], [impact(amount="הרבה")], [impact(what="")]):
            self.assertEqual(cards.quantify(self.card, bad, '640 מיליון ש"ח', [], FX), [])

    def test_results_only_for_the_same_period(self):
        text = cards.results_text(self.card, "דוח רבעון 3 לשנת 2026 - דוח iXBRL")
        self.assertIn("-1.6%", text)
        self.assertIn("+142.2%", text)
        for title in ("דוח רבעון 3 לשנת 2025", "דוח תקופתי ושנתי לשנת 2026", "עסקה"):
            self.assertEqual(cards.results_text(self.card, title), "")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(":memory:")
        self.addCleanup(self.state.db.close)
        self.card = cards.build(FOOD, DETAILS)

    def save(self, issuer="746", card=None, updated=None):
        card = card or self.card
        with self.state.db:
            self.state.db.execute("INSERT OR REPLACE INTO company_cards VALUES (?,?,?,?,?)",
                                  (issuer, card["name"], updated or time.time(), 0, json.dumps(card, ensure_ascii=False)))

    def test_fresh_card_is_reused_and_failure_keeps_the_old_one(self):
        self.save(updated=time.time() - 3600)
        with patch.object(cards, "_json", side_effect=AssertionError("network")) as api:
            self.assertEqual(cards.ensure(self.state.db, "746")["name"], "שטראוס גרופ")
            api.assert_not_called()
            self.assertEqual(cards.ensure(self.state.db, "746", 60)["name"], "שטראוס גרופ")
            self.assertIsNone(cards.ensure(self.state.db, "999"))
            self.assertIsNone(cards.ensure(self.state.db, "../x"))

    def test_background_refresh_takes_each_company_once(self):
        with self.state.db:
            self.state.db.executemany("INSERT INTO company_reports VALUES (?,?,'[]','material','s')", [("1", "746"), ("2", "662"), ("3", "746")])
        with patch.object(cards, "rates"), patch.object(cards, "_json", side_effect=lambda u: FOOD if "financials" in u else DETAILS) as api:
            for _ in range(5):
                cards.refresh_one(self.state)
        self.assertEqual(api.call_count, 4)
        self.assertEqual({k:v for k,v in cards.status(self.state.db).items() if k != "quality"}, {"cards": 2, "fresh": 2, "events": 0, "reports": 6, "kpis": 0})

    def test_old_format_card_is_rebuilt_and_every_report_period_is_kept(self):
        self.save(card={k: v for k, v in self.card.items() if k != "v"})
        with patch.object(cards, "_json", side_effect=lambda u: FOOD if "financials" in u else DETAILS):
            self.assertEqual(cards.ensure(self.state.db, "746")["v"], cards.FORMAT)
        rows = {p: json.loads(v) for p, v in self.state.db.execute("SELECT period,payload FROM card_reports")}
        self.assertEqual(sorted(rows), ["2025-09", "2025-12", "2026-09"])
        self.assertEqual(rows["2026-09"]["expenses"], (5722000 - 1026000) * 1000)
        self.assertEqual(rows["2025-12"]["assets"], 8_816_000_000)
        # The 2025 report's own figures are not replaced by next year's comparatives.
        with self.state.db:
            self.state.db.execute("UPDATE card_reports SET payload='{}' WHERE period='2025-09'")
        with patch.object(cards, "_json", side_effect=lambda u: FOOD if "financials" in u else DETAILS):
            cards.ensure(self.state.db, "746", 0)
        self.assertEqual(self.state.db.execute("SELECT payload FROM card_reports WHERE period='2025-09'").fetchone()[0], "{}")
        self.assertIn("09.2026: הכנסות 5.72 מיליארד ₪, הוצאות 4.7 מיליארד ₪", cards.lookup(self.state.db, "שטראוס"))

    KPI_TEXT = ('ליום 30.6.2026 צבר ההזמנות של הקבוצה 2,400 מיליון ש"ח (31.12.2025: 2,100 מיליון ש"ח). '
                'הצבר הבשל כולל 6,100 MW. הספק מחובר 2,000 MW')

    def fact(self, **changes):
        return {"metric": "צבר הזמנות", "value": '2,400 מיליון ש"ח', "period": "30.6.2026", "scope": "מאוחד", "source": "d", "page": "3", **changes}

    def test_half_year_report_saves_backlog_and_later_filing_is_a_share_of_it(self):
        saved = cards.save_kpis(self.state.db, "746", "7", "דוח חצי שנתי לשנת 2026", [
            self.fact(value='2,100 מיליון ש"ח', period="31.12.2025"), self.fact(),
            self.fact(metric="צבר בשל", value="6,100 MW"), self.fact(metric="הספק מחובר", value="2,000 MW")], self.KPI_TEXT)
        self.assertEqual(saved, ["backlog", "mature", "mw"])
        kept = cards.kpis(self.state.db, "746")
        self.assertEqual({k: (v["value"], v["period"]) for k, v in kept.items()},
                         {"backlog": (2.4e9, "2026-06"), "mature_mw": (6100, "2026-06"), "mw": (2000, "2026-06")})
        order = cards.quantify(self.card, [impact(metric="backlog", amount="240", amount_high="")], '240 מיליון ש"ח', [], FX, kept)[0]
        self.assertEqual((order["pct"], order["ratios"][0]["label"]), (10, "מצבר ההזמנות (06.2026)"))
        plant = cards.quantify(self.card, [impact(metric="capacity_mw", amount="610", amount_high="", currency="", scale="one")],
                               "פרויקט של 610 MW", [], FX, kept)[0]
        self.assertEqual([(r["base"], r["pct"]) for r in plant["ratios"]], [("mw", 30.5), ("mature_mw", 10)])
        self.assertIn("צבר בשל: 6,100 MW (06.2026)", cards.card_text(self.state.db, "746", self.card))

    def test_doubtful_kpis_are_not_saved(self):
        def save(title="דוח רבעון 2 לשנת 2026", **changes):
            return cards.save_kpis(self.state.db, "746", "7", title, [self.fact(**changes)], self.KPI_TEXT)
        for changes in ({"value": '2,500 מיליון ש"ח'}, {"value": "2,400 מיליון דולר"}, {"period": "31.12.2025"}, {"period": "תחזית 2026"},
                        {"scope": 'מגזר ארה"ב'}, {"metric": "צבר בשל", "value": "6,100 MWh"}, {"title": "עסקה"},
                        {"metric": "EBITDA"}, {"period": "31.12.2026"}):
            self.assertEqual(save(**changes), [], changes)
        self.assertEqual(save(), ["backlog"])

    def test_newer_report_wins(self):
        for title, value in (("דוח רבעון 2 לשנת 2026", "2,400"), ("דוח תקופתי ושנתי לשנת 2025", "2,100")):
            when = "30.6.2026" if "2026" in title else "31.12.2025"
            cards.save_kpis(self.state.db, "746", "7", title, [self.fact(value=value + ' מיליון ש"ח', period=when)], self.KPI_TEXT)
        self.assertEqual(cards.kpis(self.state.db, "746")["backlog"]["value"], 2.4e9)

    def test_exchange_rates_are_cached_and_expire(self):
        answer = {"exchangeRates": [{"key": k, "currentExchangeRate": v, "unit": 1, "lastUpdate": "2026-12-24T13:21:06Z"}
                                    for k, v in (("USD", 3.309), ("EUR", 3.5368), ("JPY", 2.0))]}
        with patch.object(cards, "_json", return_value=answer) as api:
            self.assertEqual(cards.rates(self.state.db)["USD"], 3.309)
            cards.rates(self.state.db)
            self.assertEqual(api.call_count, 1)
        with patch.object(cards, "_json", side_effect=ValueError), patch.object(cards.time, "time", return_value=time.time() + 11 * 86400):
            self.assertEqual(cards.rates(self.state.db), {"ILS": 1.0})

    def test_history_shows_what_happened_after_the_event(self):
        items = cards.quantify(self.card, [impact(what="הסכם אספקה", metric="revenue", amount="800", amount_high="", timing="annual")],
                               '800 מיליון ש"ח', [], FX)
        cards.record(self.state.db, "10", "746", self.card, items, "material")
        self.assertNotIn("עד 20", cards.history(self.state.db, "746")[0])
        later = f"{time.gmtime().tm_year + 1}-12"
        with self.state.db:
            self.state.db.execute("INSERT INTO card_periods VALUES ('746',?,?)", (later, json.dumps({"revenue": 7_729_000_000 * 1.08})))
        line = cards.history(self.state.db, "746")[0]
        self.assertIn("הסכם אספקה, 10% מההכנסות", line)
        self.assertIn(f"עד {later} הכנסות ב-12 חודשים: +8.0%", line)

    def test_standing_needs_enough_events(self):
        items = cards.quantify(self.card, [impact()], '630-650 מיליון ש"ח', [], FX)
        for n in range(8):
            self.assertIsNone(cards.rank(self.state.db, items, "תעשיה", "x"))
            small = [{**items[0], "pct": float(n), "ratios": [{**items[0]["ratios"][0], "pct": float(n)}]}]
            cards.record(self.state.db, str(n), "1", self.card, small, "material")
        self.assertEqual(cards.rank(self.state.db, items, "תעשיה", "x"), (100, 8))

    def test_owner_command_returns_the_card(self):
        subscribers.init(self.state.db)
        self.save()
        self.save("747", {**self.card, "name": "שטראוס אחרת"})
        def ask(chat, text):
            with self.state.db:
                self.state.db.execute("DELETE FROM subscriber_messages")
                subscribers.handle(self.state.db, {"update_id": 1, "message": {
                    "date": time.time() + 9, "chat": {"id": chat, "type": "private"}, "from": {"id": chat}, "text": text}}, "1")
            return [t for (t,) in self.state.db.execute("SELECT text FROM subscriber_messages")]
        self.assertIn("רווח נקי לבעלי המניות ב-12 חודשים: 798 מיליון ₪", ask(1, "/card שטראוס גרופ")[0])
        self.assertIn("נמצאו כמה חברות", ask(1, "/card שטראוס")[0])
        self.assertIn("אין עדיין כרטיס", ask(1, "/card לא קיימת")[0])
        self.assertIn("יש לכתוב שם", ask(1, "/card")[0])
        self.assertEqual(ask(2, "/card שטראוס גרופ"), [])


class EvaluateTests(unittest.TestCase):
    GAIN = 'החברה השלימה את המימוש וצפויה לרשום רווח הון המוערך בכ-630-650 מיליון ש"ח בגין מדידה מחדש'

    def setUp(self):
        self.state = main.State(":memory:")
        self.addCleanup(self.state.db.close)
        with self.state.db:
            self.state.db.execute("INSERT INTO jobs(id,subject,url) VALUES ('5','שטראוס גרופ-השלמת אופציה','u')")
            self.state.db.execute("INSERT INTO meta VALUES ('fx',?)", (json.dumps({**FX, "at": time.time(), "tried": time.time()}),))
        self.answer = {"decision": "material", "duplicate_of": "", "company": "x", "title": "השלמת אופציה", "reported_at": "24.12.2026",
                       "summary": "השלמת מימוש", "importance": "חדש: איחוד לראשונה; ביחס לחברה: שינוי מבנה הפעילות; השפעה: רווח מדידה חד פעמי; תנאים: המימוש הושלם", "impact": "חיובי", "confidence": "גבוהה",
                       "missing": "", "sector": "מזון", "facts": [], "impacts": [impact()]}

    def evaluate(self):
        def collect(url, context):
            context.update(issuer="746", issuer_name="שטראוס גרופ", title="השלמת אופציה", published="2026-12-24")
            return ["d"], [{"text": "מקור: d"}, {"text": self.GAIN}]
        with patch.object(main, "collect_documents", side_effect=collect), \
                patch.object(cards, "_json", side_effect=lambda u: FOOD if "financials" in u else DETAILS), \
                patch.object(main, "analyze_with_backup", side_effect=lambda *a: json.loads(json.dumps(self.answer))) as model:
            result = main.evaluate(self.state, "5", "u", "m", "k")
            self.parts = [p.get("text", "") for p in model.call_args.args[1]]
            return result[0]

    def test_alert_carries_the_percentages_and_model_sees_the_card(self):
        a = self.evaluate()
        self.assertTrue(any(p.startswith("כרטיס חברה") and "13.18 מיליארד ₪" in p for p in self.parts))
        text = main.alert_text(a, "https://maya/5", [])
        self.assertIn("80% מהרווח הנקי ב-12 חודשים", text)
        self.assertNotIn("impacts", a)
        self.assertEqual(self.state.db.execute("SELECT rid,metric,decision FROM card_events").fetchall(), [("5", "net_profit", "material")])

    def test_periodic_report_saves_its_backlog(self):
        self.answer.update(title="דוח רבעון 3 לשנת 2026", impacts=[], facts=[
            {"metric": "צבר הזמנות", "value": '900 מיליון ש"ח', "period": "30.9.2026", "scope": "מאוחד", "source": "https://mayafiles.tase.co.il/test.htm", "page": "HTML", "quote": 'צבר ההזמנות מאוחד ליום 30.9.2026 הוא 900 מיליון ש"ח'}],
            economic_assessment="שינוי: גידול בצבר; מנגנון: הזמנות חדשות; היקף: 900 מיליון; תנאים: אין תנאים מיוחדים")
        def collect(url, context):
            context.update(issuer="746", issuer_name="שטראוס גרופ", title="דוח רבעון 3 לשנת 2026", published="2026-11-24")
            return ["https://mayafiles.tase.co.il/test.htm"], [{"text": "מקור: https://mayafiles.tase.co.il/test.htm"}, {"text": 'צבר ההזמנות מאוחד ליום 30.9.2026 הוא 900 מיליון ש"ח'}]
        with patch.object(main, "collect_documents", side_effect=collect), \
                patch.object(cards, "_json", side_effect=lambda u: FOOD if "financials" in u else DETAILS), \
                patch.object(main, "analyze_with_backup", side_effect=lambda *a: json.loads(json.dumps(self.answer))):
            main.evaluate(self.state, "5", "u", "m", "k")
        self.assertEqual(cards.kpis(self.state.db, "746")["backlog"]["value"], 9e8)

    def test_percentages_never_push_an_alert_over_the_telegram_limit(self):
        a = self.evaluate()
        a["summary"] = "א" * 3800
        text = main.alert_text(a, "https://maya/5", [])
        self.assertFalse("📐" in text)
        self.assertLessEqual(len(text.encode("utf-16-le")) // 2, 4096)

    def test_large_verified_effect_gets_one_second_look(self):
        self.answer["decision"] = "not_material"
        with self.assertRaises(main.WorkDeferred):
            self.evaluate()
        self.assertIn("80%", self.state.get("economic_review:5"))
        self.answer["economic_assessment"] = "שינוי: רווח חד פעמי; מנגנון: מדידה מחדש; היקף: 640 מיליון; תנאים: הושלמו במלואם"
        self.assertEqual(self.evaluate()["decision"], "not_material")

    def test_amount_taken_from_the_card_is_rejected(self):
        self.answer["impacts"] = [impact(metric="deal_value", amount="13.18", amount_high="", scale="billion")]
        self.assertNotIn("quant", self.evaluate())

    def test_analysis_survives_without_a_card(self):
        with patch.object(cards, "ensure", return_value=None):
            a = self.evaluate()
        self.assertEqual(a["decision"], "material")
        self.assertNotIn("📐", main.alert_text(a, "https://maya/5", []))

    def test_model_answer_keeps_impacts_through_validation(self):
        checked = main.checked_result(json.loads(json.dumps(self.answer)), [], {})
        self.assertEqual(checked["impacts"][0]["amount"], "630")
        self.answer.pop("impacts")
        self.assertEqual(main.checked_result(dict(self.answer), [], {})["impacts"], [])


if __name__ == "__main__":
    unittest.main()
