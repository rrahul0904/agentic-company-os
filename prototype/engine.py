from __future__ import annotations
import json, uuid, re
from datetime import datetime, timezone
from db import emit, now
from task_execution import execute_task, ExecutionUnavailable
from artifacts import create_from_task
from pause_controls import task_held
from budgets import BudgetWait
from people import pin_profile

SENSITIVE_PATTERNS = {
    "BULK_MESSAGE": re.compile(r"\b(send|email|message|dm)\b.*\b(all|bulk|campaign|customers|leads)\b", re.I),
    "MONEY": re.compile(r"\b(refund|charge|pay|payment|invoice|purchase|spend|transfer)\b", re.I),
    "DESTRUCTIVE": re.compile(r"\b(delete|drop|destroy|terminate|remove production)\b", re.I),
    "PRODUCTION": re.compile(r"\b(deploy|modify|change|restart)\b.*\b(prod|production)\b", re.I),
}

def id_(prefix):
    return f"{prefix}_{uuid.uuid4().hex[:10]}"

def policy_decision(action: str, autonomy: str = "SUPERVISED"):
    reasons = [name for name, pattern in SENSITIVE_PATTERNS.items() if pattern.search(action or "")]
    if reasons:
        return {"decision": "REQUIRE_APPROVAL", "reason": ", ".join(reasons)}
    if autonomy == "ASSIST":
        return {"decision": "DENY_SIDE_EFFECT", "reason": "Assist mode is read/draft only"}
    return {"decision": "ALLOW", "reason": "Action is within current policy"}

def choose_agent(title: str):
    t = title.lower()
    if any(k in t for k in ["research", "competitor", "market"]): return "agent_research"
    if any(k in t for k in ["write", "content", "blog", "email copy"]): return "agent_content"
    if any(k in t for k in ["lead", "sales", "pipeline"]): return "agent_sales"
    if any(k in t for k in ["finance", "revenue", "budget"]): return "agent_finance"
    if any(k in t for k in ["support", "ticket", "faq"]): return "agent_support"
    if any(k in t for k in ["code", "deploy", "technical", "security"]): return "agent_engineer"
    if any(k in t for k in ["brand", "voice", "positioning"]): return "agent_brand"
    return "agent_ops"

def plan_goal(goal: str):
    g = goal.strip()
    lower = g.lower()
    tasks = []
    if any(k in lower for k in ["campaign", "launch", "market"]):
        tasks = [
          {"title": "Research market and audience", "agent": "agent_research", "depends": []},
          {"title": "Draft campaign content", "agent": "agent_content", "depends": [0]},
          {"title": "Review brand consistency", "agent": "agent_brand", "depends": [1]},
          {"title": "Prepare distribution plan", "agent": "agent_ops", "depends": [2]},
        ]
    elif any(k in lower for k in ["incident", "security", "production", "bug"]):
        tasks = [
          {"title": "Collect technical evidence", "agent": "agent_engineer", "depends": []},
          {"title": "Assess operational impact", "agent": "agent_ops", "depends": [0]},
          {"title": "Draft remediation plan", "agent": "agent_engineer", "depends": [0,1]},
        ]
    else:
        tasks = [
          {"title": "Research relevant context", "agent": "agent_research", "depends": []},
          {"title": "Create specialist draft", "agent": choose_agent(g), "depends": [0]},
          {"title": "Operations review and synthesis", "agent": "agent_ops", "depends": [1]},
        ]
    return tasks

def create_delegation(conn, workspace_id, goal, deferred=False):
    did = id_("dlg")
    ts = now()
    conn.execute("INSERT INTO delegations VALUES(?,?,?,?,?,?,?,?)",
                 (did,workspace_id,goal,"PLANNING","agent_ops",0,ts,ts))
    plan = plan_goal(goal)
    task_ids = []
    for item in plan:
        task_ids.append(id_("tsk"))
    for i,item in enumerate(plan):
        deps = [task_ids[d] for d in item["depends"]]
        action = goal if i == len(plan)-1 else None
        conn.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (task_ids[i],did,item["title"],item["agent"],"QUEUED",json.dumps(deps),action,None,ts,ts))
    conn.execute("UPDATE delegations SET status=?, updated_at=? WHERE id=?",("QUEUED" if deferred else "RUNNING",now(),did))
    emit(conn,workspace_id,"DELEGATION","INFO",f"Delegation created: {goal}",{"delegation_id":did,"tasks":len(plan)})
    conn.commit()
    if not deferred: advance(conn, did)
    return did

