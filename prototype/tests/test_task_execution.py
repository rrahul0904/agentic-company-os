from contextlib import closing
import io
import json
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1]))
from task_execution import ExecutionUnavailable, execute_task, generate_draft


class ExecutionTests(unittest.TestCase):
    def test_disabled_provider(self):
        with patch.dict(os.environ, {}, clear=True), patch('task_execution.urlopen') as call:
            with self.assertRaises(ExecutionUnavailable):
                generate_draft('g', 't', 'r', [], [])
            call.assert_not_called()

    def test_provider_receipt(self):
        receipt = {"choices": [{"finish_reason": "stop", "message": {"content": "A useful draft"}}]}
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'test', 'AGENTIC_DRAFT_MODEL': 'test', 'AGENTIC_ENABLE_PROVIDER': '1'}, clear=True), patch('task_execution.urlopen', return_value=io.BytesIO(json.dumps(receipt).encode())) as call:
            self.assertEqual(generate_draft('g', 't', 'r', [], [], lambda _: None), 'A useful draft')
            self.assertEqual(call.call_args.args[0].full_url, 'https://api.openai.com/v1/chat/completions')

    def test_incomplete_receipt(self):
        receipt = {"choices": [{"finish_reason": "length", "message": {"content": "partial"}}]}
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'test', 'AGENTIC_DRAFT_MODEL': 'test', 'AGENTIC_ENABLE_PROVIDER': '1'}, clear=True), patch('task_execution.urlopen', return_value=io.BytesIO(json.dumps(receipt).encode())):
            with self.assertRaises(ExecutionUnavailable):
                generate_draft('g', 't', 'r', [], [], lambda _: None)

    def test_workspace_and_dependency_isolation(self):
        with closing(sqlite3.connect(':memory:')) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.executescript("""
                CREATE TABLE agents(id, workspace_id, role, department);
                CREATE TABLE brain_entries(id, workspace_id, title, content);
                CREATE TABLE tasks(id, delegation_id, title, result, status);
                INSERT INTO agents VALUES ('a','w','analyst','research');
                INSERT INTO brain_entries VALUES (1,'w','own','note'),(2,'other','secret','private');
                INSERT INTO tasks VALUES ('d','dlg','prior','draft','SUCCEEDED'),('foreign','other','prior','secret','SUCCEEDED');
            """)
            dlg = {'id':'dlg','workspace_id':'w','goal':'goal'}
            task = {'assigned_agent_id':'a','title':'task','depends_on':'["d"]'}
            with patch('task_execution.budgeted_draft', return_value='draft') as call:
                self.assertEqual(execute_task(conn, dlg, task), 'draft')
                self.assertEqual(call.call_args.args[5], [{'title':'own','content':'note'}])
                self.assertEqual(call.call_args.args[6], [{'title':'prior','result':'draft'}])
                task['depends_on'] = '["foreign"]'
                with self.assertRaises(ExecutionUnavailable):
                    execute_task(conn, dlg, task)
                task['assigned_agent_id'] = 'foreign'
                with self.assertRaises(ExecutionUnavailable):
                    execute_task(conn, dlg, task)
