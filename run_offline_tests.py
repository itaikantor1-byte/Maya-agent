"""Run regression suite with all outbound HTTP disabled."""
import unittest
import os
from unittest.mock import patch

with patch.dict(os.environ, {'PATH': os.environ.get('PATH', '')}, clear=True), \
        patch('requests.sessions.Session.request', side_effect=AssertionError('Outbound HTTP forbidden in tests')), \
        patch('socket.socket.connect', side_effect=AssertionError('Outbound socket forbidden in tests')), \
        patch('socket.create_connection', side_effect=AssertionError('Outbound socket forbidden in tests')), \
        patch('subprocess.Popen', side_effect=AssertionError('Subprocess forbidden in offline tests')):
    suite = unittest.defaultTestLoader.discover('.', pattern='test_*.py')
    result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
