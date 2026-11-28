#!/usr/bin/env python3
"""V3 本地队列执行器：不开放网络端口，不更改原 Hub 授权。"""
import json, os, pathlib, sqlite3, subprocess, sys, time, uuid, traceback
ROOT=pathlib.Path(__file__).resolve().parent
DB=ROOT/'queue.sqlite3'
ALLOWED={'status':['status'],'windows':['list-windows'],'apps':['list-apps'],'snapshot':['snapshot','--timeout-ms','15000'],'open_editor':['launch','mousepad','--activate','--timeout','15000'],'verify_editor':['list-windows','--app','mousepad']}
APP='/usr/local/bin/agent-desktop'
os.umask(0o077)
def connect():
    c=sqlite3.connect(DB,timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, action TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, result TEXT)")
    c.commit()
    return c
def emit(x):
    print(json.dumps(x,ensure_ascii=False))
def run(action):
    p=subprocess.run([APP]+ALLOWED[action],capture_output=True,text=True,timeout=35)
    try: result=json.loads(p.stdout)
    except ValueError: result={'stdout':p.stdout[:200000],'stderr':p.stderr[:4000]}
    if action=='open_editor' and p.returncode==0 and result.get('ok'):
        q=subprocess.run([APP,'list-windows','--app','mousepad'],capture_output=True,text=True,timeout=20)
        check=json.loads(q.stdout)
        result={'launch':result,'verification':check}
        return ('done' if q.returncode==0 and check.get('ok') and (check.get('data') if isinstance(check.get('data'),list) else check.get('data',{}).get('windows')) else 'uncertain',result)
    if action=='verify_editor':
        data=result.get('data',[])
        windows=data if isinstance(data,list) else data.get('windows',[])
        return ('done' if p.returncode==0 and result.get('ok') and any(w.get('visible') and w.get('app_name')=='mousepad' for w in windows) else 'failed',result)
    return ('done' if p.returncode==0 and result.get('ok',True) else 'failed',result)
def worker():
    c=connect()
    # 只读任务可以恢复；已启动的写操作须先检查结果，避免重复执行。
    with c:
        c.execute("UPDATE jobs SET state='uncertain',updated=? WHERE state='running' AND action='open_editor'",(time.time(),))
        c.execute("UPDATE jobs SET state='queued',updated=? WHERE state='running'",(time.time(),))
    while True:
        with c:
            row=c.execute("SELECT id,action FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if row: c.execute("UPDATE jobs SET state='running',updated=? WHERE id=?",(time.time(),row[0]))
        if not row:
            time.sleep(0.5); continue
        ident,action=row
        try:
            state,result=run(action)
        except Exception as e:
            state,result='failed',{'error':str(e)}
        with c:
            c.execute("UPDATE jobs SET state=?,updated=?,result=? WHERE id=?",(state,time.time(),json.dumps(result,ensure_ascii=False),ident))
def main():
    if len(sys.argv)<2: raise SystemExit('用法: cc3 submit status|windows|apps|snapshot / cc3 get ID / cc3 list')
    mode=sys.argv[1]
    if mode=='worker': worker(); return
    c=connect()
    if mode=='submit' and len(sys.argv)==3 and sys.argv[2] in ALLOWED:
        ident=uuid.uuid4().hex
        now=time.time()
        with c: c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,NULL)",(ident,sys.argv[2],'queued',now,now))
        emit({'id':ident,'state':'queued'})
    elif mode=='get' and len(sys.argv)==3:
        row=c.execute("SELECT id,action,state,updated,result FROM jobs WHERE id=?",(sys.argv[2],)).fetchone()
        if not row: raise SystemExit('任务不存在')
        emit(dict(zip(('id','action','state','updated','result'),row)) | {'result':json.loads(row[4]) if row[4] else None})
    elif mode=='list':
        emit([dict(zip(('id','action','state','updated'),r)) for r in c.execute("SELECT id,action,state,updated FROM jobs ORDER BY created DESC LIMIT 30")])
    else: raise SystemExit('不支持的命令：仅允许已定义任务')
if __name__=='__main__': main()
