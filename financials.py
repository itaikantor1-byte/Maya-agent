"""Full financial profile for each company, from the structured (i)XBRL file attached to its latest financial report.

Maya's free company API has the income statement only. The XBRL of a quarterly or annual report also carries
depreciation and amortisation, cash, bank loans, bonds and leases. From them this module computes, without AI:
EBITDA (year to date and last 12 months), net financial debt, enterprise value, EV/EBITDA and leverage.
Every number is a reported figure or plain arithmetic on reported figures; nothing is estimated.
"""
import json
import logging
import re
import time
from datetime import date, datetime

import requests

LOG = logging.getLogger("maya")
VERSION = "company-financials-v1"
LIST_URL = "https://maya.tase.co.il/api/v1/reports/companies"
REPORT_URL = "https://maya.tase.co.il/api/v1/reports/"
DOC_HOST = "mayafiles.tase.co.il"
MAX_BYTES = 30 * 1024 * 1024
REFRESH_DAYS = 100  # a new quarterly report is due within about three months
HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}

DA = ("AdjustmentsForDepreciationAndAmortisationExpense", "DepreciationAndAmortisationExpense",
      ("AdjustmentsForDepreciationExpense", "AdjustmentsForAmortisationExpense"),
      ("DepreciationExpense", "AmortisationExpense"),
      "AdjustmentsForDepreciationExpense", "DepreciationExpense")
FLOWS = {"revenue": ("Revenue",), "operating": ("ProfitLossFromOperatingActivities",), "da": DA,
         "cfo": ("CashFlowsFromUsedInOperatingActivities",),
         "capex": (("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities"),
                   "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"),
         "finance_cost": ("FinanceCosts",)}
CASH = ("CashAndCashEquivalents", "ShorttermDepositsNotClassifiedAsCashEquivalents", "CurrentDepositsNotClassifiedAsCashEquivalents")
NCI = ("NoncontrollingInterests",)
ASSOCIATES = ("InvestmentsAccountedForUsingEquityMethod",
              ("InvestmentsInAssociatesAccountedForUsingEquityMethod", "InvestmentsInJointVenturesAccountedForUsingEquityMethod"),
              "InvestmentsInAssociatesAccountedForUsingEquityMethod", "InvestmentsInJointVenturesAccountedForUsingEquityMethod")
LEASES = (("CurrentLeaseLiabilities", "NoncurrentLeaseLiabilities"), "LeaseLiabilities", "NoncurrentLeaseLiabilities", "CurrentLeaseLiabilities")
DEBT_NAME = re.compile(r"Borrowings|LoansReceived|BankLoans|BondsIssued|Debentures|NotesAndDebentures|CommercialPaper|LoansFromBanks|Bonds$", re.I)
NOT_DEBT = re.compile(r"Lease|Receivable|MadeTo|Given|Granted|Proceeds|Repayment|Interest(?!Bearing)|Cost|Expense|Income|Held|Investment|Asset|FairValue|Adjustment|Increase|Decrease", re.I)
UNIT = {"ILS": "ILS", "USD": "USD", "EUR": "EUR", "GBP": "GBP"}


def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS card_fin(issuer TEXT PRIMARY KEY, rid TEXT, period TEXT, currency TEXT, "
               "payload TEXT, saved REAL, tried REAL)")


# ---------- reading the numbers ----------

CONTEXT = re.compile(rb"<(?:xbrli:)?context\b[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</(?:xbrli:)?context>", re.S)
UNIT_RE = re.compile(rb"<(?:xbrli:)?unit\b[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</(?:xbrli:)?unit>", re.S)
IX_FACT = re.compile(rb"<ix:nonFraction\b([^>]*)>(.*?)</ix:nonFraction>", re.S)
XBRL_FACT = re.compile(rb"<([A-Za-z][\w\-]*):(\w+)\b([^>]*\bcontextRef=\"[^\"]+\"[^>]*)>([^<]*)</\1:\2>")
ATTR = re.compile(rb"([\w:\-]+)=\"([^\"]*)\"")
TAG = re.compile(rb"<[^>]+>")


