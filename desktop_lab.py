#!/usr/bin/env python3
"""专用桌面写入验收窗口。仅处理本次测试的固定文本，不访问其他应用或用户文件。"""
import sys,json,pathlib,os
import gi
gi.require_version('Gtk','3.0')
gi.require_version('Gdk','3.0')
gi.require_version('GdkX11','3.0')
from gi.repository import Gtk,Gdk,GdkX11,GLib
root=pathlib.Path(sys.argv[1]); token=sys.argv[2]
win=Gtk.Window(title='V3 Desktop Lab '+token)
win.set_default_size(480,240); win.set_position(Gtk.WindowPosition.CENTER)
box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=16); box.set_border_width(22);win.add(box)
box.pack_start(Gtk.Label(label='V3 scoped desktop automation test'),False,False,0)
entry=Gtk.Entry();entry.set_placeholder_text('Test text');box.pack_start(entry,False,False,0)
button=Gtk.Button(label='Verify and save test result');box.pack_start(button,False,False,0)
label=Gtk.Label(label='Waiting for input');box.pack_start(label,False,False,0)
def save(*a):
    data={'text':entry.get_text(),'verified':entry.get_text()=='V3 desktop test '+token}
    p=root/'result.json'; tmp=root/'result.tmp'; tmp.write_text(json.dumps(data));tmp.replace(p)
    label.set_text('PASS' if data['verified'] else 'FAIL')
button.connect('clicked',save)
win.connect('destroy',Gtk.main_quit)
win.show_all()
def publish():
    # 只公布本测试窗口的实际控件位置和窗口标识。
    g=win.get_window(); origin=g.get_origin(); ox,oy=origin[-2:]
    def pos(w):
        x,y=w.translate_coordinates(win,0,0);a=w.get_allocation()
        return [int(ox+x+a.width/2),int(oy+y+a.height/2)]
    p=root/'ready.json'; p.write_text(json.dumps({'xid':g.get_xid(),'entry':pos(entry),'button':pos(button),'pid':os.getpid()}))
    return False
GLib.timeout_add(300,publish)
Gtk.main()
