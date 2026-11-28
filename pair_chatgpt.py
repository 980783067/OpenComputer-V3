"""由本机用户一次性明确授权；不提供 MCP 工具来签发或提升权限。"""
import argparse,json,os,sys,pathlib
from authorization import Store,ROOT,SCOPES
KEY=ROOT/'chatgpt-device.json'
def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description='V3 ChatGPT 连接设备授权')
    sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('pair');a.add_argument('--scopes',nargs='+',required=True,choices=sorted(SCOPES));a.add_argument('--days',type=int,default=90)
    sub.add_parser('revoke')
    a=p.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty():raise SystemExit('必须由本机操作者在交互终端确认')
    if a.cmd=='pair':
        if KEY.exists():raise SystemExit('已有绑定，请先撤销旧授权')
        print('工作区：~/V3-Workspace；授权范围：',', '.join(a.scopes))
        print('desktop_lab 仅限固定测试窗口；不授权系统目录、任意终端或其他应用。有效天数：',a.days)
        if input('同意将这些权限授予已绑定的 ChatGPT V3 连接？输入 YES：')!='YES':raise SystemExit('取消')
        s=Store(ROOT/'authorization.sqlite3');r=s.pair(s.invite('ChatGPT V3 scoped connector',a.scopes,a.days))
        try:
            fd=os.open(KEY,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'w') as f:json.dump(r,f)
        except Exception:
            s.revoke(r['device_id']);raise
        print('配对完成。授权可随时撤销。')
    else:
        if input('撤销该 ChatGPT 连接授权？输入 YES：')!='YES':raise SystemExit('取消')
        fd=os.open(KEY,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd) as f:dev=json.load(f)['device_id']
        Store(ROOT/'authorization.sqlite3').revoke(dev)
        KEY.unlink();print('已撤销')
if __name__=='__main__':main()