def _date(text):
    try:
        return date.fromisoformat(text.decode().strip()[:10])
    except (ValueError, AttributeError):
        return None


def _contexts(data):
    contexts = {}
    for cid, body in CONTEXT.findall(data):
        if re.search(rb"<(?:xbrli:)?(?:segment|scenario)\b", body):
            continue  # a segment, project or other dimension: not the group figure
        start = re.search(rb"<(?:xbrli:)?startDate>([^<]+)<", body)
        end = re.search(rb"<(?:xbrli:)?endDate>([^<]+)<", body)
        instant = re.search(rb"<(?:xbrli:)?instant>([^<]+)<", body)
        if instant:
            contexts[cid] = (None, _date(instant[1]))
        elif start and end:
            contexts[cid] = (_date(start[1]), _date(end[1]))
    return {k: v for k, v in contexts.items() if v[1]}


def _number(text, fmt):
    text = TAG.sub(b"", text).decode("utf-8", "replace").strip().replace("\u00a0", "").replace(" ", "")
    if text in ("", "-", "—", "–") or "zero" in fmt or "fixed-zero" in fmt:
        return 0.0
    if "comma-decimal" in fmt or "numcommadecimal" in fmt:
        text = text.replace(".", "").replace(",", ".")
    else:
        text = text.replace(",", "")
    text = text.strip("()")
    try:
        return float(text)
    except ValueError:
        return None


def parse(data):
    """{'concept': [(value, start, end, in_balance_sheet)], ...} and the currency, from XBRL or inline XBRL bytes."""
    contexts = _contexts(data)
    units = {uid.decode(): (re.search(rb"measure>\s*(?:\w+:)?(\w+)\s*<", body) or [b"", b""])[1].decode() for uid, body in UNIT_RE.findall(data)}
    facts, currencies = {}, {}

    def add(name, ctx, unit, value, in_bs):
        if value is None or ctx not in contexts:
            return
        start, end = contexts[ctx]
        facts.setdefault(name, []).append((value, start, end, in_bs))
        cur = UNIT.get(units.get(unit, ""))
        if cur:
            currencies[cur] = currencies.get(cur, 0) + 1

    for attrs, body in IX_FACT.findall(data):
        a = {k.decode(): v.decode() for k, v in ATTR.findall(attrs)}
        name = a.get("name", "").split(":")[-1]
        value = _number(body, a.get("format", ""))
        if value is None:
            continue
        value *= 10 ** int(a.get("scale", "0") or 0)
        if a.get("sign") == "-":
            value = -value
        add(name, a.get("contextRef", "").encode(), a.get("unitRef", ""), value, "_BS_" in a.get("id", ""))
    if not facts:
        for _prefix, name, attrs, text in XBRL_FACT.findall(data):
            a = {k.decode(): v.decode() for k, v in ATTR.findall(attrs)}
            if "unitRef" not in a:
                continue
            try:
                value = float(text.decode().strip())
            except ValueError:
                continue
            add(name.decode(), a["contextRef"].encode(), a["unitRef"], value, False)
    currency = max(currencies, key=currencies.get) if currencies else ""
    return facts, currency


# ---------- choosing periods ----------

def _months(start, end):
    return (end - start).days / 30.44 if start and end else 0


def periods(facts):
    """The report date, and its year-to-date, same-period-last-year and last-full-year durations."""
    ends = [end for rows in facts.values() for _, start, end, _ in rows if start]
    instants = [end for rows in facts.values() for _, start, end, _ in rows if not start]
    if not ends and not instants:
        return None
    report = max(instants or ends)
    durations = {(s, e) for rows in facts.values() for _, s, e, _ in rows if s}
    current = max((d for d in durations if d[1] == report), key=lambda d: _months(*d), default=None)
    if not current:
        return None
    prior = max((d for d in durations if abs((d[1] - report).days + 365) <= 5
                 and abs(_months(*d) - _months(*current)) < 1), key=lambda d: _months(*d), default=None)
    annual = max((d for d in durations if 11 <= _months(*d) <= 13 and d[1] < report), key=lambda d: d[1], default=None)
    return {"report": report, "current": current, "prior": prior, "annual": annual}


