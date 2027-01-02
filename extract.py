"""Local extraction without AI: XBRL key figures and a compact text view of report documents."""
import base64
import io
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser


class IxbrlText(HTMLParser):
    """Read text and known stl_view page boundaries without building a DOM.

    The page numbers are physical document order, not inferred printed labels.
    Unknown/unbalanced layouts fail closed instead of losing visible text.
    """
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.depth = 0
        self.page_depth = None
        self.pages = []
        self.outside = []
        self.chars = 0

    def handle_starttag(self, tag, attrs):
        if tag == "div":
            self.depth += 1
            if self.depth > 128:
                raise ValueError("iXBRL nesting limit")
        if tag in {"script", "style", "nav", "ix:header"}:
            self.hidden.append(tag)
        if self.hidden:
            return
        attrs = dict(attrs)
        # The official Israel Canada annual package also uses q_stl_view for
        # its tagged financial-statement pages. Keep both in document order.
        if tag == "div" and {"stl_view", "q_stl_view"}.intersection((attrs.get("class") or "").split()):
            if self.page_depth is not None or len(self.pages) >= 600:
                raise ValueError("iXBRL page boundaries invalid")
            self.page_depth = self.depth
            self.pages.append([])
        if tag == "input" and (attrs.get("type") or "text").lower() == "text":
            self.handle_data(attrs.get("value") or "")

    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        if tag == "div":
            if self.page_depth == self.depth:
                self.page_depth = None
            self.depth -= 1
            if self.depth < 0:
                raise ValueError("iXBRL page boundaries invalid")

    def handle_data(self, value):
        if self.hidden or not value.strip():
            return
        value = value.strip()
        self.chars += len(value) + 1
        if self.chars > 1200000:
            raise ValueError("HTML exceeds context limit")
        (self.pages[-1] if self.page_depth is not None else self.outside).append(value)

    def result(self):
        if self.hidden or self.depth or self.page_depth is not None:
            raise ValueError("iXBRL page boundaries invalid")
        if self.pages:
            if self.outside:
                raise ValueError("iXBRL page boundaries incomplete")
            pages = ["\n".join(page) for page in self.pages]
            return {"_text_pages": pages}
        text = "\n".join(self.outside)
        if len(text) > 300000:
            raise ValueError("HTML exceeds context limit")
        return {"text": text}


def ixbrl_part(data):
    # Drop embedded image payloads, not visible text, numeric tags or footnotes.
    data = re.sub(rb'''(?i)\b(?:src|href)\s*=\s*(["'])data:image/[^"']*\1''', b'src=""', data)
    parser = IxbrlText()
    parser.feed(data.decode("utf-8-sig"))
    parser.close()
    result = parser.result()
    text = result.get("text", "") or "\n".join(result.get("_text_pages", []))
    if len(text) < 150 or any(s in text.lower() for s in ("access denied", "verify you are human")):
        raise ValueError("unreadable HTML")
    return result

