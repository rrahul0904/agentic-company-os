"""Independent documented behavior: reserve first, tightest cap wins, settle or retain."""
import io
import json
import os
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]))
from db import connect, init_db, seed
from engine import create_delegation, resume_pending
from budgets import usage_summary


class BudgetContractTests(unittest.TestCase):
    def setUp(self):
        self.c=connect(':memory:'); init_db(self.c); self.ws=seed(self.c)
        self.policy={'model':'test-pinned','max_input_tokens':1000,'input_rate':1000000,'output_rate':2000000,'company_monthly':20000,'department_monthly':20000,'employee_monthly':20000,'goal_total':20000}
    def tearDown(self): self.c.close()
    def env(self):
        return {'OPENAI_API_KEY':'fixture','AGENTIC_DRAFT_MODEL':'test-pinned','AGENTIC_ENABLE_PROVIDER':'1','AGENTIC_BUDGET_POLICY':json.dumps(self.policy)}
    def receipt(self):
        return io.BytesIO(json.dumps({'model':'test-pinned','usage':{'prompt_tokens':10,'completion_tokens':20},'choices':[{'finish_reason':'stop','message':{'content':'Draft'}}]}).encode())
    def status(self,did):
        return self.c.execute('SELECT status FROM delegations WHERE id=?',(did,)).fetchone()[0]
    def test_tightest_cap_prevents_provider_and_resume_reuses_task(self):
        self.policy['employee_monthly']=3999
        with patch.dict(os.environ,self.env(),clear=True),patch('task_execution.urlopen',side_effect=lambda *a,**k:self.receipt()) as call:
            did=create_delegation(self.c,self.ws,'Research market')
            self.assertEqual(self.status(did),'WAITING_BUDGET');call.assert_not_called()
            self.assertEqual(usage_summary(self.c,self.ws)['calls'],0)
            ids=[r[0] for r in self.c.execute('SELECT id FROM tasks WHERE delegation_id=?',(did,))]
            self.policy['employee_monthly']=20000
            with patch.dict(os.environ,self.env(),clear=True): resume_pending(self.c,self.ws)
            self.assertEqual(self.status(did),'SUCCEEDED');self.assertEqual(call.call_count,4)
            self.assertEqual(usage_summary(self.c,self.ws),{'charged':200,'held':0,'calls':4})
            self.assertEqual(ids,[r[0] for r in self.c.execute('SELECT id FROM tasks WHERE delegation_id=?',(did,))])
    def test_unknown_outcome_keeps_hold_and_limits_other_work(self):
        self.policy['company_monthly']=4000
        with patch.dict(os.environ,self.env(),clear=True),patch('task_execution.urlopen',side_effect=TimeoutError()) as call:
            did=create_delegation(self.c,self.ws,'Research market')
            self.assertEqual(self.status(did),'FAILED');self.assertEqual(call.call_count,1)
            self.assertEqual(usage_summary(self.c,self.ws),{'charged':0,'held':4000,'calls':1})
            second=create_delegation(self.c,self.ws,'Research another market')
            self.assertEqual(self.status(second),'WAITING_BUDGET');self.assertEqual(call.call_count,1)
    def test_reservation_exists_before_call_and_settles(self):
        def provider(*a,**k):
            self.assertEqual(usage_summary(self.c,self.ws)['held'],4000)
            return self.receipt()
        with patch.dict(os.environ,self.env(),clear=True),patch('task_execution.urlopen',side_effect=provider) as call:
            did=create_delegation(self.c,self.ws,'Research market')
            self.assertEqual(self.status(did),'SUCCEEDED');self.assertEqual(call.call_count,4)
            self.assertEqual(usage_summary(self.c,self.ws),{'charged':200,'held':0,'calls':4})
    def test_missing_policy_fails_closed(self):
        env=self.env();del env['AGENTIC_BUDGET_POLICY']
        with patch.dict(os.environ,env,clear=True),patch('task_execution.urlopen') as call:
            did=create_delegation(self.c,self.ws,'Research market')
            self.assertEqual(self.status(did),'WAITING_BUDGET');call.assert_not_called()

    def test_invalid_usage_receipt_retains_reservation(self):
        invalid=io.BytesIO(json.dumps({'model':'wrong-model','usage':{'prompt_tokens':10,'completion_tokens':20},'choices':[{'finish_reason':'stop','message':{'content':'Draft'}}]}).encode())
        with patch.dict(os.environ,self.env(),clear=True),patch('task_execution.urlopen',return_value=invalid):
            did=create_delegation(self.c,self.ws,'Research market')
            self.assertEqual(self.status(did),'FAILED')
            self.assertEqual(usage_summary(self.c,self.ws),{'charged':0,'held':4000,'calls':1})
            self.assertEqual(self.c.execute('SELECT state FROM model_reservations').fetchone()[0],'UNKNOWN')


import test_http_api


class BudgetHTTPTests(test_http_api.HTTPTests):
    test_draft_failure_and_persistence=None
    test_approval_block_and_invalid_requests=None
    def test_wait_state_and_retry_endpoint(self):
        policy={'model':'test-pinned','max_input_tokens':1000,'input_rate':1000000,'output_rate':2000000,'company_monthly':3999,'department_monthly':20000,'employee_monthly':20000,'goal_total':20000}
        env={'OPENAI_API_KEY':'fixture','AGENTIC_DRAFT_MODEL':'test-pinned','AGENTIC_ENABLE_PROVIDER':'1','AGENTIC_BUDGET_POLICY':json.dumps(policy)}
        def receipt(*a,**k):
            return io.BytesIO(json.dumps({'model':'test-pinned','usage':{'prompt_tokens':10,'completion_tokens':20},'choices':[{'finish_reason':'stop','message':{'content':'Draft'}}]}).encode())
        with patch.dict(os.environ,env,clear=True),patch('task_execution.urlopen',side_effect=receipt) as call:
            self.assertEqual(self.request('/api/delegations',{'goal':'Research market'})[0],201)
            self.assertEqual(self.request('/api/dashboard')[1]['delegations'][0]['status'],'WAITING_BUDGET')
            call.assert_not_called()
            policy['company_monthly']=20000
            with patch.dict(os.environ,{'AGENTIC_BUDGET_POLICY':json.dumps(policy)}):
                self.assertEqual(self.request('/api/budget/retry',{})[0],200)
            dashboard=self.request('/api/dashboard')[1]
            self.assertEqual(dashboard['delegations'][0]['status'],'SUCCEEDED')
            self.assertEqual(dashboard['usage'],{'charged':200,'held':0,'calls':4})