def _value(facts, names, when, instant=False, balance_sheet_only=False):
    """First concept, or all-of-a-tuple of concepts, reported for that period."""
    for option in names:
        group = option if isinstance(option, tuple) else (option,)
        total, found = 0.0, True
        for name in group:
            rows = [v for v, s, e, bs in facts.get(name, ())
                    if (s is None if instant else (s, e) == when) and (e == when if instant else True)
                    and (bs or not balance_sheet_only)]
            if not rows:
                found = False
                break
            total += rows[0]
        if found:
            return total
    return None


def debt(facts, report):
    """Bank loans, bonds and other borrowings on the balance sheet (leases apart)."""
    on_bs = any(bs for rows in facts.values() for *_, bs in rows)
    total, lines = 0.0, []
    for name, rows in facts.items():
        if not DEBT_NAME.search(name) or NOT_DEBT.search(name):
            continue
        values = [v for v, s, e, bs in rows if s is None and e == report and (bs or not on_bs)]
        if values and values[0] > 0:
            total += values[0]
            lines.append(name)
    if not on_bs:
        # Without statement positions a total and its parts may both be tagged: use the totals only.
        parts = {"Borrowings": ("CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", "NoncurrentPortionOfNoncurrentBorrowings")}
        if "Borrowings" in lines:
            for part in parts["Borrowings"]:
                if part in lines:
                    total -= _value(facts, (part,), report, instant=True) or 0
                    lines.remove(part)
    return (total if lines else None), lines


def profile(facts, currency):
    """Reported figures and plain arithmetic on them. Money is in full units of the report's currency."""
    p = periods(facts)
    if not p:
        return None
    out = {"report_date": p["report"].isoformat(), "months": round(_months(*p["current"])), "currency": currency}
    for key, names in FLOWS.items():
        cur = _value(facts, names, p["current"])
        if cur is None:
            continue
        if key in ("da", "capex", "finance_cost"):
            cur = abs(cur)
        row = {"ytd": cur}
        prior = _value(facts, names, p["prior"]) if p["prior"] else None
        annual = _value(facts, names, p["annual"]) if p["annual"] else None
        if key in ("da", "capex", "finance_cost"):
            prior, annual = (abs(x) if x is not None else None for x in (prior, annual))
        if out["months"] >= 12:
            row["ttm"] = cur
        elif prior is not None and annual is not None:
            row["ttm"] = annual + cur - prior
        if prior is not None:
            row["prior_ytd"] = prior
        out[key] = row
    if "operating" in out and "da" in out:
        ebitda = {k: out["operating"][k] + out["da"][k] for k in ("ytd", "ttm", "prior_ytd")
                  if k in out["operating"] and k in out["da"]}
        out["ebitda"] = ebitda
    cash = sum(v for v in (_value(facts, (n,), p["report"], instant=True) for n in CASH) if v)
    out["cash"] = cash or None
    gross, lines = debt(facts, p["report"])
    out["debt"], out["debt_lines"] = gross, lines
    out["leases"] = _value(facts, LEASES, p["report"], instant=True)
    out["nci"] = _value(facts, NCI, p["report"], instant=True)
    out["associates"] = _value(facts, ASSOCIATES, p["report"], instant=True)
    if gross is not None:
        out["net_debt"] = gross - (cash or 0)
    if "cfo" in out and "capex" in out and "ttm" in out["cfo"] and "ttm" in out["capex"]:
        out["fcf_ttm"] = out["cfo"]["ttm"] - out["capex"]["ttm"]
    return out


# ---------- finding and fetching the latest report ----------

def _attachments(rid):
    r = requests.get(REPORT_URL + str(rid), timeout=(10, 20), allow_redirects=False, headers={"Accept": "application/json"})
    if r.status_code != 200 or "json" not in r.headers.get("Content-Type", ""):
        raise ValueError("report HTTP " + str(r.status_code))
    return r.json().get("attachments") or []


def structured_url(attachments):
    """The inline XBRL of a financial report. Maya's separate .xbrl file is a short summary without the full
    statements (no depreciation, cash or debt), so it is not used."""
    for a in attachments:
        if a.get("fileType") == "ixbrl" and a.get("url"):
            url = "https://" + DOC_HOST + "/" + str(a["url"]).lstrip("/")
            if re.search(r"\.html?$", url, re.I):
                return url
    return None