def create_direct_task(conn, workspace_id, employee, title, brief, deferred=False):
    if not conn.execute('SELECT 1 FROM agents WHERE workspace_id=? AND id=?',(workspace_id,employee)).fetchone():
        raise ValueError('Activate an employee before assigning work')
    did,tid,ts=id_('dlg'),id_('tsk'),now()
    conn.execute('INSERT INTO delegations VALUES(?,?,?,?,?,?,?,?)',(did,workspace_id,brief,'QUEUED' if deferred else 'RUNNING',employee,0,ts,ts))
    conn.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',(tid,did,title,employee,'QUEUED','[]',brief,None,ts,ts))
    emit(conn,workspace_id,'TASK','INFO','Direct assignment: '+title,{'task_id':tid})
    if not deferred: advance(conn,did)
    return did


def dependencies_done(conn, task):
    deps = json.loads(task["depends_on"] or "[]")
    if not deps: return True
    rows = conn.execute(f"SELECT id,status FROM tasks WHERE id IN ({','.join('?'*len(deps))})",deps).fetchall()
    return len(rows)==len(deps) and all(r["status"]=="SUCCEEDED" for r in rows)

def advance(conn, delegation_id):
    dlg = conn.execute("SELECT * FROM delegations WHERE id=?",(delegation_id,)).fetchone()
    if not dlg: return
    workspace_id = dlg["workspace_id"]
    with conn:
        conn.execute("UPDATE delegations SET status='RUNNING' WHERE id=? AND status='QUEUED'",(delegation_id,))
    tasks = conn.execute("SELECT * FROM tasks WHERE delegation_id=? ORDER BY created_at,id",(delegation_id,)).fetchall()
    progressed = True
    while progressed:
        progressed = False
        for task in tasks:
            # The claim and hold check share a write transaction. A claimed step may finish;
            # a later step cannot start after a pause commits.
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE id=?",(task["id"],)).fetchone()
            if task["status"] != "QUEUED" or not dependencies_done(conn,task) or task_held(conn,workspace_id,task):
                conn.commit()
                continue
            pin_profile(conn,workspace_id,task)
            conn.execute("UPDATE tasks SET status='RUNNING', updated_at=? WHERE id=?",(now(),task["id"]))
            conn.execute("UPDATE agents SET status='RUNNING' WHERE id=?",(task["assigned_agent_id"],))
            emit(conn,workspace_id,"TASK","INFO",f"{task['title']} started",{"task_id":task["id"]})
            action = task["action"] or task["title"]
            decision = policy_decision(action, "SUPERVISED")
            if decision["decision"] == "REQUIRE_APPROVAL" and task["action"]:
                approval_id = id_("apr")
                conn.execute("UPDATE tasks SET status='WAITING_APPROVAL', updated_at=? WHERE id=?",(now(),task["id"]))
                conn.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?)",
                             (approval_id,workspace_id,task["id"],action,decision["reason"],"PENDING",now(),None))
                conn.execute("UPDATE agents SET status='WAITING_APPROVAL' WHERE id=?",(task["assigned_agent_id"],))
                emit(conn,workspace_id,"APPROVAL","WARNING",f"Approval required: {action}",{"approval_id":approval_id})
            else:
                try:
                    result = execute_task(conn, dlg, task)
                except BudgetWait as exc:
                    conn.execute("UPDATE tasks SET status='WAITING_BUDGET', result=?, updated_at=? WHERE id=?",(str(exc),now(),task['id']))
                    conn.execute("UPDATE agents SET status='IDLE' WHERE id=?",(task['assigned_agent_id'],))
                    conn.execute("UPDATE delegations SET status='WAITING_BUDGET', updated_at=? WHERE id=?",(now(),delegation_id))
                    emit(conn,workspace_id,'BUDGET','WARNING',str(exc),{'task_id':task['id']})
                    return
                except ExecutionUnavailable as exc:
                    conn.execute("UPDATE tasks SET status='FAILED', result=?, updated_at=? WHERE id=?",(str(exc),now(),task["id"]))
                    conn.execute("UPDATE agents SET status='IDLE' WHERE id=?",(task["assigned_agent_id"],))
                    conn.execute("UPDATE tasks SET status='BLOCKED', updated_at=? WHERE delegation_id=? AND status='QUEUED'",(now(),delegation_id))
                    conn.execute("UPDATE delegations SET status='FAILED', updated_at=? WHERE id=?",(now(),delegation_id))
                    emit(conn,workspace_id,"TASK","WARNING","Draft execution failed",{"task_id":task["id"]})
                    return
                if not conn.execute("SELECT 1 FROM conversation_turns WHERE task_id=?",(task["id"],)).fetchone():
                    create_from_task(conn, workspace_id, task["id"], task["title"], result)
                conn.execute("UPDATE tasks SET status='SUCCEEDED', result=?, updated_at=? WHERE id=?",(result,now(),task["id"]))
                conn.execute("UPDATE agents SET status='IDLE', tasks_done=tasks_done+1 WHERE id=?",(task["assigned_agent_id"],))
                emit(conn,workspace_id,"TASK","INFO",f"{task['title']} draft completed",{"task_id":task["id"]})
            conn.commit()
            progressed = True
        tasks = conn.execute("SELECT * FROM tasks WHERE delegation_id=? ORDER BY created_at,id",(delegation_id,)).fetchall()
    conn.execute("BEGIN IMMEDIATE")
    tasks = conn.execute("SELECT * FROM tasks WHERE delegation_id=?",(delegation_id,)).fetchall()
    statuses = [t["status"] for t in tasks]
    if statuses and all(s=="SUCCEEDED" for s in statuses):
        changed=conn.execute("UPDATE delegations SET status='SUCCEEDED', updated_at=? WHERE id=? AND status!='SUCCEEDED'",(now(),delegation_id)).rowcount
        if changed:
            emit(conn,workspace_id,"DELEGATION","INFO","Delegation completed",{"delegation_id":delegation_id})
    elif statuses and all(s in ('QUEUED','SUCCEEDED') for s in statuses):
        waiting=any(t['status']=='QUEUED' and dependencies_done(conn,t) and task_held(conn,workspace_id,t) for t in tasks)
        conn.execute("UPDATE delegations SET status=?, updated_at=? WHERE id=? AND status IN ('RUNNING','PAUSED')",('PAUSED' if waiting else 'RUNNING',now(),delegation_id))
    conn.commit()

