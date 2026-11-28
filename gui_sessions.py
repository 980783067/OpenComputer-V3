"""隔离桌面会话管理：仅允许独立虚拟屏幕，无主机桌面、网络或个人文件。"""
import time,threading,uuid,queue,concurrent.futures
from isolated_gui import Session,APPS
from gui_app_registry import Registry,DynamicSession
class GuiSessions:
    def __init__(self,store):
        self.s=store;self.lock=threading.RLock();self.item=None
        self.registry=Registry(store);self.dynamic_id=None
        self.jobs=queue.Queue(maxsize=8)
        self.worker=threading.Thread(target=self._worker,daemon=True,name="v3-gui-lifetime")
        self.worker.start()
    def allowed(self,dev):
        with self.s.db() as c:return self.s.allowed(c,dev,'gui_isolated')
    def dynamic_allowed(self,dev):
        if not self.dynamic_id:return True
        try:self.registry.get(dev,self.dynamic_id);return True
        except (ValueError,PermissionError,OSError):return False
    def reap(self):
        with self.lock:
            if self.item:
                dev,ident,obj,count=self.item
                if not self.allowed(dev) or not self.dynamic_allowed(dev) or time.monotonic()>=obj.expiry or obj.proc.poll() is not None:
                    obj.close();self.item=None
    def cleanup_loop(self,stop):
        while not stop.wait(1):
            try:self.reap()
            except Exception:pass
    def _worker(self):
        # bwrap 的 parent-death 保护必须保留；由常驻线程创建子进程，
        # 而不是生命周期短暂的 HTTP 请求线程。
        while True:
            try:dev,b,f=self.jobs.get(timeout=.5)
            except queue.Empty:
                try:self.reap()
                except Exception:pass
                continue
            if not f.set_running_or_notify_cancel():continue
            try:f.set_result(self._call(dev,b))
            except Exception as e:f.set_exception(e)
    def call(self,dev,b):
        f=concurrent.futures.Future()
        try:self.jobs.put_nowait((dev,b,f))
        except queue.Full:raise RuntimeError('GUI queue full')
        try:return f.result(timeout=30)
        except concurrent.futures.TimeoutError:
            f.cancel()
            raise TimeoutError('GUI delivery uncertain; observe before retry')
    def _call(self,dev,b):
        if not isinstance(b,dict):raise ValueError()
        op=b.get('op')
        fields={'catalog':{'op'},'launch':{'op','app_id'},'start':{'op','app'},'observe':{'op','session'},'click':{'op','session','hash','x','y'},'key':{'op','session','hash','key'},'close':{'op','session'}}
        if op not in fields or set(b)!=fields[op]:raise ValueError('invalid GUI request')
        with self.lock:
            self.reap()
            if not self.allowed(dev):raise PermissionError()
            if op=='catalog':
                return {'built_in':list(APPS),'approved_apps':self.registry.list(dev)}
            if op in ('start','launch'):
                if op=='start' and b['app'] not in APPS:raise ValueError('unsupported app')
                if self.item:raise ValueError('an isolated session is already active')
                app=b['app'] if op=='start' else b['app_id']
                item=self.registry.get(dev,app) if op=='launch' else None
                obj=DynamicSession(item) if item else Session(app)
                ident=str(uuid.uuid4());self.dynamic_id=app if item else None
                if not self.allowed(dev) or not self.dynamic_allowed(dev):obj.close();raise PermissionError()
                self.item=(dev,ident,obj,0)
                try:r=obj.request({'op':'observe'})
                except Exception:obj.close();self.item=None;raise
                r['session']=ident;r['app']=app;r['expires_in_seconds']=300
                return r
            if not self.item or self.item[0]!=dev or self.item[1]!=b['session']:raise LookupError()
            _,ident,obj,count=self.item
            if op=='close':obj.close();self.item=None;return {'state':'closed','session':ident}
            if count>=80:obj.close();self.item=None;raise PermissionError('session action limit')
            if op in ('key','click'):
                h=b['hash']
                if not isinstance(h,str) or len(h)!=64:raise ValueError('invalid frame hash')
            payload={k:v for k,v in b.items() if k!='session'}
            r=obj.request(payload)
            self.item=(dev,ident,obj,count+1)
            r['session']=ident
            return r
