"""统一语义/视觉操作引擎的本地原型。
当前只验收由本轮创建的两个测试窗口；不改变生产远程授权。
模型负责根据观察选择动作，执行器负责身份、时效、交付及验证。
"""
import sys,os,json,time,re,secrets,subprocess,pathlib,hashlib,io,base64,fcntl
from PIL import ImageGrab
ROOT=pathlib.Path(__file__).resolve().parent
# 本次测试范围固定，禁止把未验证窗口当成操作目标。
TARGETS={'thunar':('Thunar-V3-1a237eb9 - Thunar','Thunar','25170748'),'xcalc':('V3-Calculator-Validation','XCalc','69206122')}
def cmd(*a,timeout=20):
    return subprocess.run(a,capture_output=True,text=True,timeout=timeout,check=True).stdout.strip()
def ad(*a):
    r=subprocess.run(['agent-desktop',*a],capture_output=True,text=True,timeout=20)
    return json.loads(r.stdout)
def target(app):
    title,cls,wid=TARGETS[app]
    if cmd('xdotool','getwindowname',wid)!=title or '"'+cls+'"' not in cmd('xprop','-id',wid,'WM_CLASS'):raise PermissionError('目标窗口身份改变')
    return title,wid
def active(wid):
    if cmd('xdotool','getactivewindow')!=wid:raise PermissionError('目标窗口不在前台')
def geometry(wid):
    s=cmd('xwininfo','-id',wid)
    def n(k):return int(re.search(re.escape(k)+r'\s*(-?\d+)',s).group(1))
    return tuple(n(k) for k in ('Absolute upper-left X:','Absolute upper-left Y:','Width:','Height:'))
def frame(app):
    title,wid=target(app);active(wid);x,y,w,h=geometry(wid)
    im=ImageGrab.grab()
    if min(x,y)<0 or x+w>im.width or y+h>im.height:raise PermissionError('窗口未完全可见')
    im=im.crop((x,y,x+w,y+h)).convert('RGB')
    target(app);active(wid)
    if geometry(wid)!=(x,y,w,h):raise PermissionError('窗口位置改变')
    return im,(x,y,w,h),hashlib.sha256(im.tobytes()).hexdigest()
def semantic(app):
    title,wid=target(app)
    p=ad('list-windows','--app',app)
    if not p.get('ok'):return None
    a=p.get('data',[]);a=a if isinstance(a,list) else a.get('windows',[])
    rows=[r for r in a if r.get('title')==title]
    if len(rows)!=1:return None
    q=ad('snapshot','--app',app,'--window-id',rows[0]['id'],'--timeout-ms','12000')
    if not q.get('ok'):return None
    controls=[]
    def walk(n):
        if not isinstance(n,dict):return
        role=n.get('role');ref=n.get('ref_id');name=str(n.get('name',''))
        if ref and role in ('button','menuitem','switch','entry','text','radiobutton','cell','tab','menu'):controls.append({'role':role,'name':name[:120],'ref':ref})
        for c in n.get('children',[]):walk(c)
    walk(q.get('data',{}).get('tree',{}))
    return {'window_id':rows[0]['id'],'controls':controls[:250],'ref_count':q.get('data',{}).get('ref_count')}
def observe(app):
    title,wid=target(app)
    s=semantic(app)
    if s and s['controls']:return {'app':app,'title':title,'mode':'semantic',**s}
    im,g,h=frame(app);b=io.BytesIO();im.save(b,format='PNG')
    return {'app':app,'title':title,'mode':'visual','geometry':g,'frame_hash':h,'image':base64.b64encode(b.getvalue()).decode()}
def semantic_click(app,role,name):
    # 重新观察后使用唯一控件。只有明确未交付且可安全重试才重新定位一次。
    # 本地验证仅允许文件管理器刷新；通用动作协议不等于任意远程操作授权。
    if (app,role,name)!=('thunar','button','刷新'):raise PermissionError('该控件未在本次测试范围')
    for i in range(2):
        s=semantic(app)
        if not s:raise RuntimeError('无语义观察')
        found=[c for c in s['controls'] if c['role']==role and c['name']==name]
        if len(found)!=1:raise ValueError('控件不唯一')
        target(app)
        r=ad('click',found[0]['ref'],'--timeout-ms','5000')
        if r.get('ok'):
            return {'mode':'semantic','delivery':r.get('data',{}).get('disposition'),'after':semantic(app),'retries':i}
        err=r.get('error',{});d=err.get('disposition',{})
        if not (i==0 and d.get('retry')=='safe' and d.get('delivery')=='not_delivered'):return {'state':'blocked_or_uncertain','error':err.get('code'),'delivery':d}
def visual_click(app,x,y,expected_hash):
    # 仅允许本轮独立计算器窗口。坐标必须相对于刚观察的同一画面。
    if app!='xcalc':raise PermissionError('此窗口未获物理输入许可')
    if type(x)!=int or type(y)!=int:raise ValueError('坐标必须为整数')
    im,g,h=frame(app)
    if h!=expected_hash:return {'state':'stale_observation','action_delivered':False,'after':observe(app)}
    ox,oy,w,he=g
    if not (4<=x<w-4 and 4<=y<he-4):raise ValueError('坐标越界')
    title,wid=target(app);active(wid)
    cmd('xdotool','mousemove','--sync',str(ox+x),str(oy+y))
    active(wid)
    # Xcalc有多个X11子控件，检查鼠标实际顶层窗口仍是目标窗口。
    p=cmd('xdotool','getmouselocation','--shell')
    m=re.search(r'^WINDOW=(\d+)$',p,re.M)
    if not m or m.group(1)!=wid:raise PermissionError('鼠标目标窗口不一致')
    _,g2,h2=frame(app)
    if g2!=g or h2!=h:return {'state':'stale_observation','action_delivered':False,'after':observe(app)}
    cmd('xdotool','click','1');time.sleep(.18)
    return {'state':'delivered','mode':'visual','after':observe(app),'verification':'caller must verify visible result; no blind replay'}
def main():
    os.umask(0o077)
    data=json.loads(sys.stdin.read())
    app=data['app'];target(app)
    with open(ROOT/'desktop-lab.lock','a') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        op=data['op']
        if op=='observe':out=observe(app)
        elif op=='activate':
            _,w=target(app);cmd('xdotool','windowactivate','--sync',w);out=observe(app)
        elif op=='semantic_click':out=semantic_click(app,data['role'],data['name'])
        elif op=='visual_click':out=visual_click(app,data['x'],data['y'],data['frame_hash'])
        else:raise ValueError('unknown operation')
        print(json.dumps(out,ensure_ascii=False))
if __name__=='__main__':main()
