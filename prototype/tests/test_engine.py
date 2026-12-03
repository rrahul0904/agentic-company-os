import unittest, sqlite3, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]))
from db import init_db, seed
from engine import policy_decision, create_delegation, resolve_approval
from task_execution import ExecutionUnavailable

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.conn=sqlite3.connect(":memory:"); self.conn.row_factory=sqlite3.Row; self.conn.execute("PRAGMA foreign_keys=ON")
        init_db(self.conn); self.ws=seed(self.conn)
    def tearDown(self): self.conn.close()
    def test_safe_action_allowed(self):
        self.assertEqual(policy_decision("research competitor pricing")["decision"],"ALLOW")
    def test_sensitive_action_requires_approval(self):
        self.assertEqual(policy_decision("send campaign email to all leads")["decision"],"REQUIRE_APPROVAL")
    @patch('engine.execute_task', return_value='Actual draft fixture')
    def test_delegation_completes_with_deliverables(self, provider):
        did=create_delegation(self.conn,self.ws,"research a new market opportunity")
        status=self.conn.execute("select status from delegations where id=?",(did,)).fetchone()[0]
        self.assertEqual(status,"SUCCEEDED")
        self.assertEqual(provider.call_count,4)
        tasks=self.conn.execute("select result from tasks where delegation_id=?",(did,)).fetchall()
        self.assertTrue(all(t[0]=='Actual draft fixture' for t in tasks))
        self.assertEqual(self.conn.execute("select cost from delegations where id=?",(did,)).fetchone()[0],0)
    @patch('engine.execute_task', return_value='Draft fixture')
    def test_approval_does_not_claim_execution(self, provider):
        did=create_delegation(self.conn,self.ws,"launch campaign and send email to all leads")
        a=self.conn.execute("select * from approvals where status='PENDING'").fetchone()
        self.assertIsNotNone(a)
        self.assertTrue(resolve_approval(self.conn,a["id"],True))
        self.assertFalse(resolve_approval(self.conn,a["id"],True))
        self.assertEqual(self.conn.execute("select status from delegations where id=?",(did,)).fetchone()[0],"BLOCKED")
        self.assertEqual(provider.call_count,3)
    @patch('engine.execute_task', side_effect=ExecutionUnavailable('disabled'))
    def test_provider_failure_blocks_downstream(self, provider):
        did=create_delegation(self.conn,self.ws,"research market")
        self.assertEqual(self.conn.execute("select status from delegations where id=?",(did,)).fetchone()[0],"FAILED")
        statuses=[r[0] for r in self.conn.execute("select status from tasks where delegation_id=?",(did,))]
        self.assertEqual(sorted(statuses),['BLOCKED','BLOCKED','BLOCKED','FAILED'])
        self.assertEqual(provider.call_count,1)
    @patch('engine.execute_task', return_value='Draft fixture')
    def test_rejection_remains_rejected(self, provider):
        did=create_delegation(self.conn,self.ws,"launch campaign and send email to all leads")
        a=self.conn.execute("select * from approvals where status='PENDING'").fetchone()
        self.assertTrue(resolve_approval(self.conn,a['id'],False))
        self.assertEqual(self.conn.execute("select status from delegations where id=?",(did,)).fetchone()[0],"REJECTED")

if __name__=='__main__': unittest.main()
