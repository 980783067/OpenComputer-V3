"""参数化软件执行规划器。仅创建专用工作区内的新文档，不操作已存在的用户软件窗口。"""
import pathlib,tempfile,subprocess,os,time,json,re,hashlib,fcntl,shutil,sys
from workspace_files import Workspace,components,MAX
ROOT=pathlib.Path(__file__).resolve().parent
APPS={
 'mousepad':{'path':'/usr/bin/mousepad','goal':'text_document','interactive':True},
 'libreoffice':{'path':'/usr/bin/libreoffice','goal':'pdf_document','interactive':False}
}
def available():
    return {k:{**v,'available':os.access(v['path'],os.X_OK)} for k,v in APPS.items()}
def plan(goal):
    if not isinstance(goal,dict) or set(goal)!={'kind','path','text'}:raise ValueError('目标参数不匹配')
    kind=goal['kind'];path=goal['path'];text=goal['text']
    parts=components(path)
    if not isinstance(text,str) or not 1<=len(text)<=4000 or not text.isascii() or any(ord(c)<32 and c!='\n' for c in text):raise ValueError('目前支持4000字符以内的普通ASCII文本')
    matches=[k for k,v in available().items() if v['available'] and v['goal']==kind]
    if not matches:raise ValueError('该目标尚无可用软件适配器')
    suffix='.txt' if kind=='text_document' else '.pdf'
    if not parts[-1].endswith(suffix):raise ValueError('文件扩展名与任务不一致')
    return {'app':matches[0],'goal':kind,'path':path,'steps':['validate_destination','stage','launch','produce','verify','publish','verify_published']}
def run(*a,timeout=6):
    return subprocess.run(a,check=True,capture_output=True,text=True,timeout=timeout).stdout
def check(p):
    if not p():raise PermissionError('授权已失效')
def wait_for(fn,seconds=8):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        try:
            v=fn()
            if v:return v
        except (subprocess.SubprocessError,OSError):pass
        time.sleep(.2)
    raise TimeoutError('软件状态未达到验收条件')
def mousepad(folder,text,permit):
    p=folder/'draft.txt';p.write_text('',encoding='utf8')
    proc=None;wid=None
    with open(ROOT/'desktop-lab.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            check(permit)
            proc=subprocess.Popen([APPS['mousepad']['path'],'--disable-server','--opening-mode=window',str(p)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            def identify():
                if proc.poll() is not None:raise RuntimeError('编辑器退出')
                for w in run('xdotool','search','--onlyvisible','--pid',str(proc.pid)).splitlines():
                    if w.isdigit() and 'draft.txt' in run('xdotool','getwindowname',w) and re.search(r'=\s*'+str(proc.pid)+r'\s*$',run('xprop','-id',w,'_NET_WM_PID')):return w
            wid=wait_for(identify)
            check(permit)
            run('xdotool','windowactivate','--sync',wid)
            def guard():
                check(permit)
                if proc.poll() is not None or run('xdotool','getactivewindow').strip()!=wid or identify()!=wid:raise RuntimeError('窗口身份或焦点改变')
            guard()
            for i,line in enumerate(text.split('\n')):
                guard()
                if i:run('xdotool','key','--clearmodifiers','Return')
                guard()
                if line:run('xdotool','type','--clearmodifiers','--',line,timeout=20)
            guard();run('xdotool','key','--clearmodifiers','ctrl+s')
            wait_for(lambda:p.read_bytes().rstrip(b'\n')==text.encode().rstrip(b'\n'))
            # 返回经过实际GUI保存的内容；未验证不发布。
            return p.read_bytes()
        finally:
            if proc and proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=3)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
def libreoffice(folder,text,permit):
    p=folder/'draft.txt';p.write_text(text,encoding='utf8')
    profile=(folder/'profile').as_uri()
    check(permit)
    run(APPS['libreoffice']['path'],'-env:UserInstallation='+profile,'--headless','--convert-to','pdf','--outdir',str(folder),str(p),timeout=35)
    check(permit)
    out=folder/'draft.pdf';data=out.read_bytes()
    if not data.startswith(b'%PDF-') or len(data)>MAX:raise ValueError('PDF格式或大小不符合要求')
    extract=shutil.which('pdftotext')
    if not extract:raise RuntimeError('缺少PDF文字验收工具')
    actual=run(extract,str(out),'-',timeout=5)
    if ' '.join(actual.split())!=' '.join(text.split()):raise ValueError('PDF内容验收失败')
    return data
def execute(goal,permit=lambda:True,workspace=None):
    p=plan(goal);w=workspace or Workspace();parts=components(p['path'])
    events=[];published=False
    try:
        check(permit)
        with w.directory(parts[:-1]) as d:
            try:os.stat(parts[-1],dir_fd=d,follow_symlinks=False);raise FileExistsError('目标存在；不覆盖')
            except FileNotFoundError:pass
        events.append('validate_destination')
        with tempfile.TemporaryDirectory(prefix='software-',dir=ROOT) as tmp:
            f=pathlib.Path(tmp);events.append('stage')
            check(permit);events.append('launch')
            data=(mousepad if p['app']=='mousepad' else libreoffice)(f,goal['text'],permit)
            events.append('produce')
            if len(data)>MAX:raise ValueError('产物太大')
            digest=hashlib.sha256(data).hexdigest();events.append('verify')
            check(permit)
            with w.directory(parts[:-1]) as d:
                w.write_at(d,parts[-1],data,False);published=True;events.append('publish')
                if hashlib.sha256(w.read_at(d,parts[-1])).hexdigest()!=digest:raise RuntimeError('产物哈希不匹配')
            events.append('verify_published')
        return {'state':'done','plan':p,'completed':events,'sha256':digest,'verified':True,'bytes':len(data)}
    except Exception as e:
        return {'state':'uncertain' if published else 'blocked','plan':p,'completed':events,'error_type':type(e).__name__,'no_blind_retry':True}
