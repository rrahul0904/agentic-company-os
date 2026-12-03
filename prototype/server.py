from __future__ import annotations
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse
from pathlib import Path
from contextlib import closing
import json, os
from db import connect, init_db, seed, now, emit
from engine import create_delegation, resolve_approval, resume_pending, create_direct_task
from people import roster, add_department, save_draft, activate
from conversations import create_conversation, list_conversations, update_conversation, get_turns, submit_turn
from pause_controls import holds, set_hold
from budgets import usage_summary
from owner_auth import owner_config, login, logout, session_cookie, session_valid
from artifacts import list_artifacts, revisions, revise

ROOT = Path(__file__).parent
STATIC = ROOT / "static"
OWNER_CONFIG=owner_config()
QUEUE_MODE=os.environ.get("AGENTIC_QUEUE_MODE")=="1" or os.environ.get("AGENTIC_ENABLE_PROVIDER")=="1"
conn = connect(); init_db(conn); WORKSPACE_ID = seed(conn)

def rows(sql, params=()):
    with closing(connect()) as c, c:
        return [dict(r) for r in c.execute(sql,params).fetchall()]

def row(sql, params=()):
    with closing(connect()) as c, c:
        r=c.execute(sql,params).fetchone(); return dict(r) if r else None

class Handler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("[http]", fmt % args)

    def send_json(self, data, status=200, cookie=None):
        body=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status); self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        if cookie is not None: self.send_header("Set-Cookie",cookie)
        self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)

    def trusted_host(self):
        host=self.headers.get('Host','')
        return host in ('127.0.0.1:'+str(self.server.server_port),'localhost:'+str(self.server.server_port))

    def authorized(self):
        if OWNER_CONFIG is None: return True
        with closing(connect()) as c:
            return session_valid(c,WORKSPACE_ID,OWNER_CONFIG,self.headers.get('Cookie'))

    def serve_page(self,name):
        data=(STATIC/name).read_bytes()
        self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        p=urlparse(self.path).path
        if not self.trusted_host(): self.send_json({'error':'Invalid host'},403); return
        if p in ('/','/index.html'):
            self.serve_page('index.html' if self.authorized() else 'login.html'); return
        if p!='/api/health' and not self.authorized(): self.send_json({'error':'Sign-in required'},401); return
        if p == "/api/dashboard":
            agents=rows("SELECT * FROM agents WHERE workspace_id=? ORDER BY manager DESC, department,name",(WORKSPACE_ID,))
            delegations=rows("SELECT * FROM delegations WHERE workspace_id=? ORDER BY created_at DESC LIMIT 12",(WORKSPACE_ID,))
            with closing(connect()) as c, c:
                active_holds=holds(c,WORKSPACE_ID)
                usage=usage_summary(c,WORKSPACE_ID)
            company_paused=('company',WORKSPACE_ID) in active_holds
            for agent in agents:
                agent['paused']=('employee',agent['id']) in active_holds
            for delegation in delegations:
                delegation["tasks"]=rows("SELECT t.id,t.title,t.assigned_agent_id,t.status,t.result,t.depends_on FROM tasks t JOIN delegations d ON d.id=t.delegation_id WHERE d.id=? AND d.workspace_id=? ORDER BY t.created_at,t.id",(delegation["id"],WORKSPACE_ID))
                for task in delegation['tasks']:
                    task['paused']=('task',task['id']) in active_holds
                    task['held']=company_paused or task['paused'] or ('employee',task['assigned_agent_id']) in active_holds
            approvals=rows("SELECT * FROM approvals WHERE workspace_id=? AND status='PENDING' ORDER BY created_at DESC",(WORKSPACE_ID,))
            workflows=rows("SELECT * FROM workflows WHERE workspace_id=? ORDER BY name",(WORKSPACE_ID,))
            events=rows("SELECT * FROM events WHERE workspace_id=? ORDER BY id DESC LIMIT 20",(WORKSPACE_ID,))
            brain=rows("SELECT * FROM brain_entries WHERE workspace_id=? ORDER BY id DESC",(WORKSPACE_ID,))
            task_count=row("SELECT COUNT(*) n FROM tasks t JOIN delegations d ON d.id=t.delegation_id WHERE t.status='SUCCEEDED' AND d.workspace_id=?",(WORKSPACE_ID,))["n"]
            cost=row("SELECT COALESCE(SUM(cost),0) n FROM delegations WHERE workspace_id=?",(WORKSPACE_ID,))["n"]
            active=sum(1 for a in agents if a["status"]!="IDLE")
            total_dlgs=len(rows("SELECT id FROM delegations WHERE workspace_id=?",(WORKSPACE_ID,)))
            ok_dlgs=len(rows("SELECT id FROM delegations WHERE workspace_id=? AND status='SUCCEEDED'",(WORKSPACE_ID,)))
            success=None if total_dlgs==0 else round(ok_dlgs/total_dlgs*100,1)
            self.send_json({"authRequired":OWNER_CONFIG is not None,"queueMode":QUEUE_MODE,"companyPaused":company_paused,"usage":usage,"workspace":row("SELECT * FROM workspaces WHERE id=?",(WORKSPACE_ID,)),"agents":agents,"delegations":delegations,"approvals":approvals,"workflows":workflows,"events":events,"brain":brain,"kpis":{"activeAgents":active,"tasksCompleted":task_count,"cost":round(cost,2),"costMetered":False,"successRate":success}}); return
        if p == '/api/conversations':
            with closing(connect()) as c: self.send_json({'conversations':list_conversations(c,WORKSPACE_ID)})
            return
        if p.startswith('/api/conversations/'):
            parts=p.split('/')
            if len(parts)!=5 or parts[4]!='turns': self.send_json({'error':'Unknown conversation route'},404);return
            with closing(connect()) as c: turns=get_turns(c,WORKSPACE_ID,parts[3])
            if turns is None: self.send_json({'error':'Conversation not found'},404);return
            self.send_json({'turns':turns});return
        if p == "/api/people":
            with closing(connect()) as c: self.send_json(roster(c,WORKSPACE_ID))
            return
        if p == "/api/artifacts":
            with closing(connect()) as c, c: self.send_json({"artifacts":list_artifacts(c,WORKSPACE_ID)})
            return
        if p.startswith("/api/artifacts/"):
            parts=p.split('/')
            if len(parts)!=5 or parts[4] not in ("revisions","export"):
                self.send_json({"error":"Unknown artifact route"},404); return
            with closing(connect()) as c, c: history=revisions(c,WORKSPACE_ID,parts[3])
            if not history:
                self.send_json({"error":"Artifact not found"},404); return
            if parts[4]=="revisions": self.send_json({"revisions":history}); return
            body=history[0]["body"].encode()
            self.send_response(200); self.send_header("Content-Type","text/markdown; charset=utf-8"); self.send_header("Content-Disposition",'attachment; filename="deliverable.md"'); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body); return
        if p == "/api/health": self.send_json({"status":"ok","time":now()}); return
        self.send_error(404)

    def body(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("JSON content type required")
        n=int(self.headers.get("Content-Length","0"))
        if not 0 <= n <= 65536:
            raise ValueError("Invalid body size")
        data=json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(data,dict):
            raise ValueError("JSON object required")
        return data

    def do_POST(self):
        p=urlparse(self.path).path
        if not self.trusted_host() or (self.headers.get('Origin') and self.headers.get('Origin')!='http://'+self.headers.get('Host')):
            self.send_json({'error':'Invalid request origin'},403); return
        if p!='/api/auth/login' and not self.authorized(): self.send_json({'error':'Sign-in required'},401); return
        try:
            data=self.body()
        except (ValueError,UnicodeError):
            self.send_json({"error":"Invalid JSON request"},400); return
        if any(not isinstance(v,str) for v in data.values()):
            self.send_json({"error":"String fields required"},400); return
        if p == '/api/auth/login':
            if OWNER_CONFIG is None: self.send_json({'error':'Protected mode not enabled'},409); return
            with closing(connect()) as c:
                token,status=login(c,WORKSPACE_ID,OWNER_CONFIG,data.get('email',''),data.get('password',''))
            self.send_json({'ok':True} if token else {'error':'Sign-in failed'},status,session_cookie(token) if token else None); return
        if p == '/api/auth/logout':
            with closing(connect()) as c: logout(c,self.headers.get('Cookie'))
            self.send_json({'ok':True},200,session_cookie('')); return
        if p=='/api/conversations' or p.startswith('/api/conversations/'):
            try:
                with closing(connect()) as c, c:
                    c.execute('BEGIN IMMEDIATE')
                    if p=='/api/conversations':
                        result={'id':create_conversation(c,WORKSPACE_ID,data.get('employee_id',''),data.get('title',''))}
                    else:
                        parts=p.split('/')
                        if len(parts)!=5: raise ValueError('Unknown conversation route')
                        if parts[4]=='turns': result={'id':submit_turn(c,WORKSPACE_ID,parts[3],data.get('message',''),deferred=QUEUE_MODE)}
                        elif parts[4]=='update':
                            if not update_conversation(c,WORKSPACE_ID,parts[3],data.get('action',''),data.get('title','')): raise ValueError('Conversation not found')
                            result={'ok':True}
                        else: raise ValueError('Unknown conversation route')
                self.send_json(result,201);return
            except ValueError as exc:
                self.send_json({'error':str(exc)},400);return
        if p in ('/api/departments','/api/employees/draft','/api/employees/activate','/api/tasks'):
            try:
                with closing(connect()) as c, c:
                    c.execute('BEGIN IMMEDIATE')
                    if p=='/api/departments':
                        add_department(c,WORKSPACE_ID,data.get('name',''),data.get('description',''));result={'ok':True}
                    elif p=='/api/employees/draft': result=save_draft(c,WORKSPACE_ID,data)
                    elif p=='/api/employees/activate':
                        activate(c,WORKSPACE_ID,data.get('employee_id',''),data.get('version',''));result={'ok':True}
                    else:
                        title,brief=data.get('title','').strip(),data.get('brief','').strip()
                        if not title or not brief or len(title)>200 or len(brief)>4000: raise ValueError('Title and brief required')
                        result={'id':create_direct_task(c,WORKSPACE_ID,data.get('employee_id',''),title,brief,deferred=QUEUE_MODE)}
                self.send_json(result,201);return
            except ValueError as exc:
                self.send_json({'error':str(exc)},400);return
        if p == "/api/budget/retry":
            with closing(connect()) as c, c: resume_pending(c,WORKSPACE_ID,deferred=QUEUE_MODE)
            self.send_json({'ok':True},200); return
        if p == "/api/pause":
            scope,subject,action=data.get('scope'),data.get('subject_id'),data.get('action')
            if scope not in ('company','employee','task') or action not in ('pause','resume') or not subject:
                self.send_json({'error':'Invalid pause request'},400); return
            with closing(connect()) as c, c:
                c.execute('BEGIN IMMEDIATE')
                if not set_hold(c,WORKSPACE_ID,scope,subject,action=='pause'):
                    self.send_json({'error':'Subject not found'},404); return
                c.commit()
                if action=='resume': resume_pending(c,WORKSPACE_ID,deferred=QUEUE_MODE)
            self.send_json({'ok':True},200); return
        if p == "/api/delegations":
            goal=(data.get("goal") or "").strip()
            if not goal or len(goal)>4000: self.send_json({"error":"Goal must be 1–4000 characters"},400); return
            with closing(connect()) as c, c: did=create_delegation(c,WORKSPACE_ID,goal,deferred=QUEUE_MODE)
            self.send_json({"id":did},201); return
        if p.startswith("/api/approvals/"):
            parts=p.split('/')
            if len(parts)!=5 or parts[4] not in ("approve","reject"):
                self.send_json({"error":"Unknown approval action"},400); return
            aid,action=parts[3:]
            with closing(connect()) as c, c:
                c.execute("BEGIN IMMEDIATE")
                owned=c.execute("SELECT id FROM approvals WHERE id=? AND workspace_id=? AND status='PENDING'",(aid,WORKSPACE_ID)).fetchone()
                if not owned:
                    self.send_json({"error":"Pending approval not found"},404); return
                ok=resolve_approval(c,aid,action=="approve")
            self.send_json({"ok":ok},200 if ok else 409); return
        if p.startswith("/api/artifacts/"):
            parts=p.split('/')
            if len(parts)!=5 or parts[4]!="revisions":
                self.send_json({"error":"Unknown artifact route"},404); return
            try:
                with closing(connect()) as c, c:
                    c.execute("BEGIN IMMEDIATE")
                    version=revise(c,WORKSPACE_ID,parts[3],data.get("expected_version"),data.get("body"))
            except ValueError:
                self.send_json({"error":"Invalid revision body"},400); return
            if version is None: self.send_json({"error":"Artifact not found"},404); return
            if version is False: self.send_json({"error":"Version conflict; reload before editing"},409); return
            self.send_json({"version":version},201); return
        if p == "/api/brain":
            title=(data.get("title") or "").strip(); content=(data.get("content") or "").strip(); kind=(data.get("kind") or "note").strip()
            if not title or not content: self.send_json({"error":"title and content required"},400); return
            with closing(connect()) as c, c:
                c.execute("INSERT INTO brain_entries(workspace_id,kind,title,content,created_at) VALUES(?,?,?,?,?)",(WORKSPACE_ID,kind,title,content,now()))
                emit(c,WORKSPACE_ID,"KNOWLEDGE","INFO",f"Business Brain updated: {title}")
                c.commit()
            self.send_json({"ok":True},201); return
        self.send_error(404)

if __name__ == "__main__":
    port=int(os.environ.get("PORT","8080"));
    print(f"Agentic Company OS prototype: http://127.0.0.1:{port}")
    from worker import execution_lock
    from contextlib import nullcontext
    with (nullcontext() if QUEUE_MODE else execution_lock()):
        ThreadingHTTPServer(("127.0.0.1",port),Handler).serve_forever()
