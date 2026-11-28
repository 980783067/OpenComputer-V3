#!/usr/bin/env python3
"""真实 Mousepad 文档自动化；仅操作本次工作流生成的独立文件和进程。
恢复策略：重复读检查、超时停止、写入状态不确定时禁止盲目重放。
"""
import fcntl,json,os,pathlib,re,secrets,subprocess,sys,tempfile,time
from workspace_files import Workspace
ROOT=pathlib.Path(__file__).resolve().parent
def run(*a,timeout=5):
    return subprocess.run(a,check=True,capture_output=True,text=True,timeout=timeout).stdout.strip()
def active():
    return run('xdotool','getactivewindow')
def poll(fn,seconds=8):
    last=None
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        try:
            val=fn()
            if val:return val
        except (subprocess.SubprocessError,OSError,ValueError) as e:last=type(e).__name__
        time.sleep(.2)
    raise RuntimeError('验证超时:'+str(last or '状态未满足'))
def document_test():
    os.umask(0o077)
    w=Workspace(); token=secrets.token_hex(8)
    folder='V3-Document-'+token
    w.call({'op':'mkdir','path':folder})
    rel=folder+'/document.txt'
    target=w.root/rel
    w.call({'op':'create','path':rel,'text':''})
    desired='Computer Control V3 document workflow '+token
    plan=['prepare_workspace','launch_mousepad','identify_owned_window','edit_document','save_document','verify_bytes','close_owned_instance']
    events=[]
    def mark(name):events.append(name)
    mark(plan[0])
    with open(ROOT/'desktop-lab.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        old=active()
        proc=subprocess.Popen(['/usr/bin/mousepad','--disable-server','--opening-mode=window',str(target)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        wid=None
        try:
            mark(plan[1])
            def detect():
                if proc.poll() is not None:raise RuntimeError('独立软件进程已经退出')
                raw=run('xdotool','search','--onlyvisible','--pid',str(proc.pid))
                for x in raw.splitlines():
                    if not x.isdigit():continue
                    t=run('xdotool','getwindowname',x)
                    pid=run('xprop','-id',x,'_NET_WM_PID')
                    if 'document.txt' in t and re.search(r'=\s*'+str(proc.pid)+r'\s*$',pid):return x
            wid=poll(detect)
            def guard():
                if proc.poll() is not None or active()!=wid:raise RuntimeError('失去焦点；停止，禁止向其他窗口输入')
                if 'document.txt' not in run('xdotool','getwindowname',wid):raise RuntimeError('文档窗口变化')
                if not re.search(r'=\s*'+str(proc.pid)+r'\s*$',run('xprop','-id',wid,'_NET_WM_PID')):raise RuntimeError('进程身份变化')
            run('xdotool','windowactivate','--sync',wid);guard();mark(plan[2])
            # 专用新建空文档，固定验收文本；不处理其他现存文件。
            run('xdotool','key','--clearmodifiers','ctrl+a');guard()
            run('xdotool','type','--clearmodifiers',desired);guard();mark(plan[3])
            run('xdotool','key','--clearmodifiers','ctrl+s');mark(plan[4])
            def verify():
                r=w.call({'op':'read','path':rel})
                return r['text'].rstrip('\n')==desired
            poll(verify);mark(plan[5])
            # 保存后只关闭本次专用进程，不影响其他 Mousepad 实例。
            proc.terminate()
            proc.wait(timeout=4);mark(plan[6])
            result={'state':'done','application':'Mousepad','file':rel,'verified':True,'plan':plan,'completed':events,'recovery':'bounded read polling; no replay of GUI writes'}
            w.call({'op':'create','path':folder+'/verification.json','text':json.dumps(result,ensure_ascii=False,indent=2)})
            return result
        except Exception as e:
            return {'state':'blocked_or_uncertain','error_type':type(e).__name__,'file':rel,'completed':events,'no_automatic_write_retry':True}
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=4)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
            try:
                if wid and active()==wid:run('xdotool','windowactivate',old)
            except Exception:pass
if __name__=='__main__':
    r=document_test();print(json.dumps(r,ensure_ascii=False));sys.exit(0 if r['state']=='done' else 1)
