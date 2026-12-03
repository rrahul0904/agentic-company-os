"""Loopback HTTP integration checks with isolated SQLite storage."""
import importlib
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parents[1]))
import db


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = db.DB_PATH
        db.DB_PATH = Path(self.tmp.name) / 'test.db'
        self.server = importlib.reload(sys.modules['server']) if 'server' in sys.modules else importlib.import_module('server')
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), self.server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:' + str(self.http.server_port)

    def tearDown(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join()
        self.server.conn.close()
        db.DB_PATH = self.old_db
        self.tmp.cleanup()

    def request(self, path, data=None):
        req = Request(self.base + path, data=None if data is None else json.dumps(data).encode(), headers={'Content-Type':'application/json'})
        try:
            with urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except HTTPError as e:
            return e.code, json.load(e)

    def test_draft_failure_and_persistence(self):
        status, dashboard = self.request('/api/dashboard')
        self.assertEqual(status, 200)
        self.assertIsNone(dashboard['kpis']['successRate'])
        self.assertFalse(dashboard['kpis']['costMetered'])
        with patch.dict(os.environ, {'AGENTIC_ENABLE_PROVIDER':'0'}):
            status, created = self.request('/api/delegations', {'goal':'Research a market'})
        self.assertEqual(status, 201)
        _, dashboard = self.request('/api/dashboard')
        delegation = next(d for d in dashboard['delegations'] if d['id']==created['id'])
        self.assertEqual(delegation['status'], 'FAILED')
        self.assertTrue(any(t['result']=='Draft provider not configured and enabled' for t in delegation['tasks']))
        self.assertEqual(self.request('/api/brain', {'title':'Test note','content':'Persisted'})[0],201)
        self.assertTrue(any(b['content']=='Persisted' for b in self.request('/api/dashboard')[1]['brain']))

    def test_approval_block_and_invalid_requests(self):
        self.assertEqual(self.request('/api/delegations', {'goal':42})[0],400)
        self.assertEqual(self.request('/api/approvals/bogus/unknown', {})[0],400)
        self.assertEqual(self.request('/api/approvals/bogus/approve', {})[0],404)
        with patch('engine.execute_task', return_value='Fixture draft'):
            self.assertEqual(self.request('/api/delegations', {'goal':'Launch campaign and send email to all leads'})[0],201)
        _, dashboard = self.request('/api/dashboard')
        aid = dashboard['approvals'][0]['id']
        self.assertEqual(self.request('/api/approvals/'+aid+'/approve', {})[0],200)
        self.assertEqual(self.request('/api/approvals/'+aid+'/approve', {})[0],404)
        _, dashboard = self.request('/api/dashboard')
        self.assertEqual(dashboard['delegations'][0]['status'],'BLOCKED')
        self.assertTrue(any(t['result']=='Fixture draft' for t in dashboard['delegations'][0]['tasks']))
        self.assertFalse(dashboard['approvals'])