def latest_report(company_id, now=None, windows=6, pause=1.3):
    """(report id, XBRL url) of the company's newest report carrying structured financial data, or (None, None).

    Maya's list returns the 30 newest reports of a range, so it is read in two-month ranges going back a year."""
    now = now or datetime.now()
    end = now
    for _ in range(windows):
        start = datetime.fromordinal(end.toordinal() - 61)
        body = {"pageNumber": 1, "companyId": int(company_id),
                "fromDate": start.strftime("%Y-%m-%dT00:00:00"), "toDate": end.strftime("%Y-%m-%dT23:59:59")}
        r = requests.post(LIST_URL, json=body, timeout=(10, 20), allow_redirects=False, headers=HEADERS)
        if r.status_code != 200:
            raise ValueError("list HTTP " + str(r.status_code))
        for row in r.json():
            url = structured_url(row.get("attachments") or [])
            if url:
                return str(row["id"]), url
        end = start
        time.sleep(pause)
    return None, None


def download(url):
    parts = re.match(r"https://([^/]+)/", url or "")
    if not parts or parts[1] != DOC_HOST:
        raise ValueError("non-official URL")
    with requests.get(url, timeout=(10, 60), stream=True, allow_redirects=False) as r:
        if r.status_code != 200:
            raise ValueError("document HTTP " + str(r.status_code))
        chunks, size = [], 0
        for chunk in r.iter_content(262144):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("document too large")
            chunks.append(chunk)
    return b"".join(chunks)


def save(db, issuer, rid, data):
    facts, currency = parse(data)
    result = profile(facts, currency)
    if not result or not currency:
        raise ValueError("no structured figures")
    with db:
        db.execute("INSERT OR REPLACE INTO card_fin VALUES (?,?,?,?,?,?,?)",
                   (str(issuer), str(rid), result["report_date"], currency, json.dumps(result), time.time(), time.time()))
    LOG.info("Company financials saved issuer=%s report=%s date=%s ebitda=%s net_debt=%s",
             issuer, rid, result["report_date"], "ttm" in result.get("ebitda", {}), result.get("net_debt") is not None)
    return result


def load(db, issuer):
    try:
        row = db.execute("SELECT payload FROM card_fin WHERE issuer=? AND payload IS NOT NULL", (str(issuer),)).fetchone()
    except Exception:
        return None
    return json.loads(row[0]) if row else None


def refresh_one(state):
    """Background upkeep, one company per call and only while no report is waiting for analysis.

    First any company whose newer periodic report the bot has already handled, then companies with no profile,
    then profiles older than about a quarter."""
    db = state.db
    init(db)
    if db.execute("SELECT 1 FROM jobs WHERE status='pending' LIMIT 1").fetchone():
        return
    now = time.time()
    row = db.execute(
        "SELECT c.issuer, f.rid FROM company_cards c LEFT JOIN card_fin f ON f.issuer=c.issuer "
        "WHERE c.payload IS NOT NULL AND c.issuer GLOB '[0-9]*' AND coalesce(f.tried,0)<? "
        "AND (f.payload IS NULL OR f.saved<? OR EXISTS (SELECT 1 FROM company_reports r JOIN jobs j ON j.id=r.id "
        "  WHERE r.issuer=c.issuer AND CAST(r.id AS INTEGER)>CAST(coalesce(f.rid,'0') AS INTEGER) "
        "  AND (j.subject LIKE '%רבעון%' OR j.subject LIKE '%שנתי%' OR j.subject LIKE '%תקופתי%' OR j.subject LIKE '%חצי%' OR j.subject LIKE '%iXBRL%'))) "
        "ORDER BY f.payload IS NOT NULL, coalesce(f.saved,0) LIMIT 1",
        (now - 86400, now - REFRESH_DAYS * 86400)).fetchone()
    if not row:
        return
    issuer = row[0]
    with db:
        db.execute("INSERT INTO card_fin(issuer,tried) VALUES (?,?) ON CONFLICT(issuer) DO UPDATE SET tried=excluded.tried",
                   (issuer, now))
    try:
        rid, url = latest_report(issuer)
        if not url:
            LOG.info("Company financials unavailable issuer=%s reason=no_structured_report", issuer)
            return
        save(db, issuer, rid, download(url))
    except Exception as exc:
        LOG.warning("Company financials not refreshed issuer=%s (%s)", issuer, type(exc).__name__)


