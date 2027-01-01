"""Offline download regressions; never imports or starts the production worker."""
import ast
import logging
import base64
from pathlib import Path
import re
import types
import unittest
from urllib.parse import urlsplit, urljoin
from bs4 import BeautifulSoup
import extract

tree = ast.parse(Path(__file__).with_name('main.py').read_text())
function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'download')

class Response:
    is_redirect = False
    status_code = 200
    def __init__(self, data): self.data = data
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def iter_content(self, size):
        for i in range(0, len(self.data), size): yield self.data[i:i+size]

class DownloadTests(unittest.TestCase):
    def download(self, data, path='/ixbrl/X1.htm'):
        ns = dict(re=re, base64=base64, urlsplit=urlsplit, urljoin=urljoin,
                  BeautifulSoup=BeautifulSoup, Retryable=ValueError, DocumentTooLarge=ValueError, LOG=logging.getLogger("test"),
                  MAX_BYTES=12*1024*1024, MAX_IXBRL_BYTES=40*1024*1024, extract=extract,
                  document_url=lambda u: urlsplit(u).hostname == 'mayafiles.tase.co.il',
                  requests=types.SimpleNamespace(get=lambda *a, **kw: Response(data)))
        exec(compile(ast.Module(body=[function], type_ignores=[]), '<download>', 'exec'), ns)
        return ns['download']('https://mayafiles.tase.co.il'+path)

    def test_image_heavy_ixbrl_preserves_facts_and_footnotes(self):
        visible = '<p>Revenue 123.45 million; period Q3 2025.</p>' * 6
        doc = ('<html><ix:header><ix:hidden>hidden metadata</ix:hidden></ix:header>'
               '<img src="data:image/png;base64,' + 'A'*(13*1024*1024) + '">' + visible +
               '<p>Footnote: includes subsidiary; parent share 40%.</p></html>').encode()
        result = self.download(doc)['text']
        self.assertIn('Revenue 123.45 million; period Q3 2025.', result)
        self.assertIn('Footnote: includes subsidiary; parent share 40%.', result)
        self.assertNotIn('hidden metadata', result)

    def test_generic_html_limit_unchanged(self):
        with self.assertRaisesRegex(ValueError, 'byte limit'):
            self.download(b'x'*(13*1024*1024), '/rhtm/H1.htm')

    def test_ixbrl_wire_limit(self):
        with self.assertRaisesRegex(ValueError, 'byte limit'):
            self.download(b'x'*(41*1024*1024))

    def test_ixbrl_parsed_size_limit(self):
        with self.assertRaisesRegex(ValueError, 'context limit'):
            self.download(b'<html>'+b'x'*(13*1024*1024))

    def test_large_markup_pages_keep_end_footnotes_and_units(self):
        # Over both old limits: images plus CSS, but only a modest text payload.
        doc = ('<html><style>' + ' '*(13*1024*1024) + '</style>'
               '<img src="data:image/png;base64,' + 'A'*(13*1024*1024) + '">'
               '<ix:header><ix:hidden>999 million USD hidden</ix:hidden></ix:header>'
               '<div class="stl_view"><div>' + 'Revenue 100 million ILS. '*10 + '</div></div>'
               '<div class="stl_view"><p>Final footnote: parent share 40%; period 2025.</p>'
               '<input type="text" value="Loss -8 million ILS"><input type="hidden" value="hidden field">'
               '</div></html>').encode()
        pages = self.download(doc)['_text_pages']
        self.assertEqual(len(pages), 2)
        self.assertIn('Final footnote: parent share 40%; period 2025.', pages[1])
        self.assertIn('Loss -8 million ILS', pages[1])
        self.assertNotIn('hidden', '\n'.join(pages))

    def test_page_text_limit_and_incomplete_boundaries_fail_closed(self):
        for doc, message in [
            ('<div class="stl_view">'+'x'*1200001+'</div>', 'context limit'),
            ('<div class="stl_view">'+'x'*200+'</div>unaccounted footnote', 'incomplete'),
            ('<div class="stl_view">'+'x'*200, 'invalid'),
            ('<div class="stl_view"><div class="stl_view">'+'x'*200+'</div></div>', 'invalid')]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.download(doc.encode())

    def test_mixed_tagged_financial_pages_keep_order_and_footnotes(self):
        doc = ('<div class="stl_view">' + 'Introduction '*20 + '</div>'
               '<div class="q_stl_ q_stl_02"><div class="q_stl_view">'
               '<p>Assets 12,640,955 thousand ILS; comparison 10,956,300.</p>'
               '<p>Footnote: comparison reclassified.</p></div></div>'
               '<div class="stl_view">Last page</div>')
        pages = self.download(doc.encode())['_text_pages']
        self.assertEqual(len(pages), 3)
        self.assertIn('Assets 12,640,955', pages[1])
        self.assertIn('comparison reclassified', pages[1])
        self.assertEqual(pages[2], 'Last page')
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            self.download(doc.replace('class="q_stl_view"', 'class="unknown_view"').encode())

    def test_paginated_ixbrl_ranking_and_coverage_are_explicit(self):
        import quality
        source = 'https://mayafiles.tase.co.il/ixbrl/X1.htm'
        pages = ['opening '*30]*4 + ['annex '*300]*12 + ['תחזית הכנסות רווח גולמי 80 מיליון ש"ח הערת שוליים']
        doc = '<html>' + ''.join('<div class="stl_view">'+p+'</div>' for p in pages) + '</html>'
        part = self.download(doc.encode())
        compact, note = extract.compact_parts([{'text':'מקור: '+source}, part], budget=2000)
        self.assertIn('17', note)
        self.assertIn('iXBRL', note)
        index = quality.pages(compact)
        self.assertIn('הערת שוליים', index[source, '17'])
        self.assertNotIn('_text_pages', str(compact))
        self.assertLessEqual(sum(len(v) for v in index.values()), 2100)

    def test_generic_html_compaction_never_silently_truncates(self):
        compact, note = extract.compact_parts([{'text':'מקור: a'}, {'text':'a'*100},
                                               {'text':'מקור: b'}, {'text':'b'*100}], budget=150)
        self.assertIn('HTML קוצרו', note)
        self.assertEqual(sum(len(p['text']) for p in compact if not p['text'].startswith('מקור:')), 150)

    def test_text_limit_not_silently_truncated(self):
        with self.assertRaisesRegex(ValueError, 'context limit'):
            self.download(b'<p>'+b'x'*300001+b'</p>')

    def test_pdf_unchanged(self):
        pdf = b'%PDF-1.4 test'
        result = self.download(pdf, '/rpdf/P1.pdf')
        self.assertEqual(base64.b64decode(result['inlineData']['data']), pdf)

if __name__ == '__main__': unittest.main()
