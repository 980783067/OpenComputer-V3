"""V3 文件执行器：隔离工作区、版本校验、无覆盖移动、可恢复删除。"""
import os,stat,re,hashlib,secrets,ctypes,contextlib,pathlib
MAX=65536
WORKSPACE=pathlib.Path.home()/'V3-Workspace'
OPS={'list':'files_read','read':'files_read','mkdir':'files_write','create':'files_write','edit':'files_write','move':'files_write','trash':'files_trash','restore':'files_trash'}
def components(path,empty=False):
    if empty and path=='': return []
    if not isinstance(path,str) or len(path)>512: raise ValueError('invalid path')
    names=path.split('/')
    if not 1<=len(names)<=12 or any(not re.fullmatch(r'[\w][\w .()\-]{0,119}',x) or x.endswith(' ') or x in ('.','..') for x in names): raise ValueError('invalid path')
    return names
def version(data): return hashlib.sha256(data).hexdigest()
def noreplace(a,old,b,new):
    libc=ctypes.CDLL(None,use_errno=True)
    fn=libc.renameat2
    fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    if fn(a,os.fsencode(old),b,os.fsencode(new),1)!=0:
        e=ctypes.get_errno();raise OSError(e,os.strerror(e))
class Workspace:
    def __init__(self,root=WORKSPACE):
        self.root=pathlib.Path(root)
        self.root.mkdir(mode=0o700,exist_ok=True)
        q=self.root.lstat()
        if not stat.S_ISDIR(q.st_mode) or q.st_uid!=os.getuid() or q.st_mode&0o077: raise PermissionError('workspace must be private')
    @contextlib.contextmanager
    def directory(self,parts):
        fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            for part in parts:
                nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                os.close(fd);fd=nxt
                st=os.fstat(fd)
                if st.st_uid!=os.getuid() or st.st_mode&0o022: raise PermissionError('untrusted directory')
            yield fd
        finally: os.close(fd)
    def read_at(self,d,name):
        fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=d)
        with os.fdopen(fd,'rb') as f:
            q=os.fstat(f.fileno())
            if not stat.S_ISREG(q.st_mode) or q.st_uid!=os.getuid() or q.st_nlink!=1 or q.st_size>MAX: raise PermissionError('unsupported file')
            data=f.read(MAX+1)
            if len(data)>MAX: raise ValueError('file too large')
        return data
    def write_at(self,d,name,data,replace):
        tmp='._v3_'+secrets.token_hex(12)
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=d)
        try:
            with os.fdopen(fd,'wb') as f: f.write(data);f.flush();os.fsync(f.fileno())
            if replace: os.replace(tmp,name,src_dir_fd=d,dst_dir_fd=d)
            else: noreplace(d,tmp,d,name)
            os.fsync(d)
        finally:
            try: os.unlink(tmp,dir_fd=d)
            except FileNotFoundError: pass
    def call(self,b):
        if not isinstance(b,dict): raise ValueError('bad request')
        op=b.get('op')
        fields={'list':{'op','path'},'read':{'op','path'},'mkdir':{'op','path'},'create':{'op','path','text'},'edit':{'op','path','text','version'},'move':{'op','path','destination'},'trash':{'op','path'},'restore':{'op','receipt','destination'}}
        if op not in fields or set(b)!=fields[op]: raise ValueError('unsupported file operation')
        if op=='list':
            with self.directory(components(b['path'],True)) as d:
                out=[]
                for n in sorted(os.listdir(d))[:500]:
                    try: components(n)
                    except ValueError: continue
                    q=os.stat(n,dir_fd=d,follow_symlinks=False)
                    if stat.S_ISDIR(q.st_mode) or (stat.S_ISREG(q.st_mode) and q.st_nlink==1): out.append({'name':n,'directory':stat.S_ISDIR(q.st_mode),'bytes':q.st_size})
                return {'entries':out}
        if op=='restore':
            receipt=b['receipt']
            if not isinstance(receipt,str) or not re.fullmatch(r'[a-f0-9]{32}',receipt): raise ValueError('invalid receipt')
            dest=components(b['destination'])
            with self.directory(['.trash']) as a,self.directory(dest[:-1]) as d:
                data=self.read_at(a,receipt);noreplace(a,receipt,d,dest[-1])
                return {'restored':b['destination'],'verified':self.read_at(d,dest[-1])==data}
        path=components(b['path']);name=path[-1]
        with self.directory(path[:-1]) as d:
            if op=='mkdir':
                os.mkdir(name,0o700,dir_fd=d);return {'created_directory':b['path'],'verified':stat.S_ISDIR(os.stat(name,dir_fd=d,follow_symlinks=False).st_mode)}
            if op=='read':
                data=self.read_at(d,name);return {'text':data.decode('utf-8'),'version':version(data)}
            if op in ('create','edit'):
                if not isinstance(b['text'],str): raise ValueError('text required')
                data=b['text'].encode('utf-8')
                if len(data)>MAX: raise ValueError('file too large')
                if op=='edit' and version(self.read_at(d,name))!=b['version']: raise ValueError('version conflict; read again')
                self.write_at(d,name,data,op=='edit')
                return {'path':b['path'],'version':version(data),'verified':self.read_at(d,name)==data}
            if op=='move':
                data=self.read_at(d,name);dest=components(b['destination'])
                with self.directory(dest[:-1]) as target:
                    noreplace(d,name,target,dest[-1]);return {'path':b['destination'],'verified':self.read_at(target,dest[-1])==data}
            if op=='trash':
                data=self.read_at(d,name)
                with self.directory([]) as base:
                    try: os.mkdir('.trash',0o700,dir_fd=base)
                    except FileExistsError: pass
                receipt=secrets.token_hex(16)
                with self.directory(['.trash']) as a:
                    noreplace(d,name,a,receipt);return {'receipt':receipt,'verified':self.read_at(a,receipt)==data}
