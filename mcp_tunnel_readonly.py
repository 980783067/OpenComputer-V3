#!/usr/bin/env python3
"""V3 私有 MCP 标准输入输出适配器：仅接入本地已认证诊断队列。"""
import json, pathlib, sys, time, uuid, urllib.request
ROOT=pathlib.Path(__file__).resolve().parent
API='http://127.0.0.1:18763/v1/jobs'
ACTIONS=('status','windows','apps')
TOOLS=[
 {'name':'v3_diagnostic','description':'运行指定的本地只读诊断，等待持久队列执行完成，返回实际结果。','inputSchema':{'type':'object','properties':{'action':{'type':'string','enum':list(ACTIONS)}},'required':['action'],'additionalProperties':False},'annotations':{'readOnlyHint':True,'destructiveHint':False,'idempotentHint':True,'openWorldHint':False}},
 {'name':'v3_health_workflow','description':'自动依次检查桌面权限、正在运行的应用和窗口；仅返回检查摘要。','inputSchema':{'type':'object','properties':{},'additionalProperties':False},'annotations':{'readOnlyHint':True,'destructiveHint':False,'idempotentHint':True,'openWorldHint':False}}
]
def request(path='',body=None):
    key=(ROOT/'local-api.key').read_text().strip()
    headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'}
    req=urllib.request.Request(API+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
    with urllib.request.urlopen(req,timeout=5) as r:
        return json.load(r)
def job(action):
    if action not in ACTIONS: raise ValueError('不支持的诊断类型')
    ident=str(uuid.uuid4())
    request(body={'id':ident,'action':action})
    deadline=time.monotonic()+25
    while time.monotonic()<deadline:
        data=request('/'+ident)
        if data['state'] not in ('queued','running'): return data
        time.sleep(.25)
    return {'id':ident,'action':action,'state':'pending','note':'超时，任务可能仍在本地队列执行'}
def workflow():
    out=[]
    for action in ACTIONS:
        r=job(action)
        step={'action':action,'id':r['id'],'state':r['state']}
        if r['state']=='done':
            result=r.get('result') or {}
            data=result.get('data') or {}
            if action=='status' and isinstance(data,dict): step['permissions']=data.get('permissions',{})
            if action in ('apps','windows'):
                items=data if isinstance(data,list) else data.get(action,[])
                step['count']=len(items) if isinstance(items,list) else None
        out.append(step)
        if r['state']!='done': break
    return {'state':'done' if len(out)==len(ACTIONS) and all(x['state']=='done' for x in out) else 'incomplete','steps':out}
def call(params):
    name=params.get('name'); args=params.get('arguments',{})
    if name=='v3_diagnostic': raise ValueError('Use health workflow summary')
    elif name=='v3_health_workflow' and args=={}: data=workflow()
    else: raise ValueError('未授权的工具或参数')
    return {'content':[{'type':'text','text':json.dumps(data,ensure_ascii=False)}],'isError':data.get('state') not in ('done','pending')}
def handle(msg):
    method=msg.get('method')
    p=msg.get('params') or {}
    if method=='initialize':
        requested=p.get('protocolVersion')
        supported=('2024-11-05','2025-03-26','2025-06-18','2025-11-25')
        return {'protocolVersion':requested if requested in supported else '2025-06-18','capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'computer-control-v3','version':'3.0.1'}}
    if method=='ping': return {}
    if method=='tools/list': return {'tools':[t for t in TOOLS if t['name']=='v3_health_workflow']}
    if method=='tools/call':
        try: return call(p)
        except Exception as e: return {'content':[{'type':'text','text':'诊断失败: '+type(e).__name__}],'isError':True}
    raise LookupError(method)
for line in sys.stdin:
    try:
        m=json.loads(line)
        if not isinstance(m,dict) or 'id' not in m: continue
        resp={'jsonrpc':'2.0','id':m['id']}
        try: resp['result']=handle(m)
        except LookupError: resp['error']={'code':-32601,'message':'Method not found'}
        except Exception: resp['error']={'code':-32602,'message':'Invalid params'}
        print(json.dumps(resp,ensure_ascii=False),flush=True)
    except Exception: continue
