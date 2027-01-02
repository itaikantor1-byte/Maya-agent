import ast
import json
import logging
from pathlib import Path
import re
import sqlite3
import types
import unittest
import cards
import economics
import quality
import numeric_review
import time

BAD = {'decision': 'not_material', 'summary': 'הדוח הרבעוני לשנת 2026 אינו מכיל מידע מהותי אודות עסקה או שינוי בעלות', 'importance': 'אין מידע על עסקה או שינוי בעלות שמצדיק סיווג מהותי', 'missing': ''}

class FinancialGuardTests(unittest.TestCase):
    def test_event_only_rejection_and_controls(self):
        self.assertTrue(economics.financial_event_only_rejection(BAD, True))
        self.assertFalse(economics.financial_event_only_rejection(BAD, False))
        for decision in ('material', 'unknown', 'duplicate'):
            self.assertFalse(economics.financial_event_only_rejection(dict(BAD, decision=decision), True))
        good = dict(BAD, importance='הכנסות הרבעון 100 מיליון לעומת 99 מיליון בתקופה המקבילה, ללא שינוי מהותי במרווחים')
        self.assertFalse(economics.financial_event_only_rejection(good, True))

    def test_evaluate_bounded_review_without_delivery_or_replay(self):
        # Execute the actual evaluate function with isolated in-memory collaborators.
        tree = ast.parse(Path('main.py').read_text())
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'evaluate')
        class Deferred(Exception): pass
        class State:
            def __init__(self):
                self.db = sqlite3.connect(':memory:')
                self.meta = {}
                self.db.executescript('CREATE TABLE document_cache(id,payload); CREATE TABLE jobs(id,subject); CREATE TABLE sent(id,analysis); CREATE TABLE company_reports(id); CREATE TABLE outbox(id,status);')
            def get(self,k): return self.meta.get(k)
            def set(self,k,v): self.meta[k]=v
        state=State()
        quality.init(state.db)
        cached={'docs': [], 'parts': [{'text': 'מקור כספי לבדיקה'}], 'context': {'title':'דוח רבעון 3 לשנת 2026'}, 'compacted': True}
        state.db.execute('INSERT INTO document_cache VALUES (?,?)',('9999991',json.dumps(cached)))
        state.db.execute('INSERT INTO jobs VALUES (?,?)',('9999991','דוח רבעון 3 לשנת 2026'))
        result=dict(BAD)
        calls=[]
        def analyze(*args): calls.append(args);return dict(result)
        ns=dict(quality=quality,numeric_review=numeric_review,time=time,json=json,re=re,cards=cards,economics=economics,LOG=logging.getLogger('test'),WorkDeferred=Deferred,AnalysisRateLimit=type('Rate',(Exception,),{}),AnalysisFailure=type('Failure',(Exception,),{}),rules=types.SimpleNamespace(classify=lambda s:(None,None)),reporting_company=lambda *a:'',adjustment_rows=lambda p:[],event_kind=lambda t:'financial',analyze_with_backup=analyze,insurance_transition=lambda t:False)
        exec(compile(ast.Module(body=[node],type_ignores=[]),'main.py','exec'),ns)
        with self.assertRaises(Deferred):ns['evaluate'](state,'9999991','unused','mock','mock')
        self.assertEqual(ns['evaluate'](state,'9999991','unused','mock','mock')[0]['decision'],'unknown')
        self.assertTrue(any('בקרת דוח כספי' in p.get('text','') for p in calls[-1][1]))
        result.update(decision='material',importance='חדש: שינוי תוצאות; ביחס לחברה: שינוי במגזר; השפעה: שיפור פעילות; תנאים: ללא תנאי מתלה')
        self.assertEqual(ns['evaluate'](state,'9999991','unused','mock','mock')[0]['decision'],'material')
        self.assertEqual(state.db.execute('SELECT count(*) FROM outbox').fetchone()[0],0)
        self.assertEqual(json.loads(state.db.execute('SELECT payload FROM document_cache').fetchone()[0]),cached)

if __name__ == '__main__': unittest.main()
