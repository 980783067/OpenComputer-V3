"""配对后的诊断工作流接口：仅本地监听，管理权限不通过 HTTP 暴露。"""
import hashlib,json,os,pathlib,threading,time,urllib.request,uuid,subprocess,sys
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from authorization import Store,ROOT
from workspace_files import Workspace,OPS
from software_jobs import SoftwareJobs
from gui_sessions import GuiSessions
BASE='http://127.0.0.1:18763/v1/jobs'
def internal(path='',body=None):
    key=(ROOT/'local-api.key').read_text().strip()
    headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'}
    r=urllib.request.Request(BASE+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
    with urllib.request.urlopen(r,timeout=5) as response: return json.load(response)
def execute(s,row,action):
    # 每一步都重新验证授权；只读任务使用稳定的任务编号，避免恢复时重复执行。
    if not s.still_allowed(row,action):
        s.finish(row,action,False,{'state':'revoked'}); return
    if action=='desktop_lab':
        # 固定验收动作，不接受调用方指定软件、坐标、文本或命令。
        # 不自动重试；进行中的写入不保证能够立即撤销。
        try:
            r=subprocess.run([sys.executable,str(ROOT/'desktop_selftest.py')],capture_output=True,text=True,timeout=25,check=True)
            data=json.loads(r.stdout)
            ok=data.get('state')=='done' and data.get('verified') is True
            s.finish(row,action,ok,{'state':'done' if ok else 'failed','verified':ok})
        except Exception:
            s.finish(row,action,False,{'state':'uncertain','note':'写入测试中断或失败，不自动重放'})
        return
    ident=str(uuid.UUID(bytes=hashlib.sha256((row['id']+':'+str(row['idx'])).encode()).digest()[:16],version=4))
    internal(body={'id':ident,'action':action})
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        if not s.still_allowed(row,action):
            s.finish(row,action,False,{'state':'revoked'}); return
        r=internal('/'+ident)
        state=r['state']
        if state in ('done','failed','uncertain'):
            data=(r.get('result') or {}).get('data')
            # 默认不返回窗口标题、界面内容、账户数据或凭据。
            result={'state':state}
            if state=='done':
                if action=='status' and isinstance(data,dict):
                    result['permissions']=data.get('permissions',{})
                    result['platform']=data.get('platform')
                elif action in ('windows','apps'):
                    a=data if isinstance(data,list) else data.get(action,[]) if isinstance(data,dict) else []
                    result['count']=len(a) if isinstance(a,list) else 0
            s.finish(row,action,state=='done',result)
            return
        time.sleep(.3)
    s.finish(row,action,False,{'state':'timeout','note':'已提交的只读任务可能仍执行'})
def worker(s,stop):
    s.recover()
    while not stop.is_set():
        item=s.next()
        if not item: stop.wait(.3); continue
        row,action=item
        try: execute(s,row,action)
        except Exception: s.finish(row,action,False,{'state':'internal_error'})
def make_server(s,port,workspace=None):
    workspace=workspace or Workspace()
    software=SoftwareJobs(s,workspace)
    gui=GuiSessions(s)
    gui_stop=threading.Event()
    threading.Thread(target=gui.cleanup_loop,args=(gui_stop,),daemon=True).start()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup(); self.connection.settimeout(5)
        def log_message(self,*args): pass
        def reply(self,code,obj):
            b=json.dumps(obj,ensure_ascii=False).encode()
            self.send_response(code); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
        def body(self,limit=4096):
            n=int(self.headers.get('Content-Length','0'))
            if not 1<=n<=limit: raise ValueError()
            b=json.loads(self.rfile.read(n))
            if not isinstance(b,dict): raise ValueError()
            return b
        def device(self):
            h=self.headers.get('Authorization','')
            if not h.startswith('Bearer '): raise PermissionError()
            return s.authenticate(h[7:])
        def do_POST(self):
            try:
                if self.path=='/v1/pair':
                    b=self.body()
                    if set(b)!={'ticket'}: raise ValueError()
                    return self.reply(200,s.pair(b['ticket']))
                if self.path=='/v1/gui':
                    dev=self.device();b=self.body(4096)
                    return self.reply(200,gui.call(dev,b))
                if self.path=='/v1/software':
                    dev=self.device();b=self.body(40000)
                    if set(b)!={'id','goal'}:raise ValueError()
                    return self.reply(202,software.submit(dev,b['id'],b['goal']))
                if self.path=='/v1/files':
                    dev=self.device(); b=self.body(400000)
                    op=b.get('op')
                    if not isinstance(op,str) or op not in OPS: raise ValueError()
                    # 授权和文件操作串行化；只写审计事件名，不保存文件正文。
                    with s.db() as c:
                        c.execute('BEGIN IMMEDIATE')
                        if not s.allowed(c,dev,OPS[op]): raise PermissionError()
                        out=workspace.call(b)
                        s.audit(c,dev,'file_'+op)
                    return self.reply(200,out)
                if self.path!='/v1/workflows': return self.reply(404,{'error':'not_found'})
                dev=self.device(); b=self.body()
                if set(b)!={'id','steps'} or not isinstance(b['id'],str): raise ValueError()
                return self.reply(202,s.submit(dev,b['id'],b['steps']))
            except PermissionError: return self.reply(403,{'error':'denied'})
            except LookupError: return self.reply(404,{'error':'session_not_found'})
            except (RuntimeError,TimeoutError): return self.reply(503,{'error':'operation_failed_or_uncertain'})
            except FileNotFoundError: return self.reply(404,{'error':'file_not_found'})
            except FileExistsError: return self.reply(409,{'error':'destination_exists'})
            except (ValueError,TypeError,KeyError,AttributeError,UnicodeError,OSError): return self.reply(400,{'error':'invalid_or_unsupported_request'})
        def do_GET(self):
            try:
                dev=self.device()
                if self.path=='/v1/software/capabilities':
                    return self.reply(200,software.capabilities(dev))
                if self.path.startswith('/v1/software/'):
                    return self.reply(200,software.get(dev,self.path[len('/v1/software/'):]))
                if not self.path.startswith('/v1/workflows/'): return self.reply(404,{'error':'not_found'})
                return self.reply(200,s.get(dev,self.path[len('/v1/workflows/'):]))
            except PermissionError: return self.reply(403,{'error':'denied'})
            except LookupError: return self.reply(404,{'error':'not_found'})
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)
def main():
    os.umask(0o077)
    s=Store(ROOT/'authorization.sqlite3')
    server=make_server(s,18764); stop=threading.Event()
    threading.Thread(target=SoftwareJobs(s,Workspace()).worker,args=(stop,),daemon=True).start()
    t=threading.Thread(target=worker,args=(s,stop),daemon=True); t.start()
    try: server.serve_forever()
    finally: stop.set(); server.server_close()
if __name__=='__main__': main()
