#!/usr/bin/env python3
"""只允许专用测试窗口的启动、输入、点击、结果校验与清理。"""
import fcntl,json,os,pathlib,re,secrets,subprocess,sys,tempfile,time
ROOT=pathlib.Path(__file__).resolve().parent
def run(*a): return subprocess.run(a,check=True,capture_output=True,text=True,timeout=5).stdout.strip()
def active(): return run('xdotool','getactivewindow')
def main():
    os.umask(0o077)
    with open(ROOT/'desktop-lab.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        old=active(); token=secrets.token_hex(6)
        with tempfile.TemporaryDirectory(prefix='lab-',dir=ROOT) as folder:
            p=pathlib.Path(folder); proc=subprocess.Popen([sys.executable,str(ROOT/'desktop_lab.py'),folder,token],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                deadline=time.monotonic()+8
                while not (p/'ready.json').is_file() and time.monotonic()<deadline:
                    if proc.poll() is not None: raise RuntimeError('测试窗口未启动')
                    time.sleep(.1)
                d=json.loads((p/'ready.json').read_text());wid=str(d['xid'])
                if d['pid']!=proc.pid: raise RuntimeError('进程身份不一致')
                def guard():
                    if proc.poll() is not None or active()!=wid: raise RuntimeError('测试窗口失去焦点，立即停止')
                    if run('xdotool','getwindowname',wid)!='V3 Desktop Lab '+token: raise RuntimeError('窗口身份不一致')
                    if not re.search(r'=\s*'+str(proc.pid)+r'\s*$',run('xprop','-id',wid,'_NET_WM_PID')): raise RuntimeError('窗口进程不一致')
                # 仅激活本次创建的窗口。
                run('xdotool','windowactivate','--sync',wid);guard()
                def click(coords):
                    guard();x,y=map(str,coords)
                    run('xdotool','mousemove','--sync',x,y);guard()
                    # 鼠标实际位置必须位于专用窗口或其子窗口。
                    pointer=run('xdotool','getmouselocation','--shell')
                    m=re.search(r'^WINDOW=(\d+)$',pointer,re.M)
                    if not m or m.group(1)!=wid: raise RuntimeError('指针目标不一致，未点击')
                    run('xdotool','click','1')
                click(d['entry']); guard()
                run('xdotool','type','--clearmodifiers','V3 desktop test '+token)
                guard();click(d['button'])
                for _ in range(30):
                    if (p/'result.json').exists(): break
                    time.sleep(.1)
                r=json.loads((p/'result.json').read_text())
                if not r['verified'] or r['text']!='V3 desktop test '+token: raise RuntimeError('结果不匹配')
                print(json.dumps({'state':'done','launch':True,'mouse':True,'keyboard':True,'verified':True},ensure_ascii=False))
            finally:
                proc.terminate()
                try: proc.wait(timeout=4)
                except subprocess.TimeoutExpired: proc.kill();proc.wait()
                # 仅在之前窗口仍存在、且测试窗口已关闭时恢复焦点。
                try:
                    if active()==wid: run('xdotool','windowactivate',old)
                except Exception: pass
if __name__=='__main__': main()
