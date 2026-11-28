#!/usr/bin/env python3
"""V3 独立设备授权：仅本地诊断权限，不修改既有 Hub 的安全规则。"""
import argparse, contextlib, hashlib, hmac, json, os, pathlib, secrets, sqlite3, tempfile, time, uuid
ROOT=pathlib.Path(__file__).resolve().parent
WORKFLOW_SCOPES=frozenset(('status','windows','apps','desktop_lab'))
SCOPES=WORKFLOW_SCOPES|frozenset(('files_read','files_write','files_trash','software_document','gui_isolated'))
MAX_DAYS=365
def digest(token): return hashlib.sha256(token.encode('utf-8')).hexdigest()
class Store:
    def __init__(self,path):
        self.path=pathlib.Path(path)
        self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.path.is_symlink(): raise PermissionError('拒绝符号链接')
        with self.db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS invitations(hash TEXT PRIMARY KEY,label TEXT NOT NULL,scopes TEXT NOT NULL,expires REAL NOT NULL,grant_days INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,label TEXT NOT NULL,token_hash TEXT UNIQUE NOT NULL,scopes TEXT NOT NULL,expires REAL NOT NULL,revoked INTEGER DEFAULT 0,last_seen REAL);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,ts REAL NOT NULL,device_id TEXT,event TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY,device_id TEXT NOT NULL,steps TEXT NOT NULL,idx INTEGER DEFAULT 0,state TEXT NOT NULL,result TEXT DEFAULT '[]',updated REAL NOT NULL);
            """)
        self.path.chmod(0o600)
    @contextlib.contextmanager
    def db(self):
        c=sqlite3.connect(self.path,timeout=10); c.row_factory=sqlite3.Row
        try:
            yield c
            c.commit()
        finally: c.close()
    def audit(self,c,dev,event):
        c.execute('INSERT INTO audit(ts,device_id,event) VALUES(?,?,?)',(time.time(),dev,event))
    def invite(self,label,scopes,days,ttl=600):
        scopes=sorted(set(scopes))
        if not isinstance(label,str) or not 1<=len(label)<=80 or not scopes or not set(scopes)<=SCOPES or not 1<=days<=MAX_DAYS or not 1<=ttl<=900: raise ValueError('授权范围或有效期不合法')
        ticket=secrets.token_urlsafe(32)
        with self.db() as c:
            c.execute('INSERT INTO invitations VALUES(?,?,?,?,?)',(digest(ticket),label,json.dumps(scopes),time.time()+ttl,days))
            self.audit(c,None,'invite_created')
        return ticket
    def pair(self,ticket):
        if not isinstance(ticket,str) or len(ticket)>128: raise PermissionError('配对无效')
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT * FROM invitations WHERE hash=?',(digest(ticket),)).fetchone()
            if not row or row['expires']<=time.time(): raise PermissionError('配对无效或已过期')
            dev=str(uuid.uuid4()); token=secrets.token_urlsafe(32); expiry=time.time()+row['grant_days']*86400
            c.execute('DELETE FROM invitations WHERE hash=?',(digest(ticket),))
            c.execute('INSERT INTO devices VALUES(?,?,?,?,?,0,?)',(dev,row['label'],digest(token),row['scopes'],expiry,time.time()))
            self.audit(c,dev,'paired')
        return {'device_id':dev,'token':token,'expires':expiry,'scopes':json.loads(row['scopes'])}
    def authenticate(self,token):
        if not isinstance(token,str) or len(token)>128: raise PermissionError('认证失败')
        with self.db() as c:
            row=c.execute('SELECT * FROM devices WHERE token_hash=?',(digest(token),)).fetchone()
            if not row or row['revoked'] or row['expires']<=time.time(): raise PermissionError('认证失败或授权过期')
            c.execute('UPDATE devices SET last_seen=? WHERE id=?',(time.time(),row['id']))
            return row['id']
    def allowed(self,c,dev,action):
        row=c.execute('SELECT scopes,expires,revoked FROM devices WHERE id=?',(dev,)).fetchone()
        return bool(row and not row['revoked'] and row['expires']>time.time() and action in json.loads(row['scopes']))
    def revoke(self,dev):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('UPDATE devices SET revoked=1 WHERE id=? AND revoked=0',(dev,)).rowcount: raise ValueError('没有有效授权')
            c.execute("UPDATE workflows SET state='revoked',updated=? WHERE device_id=? AND state IN ('queued','running')",(time.time(),dev))
            self.audit(c,dev,'revoked')
    def list(self):
        with self.db() as c:
            return [dict(x) for x in c.execute('SELECT id,label,scopes,expires,revoked,last_seen FROM devices')]
    def submit(self,dev,ident,steps):
        if str(uuid.UUID(ident))!=ident or not isinstance(steps,list) or not 1<=len(steps)<=10 or any(not isinstance(x,str) or x not in WORKFLOW_SCOPES for x in steps): raise ValueError('无效任务')
        payload=json.dumps(steps)
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            if any(not self.allowed(c,dev,x) for x in steps): raise PermissionError('任务超出设备授权')
            row=c.execute('SELECT device_id,steps FROM workflows WHERE id=?',(ident,)).fetchone()
            if row and (row['device_id']!=dev or row['steps']!=payload): raise ValueError('任务编号冲突')
            if not row:
                c.execute("INSERT INTO workflows(id,device_id,steps,state,updated) VALUES(?,?,?,'queued',?)",(ident,dev,payload,time.time()))
                self.audit(c,dev,'workflow_submitted')
        return self.get(dev,ident)
    def get(self,dev,ident):
        with self.db() as c:
            r=c.execute('SELECT id,steps,idx,state,result,updated FROM workflows WHERE id=? AND device_id=?',(ident,dev)).fetchone()
            if not r: raise LookupError('任务不存在')
            d=dict(r); d['steps']=json.loads(d['steps']); d['result']=json.loads(d['result']); return d
    def recover(self):
        with self.db() as c:
            # 写入动作中断后必须重新核验，不允许自动重放。
            for row in c.execute("SELECT id,steps,idx FROM workflows WHERE state='running'").fetchall():
                action=json.loads(row['steps'])[row['idx']]
                state='uncertain' if action=='desktop_lab' else 'queued'
                c.execute("UPDATE workflows SET state=?,updated=? WHERE id=?",(state,time.time(),row['id']))
    def next(self):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute("SELECT * FROM workflows WHERE state='queued' ORDER BY updated LIMIT 1").fetchone()
            if not row: return None
            action=json.loads(row['steps'])[row['idx']]
            if not self.allowed(c,row['device_id'],action):
                c.execute("UPDATE workflows SET state='revoked',updated=? WHERE id=?",(time.time(),row['id']))
                return None
            c.execute("UPDATE workflows SET state='running',updated=? WHERE id=?",(time.time(),row['id']))
            return dict(row),action
    def still_allowed(self,row,action):
        with self.db() as c:
            r=c.execute('SELECT state FROM workflows WHERE id=?',(row['id'],)).fetchone()
            return bool(r and r['state']=='running' and self.allowed(c,row['device_id'],action))
    def finish(self,row,action,ok,result):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            r=c.execute('SELECT state FROM workflows WHERE id=?',(row['id'],)).fetchone()
            if not r or r['state']!='running': return
            if not self.allowed(c,row['device_id'],action): state='revoked'; idx=row['idx']; data=json.loads(row['result'])
            else:
                data=json.loads(row['result'])+[{'action':action,'result':result}]
                idx=row['idx']+int(ok)
                state=('done' if idx==len(json.loads(row['steps'])) else 'queued') if ok else 'failed'
            c.execute('UPDATE workflows SET idx=?,state=?,result=?,updated=? WHERE id=?',(idx,state,json.dumps(data,ensure_ascii=False),time.time(),row['id']))
            self.audit(c,row['device_id'],'step_'+state)
def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description='V3 本地设备授权管理（在目标电脑终端执行）')
    sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('invite'); a.add_argument('label'); a.add_argument('--scopes',nargs='+',choices=sorted(SCOPES),required=True); a.add_argument('--days',type=int,default=90)
    a=sub.add_parser('revoke'); a.add_argument('device_id')
    sub.add_parser('list')
    args=p.parse_args()
    # 授权签发/撤销须由本机操作者在交互终端执行；不提供远程管理接口。
    if args.cmd in ('invite','revoke'):
        import sys
        if not sys.stdin.isatty() or not sys.stdout.isatty(): raise SystemExit('请在本机交互终端执行授权管理')
        if input('确认本地授权变更，输入 YES：')!='YES': raise SystemExit('已取消')
    s=Store(ROOT/'authorization.sqlite3')
    if args.cmd=='invite': print('一次性配对码（10分钟有效，请私下传给已信任客户端）：',s.invite(args.label,args.scopes,args.days))
    elif args.cmd=='revoke': s.revoke(args.device_id); print('已撤销')
    else: print(json.dumps(s.list(),ensure_ascii=False,indent=2))
if __name__=='__main__': main()
