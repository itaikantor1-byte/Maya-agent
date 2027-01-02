"""Source-backed company memory and publication checks. No network, model calls or delivery.

The checks establish traceability, not truth or investment accuracy. Missing evidence
is never interpreted as zero or as proof of immateriality.
"""
import json
import re
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

VERSION = "company-quality-v1.10"
FACT_FIELDS = ("metric", "value", "period", "scope", "source", "page", "quote")
EVENT_FIELDS = ("name", "stage", "previous_report", "source", "page", "quote")
STAGES = {
    "announced": ("הוכרז", r"הודיע|הודעה|מזכר הבנות|משא ומתן"),
    "signed": ("נחתם", r"נחתם|חתמה|התקשרה|חתימת"),
    "financed": ("הושלם מימון", r"הושלמה הסגירה הפיננסית|הושלם המימון|סגירה פיננסית הושלמה"),
    "completed": ("הושלם", r"הושלמה|הושלם|השלימה|השלימו"),
    "operating": ("החל לפעול", r"הפעלה מסחרית|החל לפעול|החלה לפעול|החלה ההפעלה"),
    "cancelled": ("בוטל", r"בוטל|ביטלה|ביטול ההסכם"),
    "delayed": ("נדחה", r"נדחה|עיכוב|דחיית"),
}
POLICY = '''
בקרת איכות וקשר לחברה:
בשדות source של facts ו-event העתק את כתובת ה-URL המלאה והמדויקת משורת "מקור: " של המסמך בקלט, ללא המילה מקור, ללא שם קובץ בלבד וללא כתובת אתר המופיעה בתוך הדוח. quote יועתק מאותו מסמך ו-page מאותו עמוד. מקור שלא נכלל בקלט אינו קביל.
ב-facts כלול עד 20 עובדות מספריות מרכזיות מהמקור הנוכחי, לרבות נתוני השוואה, ועוד 3–5 מדדים ענפיים אם פורסמו. לכל עובדה השדות metric,value,period,scope,source,page,quote. quote הוא קטע קצר ומדויק מהמקור (עד 500 תווים), לא הסבר שלך. page הוא מספר עמוד PDF לפי הסימון בקלט, או HTML במסמך HTML. יש לשמר את כותרות הטבלה הקובעות יחידות ותקופה. אל תמציא ציטוט. שמור נתונים של מגזר/פרויקט בנפרד מהמאוחד. תחזית תסומן בשם המדד ובתקופת יעד.
כל סכום, שיעור והספק מרכזיים בתקציר ובנימוק חייבים להיתמך בעובדה מצוטטת או בנתון הבסיס הרשמי שסופק. אל תחשב אחוזי גודל או צמיחה בטקסט: הקוד מחשב השוואות כאשר יש בסיס עקבי. אחוז שפורסם במקור מותר עם עובדה מצוטטת. אין להמיר מטבע בטקסט או להשתמש בנתון היסטורי כאילו הוא חדש. נתון שלא ניתן לאמת יושמט מהקביעה ויצוין כחסר אם דרוש להבנתה.
importance של התראה מהותית יכיל ארבעה חלקים קצרים עם התוויות: חדש: מה נוסף לעומת המידע הקודם; ביחס לחברה: מדד ההשוואה הרלוונטי או החסר; השפעה: מנגנון אפשרי על פעילות/רווח/תזרים והטווח בזמן; תנאים: מה טרם הושלם והסיכון העיקרי. אלו עובדות ומסקנות ציבוריות עם אסמכתאות, לא תהליך חשיבה. אין להסתפק ב"עסקה משמעותית" או בכותרת. אין להסיק מהותיות מסף אחוזים אוניברסלי.
הסכם פיתוח משותף או מוצר/טכנולוגיה חדשים מחייבים בחינה של התועלת האסטרטגית והקשר לפעילות החברה, גם כאשר ההזמנה הראשונית קטנה. לפני פסילה סכם ב-economic_assessment ראיות ומסקנה בארבעת הסעיפים שינוי, מנגנון, היקף ותנאים, לרבות פוטנציאל מסחור ומה שלא הוכח. אין להפוך כל הסכם פיתוח למהותי אוטומטית. אל תקזז הכנסה מהזמנה מול השקעה חוזרת או מו"פ כדי לקבוע שרווח או תזרים נוטרלו: סכומים שווים אינם מוכיחים עלות, טיפול חשבונאי או מועדי תשלום זהים. הפרד הזמנה, הכנסה שתוכר, רווח, השקעה ותזרים ואת התקופות של כל אחד.
למעקב עסקאות/פרויקטים ניתן להוסיף event עם name (שם הנכס/פרויקט הייחודי כפי שמופיע במקור), stage (announced/signed/financed/completed/operating/cancelled/delayed), previous_report (מזהה מהמעקב שסופק או ריק), source,page,quote. כל השדות מחרוזות. מלא רק אם המקור מאמת את השלב שכבר הושג. צפוי להסתיים אינו הושלם. אל תחבר פרויקטים לפי דמיון בלבד. מעקב היסטורי אינו הוכחה שהודעה נמסרה; רק רשימת ההתראות שנמסרו מאפשרת duplicate. שלב חדש יכול להיות מידע חדש גם כשהעסקה מוכרת.
'''