def status(db):
    try:
        total, ebitda, ev = db.execute(
            "SELECT COUNT(payload), COALESCE(SUM(instr(payload,'\"ttm\"')>0),0), COALESCE(SUM(instr(payload,'\"net_debt\"')>0),0) "
            "FROM card_fin").fetchone()
    except Exception:
        return {}
    return {"profiles": total, "with_ttm_flows": ebitda, "with_net_debt": ev}


# ---------- derived measures and text ----------

FINANCIAL_BRANCH = re.compile(r"בנק|ביטוח|פיננס|שירותים פיננסיים|אשראי")
REAL_ESTATE = re.compile(r"נדל")


def measures(fin, card, fx):
    """Shekel figures: EBITDA (12 months), net debt, EV, EV/EBITDA, net debt/EBITDA. Only what the data supports."""
    if not fin or not card:
        return {}
    rate = fx.get(fin.get("currency")) or (1.0 if fin.get("currency") == "ILS" else None)
    if not rate:
        return {}
    branch = (card.get("branch") or "") + " " + (card.get("sub_branch") or "")
    result = {}
    ebitda = (fin.get("ebitda") or {}).get("ttm")
    usable = ebitda is not None and not FINANCIAL_BRANCH.search(branch) and not REAL_ESTATE.search(branch)
    if usable:
        result["ebitda"] = ebitda * rate
    if fin.get("net_debt") is not None and not FINANCIAL_BRANCH.search(branch):
        result["net_debt"] = fin["net_debt"] * rate
        # Consolidated EBITDA includes 100% of subsidiaries: add the minority's share (book value) to EV,
        # and take out investments accounted for by the equity method, whose profit is outside EBITDA.
        nci = fin.get("nci")
        if nci is not None:
            nci *= rate
        else:
            card_nci = (card.get("metrics") or {}).get("nci", {}).get("current")
            card_rate = 1.0 if card.get("currency") == "ILS" else fx.get(card.get("currency"))
            nci = card_nci * card_rate if card_nci is not None and card_rate else None
        if nci and nci > 0:
            result["nci"] = nci
        if fin.get("associates") and fin["associates"] > 0:
            result["associates"] = fin["associates"] * rate
        if card.get("market_cap"):
            result["ev"] = card["market_cap"] + result["net_debt"] + result.get("nci", 0) - result.get("associates", 0)
            if usable and ebitda > 0:
                result["ev_ebitda"] = result["ev"] / result["ebitda"]
        if usable and ebitda > 0:
            result["net_debt_ebitda"] = result["net_debt"] / result["ebitda"]
    return result


def from_report_figures(card, rows, fx):
    """The same profile from figures the model read in a PDF financial report and the code found in its text.

    rows: (kpi, period 'YYYY-MM', value, currency). Used when the company files no inline XBRL."""
    def shekels(value, currency):
        rate = 1.0 if currency == "ILS" else fx.get(currency)
        return value * rate if rate else None
    table = {}
    for kpi, period, value, currency in rows:
        amount = shekels(value, currency)
        if amount is not None:
            table[kpi, period] = amount
    balance = [p for k, p in table if k in ("cash", "debt", "leases", "da", "bank_loans", "bonds")]
    if not balance:
        return None
    period = max(balance)
    year, month = int(period[:4]), int(period[5:])
    out = {"report_date": period, "months": month, "currency": "ILS", "source": "דוח כספי"}
    cur, prior, annual = table.get(("da", period)), table.get(("da", f"{year - 1}-{month:02d}")), table.get(("da", f"{year - 1}-12"))
    if cur is not None:
        da = {"ytd": cur}
        if month == 12:
            da["ttm"] = cur
        elif prior is not None and annual is not None:
            da["ttm"] = annual + cur - prior
        out["da"] = da
        operating = ((card or {}).get("metrics") or {}).get("operating") or {}
        rate = 1.0 if (card or {}).get("currency") == "ILS" else fx.get((card or {}).get("currency"))
        if "ttm" in da and rate and card.get("period") == period and operating.get("basis") == "ttm" \
                and operating.get("annual") is not None:
            out["ebitda"] = {"ttm": operating["annual"] * rate + da["ttm"]}
    for key in ("cash", "debt", "leases", "associates"):
        if (key, period) in table:
            out[key] = table[key, period]
    parts = [table[k, period] for k in ("bank_loans", "bank_loans_current", "bonds", "bonds_current") if (k, period) in table]
    if "debt" not in out and parts:
        out["debt"] = sum(parts)
    if out.get("debt") is not None:
        out["net_debt"] = out["debt"] - (out.get("cash") or 0)
    return out


