"""Documented behavior: hire draft, activate, version activation, direct assignment."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]))
from db import connect, init_db, seed
from people import add_department, save_draft, activate, roster
from engine import create_direct_task
from worker import tick
import test_http_api


def profile(**changes):
    return {'name':'Taylor','role':'Analyst','department':'Analytics','manager_id':'','model':'Auto','instructions':'Use supplied facts','responsibilities':'Draft analysis',**changes}


class PeopleTests(unittest.TestCase):
    def setUp(self):
        self.c=connect(':memory:');init_db(self.c);self.ws=seed(self.c)
        with self.c:add_department(self.c,self.ws,'Analytics','Reports')
    def tearDown(self):self.c.close()
    def test_draft_activation_and_direct_assignment(self):
        with patch('engine.execute_task',return_value='Draft') as provider:
            with self.c:d=save_draft(self.c,self.ws,profile())
            self.assertFalse(any(a['id']==d['employee_id'] for a in roster(self.c,self.ws)['employees']))
            with self.assertRaises(ValueError):create_direct_task(self.c,self.ws,d['employee_id'],'Report','Analyze figures')
            with self.c:activate(self.c,self.ws,d['employee_id'],d['version'])
            provider.assert_not_called()
            did=create_direct_task(self.c,self.ws,d['employee_id'],'Report','Analyze figures',deferred=True)
            tick(self.c);self.assertEqual(provider.call_count,1)
            task=self.c.execute('SELECT * FROM tasks WHERE delegation_id=?',(did,)).fetchone()
            self.assertEqual(task['assigned_agent_id'],d['employee_id'])
            self.assertEqual(json.loads(self.c.execute('SELECT profile FROM task_profiles WHERE task_id=?',(task['id'],)).fetchone()[0])['version'],1)
    def test_edit_does_not_change_live_until_activate(self):
        with self.c:
            d=save_draft(self.c,self.ws,profile());activate(self.c,self.ws,d['employee_id'],1)
            new=save_draft(self.c,self.ws,profile(employee_id=d['employee_id'],role='Senior analyst'))
        self.assertEqual(self.c.execute('SELECT role FROM agents WHERE id=?',(d['employee_id'],)).fetchone()[0],'Analyst')
        with self.c:activate(self.c,self.ws,d['employee_id'],new['version'])
        self.assertEqual(self.c.execute('SELECT role FROM agents WHERE id=?',(d['employee_id'],)).fetchone()[0],'Senior analyst')
        self.assertEqual([v['state'] for v in roster(self.c,self.ws)['versions']],['ACTIVE','SUPERSEDED'])
    def test_invalid_activation_and_manager_rejected(self):
        with self.c:d=save_draft(self.c,self.ws,profile(instructions=''))
        with self.assertRaises(ValueError):activate(self.c,self.ws,d['employee_id'],1)
        with self.assertRaises(ValueError):save_draft(self.c,self.ws,profile(manager_id='unknown'))
        with self.assertRaises(ValueError):add_department(self.c,self.ws,'analytics','')


class PeopleHTTPTests(test_http_api.HTTPTests):
    test_draft_failure_and_persistence=None
    test_approval_block_and_invalid_requests=None
    def test_hire_activate_and_assign(self):
        self.assertEqual(self.request('/api/departments',{'name':'Analytics','description':'Reports'})[0],201)
        status,d=self.request('/api/employees/draft',profile());self.assertEqual(status,201)
        payload={'employee_id':d['employee_id'],'title':'Report','brief':'Analyze figures'}
        self.assertEqual(self.request('/api/tasks',payload)[0],400)
        self.assertEqual(self.request('/api/employees/activate',{'employee_id':d['employee_id'],'version':'1'})[0],201)
        with patch('engine.execute_task',return_value='Draft') as provider:
            self.assertEqual(self.request('/api/tasks',payload)[0],201);self.assertEqual(provider.call_count,1)
        self.assertEqual(self.request('/api/artifacts')[1]['artifacts'][0]['body'],'Draft')