DIRECTION_MARKS = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def normalized(text):
    text = DIRECTION_MARKS.sub("", str(text or ""))
    return " ".join(text.replace("״", '"').replace("׳", "'").replace("־", "-").replace("−", "-").split())


def official(url):
    try:
        u = urlsplit(url)
        return (u.scheme == "https" and u.hostname == "mayafiles.tase.co.il"
                and not u.username and not u.password and not u.query and u.port in (None, 443)
                and u.path.lower().endswith((".pdf", ".htm", ".html")))
    except (ValueError, TypeError):
        return False


def pages(parts):
    """Index only source-tagged text, called before historical/model instructions are added."""
    result, source = {}, ""
    for part in parts:
        body = part.get("text", "")
        if body.startswith("מקור: "):
            source = body[6:].strip()
        elif body and official(source):
            match = re.match(r"עמוד (\d+)\s*\n", body)
            page = match[1] if match else ("HTML" if not source.lower().endswith(".pdf") else "1")
            result.setdefault((source, page), "")
            result[source, page] += "\n" + body[match.end():] if match else "\n" + body
    return result


NUMBER = r"-?\d[\d,]*(?:\.\d+)?"
SCALE = {"": Decimal(1), "אלף": Decimal(1000), "אלפי": Decimal(1000), "מיליון": Decimal(10**6),
         "מיליוני": Decimal(10**6), "מיליארד": Decimal(10**9), "thousand": Decimal(1000),
         "million": Decimal(10**6), "billion": Decimal(10**9)}
AMOUNT = re.compile(r"(?<![\d.])(" + NUMBER + r")\s*(אלפי|אלף|מיליוני|מיליון|מיליארד|thousand|million|billion)?\s*"
                    r"(ש[\"']?ח|₪|שקלים|דולר(?:ים)?|US\$|\$|USD|ILS|NIS|אירו|יורו|€|EUR|GBP|£|MW[h]?|GW[h]?|%|מניות|ordinary shares|shares|דירות)(?![A-Za-z])", re.I)
PREFIX_AMOUNT = re.compile(
    r"(?<![\w.$€£₪%-])(?P<sign>-)?(?P<unit>US\$|USD|ILS|NIS|EUR|GBP|\$|€|£|₪|%)\s*"
    r"(?P<number>" + NUMBER + r")\s*"
    r"(?P<scale>אלפי|אלף|מיליוני|מיליון|מיליארד|thousand|million|billion)?"
    r"(?!\w|[,.]\d)", re.I)
PREFIX_RANGE = re.compile(
    r"(?<![\w.$€£₪%+\-])(?P<unit>US\$|USD|ILS|NIS|EUR|GBP|\$|€|£|₪)\s*"
    r"(?P<low>\d[\d,]*(?:\.\d+)?)[\-–](?P<high>\d[\d,]*(?:\.\d+)?)\s+"
    r"(?P<scale>אלפי|אלף|מיליוני|מיליון|מיליארד|thousand|million|billion)\b", re.I)
