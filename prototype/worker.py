"""Single-host persistent task worker. Never replay an ambiguous provider call."""
import fcntl
import os
import time
from contextlib import closing, contextmanager
from pathlib import Path
import db
from db import now, emit
from engine import advance
from owner_auth import owner_config


@contextmanager
def execution_lock(path=None):
    lock = Path(path or db.DB_PATH).with_suffix('.worker.lock')
    with lock.open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another execution process owns this database') from None
        yield


def recover_interrupted(conn):
    """Call only while holding the exclusive process lock."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        tasks=conn.execute("SELECT t.id,t.delegation_id,t.assigned_agent_id,d.workspace_id,r.state AS receipt FROM tasks t JOIN delegations d ON d.id=t.delegation_id LEFT JOIN model_reservations r ON r.task_id=t.id WHERE t.status='RUNNING'").fetchall()
        for t in tasks:
            if t['receipt'] is None:
                conn.execute("UPDATE tasks SET status='QUEUED',result=NULL,updated_at=? WHERE id=?",(now(),t['id']))
            else:
                conn.execute("UPDATE model_reservations SET state='UNKNOWN' WHERE task_id=? AND state='HELD'",(t['id'],))
                conn.execute("UPDATE tasks SET status='RECONCILIATION_REQUIRED',result='Interrupted after reservation; do not repeat automatically',updated_at=? WHERE id=?",(now(),t['id']))
                conn.execute("UPDATE tasks SET status='BLOCKED',updated_at=? WHERE delegation_id=? AND status='QUEUED'",(now(),t['delegation_id']))
                conn.execute("UPDATE delegations SET status='RECONCILIATION_REQUIRED',updated_at=? WHERE id=?",(now(),t['delegation_id']))
            conn.execute("UPDATE agents SET status='IDLE' WHERE id=?",(t['assigned_agent_id'],))
            conn.execute("INSERT INTO events(workspace_id,category,severity,message,payload,created_at) VALUES (?,?,?,?,?,?)",(t['workspace_id'],'RECOVERY','WARNING','Interrupted task recovered: '+t['id'],'{}',now()))
        conn.commit()
    except Exception:
        conn.rollback(); raise
    return len(tasks)


def tick(conn):
    ids=[r['id'] for r in conn.execute("SELECT id FROM delegations WHERE status IN ('QUEUED','RUNNING','PAUSED') ORDER BY created_at,id")]
    for did in ids:
        advance(conn,did)
    return len(ids)


def main():
    if os.environ.get('AGENTIC_QUEUE_MODE')!='1':
        raise RuntimeError('Set AGENTIC_QUEUE_MODE=1 for both web and worker')
    owner_config()
    with execution_lock(), closing(db.connect()) as conn:
        db.init_db(conn); db.seed(conn)
        recover_interrupted(conn)
        while True:
            tick(conn)
            time.sleep(1)


if __name__=='__main__':
    main()