def resume_pending(conn, workspace_id, deferred=False):
    ids=[r['id'] for r in conn.execute("SELECT id FROM delegations WHERE workspace_id=? AND status IN ('QUEUED','RUNNING','PAUSED','WAITING_BUDGET')",(workspace_id,))]
    for did in ids:
        with conn:
            conn.execute("UPDATE tasks SET status='QUEUED', result=NULL WHERE delegation_id=? AND status='WAITING_BUDGET'",(did,))
            conn.execute("UPDATE delegations SET status='RUNNING' WHERE id=? AND status='WAITING_BUDGET'",(did,))
        if not deferred: advance(conn,did)


def resolve_approval(conn, approval_id, approve: bool):
    approval = conn.execute("SELECT * FROM approvals WHERE id=?",(approval_id,)).fetchone()
    if not approval or approval["status"] != "PENDING": return False
    task = conn.execute("SELECT * FROM tasks WHERE id=?",(approval["task_id"],)).fetchone()
    status = "APPROVED" if approve else "REJECTED"
    conn.execute("UPDATE approvals SET status=?, resolved_at=? WHERE id=?",(status,now(),approval_id))
    if approve:
        conn.execute("UPDATE tasks SET status='BLOCKED', result=?, updated_at=? WHERE id=?",
                     ("Approved; no external action connector configured",now(),task["id"]))
        conn.execute("UPDATE agents SET status='IDLE' WHERE id=?",(task["assigned_agent_id"],))
        conn.execute("UPDATE delegations SET status='BLOCKED', updated_at=? WHERE id=?",(now(),task["delegation_id"]))
        emit(conn,approval["workspace_id"],"APPROVAL","WARNING","Approved; external action not executed",{"approval_id":approval_id})
        conn.commit()
    else:
        conn.execute("UPDATE tasks SET status='REJECTED', result='Rejected by human reviewer', updated_at=? WHERE id=?",(now(),task["id"]))
        conn.execute("UPDATE agents SET status='IDLE' WHERE id=?",(task["assigned_agent_id"],))
        conn.execute("UPDATE delegations SET status='REJECTED', updated_at=? WHERE id=?",(now(),task["delegation_id"]))
        emit(conn,approval["workspace_id"],"APPROVAL","WARNING",f"Rejected: {approval['action']}",{"approval_id":approval_id})
        conn.commit()
    return True