ALIASES = {"שח": "ILS", 'ש"ח': "ILS", "ש'ח": "ILS", "₪": "ILS", "שקלים": "ILS", "דולר": "USD",
           "דולרים": "USD", "$": "USD", "US$": "USD", "NIS": "ILS",
           "אירו": "EUR", "יורו": "EUR", "€": "EUR", "£": "GBP",
           "SHARES": "מניות", "ORDINARY SHARES": "מניות", "שקל חדש": "ILS"}
NAMED_FIELD_AMOUNT = re.compile(r"(?<!\w)(?P<unit>שקל חדש)\s*:\s*(?P<number>" + NUMBER + r")(?![\w,.])")


def quantities(text):
    text = DIRECTION_MARKS.sub("", str(text or ""))
    # Standalone Hebrew conjunction/preposition joiners are not minus signs:
    # ו-14,037, מ-2,742, ל-2,740, ב-100%, ש-50%, as well as כ-57 / לכ-18.86%.
    # Do not remove a hyphen inside a word or before a separately signed number;
    # a mathematical minus (U+2212), or a separate signed number, stays negative.
    text = re.sub(r"(?<!\w)(ו?[בלמ]?כ|ו?[בלמ]|ו|ש)[-־](?=\s*\d)", r"\1 ", text)
    text = normalized(text)
    # Maya reports can put an explicit positive sign after a share count.
    # Only this adjacent unit is recognized; ambiguous or negative signs stay.
    text = re.sub(r"(?<![\w.,+\-])(\d+(?:,\d{3})*(?:\.\d+)?)\+\s+(?=מניות\b)", r"\1 ", text)
    matches = [(m.span(1), m[1], m[2], m[3], "") for m in AMOUNT.finditer(text)]
    matches += [(m.span('number'), m['number'], None, m['unit'], '') for m in NAMED_FIELD_AMOUNT.finditer(text)]
    matches += [(m.span("number"), m["number"], m["scale"], m["unit"], m["sign"] or "")
                for m in PREFIX_AMOUNT.finditer(text)
                if not (m["unit"] == "%" and re.search(r"\d\s*$", text[:m.start()]))]
    # Explicit currency-prefixed, scaled ranges: €72-76 million. The scale
    # belongs to both endpoints. Do not treat a bare signed number as a range.
    for m in PREFIX_RANGE.finditer(text):
        try:
            if Decimal(m["low"].replace(",", "")) > Decimal(m["high"].replace(",", "")):
                continue
        except InvalidOperation:
            continue
        if re.match(r"\s*(?:US\$|USD|ILS|NIS|EUR|GBP|\$|€|£|₪|ש[\"']?ח|אירו|דולר)", text[m.end():], re.I):
            continue  # ambiguous/doubly specified currency stays unverified
        matches = [entry for entry in matches if not (m.start() <= entry[0][0] < m.end())]
        matches.extend((m.span(k), m[k], m["scale"], m["unit"], "") for k in ("low", "high"))
    found = {}
    for span, number, multiplier, raw_unit, sign in matches:
        try:
            if sign and number.startswith("-"):
                continue
            if raw_unit == "%" and multiplier:
                continue  # a scale word never defines percentage points
            scale = SCALE[multiplier.lower() if multiplier else ""]
            value = Decimal(sign + number.replace(",", "")) * scale
            unit = ALIASES.get(raw_unit, ALIASES.get(raw_unit.upper(), raw_unit.upper()))
            if unit in ("GW", "GWH"):
                value, scale, unit = value * 1000, scale * 1000, unit.replace("G", "M", 1)
            # Half of the last displayed digit is an explicit rounding interval.
            digits = len(number.split(".")[1]) if "." in number else 0
            found.setdefault(span, []).append((value, unit, scale * Decimal(10) ** -digits / 2))
        except (InvalidOperation, KeyError):
            continue
    # A number surrounded by conflicting currencies is not evidence for either.
    # Identical prefix/suffix notation contributes one quantity only.
    return [values[-1] for _, values in sorted(found.items())
            if len({unit for _, unit, _ in values}) == 1]


