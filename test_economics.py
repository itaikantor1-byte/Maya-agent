"""Offline regression checks: synthetic model outputs, no provider/mail/delivery calls."""
import json
import sqlite3
import unittest
from unittest.mock import patch
import economics
import cards
import main
import rules

SOURCE = "https://mayafiles.tase.co.il/rpdf/1788001-1789000/P1788423-00.pdf"
ASSESSMENT = "שינוי: הארכת מועד בלבד; מנגנון: אין שינוי בזכויות; היקף: אין שינוי בסכומים; תנאים: זהים למקור הקודם"

class EconomicsTests(unittest.TestCase):
    def test_source_validation(self):
        self.assertTrue(economics.official(SOURCE))
        for s in [SOURCE.replace('https:','http:'),SOURCE.replace('mayafiles.tase.co.il','evil.example'),SOURCE+'?secret=1','https://mayafiles.tase.co.il:bad/a.pdf']:
            self.assertFalse(economics.official(s))

    def test_footnote_after_first_pages(self):
        pages=['עמוד רגיל']*50+['ביאור: הפסדים לצורכי מס בסך 5300 מיליון. הניצול כפוף לאישור.']
        records=economics.excerpts([{'text':'מקור: '+SOURCE},{'inlineData':{}}],lambda p:pages)
        self.assertEqual(records[0]['page'],'51')
        self.assertIn('5300',records[0]['text'])

    def test_proceeds_and_budget(self):
        pages=['הרחבת סדרה בסכום 100 מיליון']*25+['ייעוד התמורה: למחזור חוב קיים ולפעילות השוטפת של החברה.']
        records=economics.excerpts([{'text':'מקור: '+SOURCE},{'inlineData':{}}],lambda p:pages)
        self.assertLessEqual(len(records),8)
        self.assertTrue(any('השוטפת' in r['text'] for r in records))

    def test_unreadable_not_fabricated(self):
        self.assertEqual(economics.excerpts([{'text':'מקור: '+SOURCE},{'inlineData':{}}],lambda p:None),[])

    def test_history_isolation(self):
        db=sqlite3.connect(':memory:')
        rec=[{'source':SOURCE,'page':'1','topic':'structure','text':'מיזוג עם תנאים היסטוריים'}]
        for issuer,rid,day in [('A','1','2026-01-01'),('B','2','2026-01-02'),('A','9','2026-01-03'),('A','3','2020-01-01'),('A','4','2027-01-01')]:
            economics.remember(db,issuer,rid,day,rec)
        parts,_=economics.context(db,'A','5','מיזוג',[],[],'2026-12-13')
        body=json.dumps(parts,ensure_ascii=False)
        self.assertIn('דיווח 1,',body)
        for i in [2,3,4,9]:self.assertNotIn('דיווח '+str(i)+',',body)

    def test_review_is_selective(self):
        parts=[{'text':economics.MARKER}]
        self.assertTrue(economics.needs_review({'decision':'not_material','importance':'טרם התקבלו תוצאות הגיוס'},parts))
        self.assertTrue(economics.needs_review({'decision':'not_material','importance':'אין ודאות להשלמת המיזוג'},parts))
        self.assertFalse(economics.needs_review({'decision':'material','importance':'אין ודאות'},parts))
        self.assertFalse(economics.needs_review({'decision':'not_material','importance':'אין ודאות'},[]))
        self.assertFalse(economics.needs_review({'decision':'not_material','importance':'עדכון טכני בלבד ללא שינוי'},parts))


    def test_electra_uncertainty_wording_requires_review(self):
        parts = [{"text": economics.MARKER}]
        for reason in (
            "ההנפקה לציבור אינה ודאית, היקפה ותנאיה הסופיים טרם נקבעו",
            "אין מדובר בגיוס חוב שבוצע אלא בשלב מקדמי בהליך אפשרי",
            "היקף ההנפקה אינו ודאי",
        ):
            with self.subTest(reason=reason):
                self.assertTrue(economics.needs_review(
                    {"decision": "not_material", "importance": reason}, parts))
                self.assertFalse(economics.needs_review(
                    {"decision": "material", "importance": reason}, parts))
                self.assertFalse(economics.needs_review(
                    {"decision": "not_material", "importance": reason}, []))

    def test_public_assessment(self):
        self.assertTrue(economics.assessment_valid(ASSESSMENT))
        self.assertFalse(economics.assessment_valid('שינוי: אין'))
        self.assertFalse(economics.assessment_valid(ASSESSMENT*10))

    def test_mixed_officer_event(self):
        self.assertFalse(main.excluded_notice('סיום כהונת דירקטור בעקבות ביטול ההפרדה המבנית'))
        self.assertIsNone(rules.classify('סיום כהונה בעקבות ביטול ההפרדה המבנית')[0])
        self.assertTrue(main.excluded_notice('סיום כהונת דירקטור'))
        self.assertTrue(main.excluded_notice('מועד פרסום דוחות כספיים'))

    def test_evaluate_review_does_not_send_or_replay(self):
        state=main.State(':memory:')
        rid='9999991'
        context={'issuer':'A','title':'מיזוג','published':'2026-12-14'}
        cached={'docs':[SOURCE],'parts':[{'text':'מיזוג מותנה באישורים'}],'context':context,'compacted':True}
        state.db.execute('INSERT INTO document_cache VALUES (?,?)',(rid,json.dumps(cached)))
        state.db.execute('INSERT INTO jobs(id,subject) VALUES (?,?)',(rid,'חברה - מיזוג'))
        state.db.commit()
        result={'decision':'not_material','importance':'אין ודאות להשלמת המיזוג','missing':'','facts':[]}
        with patch.object(cards,'ensure',return_value=None), patch.object(main,'analyze_with_backup',side_effect=lambda *a:dict(result)) as ai, patch.object(main,'download',side_effect=AssertionError('no downloads')):
            with self.assertRaises(main.WorkDeferred):main.evaluate(state,rid,'unused','mock','mock')
            self.assertEqual(main.evaluate(state,rid,'unused','mock','mock')[0]['decision'],'unknown')
            result['economic_assessment']=ASSESSMENT
            self.assertEqual(main.evaluate(state,rid,'unused','mock','mock')[0]['decision'],'not_material')
            result['decision']='material'
            result['importance']='חדש: השלמת שינוי; ביחס לחברה: המבנה השתנה; השפעה: איחוד פעילות; תנאים: התקבלו האישורים'
            self.assertEqual(main.evaluate(state,rid,'unused','mock','mock')[0]['decision'],'material')
        self.assertEqual(state.db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0],0)
        self.assertEqual(state.db.execute('SELECT COUNT(*) FROM review').fetchone()[0],0)
        self.assertEqual(json.loads(state.db.execute('SELECT payload FROM document_cache').fetchone()[0]),cached)

if __name__ == '__main__':
    unittest.main()
