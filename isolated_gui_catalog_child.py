"""运行在无宿主家目录、无外网、独立 X11 显示的隔离环境内。"""
import os,sys,json,subprocess,time,ctypes as C,io,base64,hashlib,re,signal
from PIL import ImageGrab
# 软件启动参数来自本机固定目录，非远程调用参数。
CATALOG=json.load(open('/opt/catalog.json'))
def prepare(app):
    from PIL import Image,ImageDraw
    item=CATALOG[app]
    fixture=item['fixture']
    if fixture=='text':open('/home/v3/document.txt','w').close()
    elif fixture in ('image','pdf'):
        im=Image.new('RGB',(400,240),'white')
        draw=ImageDraw.Draw(im)
        draw.rectangle((30,30,370,210),fill='#d8e7ef',outline='#1e415b',width=4)
        draw.text((65,95),'V3 isolated sample',fill='black')
        if fixture=='image':im.save('/home/v3/sample.png')
        else:im.save('/home/v3/sample.pdf','PDF')
    return (['/usr/bin/dbus-run-session','--'] if item['dbus'] else [])+[item['program'],*item['args']]

X=C.CDLL('libX11.so.6');T=C.CDLL('libXtst.so.6')
def bind(lib,name,args,ret=C.c_int):
    f=getattr(lib,name);f.argtypes=args;f.restype=ret;return f
P=C.c_void_p;I=C.c_int;U=C.c_uint;L=C.c_ulong
opendisplay=bind(X,'XOpenDisplay',[C.c_char_p],P)
sync=bind(X,'XSync',[P,I])
focus=bind(X,'XSetInputFocus',[P,L,I,L])
keysym=bind(X,'XStringToKeysym',[C.c_char_p],L)
keycode=bind(X,'XKeysymToKeycode',[P,L],C.c_ubyte)
key=bind(T,'XTestFakeKeyEvent',[P,U,I,L])
motion=bind(T,'XTestFakeMotionEvent',[P,I,I,I,L])
button=bind(T,'XTestFakeButtonEvent',[P,U,I,L])
def frame():
    im=ImageGrab.grab(xdisplay=':99').convert('RGB')
    b=io.BytesIO();im.save(b,format='PNG')
    return {'width':im.width,'height':im.height,'hash':hashlib.sha256(im.tobytes()).hexdigest(),'png':base64.b64encode(b.getvalue()).decode()}
def main():
    app=sys.argv[1]
    os.makedirs('/tmp/v3-runtime',mode=0o700,exist_ok=True)
    os.environ['XDG_RUNTIME_DIR']='/tmp/v3-runtime'
    os.environ['GSETTINGS_BACKEND']='memory'
    os.environ['GDK_BACKEND']='x11'
    os.environ['GTK_IM_MODULE']='simple'
    if app not in CATALOG:raise ValueError('unsupported app')
    launch=prepare(app)
    xv=subprocess.Popen(['/opt/v3-xvfb/usr/bin/Xvfb',':99','-screen','0','1024x768x24','-nolisten','tcp'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    proc=None
    try:
        for i in range(40):
            if os.path.exists('/tmp/.X11-unix/X99'):break
            time.sleep(.1)
        d=opendisplay(b':99')
        if not d:raise RuntimeError('display unavailable')
        proc=subprocess.Popen(launch,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(100):
            out=subprocess.run(['/usr/bin/xwininfo','-root','-tree'],capture_output=True,text=True,timeout=3).stdout
            matches=re.findall(r'^\s*(0x[0-9a-f]+)\s+"[^"]+":?\s+.*?\d+x\d+\+',out,re.M)
            for wid in matches:
                info=subprocess.run(['/usr/bin/xwininfo','-id',wid],capture_output=True,text=True,timeout=3).stdout
                width=re.search(r'Width:\s*(\d+)',info);height=re.search(r'Height:\s*(\d+)',info)
                if width and height and int(width.group(1))>100 and int(height.group(1))>100 and 'Map State: IsViewable' in info:
                    focus(d,int(wid,16),1,0);sync(d,0);break
            else:
                time.sleep(.1);continue
            break
            time.sleep(.1)
        else:raise RuntimeError('application window unavailable')
        # 等待真实画面渲染；窗口存在不代表软件已经可操作。
        deadline=time.monotonic()+6
        while time.monotonic()<deadline:
            shot=ImageGrab.grab(xdisplay=':99').convert('RGB')
            if any(lo!=hi for lo,hi in shot.getextrema()):break
            time.sleep(.15)
        else:raise RuntimeError('application render timeout')
        print(json.dumps({'state':'ready','app':app}),flush=True)
        for line in sys.stdin:
            try:
                r=json.loads(line);op=r.get('op')
                if op=='close':break
                before=frame()
                if op=='observe':out={'state':'observed','frame':before}
                elif r.get('hash')!=before['hash']:out={'state':'stale','delivered':False,'frame':before}
                elif op=='click':
                    x,y=r['x'],r['y']
                    if type(x)!=int or type(y)!=int or not (0<=x<before['width'] and 0<=y<before['height']):raise ValueError('coordinates')
                    motion(d,0,x,y,0);button(d,1,1,0);button(d,1,0,0);sync(d,0);time.sleep(.15)
                    out={'state':'delivered','frame':frame()}
                elif op=='key':
                    k=r['key'];allowed=set('0123456789abcdefghijklmnopqrstuvwxyz')|{'plus','minus','asterisk','slash','equal','Return','Escape','BackSpace','Tab','Left','Right','Up','Down','space','period','Home','End'}
                    if k not in allowed:raise ValueError('key not allowed')
                    n=keycode(d,keysym(k.encode()));shift=k in ('plus','asterisk')
                    sh=keycode(d,keysym(b'Shift_L'))
                    if not n:raise ValueError('key unavailable')
                    if shift:key(d,sh,1,0)
                    key(d,n,1,0);key(d,n,0,0)
                    if shift:key(d,sh,0,0)
                    sync(d,0);time.sleep(.15);out={'state':'delivered','frame':frame()}
                else:raise ValueError('operation not allowed')
            except Exception as e:out={'state':'blocked','error':type(e).__name__}
            print(json.dumps(out),flush=True)
    finally:
        if proc and proc.poll() is None:proc.terminate()
        if xv.poll() is None:xv.terminate()
if __name__=='__main__':main()
