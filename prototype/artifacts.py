"""Workspace-scoped, versioned text deliverables for the local prototype."""
from db import now


def init_artifacts(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS artifacts (
      id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, task_id TEXT NOT NULL UNIQUE,
      title TEXT NOT NULL, current_version INTEGER NOT NULL, created_at TEXT NOT NULL,
      FOREIGN KEY(workspace_id) REFERENCES workspaces(id), FOREIGN KEY(task_id) REFERENCES tasks(id)
    );
    CREATE TABLE IF NOT EXISTS artifact_revisions (
      artifact_id TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL,
      author TEXT NOT NULL, created_at TEXT NOT NULL,
      PRIMARY KEY(artifact_id,version), FOREIGN KEY(artifact_id) REFERENCES artifacts(id)
    );
    """)


def create_from_task(conn, workspace_id, task_id, title, body):
    task = conn.execute("SELECT t.assigned_agent_id FROM tasks t JOIN delegations d ON d.id=t.delegation_id WHERE t.id=? AND d.workspace_id=?", (task_id,workspace_id)).fetchone()
    if not task or not isinstance(body,str) or not body.strip():
        raise ValueError("Valid workspace task and deliverable required")
    artifact_id = 'art_' + task_id
    conn.execute("INSERT INTO artifacts VALUES (?,?,?,?,?,?)", (artifact_id,workspace_id,task_id,title,1,now()))
    conn.execute("INSERT INTO artifact_revisions VALUES (?,?,?,?,?)", (artifact_id,1,body,task['assigned_agent_id'],now()))
    return artifact_id


def list_artifacts(conn, workspace_id):
    return [dict(r) for r in conn.execute("SELECT a.*,r.body,r.author FROM artifacts a JOIN artifact_revisions r ON r.artifact_id=a.id AND r.version=a.current_version WHERE a.workspace_id=? ORDER BY a.created_at DESC,a.id", (workspace_id,))]


def revisions(conn, workspace_id, artifact_id):
    return [dict(r) for r in conn.execute("SELECT r.* FROM artifact_revisions r JOIN artifacts a ON a.id=r.artifact_id WHERE a.workspace_id=? AND a.id=? ORDER BY r.version DESC", (workspace_id,artifact_id))]


def revise(conn, workspace_id, artifact_id, expected_version, body):
    if not isinstance(body,str) or not body.strip() or len(body)>60000:
        raise ValueError("Revision body must be 1–60000 characters")
    row=conn.execute("SELECT current_version FROM artifacts WHERE id=? AND workspace_id=?",(artifact_id,workspace_id)).fetchone()
    if not row:
        return None
    if str(row['current_version']) != str(expected_version):
        return False
    version=row['current_version']+1
    changed=conn.execute("UPDATE artifacts SET current_version=? WHERE id=? AND workspace_id=? AND current_version=?",(version,artifact_id,workspace_id,row['current_version'])).rowcount
    if changed != 1:
        return False
    conn.execute("INSERT INTO artifact_revisions VALUES (?,?,?,?,?)",(artifact_id,version,body.strip(),'local-editor',now()))
    return version
