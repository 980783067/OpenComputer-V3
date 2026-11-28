"""本机操作者为已有 V3 设备单独授予隔离桌面权限；保留原授权到期时间。"""
import sys,os,json,stat,time
from authorization import Store,ROOT
def main():
    if not sys.stdin.isatty() or not sys.stdout.isatty():raise SystemExit('请在本机交互终端执行')
    print('新增权限：隔离图形会话。支持 Xcalc、Mousepad、Thunar；每次最多5分钟。')
    print('不开放宿主机主桌面、个人文件、外部网络或任意终端命令。')
    print('原设备授权有效期不变，仍可撤销。')
    if input('同意授予隔离桌面操作权限？输入 YES：')!='YES':raise SystemExit('取消')
    fd=os.open(ROOT/'chatgpt-device.json',os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd) as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:raise PermissionError()
        token=json.load(f)['token']
    s=Store(ROOT/'authorization.sqlite3');dev=s.authenticate(token)
    with s.db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT scopes,expires,revoked FROM devices WHERE id=?',(dev,)).fetchone()
        if not row or row['revoked'] or row['expires']<=time.time():raise PermissionError('授权无效')
        scopes=sorted(set(json.loads(row['scopes']))|{'gui_isolated'})
        c.execute('UPDATE devices SET scopes=? WHERE id=?',(json.dumps(scopes),dev))
        s.audit(c,dev,'isolated_gui_grant')
    print('隔离桌面权限已加入；既有有效期不变。')
if __name__=='__main__':main()
