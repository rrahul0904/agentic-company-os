"""Conservative USD micro-unit reservations; operator-supplied rates, not invoices."""
import json
import os
from db import now


class BudgetWait(RuntimeError):
    pass


def init_budgets(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS model_reservations (
        task_id TEXT PRIMARY KEY REFERENCES tasks(id), workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        employee_id TEXT NOT NULL, department TEXT NOT NULL, delegation_id TEXT NOT NULL,
        model TEXT NOT NULL, reserved_micros INTEGER NOT NULL, charged_micros INTEGER,
        prompt_tokens INTEGER, completion_tokens INTEGER, state TEXT NOT NULL,
        created_at TEXT NOT NULL)""")


def money_micros(tokens, rate):
    return (tokens*rate+999999)//1000000


def config():
    """Rates/caps are mandatory, trusted operator config for a pinned model."""
    try:
        c=json.loads(os.environ['AGENTIC_BUDGET_POLICY'])
        required=('max_input_tokens','input_rate','output_rate','company_monthly','department_monthly','employee_monthly','goal_total')
        if not isinstance(c,dict) or c.get('model')!=os.environ.get('AGENTIC_DRAFT_MODEL'):
            raise ValueError()
        for k in required:
            if type(c.get(k)) is not int or not 0<c[k]<=10**12:
                raise ValueError()
        for k in ('company_daily','department_daily','employee_daily'):
            if k in c and (type(c[k]) is not int or not 0<c[k]<=10**12):
                raise ValueError()
        return c
    except (KeyError,ValueError,TypeError):
        raise BudgetWait('Verified model rates and spending limits are required') from None


def reserve(conn, dlg, task, department, policy):
    stamp=now(); model=policy['model']; ws=dlg['workspace_id']
    amount=money_micros(policy['max_input_tokens'],policy['input_rate'])+money_micros(1500,policy['output_rate'])
    if not 0<amount<=10**12:
        raise BudgetWait('Invalid maximum call reservation')
    scopes=[('company_monthly','workspace_id',ws,stamp[:7]),('department_monthly','department',department,stamp[:7]),('employee_monthly','employee_id',task['assigned_agent_id'],stamp[:7]),('goal_total','delegation_id',dlg['id'],'')]
    scopes += [(k,field,value,stamp[:10]) for k,field,value in [('company_daily','workspace_id',ws),('department_daily','department',department),('employee_daily','employee_id',task['assigned_agent_id'])] if k in policy]
    conn.execute('BEGIN IMMEDIATE')
    try:
        if conn.execute('SELECT 1 FROM model_reservations WHERE task_id=?',(task['id'],)).fetchone():
            raise BudgetWait('Task already has a provider reservation; reconciliation required')
        for key,field,value,prefix in scopes:
            spent=conn.execute('SELECT COALESCE(SUM(COALESCE(charged_micros,reserved_micros)),0) FROM model_reservations WHERE workspace_id=? AND '+field+'=? AND (created_at LIKE ? OR state!=\'SETTLED\')',(ws,value,prefix+'%')).fetchone()[0]
            if spent+amount>policy[key]:
                raise BudgetWait('Call exceeds '+key+' limit; reservation not made')
        conn.execute('INSERT INTO model_reservations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',(task['id'],ws,task['assigned_agent_id'],department,dlg['id'],model,amount,None,None,None,'HELD',stamp))
        conn.commit()
    except Exception:
        conn.rollback(); raise
    return amount


def settle(conn, task_id, policy, receipt):
    usage=receipt.get('usage') or {}
    inp,out=usage.get('prompt_tokens'),usage.get('completion_tokens')
    if receipt.get('model')!=policy['model'] or type(inp) is not int or type(out) is not int or not 0<=inp<=policy['max_input_tokens'] or not 0<=out<=1500:
        raise ValueError('Usage receipt outside configured bounds')
    cost=money_micros(inp,policy['input_rate'])+money_micros(out,policy['output_rate'])
    with conn:
        changed=conn.execute("UPDATE model_reservations SET charged_micros=?,prompt_tokens=?,completion_tokens=?,state='SETTLED' WHERE task_id=? AND state='HELD' AND reserved_micros>=?",(cost,inp,out,task_id,cost)).rowcount
        if changed!=1: raise ValueError('Reservation not available for settlement')


def mark_unknown(conn, task_id):
    with conn:
        conn.execute("UPDATE model_reservations SET state='UNKNOWN' WHERE task_id=? AND state='HELD'",(task_id,))


def usage_summary(conn, workspace_id):
    row=conn.execute("SELECT COALESCE(SUM(charged_micros),0) charged,COALESCE(SUM(CASE WHEN charged_micros IS NULL THEN reserved_micros ELSE 0 END),0) held,COUNT(*) calls FROM model_reservations WHERE workspace_id=?",(workspace_id,)).fetchone()
    return dict(row)
