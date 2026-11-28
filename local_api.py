"""本地认证任务接口。仅回环网络，固定只读权限，不接受任意命令。"""
import hmac, json, os, pathlib, secrets, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from control import connect
ROOT=pathlib.Path(__file__).resolve().parent
KEY=ROOT/'local-api.key'
ALLOWED={'status','windows','apps'}
os.umask(0o077)
if not KEY.exists():
    try:
        with KEY.open('x') as f: f.write(secrets.token_urlsafe(32))
    except FileExistsError: pass
KEY.chmod(0o600)
class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.0'
    def setup(self):
        super().setup()
        self.connection.settimeout(5)
    def log_message(self,fmt,*args):
        # 不记录令牌、请求体或桌面内容
        pass
    def reply(self,code,obj):
        data=json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code); self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data))); self.end_headers()
        self.wfile.write(data)
    def authorized(self):
        supplied=self.headers.get('Authorization','')
        return hmac.compare_digest(supplied.encode(),('Bearer '+KEY.read_text().strip()).encode())
    def do_POST(self):
        if not self.authorized(): return self.reply(401,{'error':'unauthorized'})
        if self.path!='/v1/jobs': return self.reply(404,{'error':'not_found'})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=4096: raise ValueError()
            b=json.loads(self.rfile.read(n))
            if not isinstance(b,dict) or set(b)!={'id','action'}: raise ValueError()
            ident=str(uuid.UUID(b['id'],version=4))
            if ident!=b['id']: raise ValueError()
            action=b['action']
            if not isinstance(action,str): raise ValueError()
        except (ValueError,TypeError,KeyError,AttributeError):
            return self.reply(400,{'error':'invalid_job'})
        if action not in ALLOWED: return self.reply(403,{'error':'action_not_allowed'})
        c=connect()
        try:
            with c:
                c.execute('BEGIN IMMEDIATE')
                old=c.execute('SELECT action,state FROM jobs WHERE id=?',(ident,)).fetchone()
                if old:
                    if old[0]!=action: return self.reply(409,{'error':'id_conflict'})
                    return self.reply(200,{'id':ident,'state':old[1],'duplicate':True})
                now=time.time()
                c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,NULL)',(ident,action,'queued',now,now))
            return self.reply(201,{'id':ident,'state':'queued'})
        finally: c.close()
    def do_GET(self):
        if not self.authorized(): return self.reply(401,{'error':'unauthorized'})
        if not self.path.startswith('/v1/jobs/'): return self.reply(404,{'error':'not_found'})
        ident=self.path[len('/v1/jobs/'):]
        c=connect()
        try:
            row=c.execute('SELECT action,state,result FROM jobs WHERE id=?',(ident,)).fetchone()
        finally: c.close()
        if not row or row[0] not in ALLOWED: return self.reply(404,{'error':'not_found'})
        return self.reply(200,{'id':ident,'action':row[0],'state':row[1],'result':json.loads(row[2]) if row[2] else None})
if __name__=='__main__':
    ThreadingHTTPServer(('127.0.0.1',18763),Handler).serve_forever()
