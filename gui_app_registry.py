"""设备级应用目录；新增应用必须由本机操作者审查授权。
远程只能查询已批准的应用ID，不能授权、指定路径或启动参数。
"""
import os,sys,json,pathlib,stat,re,shlex,hashlib,tempfile,subprocess,time
from gi.repository import Gio
from isolated_gui_catalog import Session as BaseSession, argv as base_argv
ROOT=pathlib.Path(__file__).resolve().parent
SYSTEM=pathlib.Path('/usr/share/applications')
def inspect(ident):
    if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,160}\.desktop',ident):raise ValueError('invalid application ID')
    path=SYSTEM/ident
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:raise PermissionError('untrusted desktop entry')
    app=Gio.DesktopAppInfo.new_from_filename(str(path))
    if not app or not app.should_show() or app.get_boolean('Terminal'):raise PermissionError('not a visible GUI application')
    categories=set((app.get_string('Categories') or '').split(';'))
    if not categories&{'Utility','Office','Graphics','Game','Education','Science'} or categories&{'System','Settings','Network','TerminalEmulator'}:raise PermissionError('unsupported application category')
    words=shlex.split(app.get_string('Exec') or '')
    if len(words)!=1 or not re.fullmatch(r'[A-Za-z0-9._-]+',words[0]):raise ValueError('complex launcher requires local review and adaptation')
    if re.search(r'(terminal|shell|appfinder|launcher|^sh$|^bash$|^dash$|^zsh$|^fish$|^python|^perl|^ruby|^env$|^sudo$|^pkexec$|^exo-open$|^xterm$)',words[0],re.I):raise PermissionError('command launcher unavailable')
    candidates=[pathlib.Path(base)/words[0] for base in ('/usr/bin','/usr/games') if (pathlib.Path(base)/words[0]).is_file()]
    if len(candidates)!=1:raise ValueError('executable unavailable or ambiguous')
    binary=candidates[0]
    st=binary.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022 or st.st_mode&0o6000 or not os.access(binary,os.X_OK):raise PermissionError('untrusted executable')
    # 软件升级或启动配置改变后要求复核，不执行未经授权的替换二进制。
    with binary.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
    return {'id':ident,'name':app.get_name(),'program':str(binary),'args':[],'dbus':True,'fixture':'none','digest':digest}
class Registry:
    def __init__(self,store):
        self.s=store
        with self.s.db() as c:c.execute('CREATE TABLE IF NOT EXISTS gui_app_grants(device_id TEXT NOT NULL,app_id TEXT NOT NULL,manifest TEXT NOT NULL,PRIMARY KEY(device_id,app_id))')
    def get(self,dev,ident):
        with self.s.db() as c:
            if not self.s.allowed(c,dev,'gui_isolated'):raise PermissionError()
            row=c.execute('SELECT manifest FROM gui_app_grants WHERE device_id=? AND app_id=?',(dev,ident)).fetchone()
        if not row:raise PermissionError('application not approved')
        expected=json.loads(row[0]);actual=inspect(ident)
        if expected!=actual:raise PermissionError('application changed; local review required')
        return actual
    def list(self,dev):
        with self.s.db() as c:
            if not self.s.allowed(c,dev,'gui_isolated'):raise PermissionError()
            ids=[r[0] for r in c.execute('SELECT app_id FROM gui_app_grants WHERE device_id=? ORDER BY app_id',(dev,))]
        out=[]
        for ident in ids:
            try:r=self.get(dev,ident);out.append({'id':ident,'name':r['name'],'available':True})
            except (ValueError,PermissionError,OSError):out.append({'id':ident,'available':False,'reason':'unavailable or requires local review'})
        return out
    def grant_local(self,dev,item):
        if inspect(item['id'])!=item:raise PermissionError('application changed')
        with self.s.db() as c:
            c.execute('BEGIN IMMEDIATE')
            if not self.s.allowed(c,dev,'gui_isolated'):raise PermissionError()
            c.execute('INSERT OR REPLACE INTO gui_app_grants VALUES(?,?,?)',(dev,item['id'],json.dumps(item,sort_keys=True)))
            self.s.audit(c,dev,'gui_app_grant')
    def revoke_local(self,dev,ident):
        with self.s.db() as c:
            c.execute('DELETE FROM gui_app_grants WHERE device_id=? AND app_id=?',(dev,ident))
            self.s.audit(c,dev,'gui_app_revoke')
class DynamicSession(BaseSession):
    def __init__(self,item):
        self.catalog=tempfile.TemporaryDirectory(prefix='gui-approved-',dir=ROOT);self.proc=None
        try:
            manifest=pathlib.Path(self.catalog.name)/'catalog.json'
            manifest.write_text(json.dumps({item['id']:item}));manifest.chmod(0o600)
            args=base_argv('xcalc');args[args.index(str(ROOT/'gui_app_catalog.json'))]=str(manifest);args[-1]=item['id']
            self.proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
            self.expiry=time.monotonic()+300
            if self.read(18).get('state')!='ready':raise RuntimeError('startup failed')
        except Exception:self.close();raise
    def close(self):
        if self.proc is not None:super().close()
        self.catalog.cleanup()
def local():
    if not sys.stdin.isatty() or not sys.stdout.isatty():raise SystemExit('本地交互终端确认 required')
    from authorization import Store
    from mcp_authorized import credential
    s=Store(ROOT/'authorization.sqlite3');dev=s.authenticate(credential());r=Registry(s)
    print('仅授权独立离线虚拟桌面。无主桌面、网络、个人文件或终端权限。')
    print('当前动态授权:',r.list(dev))
    print('可选应用:')
    for app in Gio.AppInfo.get_all():
        ident=app.get_id()
        if not ident:continue
        try:
            if app.should_show():
                # 展示候选，实际授权时再严格检查完整二进制。
                path=SYSTEM/ident
                if path.is_file():print(ident,app.get_name())
        except Exception:pass
    action=input('输入 grant 或 revoke（其他输入取消）：').strip()
    if action not in ('grant','revoke'):return
    ident=input('输入应用ID：').strip()
    if action=='grant':
        item=inspect(ident);print('将授予:',item['name'],item['program'])
        if input('同意此软件隔离操作？输入 YES：')=='YES':r.grant_local(dev,item);print('已授权；有效期继承设备授权')
    elif input('撤销该软件？输入 YES：')=='YES':r.revoke_local(dev,ident);print('已撤销')
if __name__=='__main__':local()
