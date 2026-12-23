"""Persist window placement separately from synchronization jobs."""
import json
import ctypes
from ctypes import wintypes

def visible_bounds(x,y,width,height):
    class MonitorInfo(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('monitor',wintypes.RECT),('work',wintypes.RECT),('flags',wintypes.DWORD)]
    user=ctypes.windll.user32
    user.MonitorFromRect.argtypes=[ctypes.POINTER(wintypes.RECT),wintypes.DWORD]
    user.MonitorFromRect.restype=wintypes.HANDLE
    user.GetMonitorInfoW.argtypes=[wintypes.HANDLE,ctypes.POINTER(MonitorInfo)]
    rect=wintypes.RECT(x,y,x+width,y+height)
    monitor=user.MonitorFromRect(ctypes.byref(rect),2)
    info=MonitorInfo();info.size=ctypes.sizeof(info)
    if user.GetMonitorInfoW(monitor,ctypes.byref(info)):
        area=info.work
        width=min(width,area.right-area.left);height=min(height,area.bottom-area.top)
        x=max(area.left,min(x,area.right-width));y=max(area.top,min(y,area.bottom-height))
    return x,y,width,height

class WindowState:
    def __init__(self,root,path):
        self.root,self.path=root,path
        self.normal=None
        try:
            saved=json.loads(path.read_text(encoding='utf-8'))
            x,y,w,h=[int(saved[k]) for k in ('x','y','width','height')]
            if not (100<=w<=20000 and 100<=h<=20000):raise ValueError('Invalid window dimensions')
            x,y,w,h=visible_bounds(x,y,w,h)
            self.normal=dict(x=x,y=y,width=w,height=h)
            root.geometry(f'{w}x{h}+{x}+{y}')
            if saved.get('maximized'):root.state('zoomed')
        except (OSError,ValueError,KeyError,TypeError):pass
        root.bind('<Configure>',self.changed,add='+')
    def changed(self,event):
        if event.widget is self.root and self.root.state()=='normal':
            w,h=self.root.winfo_width(),self.root.winfo_height()
            if w>1 and h>1:
                self.normal=dict(x=self.root.winfo_x(),y=self.root.winfo_y(),width=w,height=h)
    def save(self):
        if self.root.state()=='normal':
            self.changed(type('Event',(),{'widget':self.root})())
        if self.normal:
            data=dict(self.normal,maximized=self.root.state()=='zoomed')
            temporary=self.path.with_suffix('.tmp')
            temporary.write_text(json.dumps(data,indent=2),encoding='utf-8')
            temporary.replace(self.path)
