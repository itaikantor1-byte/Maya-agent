"""Bounded source context and review of conditional economic events. No external writes."""
import json
import re
from datetime import date
from urllib.parse import urlsplit

VERSION = "economic-context-v3"
TOPICS = {
    "tax": re.compile(r"הפסדים.{0,25}(?:מס|מועברים)|נכס.{0,8}מס|הטבת מס|חיסכון.{0,12}מס|החלטת מיסוי|tax loss|deferred tax", re.I),
    "structure": re.compile(r"הפרדה\s+ה?מבנית|מיזוג|פיצול|שינוי שליטה|merger|structural separation", re.I),
    "funding": re.compile(r"תמורת\s+ההנפקה|הרחבת\s+סדר|גיוס.{0,20}(?:חוב|אג)|הנפקת.{0,20}(?:חוב|אג)|use of proceeds", re.I),
    "regulation": re.compile(r"רגולטור|שימוע|המלצות.{0,20}ועדה|אישור.{0,20}ממונה|היתר(?:י)?\s+(?:ה?פליטה|ה?הפעלה)|רישי(?:ון|ונות)\s+ה?\s*ייצור|regulatory approval|emissions? permit|operating licen[cs]e", re.I),
}
PURPOSE = re.compile(r"(?:ייעוד|יעוד)\s+|התמורה.{0,80}תשמש|מחזור.{0,35}חוב|use of proceeds", re.I|re.S)
UNCERTAIN = re.compile(r"אין ודאות|ללא החלטה סופית|טרם.{0,35}(?:אושר|הושל|תוצאות|ביצוע)|טרם\s+התקבל[הו]?\s+(?:החלטה|עמדה|עמדת|אישור|היתר)|בטרם|אין אישור|אין.{0,30}מיידי|היעדר.{0,40}מיידי|שלב מקד(?:ים|מי)|אינ[והםן]\s+ודאי[תהםן]*|טרם.{0,35}נקבע|עדיין\s+לא\s+אושר|תלוי(?:ה|ים|ות)?\s+באישור")
MARKER = "בקרת מהותיות כלכלית מותנית"
POLICY = '''
סכומי תביעה או חשיפה המתוארים כ"למעלה מ-", "מעל" או "לפחות" הם גבול תחתון, לא אומדן סופי ולא תקרה. אין לכנותם זניחים או להוסיף "בלבד" כדי לשלול מהותיות. הפרד סכום נטען, אומדן חשיפה, הפרשה וסעדים שאינם כספיים; אם החשיפה אינה ניתנת לאמידה ציין זאת. אין להפוך כל תביעה למהותית אוטומטית. במכירה בתשלומים, משך גביית התמורה אינו תקופת ההכרה ברווח; אם מועד ההכרה לא דווח, ציין חסר ואל תפרוס את הרווח לפי לוח התשלומים. תרגום של דיווח קודם אינו ראיה שהאירוע כבר נמסר; קבע כפילות רק מול אישור מסירה קודם.
בקרת מהותיות כלכלית מותנית: אי ודאות, היעדר אישור סופי או היעדר השפעה מיידית אינם לבדם סיבה לסיווג not_material. בדוק מה חדש, מנגנון השפעה על רווח/תזרים/מימון/אסטרטגיה, היקף ותקופה, ותנאים למימוש. הפרד הסתברות מימוש מגודל ההשפעה המותנית. אל תהפוך כל שימוע או הארכה טכנית למהותיים אוטומטית; השווה למידע הקודם שסופק.
בהיתר פליטה או ברישיון הפעלה/ייצור הבחן בין תוקף הרישיון לבין היתר סביבתי, והשווה את המועד הנדרש לתאריך הדיווח. בחן סיכון להיקף ההפעלה, זמינות והכנסות גם כשטרם התקבלה החלטה וכשחסר אומדן כספי. זמינות למנהל המערכת אינה הוכחה להפעלה בפועל; היעדר היתר מאושר אינו לבדו הוכחת השבתה. נתח רק את היחידות שעליהן חל הדיווח, ואת החזקות המדווחת הישירות והעקיפות לפי מקורות מאומתים; אין להסיק שהחזקה ישירה קטנה היא מלוא החשיפה. אם חסר מידע על שרשרת ההחזקות, ציין חסר ואל תשלים אחוז מהזיכרון. שמור הבחנה בין הארכה טכנית לבין שינוי בסיכון הכלכלי.
באג"ח אין כלל המחייב להמתין לתוצאות הגיוס: הצעת מדף קונקרטית עם סכום, תנאים והתחייבויות מוקדמות מחייבת בחינת מהותיות כלכלית. הבחן בינה לבין בחינת אפשרות וטיוטה ללא תנאים. השווה לסדרת החוב הקיימת ולנתוני החברה הזמינים, בלי להציג סדרה יחידה כסך חובות החברה. קרא סעיף תמורת ההנפקה וייעודה; מחזור חוב אינו בהכרח גידול בחוב נטו או ברוטו. סכום גדול או יחס לסדרה לבדם אינם סף אוניברסלי. אין לפסול רק בגלל מכנה חסר; אם חסרה ראיה קריטית החזר unknown.
במיזוג/שינוי מבני בדוק גם השלכות מס עקיפות: הפרד הפסדים לצורכי מס, פוטנציאל קיזוז, נכס מס נדחה שהוכר וחיסכון מזומן. חישוב מס מותנה מותר רק כשבסיס ההפסד, שיעור המס, מגבלות קיזוז ותקופה מפורשים במקורות שסופקו. אל תניח שכל הפסד ניתן להעברה או לניצול. הבחן סך פוטנציאל מחיסכון שנתי, הוסף מגבלת רווח חייב ואישורים ותייג אומדן כתלוי תנאים. אל תשתמש בשיעור מס מהזיכרון.
במיזוג ובמשיכת הצעה מתחרה שמור את החריגים גם בנימוק המהותיות, לא רק בתקציר. No-Shop בכפוף לחריגים, ובפרט fiduciary out, אינו שולל כל הצעה חלופית ואינו מוכיח בלעדיות מוחלטת. משיכת הצעה מסוימת מוכיחה רק שאותה הצעה נמשכה. אין לקבוע שמחירה היה גבוה יותר אם המחיר לא דווח; הבחנה של הדירקטוריון שהיא עשויה להוביל להצעה עדיפה אינה מחיר מאומת. נסח: ההצעה המתחרה נמשכה והחרגת המציע הסתיימה, אך נשמרו החריגים המפורשים במקור. התאם ניסוח זה לעובדות בכל דיווח ואל תניח שקיימים חריגים כשהמקור אינו מציין אותם.
בנתוני אג"ח אמת את לוח הסילוקין מול סעיף הפירעון ותעודת האג"ח: הפרד מספר תשלומים כולל ממספר התשלומים בכל מדרגה, ודא שסכום אחוזי הקרן 100% ושמספר השנים מתאים ללא חפיפה. דוגמה חשבונית בלבד: שבעה תשלומים של 10% ושניים של 15% הם תשעה תשלומים ו-100%, ולא תשעה של 10% ועוד שניים של 15%. אל תעתיק מספרי דוגמה לדיווח אחר. אם המקורות סותרים ציין זאת ואל תמציא לוח. בהנפקה מרובת סדרות הצג התחייבויות מוקדמות לכל סדרה וסכום כולל רק לאחר התאמת היחידות; אין להציג נתון של סדרה אחת כסך ההתחייבויות. הפרד ערך נקוב מתמורה ברוטו ומנטו, ותחזית מהשלמה. תאריך הדיווח הוא תאריך המסמך הראשי; אין להחליפו בתאריך נספח דירוג. גיוס אינו מוכיח עלייה בחוב נטו או במינוף בלי בדיקת השימוש בתמורה ומכנה עקבי.
בעסקת רכישה או מכירה זהה במפורש את החברה המדווחת, הרוכש, המוכר וחברת היעד; נתח את ההשפעה על המדווחת, ואל תייחס למוכרת גידול בהחזקות או בהכנסות של הרוכשת. לכל סכום מרכזי אמת במקור מי משלם למי, בגין מה ובאילו תנאים. הפרד תמורה בסיסית, התאמות תמורה, תמורה מותנית, השקעה בציוד ואופציות עתידיות מתקרת שיפוי או אחריות. שיפוי מהמוכר לטובת הרוכש בגין הפרת מצגים אינו תשלום רכישה נוסף של הרוכש. קרא גם הערות שוליים וסעיפי השקעות המשך ומקורות מימון; אין לטעון שמימון חסר כאשר פורט מימון ממזומן. שליטה אינה בעלות של 100%; שמור את שיעור הרכישה וזכויות המיעוט. אל תקבע שהסכום משמעותי ביחס למקורות החברה או שמינופה השתנה ללא נתונים תומכים. לפני סיום ודא שההחלטה והנימוק הכלכלי עקביים: not_material מחייב הסבר מדוע השינוי אינו מהותי, ואינו יכול להסתמך רק על תנאים מתלים כשאותו נימוק טוען להשפעה משמעותית. אין להפוך כל רכישה למהותית אוטומטית; חסר ראייתי קריטי מחייב unknown.
קטעי רקע ממסמכים קודמים הם עובדות היסטוריות בלבד, לא ראיה שהמהלך הושלם. העדף מקור עדכני סותר. לכל נתון מספרי ציין תקופה, יחידה, מקור ועמוד. אם אין מקור תומך, ציין חסר.
בחר רק מדדים רלוונטיים לאירוע ולפעילות החברה; אין למלא missing ברשימת כל מדדי הסקטור. לאחר בדיקה כלכלית מותנית ניתן להוסיף שדה economic_assessment כמחרוזת עד 600 תווים עם ארבעה פריטים: שינוי: ...; מנגנון: ...; היקף: ...; תנאים: ... . זהו סיכום ציבורי של עובדות ומסקנה עם אסמכתאות קצרות, לא תיאור תהליך חשיבה.
'''

