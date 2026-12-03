"""Loopback owner authentication; no public deployment or shared-member claims."""
import getpass
import hashlib
import hmac
import os
import secrets
import time
from http.cookies import SimpleCookie, CookieError

COOKIE='agentic_owner'
TTL=8*60*60


def password_hash(password):
    if not isinstance(password,str) or not 12<=len(password)<=1024:
        raise ValueError('Password must contain 12–1024 characters')
    salt=secrets.token_bytes(16)
    digest=hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1,dklen=32)
    return 'scrypt$'+salt.hex()+'$'+digest.hex()


def parse_hash(verifier):
    prefix,salt,digest=verifier.split('$')
    salt,digest=bytes.fromhex(salt),bytes.fromhex(digest)
    if prefix!='scrypt' or len(salt)!=16 or len(digest)!=32:
        raise ValueError('Invalid owner verifier')
    return salt,digest


def verify(password,verifier):
    if not isinstance(password,str) or not 12<=len(password)<=1024: return False
    try:
        salt,expected=parse_hash(verifier)
        actual=hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1,dklen=32)
        return hmac.compare_digest(actual,expected)
    except (ValueError,TypeError): return False


def owner_config():
    required=os.environ.get('AGENTIC_REQUIRE_AUTH')=='1' or os.environ.get('AGENTIC_ENABLE_PROVIDER')=='1'
    if not required: return None
    email=os.environ.get('AGENTIC_OWNER_EMAIL','').strip().casefold()
    verifier=os.environ.get('AGENTIC_OWNER_PASSWORD_HASH','')
    try:
        if not email or '@' not in email or len(email)>254: raise ValueError()
        parse_hash(verifier)
    except ValueError:
        raise RuntimeError('Live provider or protected mode requires configured owner email and password verifier') from None
    return email,verifier


def init_owner_auth(conn):
    conn.executescript("""CREATE TABLE IF NOT EXISTS owner_sessions (
        token_digest TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        identity_digest TEXT NOT NULL, expires_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS owner_login_attempts (
        workspace_id TEXT NOT NULL REFERENCES workspaces(id), attempted_at INTEGER NOT NULL);
    """)


def identity_digest(config):
    return hashlib.sha256((config[0]+'\0'+config[1]).encode()).hexdigest()


def login(conn,workspace,config,email,password):
    ts=int(time.time());conn.execute('BEGIN IMMEDIATE')
    try:
        conn.execute('DELETE FROM owner_login_attempts WHERE attempted_at<?',(ts-300,))
        attempts=conn.execute('SELECT COUNT(*) FROM owner_login_attempts WHERE workspace_id=?',(workspace,)).fetchone()[0]
        if attempts>=10:
            conn.commit();return None,429
        conn.execute('INSERT INTO owner_login_attempts VALUES (?,?)',(workspace,ts));conn.commit()
    except Exception:
        conn.rollback();raise
    correct=verify(password,config[1])
    if not correct or not hmac.compare_digest(email.strip().casefold().encode(),config[0].encode()): return None,401
    token=secrets.token_urlsafe(32);digest=hashlib.sha256(token.encode()).hexdigest()
    with conn:
        conn.execute('DELETE FROM owner_sessions WHERE expires_at<=?',(ts,))
        conn.execute('INSERT INTO owner_sessions VALUES (?,?,?,?)',(digest,workspace,identity_digest(config),ts+TTL))
        conn.execute('DELETE FROM owner_login_attempts WHERE workspace_id=?',(workspace,))
    return token,200


def token_from_cookie(header):
    try:
        cookies=SimpleCookie();cookies.load(header or '')
        token=cookies[COOKIE].value if COOKIE in cookies else ''
        return token if len(token)==43 else ''
    except CookieError: return ''


def session_valid(conn,workspace,config,header):
    token=token_from_cookie(header)
    if not token: return False
    digest=hashlib.sha256(token.encode()).hexdigest()
    return conn.execute('SELECT 1 FROM owner_sessions WHERE token_digest=? AND workspace_id=? AND identity_digest=? AND expires_at>?',(digest,workspace,identity_digest(config),int(time.time()))).fetchone() is not None


def logout(conn,header):
    token=token_from_cookie(header)
    if token:
        with conn: conn.execute('DELETE FROM owner_sessions WHERE token_digest=?',(hashlib.sha256(token.encode()).hexdigest(),))


def session_cookie(token):
    return f'{COOKIE}={token}; Path=/; Max-Age={TTL if token else 0}; HttpOnly; SameSite=Strict'


if __name__=='__main__':
    print(password_hash(getpass.getpass('Owner password (12+ characters): ')))
