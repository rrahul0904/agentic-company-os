"""Persistent conversation contracts with real local storage and fixture model responses."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]))
from db import connect, init_db, seed, now
from conversations import create_conversation, submit_turn, get_turns, update_conversation, chat_context
from worker import tick
import test_http_api


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.c=connect(':memory:');init_db(self.c);self.ws=seed(self.c)
    def tearDown(self):self.c.close()
    def test_history_is_scoped_and_replies_are_not_artifacts(self):
        with self.c:
            first=create_conversation(self.c,self.ws,'','Company');second=create_conversation(self.c,self.ws,'agent_research','Research')
        with patch('task_execution.budgeted_draft',return_value='First answer') as provider:
            submit_turn(self.c,self.ws,first,'Explain the plan');self.assertEqual(provider.call_count,1)
        with patch('task_execution.budgeted_draft',return_value='Second answer') as provider:
            submit_turn(self.c,self.ws,first,'What next?')
            self.assertEqual(provider.call_args.args[-1],[{'user':'Explain the plan','assistant':'First answer'}])
            submit_turn(self.c,self.ws,second,'What next?')
            self.assertEqual(provider.call_args.args[-1],[])
        self.assertEqual(len(get_turns(self.c,self.ws,first)),2)
        self.assertEqual(self.c.execute('SELECT count(*) FROM artifacts').fetchone()[0],0)
        self.assertIsNone(get_turns(self.c,'foreign',first))
    def test_archive_restore_and_pending_guard(self):
        with self.c:cid=create_conversation(self.c,self.ws,'','Thread')
        submit_turn(self.c,self.ws,cid,'First',deferred=True)
        with self.assertRaises(ValueError):submit_turn(self.c,self.ws,cid,'Second',deferred=True)
        with patch('engine.execute_task',return_value='Reply'):tick(self.c)
        with self.c:
            self.assertTrue(update_conversation(self.c,self.ws,cid,'archive'))
            self.assertFalse(update_conversation(self.c,'foreign',cid,'restore'))
        with self.assertRaises(ValueError):submit_turn(self.c,self.ws,cid,'Second')
        with self.c:self.assertTrue(update_conversation(self.c,self.ws,cid,'restore'))
        self.assertEqual(get_turns(self.c,self.ws,cid)[0]['result'],'Reply')
    def test_conversation_cannot_request_external_execution(self):
        with self.c:cid=create_conversation(self.c,self.ws,'','Thread')
        with patch('engine.execute_task',return_value='Discussion only'):
            submit_turn(self.c,self.ws,cid,'Send campaign email to all leads')
        self.assertEqual(self.c.execute('SELECT count(*) FROM approvals').fetchone()[0],0)
        self.assertIsNone(self.c.execute('SELECT action FROM tasks').fetchone()[0])


class ConversationHTTPTests(test_http_api.HTTPTests):
    test_draft_failure_and_persistence=None
    test_approval_block_and_invalid_requests=None
    def test_create_message_rename_archive_restore(self):
        status,d=self.request('/api/conversations',{'title':'Thread','employee_id':'agent_research'});self.assertEqual(status,201)
        path='/api/conversations/'+d['id']
        with patch('engine.execute_task',return_value='Reply'):
            self.assertEqual(self.request(path+'/turns',{'message':'Explain the evidence'})[0],201)
        self.assertEqual(self.request(path+'/turns')[1]['turns'][0]['result'],'Reply')
        self.assertEqual(self.request(path+'/update',{'action':'rename','title':'Evidence'})[0],201)
        self.assertEqual(self.request('/api/conversations')[1]['conversations'][0]['title'],'Evidence')
        self.assertEqual(self.request(path+'/update',{'action':'archive'})[0],201)
        self.assertEqual(self.request(path+'/turns',{'message':'Blocked'})[0],400)
        self.assertEqual(self.request(path+'/update',{'action':'restore'})[0],201)
        self.assertEqual(self.request(path+'/turns')[1]['turns'][0]['result'],'Reply')
