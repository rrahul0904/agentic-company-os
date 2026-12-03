"""Persistent execution holds for the loopback prototype, scoped to a workspace."""
from db import now


def init_pause_controls(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS execution_holds (
        workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        scope TEXT NOT NULL CHECK(scope IN ('company','employee','task')),
        subject_id TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY(workspace_id,scope,subject_id))""")


def owns_subject(conn, workspace_id, scope, subject_id):
    queries = {
        'company': 'SELECT id FROM workspaces WHERE id=? AND id=?',
        'employee': 'SELECT id FROM agents WHERE workspace_id=? AND id=?',
        'task': 'SELECT t.id FROM tasks t JOIN delegations d ON t.delegation_id=d.id WHERE d.workspace_id=? AND t.id=?',
    }
    return scope in queries and conn.execute(queries[scope],(workspace_id,subject_id)).fetchone() is not None


def set_hold(conn, workspace_id, scope, subject_id, paused):
    if not owns_subject(conn,workspace_id,scope,subject_id):
        return False
    if paused:
        changed=conn.execute('INSERT OR IGNORE INTO execution_holds VALUES (?,?,?,?)',(workspace_id,scope,subject_id,now())).rowcount
    else:
        changed=conn.execute('DELETE FROM execution_holds WHERE workspace_id=? AND scope=? AND subject_id=?',(workspace_id,scope,subject_id)).rowcount
    if changed:
        conn.execute('INSERT INTO events(workspace_id,category,severity,message,payload,created_at) VALUES (?,?,?,?,?,?)',
                     (workspace_id,'PAUSE','INFO',scope+' '+('paused' if paused else 'resumed')+': '+subject_id,'{}',now()))
    return True


def holds(conn, workspace_id):
    return {(r['scope'],r['subject_id']) for r in conn.execute('SELECT scope,subject_id FROM execution_holds WHERE workspace_id=?',(workspace_id,))}


def task_held(conn, workspace_id, task):
    active=holds(conn,workspace_id)
    return bool(active & {('company',workspace_id),('employee',task['assigned_agent_id']),('task',task['id'])})