def contains_quantity(wanted, available, exact=False):
    value, unit, rounding = wanted
    return any(unit == u and abs(value - v) <= (0 if exact else rounding) for v, u, _ in available)


def cited_page(fact, index):
    source, page, quote = (str(fact.get(k) or "").strip() for k in ("source", "page", "quote"))
    text = index.get((source, page), "")
    return text if len(normalized(quote)) >= 8 and normalized(quote) in normalized(text) else ""


def clean_fact_candidates(raw, sources, *, present=True):
    """Validate the model envelope and report only fixed codes/counts, never prose."""
    stats = {"field": "missing" if not present else ("array" if isinstance(raw, list) else "invalid_type"),
             "raw": len(raw) if isinstance(raw, list) else 0,
             "invalid_shape": 0, "unknown_source": 0, "over_limit": 0}
    clean = []
    for fact in raw if isinstance(raw, list) else []:
        if (not isinstance(fact, dict)
                or any(not isinstance(fact.get(k), str) or len(fact[k]) > (500 if k == "quote" else 350)
                       for k in FACT_FIELDS)
                or any(not fact[k].strip() for k in FACT_FIELDS if k != "page")):
            stats["invalid_shape"] += 1
        elif fact["source"] not in sources:
            stats["unknown_source"] += 1
        elif len(clean) >= 24:
            stats["over_limit"] += 1
        else:
            clean.append({k: fact[k] for k in FACT_FIELDS})
    stats["candidates"] = len(clean)
    return clean, stats


def verify_facts(facts, index, diagnostics=None):
    """Keep exact source/page/quote-backed values. A URL alone is not evidence."""
    accepted = []
    def reject(reason):
        if diagnostics is not None:
            diagnostics[reason] = diagnostics.get(reason, 0) + 1
    for raw in facts if isinstance(facts, list) else []:
        if not isinstance(raw, dict):
            reject("invalid_shape")
            continue
        f = {k: str(raw.get(k) if raw.get(k) is not None else "").strip() for k in FACT_FIELDS}
        if any(not f[k] or len(f[k]) > (500 if k == "quote" else 350) for k in FACT_FIELDS):
            reject("invalid_shape")
            continue
        if (f["source"], f["page"]) not in index:
            reject("source_page_missing")
            continue
        page = cited_page(f, index)
        if not page:
            reject("quote_mismatch")
            continue
        words = normalized(f["metric"]).split()
        metric_pattern = r"\s+".join("ה?" + re.escape(w) for w in words)
        if not re.search(metric_pattern, normalized(f["quote"]), re.I):
            reject("metric_mismatch")
            continue
        values = quantities(f["value"])
        # The source excerpt must itself carry the amount and unit. Header-only
        # table units need an exact excerpt that includes the header, not a guessed currency.
        if not values or not all(contains_quantity(v, quantities(f["quote"]), exact=True) for v in values):
            reject("value_or_unit_mismatch")
            continue
        period_numbers = re.findall(r"\d+", f["period"])
        if not period_numbers or any(not re.search(r"(?<!\d)0*" + str(int(n)) + r"(?!\d)", f["quote"]) for n in period_numbers):
            reject("period_mismatch")
            continue
        scope = normalized(f["scope"])
        if scope not in normalized(f["quote"]):
            reject("scope_mismatch")
            continue
        if f not in accepted:
            accepted.append(f)
        else:
            reject("duplicate")
    if diagnostics is not None:
        diagnostics["accepted"] = min(24, len(accepted))
    return accepted[:24]


BASELINE_LABELS = ("צבר הזמנות", "צבר עבודות", "הספק מחובר", "צבר בשל", "EBITDA", "NOI", "FFO", "ARR", "NRR",
                   "CSM", "CET1", "NIM", "ARPU", "RevPAR", "מזומנים", "חוב נטו", "שיעור תפוסה", "נכסים מנוהלים")


