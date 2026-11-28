"""持久软件任务：按设备授权、请求去重、结果查询和非幂等任务安全恢复。"""
import json,time,uuid
from software_planner import plan,execute,available
class SoftwareJobs:
    def __init__(self,store,workspace):
        self.s=store;self.w=workspace
        with self.s.db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS software_jobs(id TEXT PRIMARY KEY,device_id TEXT NOT NULL,goal TEXT NOT NULL,state TEXT NOT NULL,result TEXT,updated REAL NOT NULL)""")
    def permitted(self,dev,scope='software_document'):
        with self.s.db() as c:return self.s.allowed(c,dev,scope)
    def capabilities(self,dev):
        if not self.permitted(dev,'status'):raise PermissionError()
        return {'apps':available(),'software_document_authorized':self.permitted(dev),'scope':'software_document','limits':'新建工作区内的ASCII文本或PDF文档；不覆盖，不操作现存窗口'}
    def submit(self,dev,ident,goal):
        if str(uuid.UUID(ident))!=ident:raise ValueError('invalid id')
        plan(goal)
        payload=json.dumps(goal,sort_keys=True,ensure_ascii=False)
        with self.s.db() as c:
            c.execute('BEGIN IMMEDIATE')
            if not self.s.allowed(c,dev,'software_document'):raise PermissionError()
            r=c.execute('SELECT device_id,goal FROM software_jobs WHERE id=?',(ident,)).fetchone()
            if r:
                if r['device_id']!=dev or r['goal']!=payload:raise ValueError('request conflict')
            else:
                n=c.execute("SELECT count(*) FROM software_jobs WHERE device_id=? AND state IN ('queued','running')",(dev,)).fetchone()[0]
                if n>=5:raise ValueError('queue limit')
                c.execute("INSERT INTO software_jobs VALUES(?,?,?,'queued',NULL,?)",(ident,dev,payload,time.time()))
                self.s.audit(c,dev,'software_job_submitted')
        return self.get(dev,ident)
    def get(self,dev,ident):
        with self.s.db() as c:
            if not self.s.allowed(c,dev,'software_document'):raise PermissionError()
            r=c.execute('SELECT id,state,result,updated FROM software_jobs WHERE id=? AND device_id=?',(ident,dev)).fetchone()
            if not r:raise LookupError()
            d=dict(r);d['result']=json.loads(d['result']) if d['result'] else None;return d
    def recover(self):
        with self.s.db() as c:
            c.execute("UPDATE software_jobs SET state='uncertain',result=?,updated=? WHERE state='running'",(json.dumps({'error':'interrupted; verify output before retry','no_blind_retry':True}),time.time()))
    def once(self):
        with self.s.db() as c:
            c.execute('BEGIN IMMEDIATE')
            r=c.execute("SELECT * FROM software_jobs WHERE state='queued' ORDER BY updated LIMIT 1").fetchone()
            if not r:return False
            r=dict(r)
            if not self.s.allowed(c,r['device_id'],'software_document'):
                c.execute("UPDATE software_jobs SET state='revoked',updated=? WHERE id=?",(time.time(),r['id']));return True
            c.execute("UPDATE software_jobs SET state='running',updated=? WHERE id=?",(time.time(),r['id']))
        try:result=execute(json.loads(r['goal']),lambda:self.permitted(r['device_id']),self.w)
        except Exception as e:result={'state':'blocked','error_type':type(e).__name__}
        with self.s.db() as c:
            c.execute('BEGIN IMMEDIATE')
            state=result['state'] if self.s.allowed(c,r['device_id'],'software_document') else 'revoked'
            c.execute('UPDATE software_jobs SET state=?,result=?,updated=? WHERE id=?',(state,json.dumps(result,ensure_ascii=False),time.time(),r['id']))
            self.s.audit(c,r['device_id'],'software_job_'+state)
        return True
    def worker(self,stop):
        self.recover()
        while not stop.is_set():
            try:
                if not self.once():stop.wait(.3)
            except Exception:stop.wait(1)