# ifrs-full element -> Hebrew label. Order is the order shown in alerts.
XBRL_FIELDS = [
    ("Revenue", "הכנסות"),
    ("GrossProfit", "רווח גולמי"),
    ("ProfitLossFromOperatingActivities", "רווח תפעולי"),
    ("ProfitLossBeforeTax", "רווח לפני מס"),
    ("ProfitLoss", "רווח נקי"),
    ("ProfitLossAttributableToOwnersOfParent", "רווח נקי לבעלי המניות"),
    ("BasicEarningsLossPerShare", "רווח למניה (בסיסי)"),
    ("CashFlowsFromUsedInOperatingActivities", "תזרים מפעילות שוטפת"),
    ("Assets", "סך מאזן"),
    ("Equity", "הון עצמי"),
    ("EquityAttributableToOwnersOfParent", "הון עצמי לבעלי המניות"),
    ("Liabilities", "סך התחייבויות"),
    ("CurrentAssets", "נכסים שוטפים"),
    ("CurrentLiabilities", "התחייבויות שוטפות"),
]
CURRENCY = {"ILS": "₪", "USD": "$", "EUR": "€", "GBP": "£"}


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_xbrl(data, source):
    """Return {"company", "period", "facts": [...]} from a Maya XBRL instance, or None."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    contexts, units = {}, {}
    for el in root:
        name = _local(el.tag)
        if name == "context":
            period = {_local(p.tag): (p.text or "").strip() for p in el.iter() if _local(p.tag) in ("startDate", "endDate", "instant")}
            scenario = any(_local(x.tag) in ("scenario", "segment") for x in el.iter())
            contexts[el.get("id")] = (period, scenario)
        elif name == "unit":
            measure = next((m.text or "" for m in el.iter() if _local(m.tag) == "measure"), "")
            units[el.get("id")] = measure.split(":")[-1].strip()
    values, company, statement_period = {}, "", ""
    for el in root:
        name, text = _local(el.tag), (el.text or "").strip()
        if name == "ShortNameAtTelAvivStockExchangeOfReportingEntity" and text:
            company = text
        if name in ("InterimFinancialStatementsForPeriod", "PeriodicFinancialStatementsForYear") and text:
            statement_period = text
        if "ifrs.org" not in el.tag or not text:
            continue
        ctx = contexts.get(el.get("contextRef"))
        if not ctx or ctx[1] or name in values:
            continue
        try:
            number = float(text)
        except ValueError:
            continue
        values[name] = (number, ctx[0], units.get(el.get("unitRef"), ""))
    if not values:
        return None
    facts = []
    for key, label in XBRL_FIELDS:
        if key not in values:
            continue
        number, period, unit = values[key]
        facts.append({"metric": label, "value": format_value(number, unit, per_share=key.endswith("PerShare")),
                      "period": period_text(period), "scope": "מאוחד", "source": source, "page": "XBRL"})
    revenue = values.get("Revenue", (0,))[0]
    for key, label in (("GrossProfit", "שיעור רווח גולמי"), ("ProfitLossFromOperatingActivities", "שיעור רווח תפעולי"),
                       ("ProfitLoss", "שיעור רווח נקי")):
        if key in values and revenue > 0:
            facts.append({"metric": label, "value": f"{values[key][0] / revenue * 100:.1f}%",
                          "period": period_text(values[key][1]), "scope": "חישוב מקומי מנתוני XBRL",
                          "source": source, "page": "XBRL"})
    if "Equity" in values and values.get("Assets", (0,))[0] > 0:
        facts.append({"metric": "הון עצמי למאזן", "value": f"{values['Equity'][0] / values['Assets'][0] * 100:.1f}%",
                      "period": period_text(values["Equity"][1]), "scope": "חישוב מקומי מנתוני XBRL",
                      "source": source, "page": "XBRL"})
    return {"company": company, "period": statement_period, "facts": facts}


def format_value(number, unit, per_share=False):
    symbol = CURRENCY.get(unit, unit)
    if per_share:
        return f"{number:g} {symbol}".strip()
    if abs(number) >= 1e9:
        return f"{number / 1e9:,.2f} מיליארד {symbol}".strip()
    if abs(number) >= 1e6:
        return f"{number / 1e6:,.1f} מיליון {symbol}".strip()
    return f"{number:,.0f} {symbol}".strip()


def period_text(period):
    if period.get("startDate") and period.get("endDate"):
        return f"{period['startDate']} עד {period['endDate']}"
    return "ליום " + period.get("instant", "")


def fact_sheet(xbrl):
    lines = [f"• {f['metric']}: {f['value']}" for f in xbrl["facts"]]
    return "\n".join(lines)


KEY_TERMS = re.compile(
    r"תחזית|אירועים מהותיים|אירועים לאחר|אירועים בתקופת|עיקרי|תמצית|הסבר(?:י)? הדירקטוריון|מצב עסקי|"
    r"הכנסות|רווח גולמי|רווח תפעולי|רווח נקי|EBITDA|NOI|FFO|תפוסה|LTV|שיעור היוון|CSM|סולבנסי|כושר פירעון|"
    r"תשואה להון|ROE|NIM|הפרש(?:ה|ות) להפסדי אשראי|CET1|הון עצמי|חוב (?:פיננסי )?נטו|צבר|הזמנות|"
    r"מגה ?וואט|MW|MWh|דירות|נמכרו|קצב מכירות|חוזים|הסכם|רכישה|מיזוג|דיבידנד|אמות מידה|תזרים|נזילות|מימון|"
    r"חנויות זהות|סניפים זהים|same.?store|SSS|למ\"ר|ARPU|מנויים|נטישה|RevPAR|ADR|book.?to.?bill|"
    r"NAV|רזרבות|הפקה|ניסוי|תפוסה|יחס יעילות|עסקים חדשים|יחס משולב|"
    r"צבירה נטו|צבירות נטו|נכסים מנוהלים|פיקדונות הציבור|משכנתאות|LCR|כיסוי נזילות|מדיניות דיבידנד|יעד הדירקטוריון", re.I)


def restore_split_percentages(text, layout):
    """Restore a split RTL percentage only with exact layout-mode corroboration.

    pypdf plain mode can emit 2.785424% as %7854242. when the decimal
    fragments are separate PDF text objects. Never infer a number without
    the independently positioned layout token, or when both readings occur.
    """
    layout_values = set(re.findall(r"(?<![\d.])([0-9]+\.[0-9]+|[0-9]+)\s*%", layout))
    def replace(match):
        fraction, whole = match.groups()
        candidate = whole + "." + fraction
        ambiguous = fraction + whole
        if candidate in layout_values and ambiguous not in layout_values:
            return candidate + "%"
        return match.group(0)
    return re.sub(r"(?<![\d.])%([0-9]+)([0-9])\.(?![0-9])", replace, text)


DISPLACED_UNIT_COMMA = re.compile(r"(?<![\w.,+\-])(-?\d+(?:,\d{3})*)\s+,(מניות|דירות)\b")
ATTACHED_JOINER = re.compile(r"(?P<word>[א-ת]{2,})(?P<joiner>[בלמכוש])[-־](?P<number>\d+(?:\.\d+)?)\s*%")
SPACED_APPROX = re.compile(r"(?<!\w)(?P<joiner>ו?[בלמ]?כ)[ \t]+[-־][ \t]*(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)(?P<pct>[ \t]*%)?")
DISPLACED_AMOUNT = re.compile(
    r"(?<![\d.,+\-])(?P<joiner>(?:ו?[בלמ]?כ|ו?[בלמ]|ו|ש)[ \t]*[-־][ \t]*)?"
    r"(?P<number>-?\d+(?:,\d{3})*(?:\.\d+)?)[ \t]+(?:[.,]|\"[ \t]*:)[ \t]*"
    r"(?P<unit>(?:אלפי|אלף|מיליוני|מיליון|מיליארד)[ \t]*(?:ש[\"״']?ח|דולרים|דולר|אירו|יורו))")
ENCODED_MILLIONS = re.compile(r"(?<![\d.,+\-])(?P<number>-?\d+(?:,\d{3})*(?:\.\d+)?)[ \t]+\.?י[ \t]+ש[\"״']חðמיליו(?![א-ת])")


def restore_encoded_millions(text, layout):
    """A PDF font encodes nun as eth and plain RTL moves the unit fragments.

    Repair only the observed complete ILS-million fragments, with the same
    unique signed number adjacent to that unit in the independent layout view.
    Never replace eth globally, infer a currency, or cross a layout line.
    """
    layout = layout.replace('״', '"')
    def replace(match):
        number = match['number']
        token = r"(?<![\d.,+\-])" + re.escape(number) + r"(?![\d.,])"
        if len(re.findall(token, layout)) != 1:
            return match[0]
        if not re.search(r"(?<![א-ת])ח[\"']ש[ \t]+יðוילימ[ \t]+" + token, layout):
            return match[0]
        return number + ' מיליוני ש"ח'
    return ENCODED_MILLIONS.sub(replace, text)


def restore_pdf_numeric_layout(text, layout):
    """Repair only numeric punctuation/joiners corroborated on the same PDF page.

    A unique, exactly matching layout token is required. Different values, units,
    signs, row-separated labels or ambiguous repeated numbers stay untouched.
    """
    clean = lambda s: re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", s).replace('״', '"')
    layout = clean(layout)
    def unique_number(number):
        token = r"(?<![\d.,+\-])" + re.escape(number) + r"(?![\d.,])"
        return token if len(re.findall(token, layout)) == 1 else None
    def joiner(match):
        token = unique_number(match['number'])
        if token and re.search(token + r"[ \t]*%[ \t]*[-־][ \t]*" + match['joiner'] + r"(?![א-ת])", layout):
            return match['word'] + ' ' + match['joiner'] + '-' + match['number'] + '%'
        return match[0]
    text = ATTACHED_JOINER.sub(joiner, text)
    def approximation(match):
        token = unique_number(match['number'])
        suffix = r"[ \t]*%" if match['pct'] else ""
        if token and re.search(token + suffix + r"[ \t]*[-־][ \t]*" + re.escape(match['joiner'][::-1]) + r"(?![א-ת])", layout):
            return match['joiner'] + '-' + match['number'] + (match['pct'] or '')
        return match[0]
    text = SPACED_APPROX.sub(approximation, text)
    def amount(match):
        token = unique_number(match['number'])
        if not token:
            return match[0]
        unit = clean(match['unit'])
        forward = r"[ \t]*".join(map(re.escape, unit.split()))
        backward = r"[ \t]*".join(map(re.escape, unit[::-1].split()))
        adjacent = (r"(?<![א-ת])" + backward + r"[ \t]+" + token +
                    "|" + token + r"[ \t]+" + forward + r"(?![א-ת])")
        if re.search(adjacent, layout):
            return (match['joiner'] or '') + match['number'] + ' ' + match['unit']
        return match[0]
    return DISPLACED_AMOUNT.sub(amount, text)


def restore_displaced_unit_commas(text, layout):
    """Join a count and its unit only when a unique layout token corroborates it.

    RTL plain extraction can move the comma after 'shares' before that word.
    Do not relax numeric validation or infer a unit from another table row.
    """
    def replace(match):
        number, unit = match.groups()
        token = r"(?<![\w.,+\-])" + re.escape(number) + r"(?![\d.,])"
        if len(re.findall(token, layout)) != 1:
            return match[0]
        label = r"(?:" + re.escape(unit) + "|" + re.escape(unit[::-1]) + r")"
        adjacent = token + r"[ \t]+,?" + label + r"\b|\b" + label + r"[ \t]+" + token
        if not re.search(adjacent, layout):
            return match[0]
        return number + " " + unit
    return DISPLACED_UNIT_COMMA.sub(replace, text)


# Some Hebrew PDF fonts map the letter nun to "ð" and emit each line in
# visual (reversed) order. Words then start with final letters (םןץףך),
# which never happens in normal Hebrew. Detect that and rebuild the page
# from pypdf's layout view, reversing each column segment back to reading order.
FINAL_START = re.compile(r"(?<![\w])[םןץףך][א-ת]")
FINAL_END = re.compile(r"[א-ת][םןץףך](?![\w])")
LTR_RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.,/:\-%+]*[A-Za-z0-9%]|[A-Za-z0-9]")


def visual_hebrew(text):
    return len(FINAL_START.findall(text)) > max(3, len(FINAL_END.findall(text)))


def hebrew_order_score(text):
    """Higher means closer to normal reading order."""
    return len(FINAL_END.findall(text)) - len(FINAL_START.findall(text))


def _logical_segment(segment):
    r = LTR_RUN.sub(lambda m: m.group(0)[::-1], segment[::-1])
    return r.translate(str.maketrans("()[]{}<>", ")(][}{><"))


def logical_hebrew(layout):
    lines = []
    for line in layout.split("\n"):
        if not re.search(r"[א-ת]", line):
            lines.append(line.strip())
            continue
        segments = [seg for seg in re.split(r"\s{3,}", line.strip()) if seg]
        lines.append("   ".join(_logical_segment(seg) for seg in reversed(segments)))
    return "\n".join(lines)


def repair_hebrew(text):
    return text.replace("ð", "נ") if re.search(r"[א-ת]", text) else text


def pdf_pages(part):
    """Text of every extracted iXBRL/PDF page; None for unreadable/scanned PDFs."""
    if "_text_pages" in part:
        return part["_text_pages"]
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(base64.b64decode(part["inlineData"]["data"])))
        pages = []
        for page in reader.pages:
            text = page.extract_text() or ""
            if (re.search(r"%[0-9]{2,}\.(?![0-9])", text) or DISPLACED_UNIT_COMMA.search(text)
                    or ATTACHED_JOINER.search(text) or DISPLACED_AMOUNT.search(text) or SPACED_APPROX.search(text)
                    or ENCODED_MILLIONS.search(text)):
                try:
                    layout = page.extract_text(extraction_mode="layout") or ""
                    text = restore_encoded_millions(text, layout)
                    text = restore_split_percentages(text, layout)
                    text = restore_displaced_unit_commas(text, layout)
                    text = restore_pdf_numeric_layout(text, layout)
                except Exception:
                    # Preserve original evidence if the corroborating view fails.
                    pass
            if "ð" in text or visual_hebrew(text):
                try:
                    rebuilt = logical_hebrew(page.extract_text(extraction_mode="layout") or "")
                    if rebuilt.strip() and hebrew_order_score(rebuilt) > hebrew_order_score(text):
                        text = rebuilt
                except Exception:
                    pass
            pages.append(repair_hebrew(text))
    except Exception:
        return None
    readable = sum(len(re.sub(r"\s", "", p)) >= 40 for p in pages)
    if not pages or readable < max(1, len(pages) // 2):
        return None
    return pages


def first_pages_pdf(part, count):
    """A smaller PDF holding the first pages, for visual analysis of scanned documents."""
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(io.BytesIO(base64.b64decode(part["inlineData"]["data"])))
    if len(reader.pages) <= count:
        return part
    writer = PdfWriter()
    for page in reader.pages[:count]:
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return {"inlineData": {"mimeType": "application/pdf", "data": base64.b64encode(out.getvalue()).decode()}}


def compact_parts(parts, budget=60000, scanned_pages=20):
    """Text-first view of the documents within a character budget.

    Keeps source lines, short HTML, opening pages and then financial key pages.
    iXBRL pages use the same ranking and explicit coverage note as PDF pages.
    Returns (parts, note) where note says how much was left out.
    """
    blocks = []   # (source, page_or_None, text)
    scanned = []
    source = ""
    for part in parts:
        if "text" in part:
            if part["text"].startswith("מקור: "):
                source = part["text"]
            else:
                blocks.append((source, None, part["text"]))
            continue
        pages = pdf_pages(part)
        if pages is None:
            scanned.append((source, first_pages_pdf(part, scanned_pages)))
        else:
            blocks.extend((source, number, text) for number, text in enumerate(pages, 1))
    total_pages = sum(1 for b in blocks if b[1])
    chosen = set()
    used = 0
    def take(index):
        nonlocal used
        text = blocks[index][2]
        if index in chosen or used + len(text) > budget:
            return
        chosen.add(index)
        used += len(text)
    for i, (_, page, _) in enumerate(blocks):
        if page is None or page <= 4:
            take(i)
    # Offer proceeds/approvals can be far after boilerplate and contain fewer
    # generic financial keywords than tax annexes. Preserve these sections first.
    offer_heading = re.compile(
        r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?"
        r"(?:תמורת\s+ההנפקה|ניירות\s+הערך\s+המוצעים|היתרים\s+ואישורים|משקיעים\s+מסווגים)"
        r"\s*\d*\s*$", re.M)
    def page_rank(index):
        text = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", blocks[index][2])
        return (-bool(offer_heading.search(text)), -len(KEY_TERMS.findall(text)))
    ranked = sorted((i for i, b in enumerate(blocks) if b[1] and b[1] > 4),
                    key=page_rank)
    for i in ranked:
        take(i)
    truncated_html = 0
    for i, (_, page, text) in enumerate(blocks):
        if page is None and i not in chosen:
            available = max(0, budget - used)
            truncated_html += 1
            if not available:
                continue
            chosen.add(i)
            blocks[i] = (blocks[i][0], None, text[:available])
            used += len(blocks[i][2])
    out, last = [], None
    for i, (src, page, text) in enumerate(blocks):
        if i not in chosen:
            continue
        if src != last:
            out.append({"text": src})
            last = src
        out.append({"text": (f"עמוד {page}\n" if page else "") + text})
    for src, part in scanned:
        out.extend([{"text": src}, part])
    kept_pages = sum(1 for i in chosen if blocks[i][1])
    note = ""
    if kept_pages < total_pages:
        note = (f"הערה: הוצגו {kept_pages} מתוך {total_pages} עמודי מסמכי PDF/iXBRL, שנבחרו לפי רלוונטיות פיננסית. "
                "אם נתון חסר ייתכן שהוא בעמוד שלא הוצג: כתוב שהוא לא נמצא בקטעים שהוצגו ואל תסיק שאינו קיים.")
    if truncated_html:
        note += f" הערה: {truncated_html} קטעי HTML קוצרו או לא הוצגו בגלל תקציב הקלט; אין להסיק שלא קיים בהם מידע נוסף."
    if scanned:
        note += f" {len(scanned)} מסמכים סרוקים הוצגו כתמונה ({scanned_pages} עמודים ראשונים לכל היותר)."
    return out, note.strip()