def seed_facts(old_facts, index):
    """Recheck saved pointers against read sources; discover only unambiguous labelled lines.

    Does not call an AI, reclassify a report, update jobs or enqueue notifications.
    Ambiguous tables are left missing for future source-backed extraction.
    """
    candidates = []
    for raw in old_facts if isinstance(old_facts, list) else []:
        if not isinstance(raw, dict) or not quantities(raw.get("value", "")):
            continue
        for (source, page), body in index.items():
            if source != raw.get("source"):
                continue
            for match in AMOUNT.finditer(normalized(body)):
                quote = normalized(body)[max(0, match.start()-100):match.end()+100]
                f = {**raw, "source": source, "page": page, "quote": quote}
                accepted = verify_facts([f], index)
                candidates.extend(accepted)
                if accepted:
                    break
    for (source, page), body in index.items():
        for line in body.splitlines():
            # Requiring explicit scope and date in the same line avoids guessing
            # which of several period/segment columns a value belongs to.
            dates = re.findall(r"\b\d{1,2}[./]\d{1,2}[./]20\d{2}\b|\b20\d{2}-\d{2}-\d{2}\b", line)
            if len(set(dates)) != 1 or "מאוחד" not in line or len(quantities(line)) != 1 or len(line) > 500:
                continue
            label = next((label for label in BASELINE_LABELS if label in line), None)
            match = AMOUNT.search(normalized(line))
            if label and match:
                metric = ("תחזית " if re.search(r"תחזית|צפוי|יעד|forecast", line, re.I) else "") + label
                candidates.extend(verify_facts([dict(metric=metric, value=match[0], period=dates[0], scope="מאוחד",
                    source=source, page=page, quote=line.strip())], index))
    unique = {tuple(f[k] for k in FACT_FIELDS[:-1]): f for f in candidates}
    return list(unique.values())[:32]


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS verified_company_facts (
      issuer TEXT, rid TEXT, metric TEXT, period TEXT, scope TEXT, payload TEXT, saved REAL,
      PRIMARY KEY(issuer,rid,metric,period,scope));
    CREATE TABLE IF NOT EXISTS company_event_stages (
      issuer TEXT, name TEXT, rid TEXT, published TEXT, stage TEXT, payload TEXT,
      PRIMARY KEY(issuer,name,rid));
    CREATE TABLE IF NOT EXISTS card_enrichment (
      issuer TEXT, rid TEXT, status TEXT, facts INTEGER, tried REAL,
      PRIMARY KEY(issuer,rid));
    CREATE TABLE IF NOT EXISTS analysis_quality (
      rid TEXT PRIMARY KEY, provider TEXT, facts INTEGER, issue_codes TEXT, seconds REAL, checked REAL);
    ''')


def remember(db, issuer, rid, facts):
    if not issuer:
        return
    with db:
        for f in facts:
            db.execute("INSERT OR REPLACE INTO verified_company_facts VALUES (?,?,?,?,?,?,?)",
                       (str(issuer), str(rid), f["metric"], f["period"], f["scope"], json.dumps(f, ensure_ascii=False), time.time()))


def history_facts(db, issuer, rid=None):
    rows = db.execute("SELECT payload FROM verified_company_facts WHERE issuer=? AND (? IS NULL OR CAST(rid AS INTEGER)<?) "
                      "ORDER BY CAST(rid AS INTEGER) DESC LIMIT 120", (str(issuer), rid, int(rid) if rid else None))
    result, seen = [], set()
    for (payload,) in rows:
        f = json.loads(payload)
        key = (f["metric"], f["period"], f["scope"])
        if key not in seen:
            result.append(f)
            seen.add(key)
    return result


def context(db, issuer, rid=None):
    facts = history_facts(db, issuer, rid)
    categories = {
        "פעילות וצבר": r"צבר|הספק|מכירות|הזמנות|ARR|תפוסה|אשראי|נכסים מנוהלים",
        "רווחיות ותזרים": r"רווח|EBITDA|FFO|NOI|תזרים|מרווח|CSM|NIM",
        "מימון ונזילות": r"חוב|מזומן|נזילות|פירעון|קובננט|CET1|כושר",
        "תחזית": r"תחזית|צפוי|יעד|forecast|guidance",
    }
    lines = ["נתוני השוואה עם קטע מקור מאומת (היסטוריים; בדוק תקופה והיקף):"]
    selected = set()
    for category, pattern in categories.items():
        matches = [f for f in facts if re.search(pattern, f["metric"], re.I)]
        added = 0
        for f in matches:
            identity = (f["metric"], f["scope"])
            if identity in selected:
                continue
            lines.append(f"• {f['metric']}: {f['value']}; {f['period']}; {f['scope']}; מקור {f['source']}, עמוד {f['page']}")
            selected.add(identity)
            added += 1
            if added >= 2:
                break
        if not matches:
            lines.append(f"• {category}: חסר נתון מאומת; אין להסיק אפס.")
    lines.append("תחזיות היסטוריות אינן תחזיות בתוקף בלי אישור עדכני. אין להשוות מאוחד למגזר או חלק חברה ל-100% פרויקט.")
    return "\n".join(lines)


def verify_event(event, index):
    if not isinstance(event, dict):
        return None
    e = {k: str(event.get(k) or "").strip() for k in EVENT_FIELDS}
    if (e["stage"] not in STAGES or not 4 <= len(e["name"]) <= 100 or len(e["quote"]) > 500
            or e["name"] in ("הפרויקט", "העסקה", "החברה", "ההסכם", "פרויקט", "עסקה")):
        return None
    if not cited_page(e, index) or normalized(e["name"]) not in normalized(e["quote"]):
        return None
    if not re.search(STAGES[e["stage"]][1], e["quote"]):
        return None
    if e["stage"] not in ("announced", "delayed") and re.search(
            r"צפוי|צפויה|טרם|בכפוף|אם י|לא הושל|לא נחת|עתיד|תושלם|יושלם", e["quote"]):
        return None
    return e


def remember_event(db, issuer, rid, published, event):
    if not issuer or not event or not published:
        return
    e = dict(event)
    prev = e["previous_report"]
    if prev and not db.execute("SELECT 1 FROM company_event_stages WHERE issuer=? AND name=? AND rid=?",
                               (str(issuer), e["name"], prev)).fetchone():
        e["previous_report"] = ""
    with db:
        db.execute("INSERT OR REPLACE INTO company_event_stages VALUES (?,?,?,?,?,?)",
                   (str(issuer), e["name"], str(rid), published, e["stage"], json.dumps(e, ensure_ascii=False)))


def event_context(db, issuer, rid):
    rows = db.execute("SELECT name,rid,published,stage,payload FROM company_event_stages WHERE issuer=? AND CAST(rid AS INTEGER)<? "
                      "ORDER BY CAST(rid AS INTEGER) DESC LIMIT 8", (str(issuer), int(rid))).fetchall()
    if not rows:
        return ""
    lines = ["שלבי אירועים מאומתים בעבר — אין בכך אישור מסירה או הוכחה שהושלם שלב נוסף:"]
    for name, old_id, published, stage, payload in rows:
        e = json.loads(payload)
        lines.append(f"• {name}: {STAGES[stage][0]}, {published}; דיווח {old_id}; מקור {e['source']}, עמוד {e['page']}")
    return "\n".join(lines)


def baseline_quantities(card):
    if not card:
        return []
    result = []
    for metric in card.get("metrics", {}).values():
        for key in ("current", "prior", "annual"):
            if metric.get(key) is not None:
                result.append((Decimal(str(metric[key])), card["currency"], Decimal(0)))
    if card.get("market_cap") is not None:
        result.append((Decimal(str(card["market_cap"])), "ILS", Decimal(0)))
    return result


def unsupported_quantities(result, verified, historical=(), card=None, filing_text=""):
    """Return unmatched typed values, without copying source or model prose."""
    body = result.get("summary", "") + "\n" + result.get("importance", "")
    allowed = [q for f in list(verified) + list(historical) for q in quantities(f["value"])]
    allowed += baseline_quantities(card)
    # A current transaction may state an amount without the explicit date and
    # group scope required for a reusable financial baseline. Trace that amount
    # directly to the current filing instead of blocking it or storing invented
    # period/scope metadata. This is numeric traceability, not semantic proof.
    allowed += quantities(filing_text)
    derived = derived_quantities(allowed, filing_text)
    return list(dict.fromkeys(q for q in quantities(body)
                              if not contains_quantity(q, allowed) and not near_derived(q, derived)))


# Latest Bank of Israel rates to the shekel ({'USD': 3.6, 'EUR': 3.9, ...});
# main sets this before checking. Empty means no currency conversion is accepted.
FX = {}
MONEY = ("ILS", "USD", "EUR", "GBP")
FULL_OWNERSHIP = re.compile(r"בבעלות(?:ה|ו|ם|ן)?\s+(?:ה)?מלאה|בבעלות\s+מלאה|wholly[\s-]owned", re.I)


def derived_quantities(source, filing_text=""):
    """Simple arithmetic on source numbers, with a relative tolerance.

    Sums and differences of two amounts in the same currency (660 - 100 = 560),
    percentage-point gaps between two source percentages (6.5% - 3.5% = 3 points),
    shekel conversions of a foreign-currency source amount at the current
    representative rate (3% tolerance for rate moves), and 100% for a stated
    full ownership. Never derives from numbers absent from the source.
    """
    by_unit = {}
    for value, unit, _ in source:
        bucket = by_unit.setdefault(unit, [])
        if value not in bucket and len(bucket) < 40:
            bucket.append(value)
    derived = []
    for unit, values in by_unit.items():
        if unit not in MONEY and unit != "%":
            continue
        for i, a in enumerate(values):
            for b in values[i + 1:]:
                derived.append((abs(a - b), unit, Decimal("0.01")))
                if unit in MONEY:
                    derived.append((a + b, unit, Decimal("0.01")))
    for unit in ("USD", "EUR", "GBP"):
        rate = FX.get(unit)
        if rate:
            for value in by_unit.get(unit, []):
                derived.append((value * Decimal(str(rate)), "ILS", Decimal("0.03")))
    if FULL_OWNERSHIP.search(normalized(filing_text)):
        derived.append((Decimal(100), "%", Decimal(0)))
    return [d for d in derived if d[0] != 0]


def display_quantity(q):
    value, unit, _ = q
    symbol = {"ILS": "₪", "USD": "$", "EUR": "€", "GBP": "£"}.get(unit)
    if symbol and abs(value) >= 10**9:
        return f"{format((value / 10**9).normalize(), 'f')} מיליארד {symbol}"
    if symbol and abs(value) >= 10**6:
        amount = (value / 10**6).normalize()
        return f"{format(amount, 'f')} מיליון {symbol}"
    number = format(value.normalize(), "f")
    return number + unit if unit == "%" else f"{number} {symbol or unit}"


def near_derived(wanted, derived):
    value, unit, rounding = wanted
    return any(unit == u and abs(value - v) <= max(rounding, abs(v) * tol) for v, u, tol in derived)


def review_feedback(codes, unmatched=()):
    # Generated numeric/unit pairs only. Never insert arbitrary output or source
    # prose as review instructions, and keep the existing one-review budget.
    details = [{"value": format(v, "f"), "unit": u} for v, u, _ in unmatched[:8]]
    bound_hint = ("; סכום המתואר כמעל או לפחות הוא גבול תחתון, לא תקרה ולא חשיפה מרבית. "
                  "אין להסיק ממנו שהחשיפה זניחה; בדוק את אי הוודאות והסעדים בלי לקבוע מהותיות אוטומטית."
                  if "lower_bound_as_exposure_cap" in codes else "")
    return ",".join(codes) + bound_hint + ("; מספרים ללא התאמה במקור/בסיס שסופק: " +
        json.dumps(details, ensure_ascii=False) +
        "; גם מספר שחושב נכון, כגון חלוקת הכנסות כוללות במספר שנים, אינו נתון מדווח. "
        "השמט אותו מהתקציר והנימוק; אל תחליפו בחישוב, בהמרת מטבע או באחוז חדש. "
        "בעלות מלאה תתואר במילים כאשר 100% אינו כתוב. כלול ב-impacts רק סכומים מדווחים, והקוד יחשב בנפרד."
        if details else "")


def lower_bound_minimized(result, filing_text):
    """Catch the observed legal-exposure floor being presented as a small cap."""
    source = normalized(filing_text)
    if not re.search(r"תובענ|תביע|נזק|חשיפה|סעדים|claim|damages", source, re.I):
        return False
    bounds = []
    for match in re.finditer(r"(?:למעלה\s+מ|יותר\s+מ|מעל|לפחות|more than|at least)\s*[-:]?\s*", source, re.I):
        following = source[match.end():match.end()+90]
        amount = AMOUNT.match(following)
        if amount:
            bounds.extend(q for q in quantities(amount[0]) if q[1] in ("ILS", "USD", "EUR", "GBP"))
    body = normalized(result.get("summary", "") + "\n" + result.get("importance", ""))
    for clause in re.split(r"[;\n]|(?<!\d)\.(?!\d)", body):
        if not any(contains_quantity(q, bounds, exact=True) for q in quantities(clause)):
            continue
        for m in re.finditer(r"בלבד|זניח|מוגבל[ת]?\s+ל|תקרת|חשיפה (?:ה)?מרבית", clause):
            before = clause[max(0,m.start()-55):m.start()]
            if re.search(r"לא|אין|אינו|אינה|בלתי|בלי|ללא", before):
                continue
            return True
    return False


def issues(result, verified, historical=(), card=None, partial=False, filing_text=""):
    """Check central money/percent/capacity claims; never claim full semantic verification."""
    codes = []
    body = result.get("summary", "") + "\n" + result.get("importance", "")
    if unsupported_quantities(result, verified, historical, card, filing_text):
        codes.append("unsupported_quantity")
    if lower_bound_minimized(result, filing_text):
        codes.append("lower_bound_as_exposure_cap")
    if result.get("decision") == "material":
        if not all(re.search(label + r"\s*[^;\n]{5,}", result.get("importance", ""))
                   for label in ("חדש:", "ביחס לחברה:", "השפעה:", "תנאים:")):
            codes.append("company_explanation_incomplete")
    if partial and result.get("decision") in ("not_material", "duplicate"):
        codes.append("partial_source_before_rejection")
    if re.search(r"פיתוח משותף|הסכם פיתוח|טכנולוגיה חדשה|מוצר חדש|מערכת .{0,20}חדשה", filing_text):
        assessment = result.get("economic_assessment", "")
        if result.get("decision") == "not_material" and not (
                all(label in assessment for label in ("שינוי", "מנגנון", "היקף", "תנאים"))
                and re.search(r"מסחור|טכנולוג|מחקר|פיתוח|קניין|מוצר|שוק|לקוחות", assessment)):
            codes.append("strategic_context_missing")
    if (re.search(r"יושקע מחדש|השקעה חוזרת|ישקיע מחדש", filing_text)
            and re.search(r"(?:רווח|תזרים|תזרימ).{0,80}(?:מנוטרל|מתאפס)|(?:מנוטרל|מתאפס).{0,60}(?:רווח|תזרים)", body)):
        codes.append("unsupported_cash_profit_netting")
    return codes


def record_check(db, rid, provider, facts, codes, seconds):
    with db:
        db.execute("INSERT OR REPLACE INTO analysis_quality VALUES (?,?,?,?,?,?)",
                   (str(rid), provider, len(facts), json.dumps(codes), seconds, time.time()))


def status(db):
    return {"version": VERSION,
            "verified_facts": db.execute("SELECT COUNT(*) FROM verified_company_facts").fetchone()[0],
            "companies_with_verified_facts": db.execute("SELECT COUNT(DISTINCT issuer) FROM verified_company_facts").fetchone()[0],
            "event_stages": db.execute("SELECT COUNT(*) FROM company_event_stages").fetchone()[0],
            "enriched_reports": db.execute("SELECT COUNT(*) FROM card_enrichment WHERE status='checked'").fetchone()[0],
            "checks": db.execute("SELECT COUNT(*) FROM analysis_quality").fetchone()[0]}
