"""独立图形会话宿主。无宿主桌面或账户访问，无网络，不传递任意命令。"""
import os,sys,subprocess,threading,time,select,json,pathlib
ROOT=pathlib.Path(__file__).resolve().parent
CATALOG=json.loads((ROOT/'gui_app_catalog.json').read_text())
APPS=tuple(CATALOG)
def approved(app):
    item=CATALOG.get(app)
    if not item:raise ValueError('not in locally reviewed catalog')
    program=pathlib.Path(item['program'])
    if program.parent!=pathlib.Path('/usr/bin') or not program.is_file() or not os.access(program,os.X_OK):raise ValueError('application unavailable')
    return item
def argv(app):
    approved(app)
    return ['/usr/bin/bwrap','--unshare-all','--die-with-parent','--new-session','--cap-drop','ALL','--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev','--tmpfs','/tmp','--dir','/run','--dir','/home','--dir','/home/v3','--dir','/etc','--ro-bind',str(ROOT/'isolated-display/etc/passwd'),'/etc/passwd','--ro-bind',str(ROOT/'isolated-display/etc/group'),'/etc/group','--ro-bind',str(ROOT/'isolated-display/etc/machine-id'),'/etc/machine-id','--ro-bind','/etc/fonts','/etc/fonts','--dir','/etc/X11','--ro-bind','/etc/X11/app-defaults','/etc/X11/app-defaults','--dir','/opt','--ro-bind',str(ROOT/'isolated-display/root'),'/opt/v3-xvfb','--ro-bind',str(ROOT/'isolated_gui_catalog_child.py'),'/opt/child.py','--ro-bind',str(ROOT/'gui_app_catalog.json'),'/opt/catalog.json','--clearenv','--setenv','HOME','/home/v3','--setenv','PATH','/usr/bin','--setenv','DISPLAY',':99','--setenv','XDG_RUNTIME_DIR','/tmp','--setenv','LANG','C.UTF-8','--chdir','/home/v3','/usr/bin/python3','-u','/opt/child.py',app]
class Session:
    def __init__(self,app):
        self.proc=subprocess.Popen(argv(app),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self.expiry=time.monotonic()+300
        try:
            r=self.read(18)
            if r.get('state')!='ready':raise RuntimeError('sandbox launch failed')
        except Exception:self.close();raise
    def read(self,timeout=10):
        if not select.select([self.proc.stdout],[],[],timeout)[0]:raise TimeoutError('sandbox reply timeout')
        line=self.proc.stdout.readline(2000000)
        if not line or len(line)>=2000000:raise RuntimeError('invalid sandbox reply')
        return json.loads(line)
    def request(self,r):
        if time.monotonic()>=self.expiry:self.close();raise PermissionError('session expired')
        try:
            self.proc.stdin.write((json.dumps(r)+'\n').encode());self.proc.stdin.flush()
            return self.read()
        except Exception:self.close();raise
    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
if __name__=='__main__':
    s=Session(sys.argv[1])
    try:
        for line in sys.stdin:
            r=json.loads(line)
            if r.get('op')=='close':break
            print(json.dumps(s.request(r)),flush=True)
    finally:s.close()