def text_lines(fin, card, fx, money):
    """Lines for the company card shown to the model and to /card."""
    if not fin:
        return []
    symbol = {"ILS": "₪", "USD": "$", "EUR": "€", "GBP": "£"}.get(fin.get("currency"), "")
    when = ".".join(reversed(fin["report_date"].split("-")))
    source = fin.get("source") or "דוח ה-XBRL"
    lines = [f"נתונים מ{source} האחרון ({when}, {fin.get('months', '?')} חודשים מתחילת השנה):"]
    m = measures(fin, card, fx)
    for key, label in (("da", "פחת והפחתות"), ("ebitda", "EBITDA (רווח תפעולי + פחת והפחתות)"),
                       ("cfo", "תזרים מפעילות שוטפת"), ("capex", "השקעות ברכוש קבוע ובלתי מוחשי")):
        row = fin.get(key) or {}
        if key == "ebitda" and "ebitda" not in m:
            continue  # banks, insurers and real estate: not a meaningful measure
        if "ttm" in row:
            lines.append(f"• {label} ב-12 חודשים: {money(row['ttm'], symbol)}")
        elif "ytd" in row:
            lines.append(f"• {label} מתחילת השנה: {money(row['ytd'], symbol)}")
    if fin.get("fcf_ttm") is not None:
        lines.append(f"• תזרים חופשי (תזרים שוטף פחות השקעות) ב-12 חודשים: {money(fin['fcf_ttm'], symbol)}")
    for key, label in (("cash", "מזומנים ופיקדונות קצרים"), ("debt", "חוב פיננסי (בנקים ואג\"ח, ללא חכירות)"),
                       ("leases", "התחייבויות חכירה"), ("net_debt", "חוב פיננסי נטו")):
        if fin.get(key) is not None:
            lines.append(f"• {label}: {money(fin[key], symbol)}")
    if "nci" in m:
        lines.append(f"• זכויות שאינן מקנות שליטה (ערך במאזן): {money(m['nci'])}")
    if "associates" in m:
        lines.append(f"• השקעות בחברות כלולות (שווי מאזני): {money(m['associates'])}")
    if "ev" in m:
        parts = "שווי שוק + חוב נטו" + (" + זכויות שאינן מקנות שליטה" if "nci" in m else "") \
            + (" − השקעות בחברות כלולות" if "associates" in m else "")
        lines.append(f"• שווי פעילות (EV = {parts}): {money(m['ev'])}")
    if "ev_ebitda" in m:
        lines.append(f"• EV/EBITDA: {m['ev_ebitda']:.1f}")
    if "net_debt_ebitda" in m:
        lines.append(f"• חוב נטו ל-EBITDA: {m['net_debt_ebitda']:.1f}")
    branch = (card or {}).get("branch", "") or ""
    if REAL_ESTATE.search(branch):
        lines.append("• בנדל\"ן הרווח התפעולי כולל שערוכים, ולכן EBITDA ו-EV/EBITDA לא מחושבים.")
    if FINANCIAL_BRANCH.search(branch):
        lines.append("• בבנקים, בביטוח ובחברות אשראי חוב ו-EBITDA אינם מדד רלוונטי ולא מחושבים.")
    return lines
