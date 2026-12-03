"""Queue acceptance: request lifetime independent, recovery conservatively fails closed."""
import os
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]))
from db import connect, init_db, seed, now
from engine import create_delegation
from worker import tick, recover_interrupted, execution_lock
from budgets import reserve
import test_http_api


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.c=connect(':memory:');init_db(self.c);self.ws=seed(self.c)
    def tearDown(self):self.c.close()
    def test_queued_work_survives_until_worker(self):
        with patch('engine.execute_task',return_value='Draft') as provider:
            did=create_delegation(self.c,self.ws,'Research market',deferred=True)
            provider.assert_not_called()
            self.assertEqual(self.c.execute('SELECT status FROM delegations WHERE id=?',(did,)).fetchone()[0],'QUEUED')
            tick(self.c);tick(self.c)
            self.assertEqual(provider.call_count,4)
            self.assertEqual(self.c.execute('SELECT count(*) FROM artifacts').fetchone()[0],4)
    def test_recovery_does_not_replay_reserved_step(self):
        did=create_delegation(self.c,self.ws,'Research market',deferred=True)
        task=self.c.execute("SELECT * FROM tasks WHERE delegation_id=? AND depends_on='[]'",(did,)).fetchone()
        dlg=self.c.execute('SELECT * FROM delegations WHERE id=?',(did,)).fetchone()
        policy={'model':'fixture','max_input_tokens':1000,'input_rate':1000000,'output_rate':2000000,'company_monthly':20000,'department_monthly':20000,'employee_monthly':20000,'goal_total':20000}
        with self.c:self.c.execute("UPDATE tasks SET status='RUNNING' WHERE id=?",(task['id'],))
        reserve(self.c,dlg,task,'Research',policy)
        self.assertEqual(recover_interrupted(self.c),1)
        self.assertEqual(self.c.execute('SELECT state FROM model_reservations').fetchone()[0],'UNKNOWN')
        self.assertEqual(self.c.execute('SELECT status FROM delegations WHERE id=?',(did,)).fetchone()[0],'RECONCILIATION_REQUIRED')
        with patch('engine.execute_task') as provider:tick(self.c);provider.assert_not_called()
    def test_unreserved_claim_can_requeue(self):
        did=create_delegation(self.c,self.ws,'Research market',deferred=True)
        with self.c:self.c.execute("UPDATE tasks SET status='RUNNING' WHERE delegation_id=? AND depends_on='[]'",(did,))
        self.assertEqual(recover_interrupted(self.c),1)
        with patch('engine.execute_task',return_value='Draft') as provider:tick(self.c);self.assertEqual(provider.call_count,4)


class WorkerHTTPTests(test_http_api.HTTPTests):
    test_draft_failure_and_persistence=None
    test_approval_block_and_invalid_requests=None
    def setUp(self):
        self.env=patch.dict(os.environ,{'AGENTIC_QUEUE_MODE':'1'});self.env.start();self.addCleanup(self.env.stop)
        super().setUp()
    def test_http_returns_before_work_and_worker_owns_lock(self):
        with patch('engine.execute_task',return_value='Draft') as provider:
            status,body=self.request('/api/delegations',{'goal':'Research market'})
            self.assertEqual(status,201);provider.assert_not_called()
            self.assertTrue(self.request('/api/dashboard')[1]['queueMode'])
            with execution_lock():
                with self.assertRaises(RuntimeError):
                    with execution_lock(): pass
                with closing(connect()) as c: tick(c)
            self.assertEqual(provider.call_count,4)
            self.assertEqual(self.request('/api/dashboard')[1]['delegations'][0]['status'],'SUCCEEDED')
