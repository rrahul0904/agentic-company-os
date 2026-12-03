"""Owner boundary checks for the protected loopback environment."""
import http.cookiejar
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import build_opener, HTTPCookieProcessor, Request, urlopen
from urllib.error import HTTPError
sys.path.insert(0,str(Path(__file__).parents[1]))
from owner_auth import owner_config, password_hash, verify, session_valid, login, session_cookie
from db import connect, init_db, seed
import test_http_api


class AuthStorageTests(unittest.TestCase):
    def test_live_provider_requires_owner_config(self):
        with patch.dict(os.environ,{'AGENTIC_ENABLE_PROVIDER':'1'},clear=True):
            with self.assertRaises(RuntimeError): owner_config()
    def test_password_and_session_scope_and_rotation(self):
        secret='fixture password only';verifier=password_hash(secret)
        self.assertTrue(verify(secret,verifier));self.assertFalse(verify('incorrect password',verifier))
        self.assertNotIn(secret,verifier)
        config=('owner@example.test',verifier)
        c=connect(':memory:')
        try:
            init_db(c);ws=seed(c)
            token,status=login(c,ws,config,config[0],secret)
            self.assertEqual(status,200);cookie=session_cookie(token).split(';')[0]
            self.assertTrue(session_valid(c,ws,config,cookie))
            self.assertFalse(session_valid(c,'foreign',config,cookie))
            self.assertFalse(session_valid(c,ws,(config[0],password_hash('another test password')),cookie))
            self.assertNotEqual(c.execute('SELECT token_digest FROM owner_sessions').fetchone()[0],token)
            with c: c.execute('UPDATE owner_sessions SET expires_at=0')
            self.assertFalse(session_valid(c,ws,config,cookie))
        finally: c.close()


class AuthHTTPTests(test_http_api.HTTPTests):
    test_draft_failure_and_persistence=None
    test_approval_block_and_invalid_requests=None
    def setUp(self):
        self.secret='fixture password only'
        self.env=patch.dict(os.environ,{'AGENTIC_REQUIRE_AUTH':'1','AGENTIC_OWNER_EMAIL':'owner@example.test','AGENTIC_OWNER_PASSWORD_HASH':password_hash(self.secret)},clear=True)
        self.env.start();self.addCleanup(self.env.stop)
        super().setUp()
        self.opener=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def request(self,path,data=None,headers=None):
        request=Request(self.base+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json',**(headers or {})})
        try:
            with self.opener.open(request,timeout=10) as response:return response.status,json.load(response)
        except HTTPError as e:return e.code,json.load(e)
    def test_protected_login_owner_actions_logout(self):
        with urlopen(self.base) as response:self.assertIn('Sign in',response.read().decode())
        self.assertEqual(self.request('/api/dashboard')[0],401)
        self.assertEqual(self.request('/api/pause',{'scope':'company','subject_id':'ws_demo','action':'pause'})[0],401)
        self.assertEqual(self.request('/api/auth/login',{'email':'owner@example.test','password':'wrong password'})[0],401)
        self.assertEqual(self.request('/api/auth/login',{'email':'owner@example.test','password':self.secret})[0],200)
        self.assertTrue(self.request('/api/dashboard')[1]['authRequired'])
        self.assertEqual(self.request('/api/pause',{'scope':'company','subject_id':'ws_demo','action':'pause'},{'Origin':'http://foreign.test'})[0],403)
        self.assertEqual(self.request('/api/pause',{'scope':'company','subject_id':'ws_demo','action':'pause'})[0],200)
        self.assertTrue(self.request('/api/dashboard')[1]['companyPaused'])
        self.assertEqual(self.request('/api/auth/logout',{})[0],200)
        self.assertEqual(self.request('/api/dashboard')[0],401)
