"""通用软件观察器：基于窗口 ID 读取控件结构，不执行写入，不输出其他窗口内容。"""
import json,subprocess,collections
def invoke(*argv,timeout=20):
    r=subprocess.run(['agent-desktop',*argv],capture_output=True,text=True,timeout=timeout)
    d=json.loads(r.stdout)
    if not d.get('ok'): raise RuntimeError(str(d.get('error',{}).get('code','OBSERVATION_FAILED')))
    return d.get('data',{})
def windows(app):
    d=invoke('list-windows','--app',app)
    return d if isinstance(d,list) else d.get('windows',[])
def observe(app,window_id):
    matches=[w for w in windows(app) if w.get('id')==window_id]
    if len(matches)!=1:raise ValueError('窗口未能唯一识别')
    d=invoke('snapshot','--app',app,'--window-id',window_id,'--timeout-ms','12000')
    roles=collections.Counter(); controls=[]
    def walk(n):
        if not isinstance(n,dict):return
        roles[n.get('role','unknown')]+=1
        if n.get('ref_id') and n.get('role') in ('button','pushbutton','menuitem','menu item','text','entry','check box','tree item','table cell','combo box'):
            controls.append({'role':n.get('role'),'name':str(n.get('name',''))[:80],'ref':n['ref_id']})
        for x in n.get('children',[]):walk(x)
    walk(d.get('tree',{}))
    return {'app':app,'window_id':window_id,'roles':dict(roles),'ref_count':d.get('ref_count'),'controls':controls[:60]}
