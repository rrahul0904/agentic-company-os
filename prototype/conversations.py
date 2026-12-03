"""Persistent owner conversations. Chat cannot grant access or execute external actions."""
import uuid
from db import now, emit


def init_conversations(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id), employee_id TEXT REFERENCES agents(id), title TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS conversation_turns(id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id), task_id TEXT NOT NULL UNIQUE REFERENCES tasks(id), message TEXT NOT NULL, created_at TEXT NOT NULL);
    """)


def create_conversation(conn, ws, employee, title):
    if employee and not conn.execute('SELECT 1 FROM agents WHERE workspace_id=? AND id=?',(ws,employee)).fetchone(): raise ValueError('Employee not available')
    title=title.strip() or 'New conversation'
    if len(title)>200: raise ValueError('Conversation title too long')
    cid='chat_'+uuid.uuid4().hex
    conn.execute('INSERT INTO conversations VALUES (?,?,?,?,0,?)',(cid,ws,employee or None,title,now()))
    return cid


def list_conversations(conn, ws):
    return [dict(r) for r in conn.execute('SELECT c.*,a.name AS employee_name FROM conversations c LEFT JOIN agents a ON a.id=c.employee_id WHERE c.workspace_id=? ORDER BY c.created_at DESC,c.id',(ws,))]


def update_conversation(conn, ws, cid, action, title=''):
    if action=='rename':
        title=title.strip()
        if not title or len(title)>200: raise ValueError('Title must be 1–200 characters')
        return conn.execute('UPDATE conversations SET title=? WHERE id=? AND workspace_id=?',(title,cid,ws)).rowcount==1
    if action not in ('archive','restore'): raise ValueError('Unknown conversation action')
    return conn.execute('UPDATE conversations SET archived=? WHERE id=? AND workspace_id=?',(int(action=='archive'),cid,ws)).rowcount==1


def get_turns(conn, ws, cid):
    if not conn.execute('SELECT 1 FROM conversations WHERE id=? AND workspace_id=?',(cid,ws)).fetchone(): return None
    return [dict(r) for r in conn.execute('SELECT m.id,m.message,m.created_at,t.status,t.result,t.id AS task_id FROM conversation_turns m JOIN tasks t ON t.id=m.task_id WHERE m.conversation_id=? ORDER BY m.created_at,m.id',(cid,))]


def submit_turn(conn, ws, cid, message, deferred=False):
    from engine import advance, id_
    message=message.strip()
    if not message or len(message)>4000: raise ValueError('Message must be 1–4000 characters')
    chat=conn.execute('SELECT * FROM conversations WHERE id=? AND workspace_id=? AND archived=0',(cid,ws)).fetchone()
    if not chat: raise ValueError('Active conversation not found')
    if conn.execute("SELECT 1 FROM conversation_turns m JOIN tasks t ON t.id=m.task_id WHERE m.conversation_id=? AND t.status IN ('QUEUED','RUNNING','WAITING_BUDGET','WAITING_APPROVAL')",(cid,)).fetchone(): raise ValueError('Previous reply is still pending')
    employee=chat['employee_id'] or 'agent_ops'
    if not conn.execute('SELECT 1 FROM agents WHERE workspace_id=? AND id=?',(ws,employee)).fetchone(): raise ValueError('Employee not available')
    did,tid,mid,ts=id_('dlg'),id_('tsk'),id_('msg'),now()
    conn.execute('INSERT INTO delegations VALUES(?,?,?,?,?,?,?,?)',(did,ws,message,'QUEUED' if deferred else 'RUNNING',employee,0,ts,ts))
    conn.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',(tid,did,'Conversation reply',employee,'QUEUED','[]',None,None,ts,ts))
    conn.execute('INSERT INTO conversation_turns VALUES (?,?,?,?,?)',(mid,cid,tid,message,ts))
    emit(conn,ws,'CHAT','INFO','Conversation message queued',{'conversation_id':cid,'task_id':tid})
    if not deferred: advance(conn,did)
    return mid


def chat_context(conn, ws, task_id):
    row=conn.execute('SELECT m.conversation_id,c.employee_id,m.created_at FROM conversation_turns m JOIN conversations c ON c.id=m.conversation_id WHERE m.task_id=? AND c.workspace_id=?',(task_id,ws)).fetchone()
    if not row: return None
    previous=conn.execute("SELECT m.message,t.result FROM conversation_turns m JOIN tasks t ON t.id=m.task_id WHERE m.conversation_id=? AND m.created_at<? AND t.status='SUCCEEDED' ORDER BY m.created_at DESC LIMIT 10",(row['conversation_id'],row['created_at'])).fetchall()
    return {'company':row['employee_id'] is None,'history':[{'user':r['message'],'assistant':r['result']} for r in reversed(previous)]}
