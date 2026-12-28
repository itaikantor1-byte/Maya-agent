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
                  MAX_BYTES=12*1024*1024, MAX_IXBRL_BYTES=24*1024*1024,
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
            self.download(b'x'*(25*1024*1024))

    def test_ixbrl_parsed_size_limit(self):
        with self.assertRaisesRegex(ValueError, 'byte limit'):
            self.download(b'<html>'+b'x'*(13*1024*1024))

    def test_text_limit_not_silently_truncated(self):
        with self.assertRaisesRegex(ValueError, 'context limit'):
            self.download(b'<p>'+b'x'*300001+b'</p>')

    def test_pdf_unchanged(self):
        pdf = b'%PDF-1.4 test'
        result = self.download(pdf, '/rpdf/P1.pdf')
        self.assertEqual(base64.b64decode(result['inlineData']['data']), pdf)

if __name__ == '__main__': unittest.main()
