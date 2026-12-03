"""Specification-based tests: new work waits; in-flight step finishes; resume preserves work."""
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]))
from db import connect, init_db, seed, now
from engine import create_delegation, resume_pending
from pause_controls import set_hold, holds
import test_http_api


class PauseContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'pause.db'
        self.c=connect(self.path); init_db(self.c); self.ws=seed(self.c)
    def tearDown(self):
        self.c.close(); self.tmp.cleanup()
    def state(self,did):
        return self.c.execute('SELECT status FROM delegations WHERE id=?',(did,)).fetchone()[0]
    def hold(self,scope,subject,paused=True):
        with self.c:
            return set_hold(self.c,self.ws,scope,subject,paused)
    def test_company_hold_is_durable_and_resume_does_not_repeat(self):
        self.assertTrue(self.hold('company',self.ws))
        with patch('engine.execute_task',return_value='Draft') as provider:
            did=create_delegation(self.c,self.ws,'Research market')
            self.assertEqual(self.state(did),'PAUSED'); provider.assert_not_called()
            with closing(connect(self.path)) as reopened:
                self.assertIn(('company',self.ws),holds(reopened,self.ws))
            self.hold('company',self.ws,False); resume_pending(self.c,self.ws)
            self.assertEqual(self.state(did),'SUCCEEDED'); self.assertEqual(provider.call_count,4)
            resume_pending(self.c,self.ws); self.assertEqual(provider.call_count,4)
            self.assertEqual(self.c.execute('SELECT count(*) FROM artifacts').fetchone()[0],4)
    def test_employee_and_task_holds_compose(self):
        self.hold('employee','agent_research')
        with patch('engine.execute_task',return_value='Draft') as provider:
            did=create_delegation(self.c,self.ws,'Research market')
            task=self.c.execute("SELECT id FROM tasks WHERE delegation_id=? AND assigned_agent_id='agent_research'",(did,)).fetchone()[0]
            self.hold('task',task); self.hold('employee','agent_research',False)
            resume_pending(self.c,self.ws); provider.assert_not_called()
            self.assertEqual(self.state(did),'PAUSED')
            self.hold('task',task,False); resume_pending(self.c,self.ws)
            self.assertEqual(self.state(did),'SUCCEEDED'); self.assertEqual(provider.call_count,4)
    def test_pause_during_call_stops_next_step(self):
        started=threading.Event(); release=threading.Event(); result=[]; errors=[]
        def provider(*args):
            started.set()
            if not release.wait(5): raise RuntimeError('fixture timed out')
            return 'Draft'
        def run():
            try:
                with closing(connect(self.path)) as c: result.append(create_delegation(c,self.ws,'Research market'))
            except Exception as exc: errors.append(exc)
        with patch('engine.execute_task',side_effect=provider) as call:
            t=threading.Thread(target=run); t.start()
            try:
                self.assertTrue(started.wait(5)); self.hold('company',self.ws)
            finally:
                release.set(); t.join(10)
            self.assertFalse(t.is_alive()); self.assertFalse(errors)
            self.assertEqual(self.state(result[0]),'PAUSED'); self.assertEqual(call.call_count,1)
            self.hold('company',self.ws,False); resume_pending(self.c,self.ws)
            self.assertEqual(self.state(result[0]),'SUCCEEDED'); self.assertEqual(call.call_count,4)
    def test_foreign_subject_rejected_and_repeated_pause_is_idempotent(self):
        with self.c:
            self.c.execute('INSERT INTO workspaces VALUES (?,?,?,?)',('foreign','Foreign','SUPERVISED',now()))
        self.assertFalse(self.hold('company','foreign'))
        self.assertFalse(self.hold('task','missing'))
        self.hold('company',self.ws); self.hold('company',self.ws)
        self.assertEqual(self.c.execute("SELECT count(*) FROM events WHERE category='PAUSE'").fetchone()[0],1)


class PauseHTTPTests(test_http_api.HTTPTests):
    test_draft_failure_and_persistence=None
    test_approval_block_and_invalid_requests=None
    def test_pause_and_resume_api(self):
        ws=self.request('/api/dashboard')[1]['workspace']['id']
        payload={'scope':'company','subject_id':ws,'action':'pause'}
        self.assertEqual(self.request('/api/pause',payload)[0],200)
        with patch('engine.execute_task',return_value='Draft') as provider:
            self.assertEqual(self.request('/api/delegations',{'goal':'Research market'})[0],201)
            dash=self.request('/api/dashboard')[1]
            self.assertTrue(dash['companyPaused']); self.assertTrue(all(t['held'] for t in dash['delegations'][0]['tasks']))
            provider.assert_not_called()
            self.assertEqual(self.request('/api/pause',{**payload,'subject_id':'foreign'})[0],404)
            self.assertEqual(self.request('/api/pause',{**payload,'action':'resume'})[0],200)
            self.assertFalse(self.request('/api/dashboard')[1]['companyPaused']); self.assertEqual(provider.call_count,4)