def topics(text):
    return {k for k, pattern in TOPICS.items() if pattern.search(text or "")}

def official(url):
    try:
        u = urlsplit(url)
        return (u.scheme == "https" and u.hostname == "mayafiles.tase.co.il"
                and not u.username and not u.password and u.port in (None,443)
                and not u.query and u.path.lower().endswith((".pdf", ".htm", ".html")))
    except (ValueError, TypeError):
        return False

def excerpts(parts, pdf_pages):
    """Keep verbatim windows from original pages before lossy compaction, with sources."""
    records, source = [], ""
    for part in parts:
        text = part.get("text", "")
        if text.startswith("מקור: "):
            source = text[6:].strip()
            continue
        if not official(source):
            continue
        pages = [text] if text else pdf_pages(part)
        for page, raw in enumerate(pages or [], 1):
            # Preserve original text and number order.
            for body in (raw,):
                matches = [(m.start(), key) for key, pattern in TOPICS.items() for m in pattern.finditer(body)]
                matches += [(m.start(), "purpose") for m in PURPOSE.finditer(body)]
                for pos, key in sorted(matches, key=lambda m: (m[1] != "purpose", m[1] != "tax", m[0]))[:2]:
                    record = {"source":source,"page":str(page),"topic":key,
                              "text":body[max(0,pos-220):pos+1300]}
                    if record not in records:
                        records.append(record)
    records.sort(key=lambda r:(r["topic"] != "purpose",r["topic"] != "tax"))
    return records[:8]

