"""动态软件发现与统一启动原型。只发现系统桌面程序；执行须在本机审核目录内。
不改生产权限，不接收远程命令、路径或任意启动参数。"""
import os,pathlib,stat,json,re,shlex,tempfile,subprocess,time
from gi.repository import Gio
from isolated_gui_catalog import Session as BaseSession, argv as base_argv
ROOT=pathlib.Path(__file__).resolve().parent
SYSTEM=pathlib.Path('/usr/share/applications')
# 此文件仅为本地兼容测试注册表，不是生产远程授权。
REGISTRY=ROOT/'gui_discovery_lab_approved.json'
def discover():
    result=[]
    for item in Gio.AppInfo.get_all():
        ident=item.get_id()
        if not ident or not item.should_show():continue
        result.append({'id':ident,'name':item.get_name(),'executable':item.get_executable()})
    return sorted(result,key=lambda r:r['id'])
def reviewed(ident):
    if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9._-]+\.desktop',ident):raise ValueError('invalid application ID')
    approvals=json.loads(REGISTRY.read_text())
    if ident not in approvals:raise PermissionError('application not approved in this test catalog')
    path=SYSTEM/ident
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:raise PermissionError('untrusted desktop entry')
    app=Gio.DesktopAppInfo.new_from_filename(str(path))
    if not app or app.get_boolean('Terminal'):raise ValueError('not a graphical application')
    words=shlex.split(app.get_string('Exec') or '')
    # 本地试验只接受已审核的单一 GUI 程序，不解析复杂 Exec 或启动器。
    if words!=[approvals[ident]]:raise PermissionError('application launch metadata changed')
    candidates=[Path for base in ('/usr/bin','/usr/games') if (Path:=pathlib.Path(base)/words[0]).is_file()]
    if len(candidates)!=1:raise ValueError('executable unavailable or ambiguous')
    binary=candidates[0]
    st=binary.stat()
    if st.st_uid!=0 or st.st_mode&0o022 or not os.access(binary,os.X_OK):raise PermissionError('untrusted executable')
    return {'program':str(binary),'args':[],'dbus':True,'fixture':'none'}
class Session(BaseSession):
    def __init__(self,ident):
        item=reviewed(ident)
        self.catalog=tempfile.TemporaryDirectory(prefix='gui-discovery-',dir=ROOT)
        self.proc=None
        try:
            manifest=pathlib.Path(self.catalog.name)/'catalog.json'
            manifest.write_text(json.dumps({ident:item}));manifest.chmod(0o600)
            args=base_argv('xcalc')
            old=str(ROOT/'gui_app_catalog.json')
            args[args.index(old)]=str(manifest);args[-1]=ident
            self.proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
            self.expiry=time.monotonic()+300
            if self.read(18).get('state')!='ready':raise RuntimeError('startup failed')
        except Exception:self.close();raise
    def close(self):
        if self.proc is not None:super().close()
        self.catalog.cleanup()
