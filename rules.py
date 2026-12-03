"""Local pre-AI rules: close routine Maya filings by subject, flag holdings filings for a text check.

Rules only ever *skip* routine filings or *route* work. They never mark a filing material,
and anything ambiguous falls through to the normal document + model path.
"""
import re

# Words that mean a business event may be inside, so a subject is never closed as routine.
EVENT = re.compile(
    r"עסק[הא]|מיזוג|רכיש|מכירת|הסכם|התקשרות|חוזה|תחזית|אזהרת רווח|שינוי שליטה|"
    r"דוח(?:ות)?\s*(?:רבעון|תקופתי|שנתי|כספי)|תוצאות(?:יה)?\s+ה?כספיות|הסדר חוב|חדלות|"
    r"הורדת דירוג|העלאת דירוג|שינוי (?:ב)?(?:דירוג|אופק)|הפסקת מסחר|"
    r"merger|acquisition|agreement|contract|guidance|financial results|earnings", re.I)

# Interested-party status change (e.g. an insurer becoming / ceasing to be an interested party).
STATUS_CHANGE = re.compile(
    r"(חדל(?:ה|ו)?|החל(?:ה|ו)?|נעש(?:ה|תה|ו)|הפ[ךכ](?:ה|ו)?|הייתה|היתה|היה|נהי(?:ה|תה|ו))\s+"
    r"(?:להיות\s+)?(?:ל)?בעל(?:ת|י)?\s+עניי?ן")

INSURER_TEXT = re.compile(
    r"ביטוח|הראל|הפניקס|מנורה|מבטחים|כלל החזקות|כלל ביטוח|מגדל|איילון|הכשרה|"
    r"insurance|harel|phoenix|menora|migdal|clal", re.I)

ROUTINE = [
    ("dormant_shares", r"מניות רדומות"),
    ("share_register", r"מרשם בעלי מניות|מצבת הון"),
    ("option_exercise", r"מימוש (?:כתבי )?אופצי|מימוש כתבי אופציה"),
    ("officer_roster", r"הנהלה ונושאי משרה|מצבת נושאי משרה"),
    ("meeting_results", r"תוצאות אסיפה"),
    ("employee_options",
     r"הנפקה לעובדים|הקצאת אופציות ל(?:עובדים|נושאי משרה)|"
     r"הנפקה פרטית של [\d,.]+\s*(?:אופ['׳]?|אופציות|כתבי אופציה).{0,60}(?:עובד|נ\.\s?משרה|נושאי משרה)"),
    ("liabilities_schedule", r"מצבת התחייבו"),
    ("security_identifiers", r"פרטים מזהים לנייר"),
    ("report_date", r"מועד צפוי לפרסום|מועד (?:פרסום|הפרסום) (?:ה)?דוחות"),
    ("reporting_policy", r"מדיניות דיווח"),
    ("typo_correction", r"טעות סופר"),
    ("translation", r"translated version|English translation|תרגום (?:נוחות )?(?:לאנגלית|באנגלית)"),
    ("periodic_rating_review", r"בחינה תקופתית"),
    ("officer_change",
     r"מינוי (?:דח\"צ|דירקטור|דירקטורית|רואה חשבון|רו\"ח|מבקר(?:ת)? פנים|מזכיר(?:ת)? חברה)|"
     r"סיום כהונ|חידוש כהונ|הארכת כהונ"),
]
ROUTINE = [(name, re.compile(pattern, re.I)) for name, pattern in ROUTINE]
STRONG = {"report_date", "typo_correction", "security_identifiers", "liabilities_schedule", "translation"}

ROUTINE_MEETING = re.compile(r"זימון אסיפה|אסיפה (?:כללית|שנתית|מיוחדת)")
ROUTINE_MEETING_ITEMS = re.compile(r"מינוי|כהונ|תקנון|תגמול|רואה חשבון|רו\"ח|דוחות כספיים שנתיים")
MEETING_EVENT = re.compile(r"הקצא|הנפק|שליטה|בעל(?:ת|י)? שליטה|דילול|אישור עסק", re.I)

HOLDINGS = re.compile(r"(?:שינוי|מצבת|דוח על)\s+(?:ה)?החזקות\s+(?:של\s+)?(?:בעלי|בעל|בעלת)\s+עניין")


def normalize(subject):
    return re.sub(r"[״“”]", '"', re.sub(r"[׳‘’`]", "'", subject or ""))


def classify(subject):
    """Return (category, rule) for a Maya mail subject.

    category is "routine" (close without documents or AI), "holdings" (fetch documents,
    send to AI only if an insurer is named), or None (normal path).
    """
    s = normalize(subject)
    if "התאמת החזקות" in s or STATUS_CHANGE.search(s):
        return None, None
    if HOLDINGS.search(s):
        return "holdings", "interested_party_holdings"
    # Notices *about* reports or securities, even when a report type is named in them.
    for name, pattern in ROUTINE:
        if name in STRONG and pattern.search(s):
            return "routine", name
    if EVENT.search(s):
        return None, None
    for name, pattern in ROUTINE:
        if pattern.search(s):
            return "routine", name
    if ROUTINE_MEETING.search(s) and ROUTINE_MEETING_ITEMS.search(s) and not MEETING_EVENT.search(s):
        return "routine", "routine_meeting"
    return None, None


def holdings_mention_insurer(texts):
    """True when any document text names an insurer: then the model must decide."""
    return any(INSURER_TEXT.search(t or "") for t in texts)