def remember(db, issuer, rid, published, records):
    if not issuer or not records or not published:
        return
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS economic_sources (issuer TEXT,rid INTEGER,published TEXT,records TEXT,PRIMARY KEY(issuer,rid))")
        db.execute("INSERT OR REPLACE INTO economic_sources VALUES (?,?,?,?)",(issuer,int(rid),published,json.dumps(records,ensure_ascii=False)))
        db.execute("DELETE FROM economic_sources WHERE issuer=? AND rid NOT IN (SELECT rid FROM economic_sources WHERE issuer=? ORDER BY rid DESC LIMIT 24)",(issuer,issuer))

def context(db, issuer, rid, title, parts, current, published):
    combined = title + " " + " ".join(p.get("text", "") for p in parts)
    wanted = topics(combined) | {r["topic"] for r in current}
    additions, sources = [], []
    # Relevant original-page evidence is restored even if the page missed compaction.
    records = list(current)
    try:
        now = date.fromisoformat(published[:10])
        rows = db.execute("SELECT rid,published,records FROM economic_sources WHERE issuer=? AND rid<? ORDER BY rid DESC LIMIT 24",(issuer,int(rid))).fetchall()
    except (ValueError, TypeError):
        rows = []
    except Exception as exc:
        # A fresh database has no context table until the first source is recorded.
        if "no such table" not in str(exc):
            raise
        rows = []
    historical = 0
    for old_id, old_date, payload in rows:
        try:
            age = (now-date.fromisoformat(old_date[:10])).days
        except ValueError:
            continue
        if not 0 <= age <= 550:
            continue
        for record in json.loads(payload):
            if historical >= 4:
                break
            if record["topic"] in wanted and official(record["source"]):
                records.append({**record,"historical":f"רקע היסטורי בלבד: דיווח {old_id}, תאריך {old_date}"})
                historical += 1
    for record in records:
        if not official(record["source"]):
            continue
        sources.append(record["source"])
        additions += [{"text":"מקור: "+record["source"]}, {"text":record.get("historical","קטע מהמקור הנוכחי לפני קיצור")+"; עמוד "+record["page"]+"\n"+record["text"]}]
    if wanted:
        additions.insert(0,{"text":MARKER+": בחן שינוי חדש, מנגנון, היקף ותנאים לפי המקורות. חסר ראייתי קריטי אינו היעדר מהותיות."})
    return additions, list(dict.fromkeys(sources))

def needs_review(result, parts):
    return (result.get("decision") == "not_material"
            and any(MARKER in p.get("text", "") for p in parts)
            and bool(UNCERTAIN.search(result.get("importance", "")+" "+result.get("missing", ""))))

def assessment_valid(value):
    return isinstance(value,str) and len(value)<=600 and all(re.search(label+r"\s*[^;\n]{8,}",value) for label in ("שינוי:","מנגנון:","היקף:","תנאים:"))

def financial_event_only_rejection(result, financial):
    """Reject event-only reasoning for financial statements, not their materiality."""
    if not financial or result.get("decision") != "not_material":
        return False
    body = " ".join(result.get(k, "") for k in ("summary", "importance", "economic_assessment"))
    event_only = re.search(r"(?:אין|אינו|אינה|לא).{0,80}(?:עסקה|שינוי בעלות|שינוי שליטה)", body)
    financial_evidence = re.search(
        r"(?:הכנסות|רווח|הפסד|תזרים|מכירות|מרווח|EBITDA|FFO|NOI|הפרשות|הון).{0,45}\d", body, re.I)
    return bool(event_only and not financial_evidence)
