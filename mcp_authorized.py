"""V3 可授权 MCP 适配器。无本机操作者签发的设备授权即拒绝调用。"""
import json,os,pathlib,stat,sys,time,urllib.request,urllib.error,uuid
ROOT=pathlib.Path(__file__).resolve().parent
KEY=ROOT/'chatgpt-device.json'
BASE='http://127.0.0.1:18764/v1'
S={'type':'string','maxLength':512}; T={'type':'string','maxLength':65536}
ACTIONS=['status','windows','apps','desktop_lab']
def spec(n,desc,props,read=False):
    return {'name':n,'description':desc,'inputSchema':{'type':'object','properties':props,'required':list(props),'additionalProperties':False},'annotations':{'readOnlyHint':read,'destructiveHint':n in ('v3_file_edit','v3_file_trash','v3_file_move'),'idempotentHint':read,'openWorldHint':False}}
TOOLS=[
 spec('v3_gui_catalog','查询本设备可操作的内置软件及本地逐项授权的动态应用目录。新增软件不需更新此接口。',{},True),
 spec('v3_gui_launch','按目录返回的应用ID启动已授权的独立离线软件。不能传入命令、任意路径或启动参数。',{'app_id':{'type':'string','maxLength':160}}),
 spec('v3_gui_start','启动无宿主机个人文件及网络访问的独立图形会话。需要单独的 gui_isolated 授权。',{'app':{'type':'string','enum':['xcalc','mousepad','thunar']}}),
 spec('v3_gui_observe','读取已授权隔离会话当前PNG画面和哈希；不访问宿主机主桌面。',{'session':S},True),
 spec('v3_gui_click','点击隔离会话中刚观察到的坐标；必须提供最新画面哈希。',{'session':S,'hash':S,'x':{'type':'integer','minimum':0,'maximum':1023},'y':{'type':'integer','minimum':0,'maximum':767}}),
 spec('v3_gui_key','在隔离会话按一个支持的键；必须提供最新画面哈希。',{'session':S,'hash':S,'key':{'type':'string','maxLength':20}}),
 spec('v3_gui_close','结束本设备创建的隔离图形会话。',{'session':S}),
 spec('v3_software_capabilities','检查真实软件适配器及当前设备的软件授权范围。',{},True),
 spec('v3_software_submit','创建新的工作区文档；自动选择Mousepad或LibreOffice。仅限ASCII文本，必须拥有独立软件授权。',{'id':S,'kind':{'type':'string','enum':['text_document','pdf_document']},'path':S,'text':{'type':'string','maxLength':4000}}),
 spec('v3_software_status','查询软件任务及产物核验状态。',{'id':S},True),
 spec('v3_file_list','列出 V3-Workspace 内的目录。根目录传空字符串。',{'path':S},True),
 spec('v3_file_read','读取授权工作区 UTF-8 文本及版本哈希。',{'path':S},True),
 spec('v3_file_mkdir','在工作区内新建目录，不覆盖。',{'path':S}),
 spec('v3_file_create','新建 UTF-8 文本文件，不覆盖原文件。',{'path':S,'text':T}),
 spec('v3_file_edit','依据最近读取的版本哈希修改文件；版本冲突时拒绝。',{'path':S,'text':T,'version':S}),
 spec('v3_file_move','移动或重命名普通文件，不覆盖目标。',{'path':S,'destination':S}),
 spec('v3_file_trash','把授权工作区文件移入可恢复回收区，返回恢复凭据。',{'path':S}),
 spec('v3_file_restore','用回收凭据恢复文件，不覆盖目标。',{'receipt':S,'destination':S}),
 spec('v3_submit_workflow','提交已授权步骤。desktop_lab 仅操作专用桌面验收窗口。',{'id':S,'steps':{'type':'array','minItems':1,'maxItems':10,'items':{'type':'string','enum':ACTIONS}}}),
 spec('v3_workflow_status','查询已授权设备自己的任务结果，不重复执行。',{'id':S},True)
]
def credential():
    try:
        fd=os.open(KEY,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd) as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077 or st.st_size>4096: raise PermissionError()
            return json.load(f)['token']
    except Exception: raise PermissionError('本地设备尚未配对或授权配置无效')
def request(path,body=None):
    token=credential()
    r=urllib.request.Request(BASE+path,data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    with urllib.request.urlopen(r,timeout=28 if path=="/gui" and body and body.get("op") in ("start","launch") else 10) as f: return json.load(f)
def dispatch(name,args):
    schema=next((t for t in TOOLS if t['name']==name),None)
    if not schema or not isinstance(args,dict) or set(args)!=set(schema['inputSchema']['required']): raise ValueError('参数不匹配')
    if name.startswith('v3_gui_'):return request('/gui',{'op':name[len('v3_gui_'):],**args})
    if name=='v3_software_capabilities':return request('/software/capabilities')
    if name=='v3_software_submit':
        return request('/software',{'id':args['id'],'goal':{k:args[k] for k in ('kind','path','text')}})
    if name=='v3_software_status':
        if str(uuid.UUID(args['id']))!=args['id']:raise ValueError('无效任务编号')
        return request('/software/'+args['id'])
    if name.startswith('v3_file_'): return request('/files',{'op':name[len('v3_file_'):],**args})
    if name=='v3_submit_workflow': return request('/workflows',args)
    if name=='v3_workflow_status':
        if str(uuid.UUID(args['id']))!=args['id']: raise ValueError('无效任务编号')
        return request('/workflows/'+args['id'])
def handle(m):
    meth=m.get('method');p=m.get('params') or {}
    if meth=='initialize':
        v=p.get('protocolVersion')
        return {'protocolVersion':v if v in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25') else '2025-06-18','capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'computer-control-v3-authorized','version':'3.2.0'}}
    if meth=='ping':return {}
    if meth=='tools/list':return {'tools':TOOLS}
    if meth=='tools/call':
        try: r=dispatch(p.get('name'),p.get('arguments',{}));err=False
        except PermissionError as e:r={'error':str(e)};err=True
        except urllib.error.HTTPError as e:r={'error':'网关拒绝或任务冲突','status':e.code};err=True
        except Exception as e:r={'error':type(e).__name__};err=True
        contents=[]
        if isinstance(r,dict) and isinstance(r.get('frame'),dict):
            frame=r['frame'];png=frame.pop('png',None)
            if png:contents.append({'type':'image','data':png,'mimeType':'image/png'})
        contents.insert(0,{'type':'text','text':json.dumps(r,ensure_ascii=False)})
        return {'content':contents,'isError':err}
    raise LookupError()
def main():
    for line in sys.stdin:
        try:
            m=json.loads(line)
            if 'id' not in m:continue
            out={'jsonrpc':'2.0','id':m['id']}
            try:out['result']=handle(m)
            except LookupError:out['error']={'code':-32601,'message':'Method not found'}
            print(json.dumps(out,ensure_ascii=False),flush=True)
        except Exception:continue
if __name__=='__main__':main()
