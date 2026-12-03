"""Department and employee drafts; activation is a local state change, never a model call."""
import json
import os
import uuid
from db import now


def init_people(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS departments(workspace_id TEXT NOT NULL REFERENCES workspaces(id), name TEXT NOT NULL, description TEXT NOT NULL, PRIMARY KEY(workspace_id,name));
    CREATE TABLE IF NOT EXISTS employee_versions(employee_id TEXT NOT NULL, version INTEGER NOT NULL, workspace_id TEXT NOT NULL REFERENCES workspaces(id), profile TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(employee_id,version));
    CREATE TABLE IF NOT EXISTS task_profiles(task_id TEXT PRIMARY KEY REFERENCES tasks(id), profile TEXT NOT NULL);
    """)


def departments(conn, ws):
    result={r['name']:r['description'] for r in conn.execute('SELECT name,description FROM departments WHERE workspace_id=?',(ws,))}
    for row in conn.execute('SELECT DISTINCT department FROM agents WHERE workspace_id=?',(ws,)):
        result.setdefault(row['department'],'')
    return [{'name':k,'description':v} for k,v in sorted(result.items())]


def add_department(conn, ws, name, description):
    name=name.strip();description=description.strip()
    if not name or len(name)>80 or len(description)>4000: raise ValueError('Invalid department')
    if any(d['name'].casefold()==name.casefold() for d in departments(conn,ws)): raise ValueError('Department already exists')
    conn.execute('INSERT INTO departments VALUES (?,?,?)',(ws,name,description))


def roster(conn, ws):
    rows=[]
    for a in conn.execute('SELECT id,name,role,department,status FROM agents WHERE workspace_id=? ORDER BY name',(ws,)):
        rows.append(dict(a))
    versions=[{**dict(r),'profile':json.loads(r['profile'])} for r in conn.execute('SELECT * FROM employee_versions WHERE workspace_id=? ORDER BY employee_id,version DESC',(ws,))]
    return {'departments':departments(conn,ws),'employees':rows,'versions':versions}


def save_draft(conn, ws, data):
    employee=data.get('employee_id','') or 'emp_'+uuid.uuid4().hex
    if data.get('employee_id') and not (conn.execute('SELECT 1 FROM agents WHERE workspace_id=? AND id=?',(ws,employee)).fetchone() or conn.execute('SELECT 1 FROM employee_versions WHERE workspace_id=? AND employee_id=?',(ws,employee)).fetchone()): raise ValueError('Employee not found')
    profile={k:data.get(k,'').strip() for k in ('name','role','department','manager_id','model','instructions','responsibilities')}
    if any(len(v)>4000 for v in profile.values()) or not profile['name'] or not profile['role'] or not profile['department']: raise ValueError('Name, role and department required')
    if profile['department'] not in {d['name'] for d in departments(conn,ws)}: raise ValueError('Unknown department')
    if profile['manager_id'] and (profile['manager_id']==employee or not conn.execute('SELECT 1 FROM agents WHERE workspace_id=? AND id=?',(ws,profile['manager_id'])).fetchone()): raise ValueError('Invalid manager')
    version=conn.execute('SELECT COALESCE(MAX(version),0)+1 FROM employee_versions WHERE employee_id=? AND workspace_id=?',(employee,ws)).fetchone()[0]
    conn.execute("UPDATE employee_versions SET state='SUPERSEDED' WHERE workspace_id=? AND employee_id=? AND state='DRAFT'",(ws,employee))
    conn.execute('INSERT INTO employee_versions VALUES (?,?,?,?,?,?)',(employee,version,ws,json.dumps(profile),'DRAFT',now()))
    return {'employee_id':employee,'version':version}


def activate(conn, ws, employee, version):
    row=conn.execute("SELECT profile FROM employee_versions WHERE workspace_id=? AND employee_id=? AND version=? AND state='DRAFT'",(ws,employee,version)).fetchone()
    if not row: raise ValueError('Draft no longer available')
    p=json.loads(row['profile'])
    if not all(p[k] for k in ('instructions','responsibilities','model')): raise ValueError('Instructions, responsibilities and model required')
    if p['model']!='Auto' and p['model']!=os.environ.get('AGENTIC_DRAFT_MODEL'): raise ValueError('Model not configured')
    seen={employee};manager=p['manager_id']
    while manager:
        if manager in seen or not conn.execute('SELECT 1 FROM agents WHERE workspace_id=? AND id=?',(ws,manager)).fetchone(): raise ValueError('Invalid reporting hierarchy')
        seen.add(manager)
        parent=conn.execute("SELECT profile FROM employee_versions WHERE workspace_id=? AND employee_id=? AND state='ACTIVE'",(ws,manager)).fetchone()
        manager=json.loads(parent['profile'])['manager_id'] if parent else ''
    if conn.execute('SELECT 1 FROM agents WHERE workspace_id=? AND id=?',(ws,employee)).fetchone():
        conn.execute('UPDATE agents SET name=?,role=?,department=? WHERE workspace_id=? AND id=?',(p['name'],p['role'],p['department'],ws,employee))
    else:
        conn.execute("INSERT INTO agents VALUES (?,?,?,?,?,0,'IDLE','SUPERVISED',25,0,0,?)",(employee,ws,p['name'],p['role'],p['department'],now()))
    conn.execute("UPDATE employee_versions SET state='SUPERSEDED' WHERE workspace_id=? AND employee_id=? AND state='ACTIVE'",(ws,employee))
    conn.execute("UPDATE employee_versions SET state='ACTIVE' WHERE workspace_id=? AND employee_id=? AND version=?",(ws,employee,version))


def pin_profile(conn, ws, task):
    row=conn.execute("SELECT version,profile FROM employee_versions WHERE workspace_id=? AND employee_id=? AND state='ACTIVE'",(ws,task['assigned_agent_id'])).fetchone()
    if row:
        profile=json.loads(row['profile']);profile['version']=row['version']
    else:
        agent=conn.execute('SELECT role,department FROM agents WHERE workspace_id=? AND id=?',(ws,task['assigned_agent_id'])).fetchone()
        if not agent: raise ValueError('Employee not found')
        profile={**dict(agent),'version':0,'model':'Auto','instructions':'','responsibilities':''}
    conn.execute('INSERT OR IGNORE INTO task_profiles VALUES (?,?)',(task['id'],json.dumps(profile)))
