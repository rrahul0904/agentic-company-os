import sqlite3
from contextlib import closing
import sys
import unittest
from pathlib import Path
from urllib.request import urlopen
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1]))
from db import init_db, seed, now
from artifacts import create_from_task, list_artifacts, revise, revisions
from engine import create_delegation
import test_http_api


class ArtifactStorageTests(unittest.TestCase):
    def test_scoped_version_history_and_failed_tasks(self):
        with closing(sqlite3.connect(':memory:')) as c, c:
            c.row_factory=sqlite3.Row
            c.execute('PRAGMA foreign_keys=ON')
            init_db(c); ws=seed(c)
            with patch('engine.execute_task',return_value='Initial draft'):
                create_delegation(c,ws,'Research a market')
            items=list_artifacts(c,ws)
            self.assertEqual(len(items),4)
            aid=items[0]['id']
            c.execute('INSERT INTO workspaces VALUES (?,?,?,?)',('other','Other','SUPERVISED',now()))
            self.assertEqual(list_artifacts(c,'other'),[])
            self.assertEqual(revisions(c,'other',aid),[])
            self.assertIsNone(revise(c,'other',aid,1,'Foreign edit'))
            self.assertEqual(revise(c,ws,aid,1,'Revised draft'),2)
            self.assertIs(revise(c,ws,aid,1,'Stale edit'),False)
            self.assertEqual([r['body'] for r in revisions(c,ws,aid)],['Revised draft','Initial draft'])
            self.assertEqual(next(a for a in list_artifacts(c,ws) if a['id']==aid)['body'],'Revised draft')
            with self.assertRaises(ValueError):
                revise(c,ws,aid,2,' ')
            with patch.dict('os.environ',{'AGENTIC_ENABLE_PROVIDER':'0'}):
                create_delegation(c,ws,'Research another market')
            self.assertEqual(len(list_artifacts(c,ws)),4)


class ArtifactHTTPTests(test_http_api.HTTPTests):
    # Override inherited tests to avoid duplicate discovery of the parent cases.
    test_draft_failure_and_persistence = None
    test_approval_block_and_invalid_requests = None

    def test_artifact_create_edit_history_export(self):
        self.assertEqual(self.request('/api/artifacts')[1]['artifacts'],[])
        with patch('engine.execute_task',return_value='Initial draft'):
            self.assertEqual(self.request('/api/delegations',{'goal':'Research a market'})[0],201)
        items=self.request('/api/artifacts')[1]['artifacts']
        self.assertEqual(len(items),4)
        aid=items[0]['id']; path='/api/artifacts/'+aid
        self.assertEqual(self.request(path+'/revisions',{'expected_version':'1','body':'Revised draft'}),(201,{'version':2}))
        self.assertEqual(self.request(path+'/revisions',{'expected_version':'1','body':'Stale edit'})[0],409)
        self.assertEqual(self.request(path+'/revisions',{'expected_version':'2','body':' '})[0],400)
        self.assertEqual(self.request('/api/artifacts/unknown/revisions')[0],404)
        versions=self.request(path+'/revisions')[1]['revisions']
        self.assertEqual([r['version'] for r in versions],[2,1])
        with urlopen(self.base+path+'/export') as response:
            self.assertEqual(response.read().decode(),'Revised draft')
            self.assertIn('attachment',response.headers['Content-Disposition'])
