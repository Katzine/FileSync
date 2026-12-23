"""Windows display scaling and saved window placement."""
import json
import ctypes
from ctypes import wintypes


def enable_dpi_awareness():
    """Call in the Python GUI process before Tk creates any windows."""
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return  # Per-monitor v2
    except AttributeError:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except AttributeError:
        ctypes.windll.user32.SetProcessDPIAware()


def window_dpi(root):
    try:
        dpi = ctypes.windll.user32.GetDpiForWindow(wintypes.HWND(root.winfo_id()))
    except AttributeError:
        dpi = 0
    return dpi or round(root.winfo_fpixels('1i'))


def pixels(widget, value):
    """Scale a 96-DPI layout measurement for the current Tk display."""
    return round(value * round(widget.winfo_fpixels('1i')) / 96)


def resize_client(root,width,height):
    """Tk 8.6 uses the primary monitor's border sizes in wm geometry."""
    user=ctypes.windll.user32
    user.GetAncestor.restype=wintypes.HWND
    hwnd=wintypes.HWND(user.GetAncestor(wintypes.HWND(root.winfo_id()),2))
    outer,client=wintypes.RECT(),wintypes.RECT()
    if user.GetWindowRect(hwnd,ctypes.byref(outer)) and user.GetClientRect(hwnd,ctypes.byref(client)):
        width+=outer.right-outer.left-client.right
        height+=outer.bottom-outer.top-client.bottom
        # Keep the window's current location, Z order and focus.
        user.SetWindowPos(hwnd,None,0,0,width,height,0x0002|0x0004|0x0010)


def _monitor(x,y,width,height):
    class MonitorInfo(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('monitor',wintypes.RECT),('work',wintypes.RECT),('flags',wintypes.DWORD)]
    user=ctypes.windll.user32
    user.MonitorFromRect.argtypes=[ctypes.POINTER(wintypes.RECT),wintypes.DWORD]
    user.MonitorFromRect.restype=wintypes.HANDLE
    user.GetMonitorInfoW.argtypes=[wintypes.HANDLE,ctypes.POINTER(MonitorInfo)]
    rect=wintypes.RECT(x,y,x+width,y+height)
    monitor=user.MonitorFromRect(ctypes.byref(rect),2)
    info=MonitorInfo();info.size=ctypes.sizeof(info)
    if not user.GetMonitorInfoW(monitor,ctypes.byref(info)):
        raise ctypes.WinError()
    dx,dy=wintypes.UINT(),wintypes.UINT()
    try:
        ctypes.windll.shcore.GetDpiForMonitor(wintypes.HMONITOR(monitor),0,ctypes.byref(dx),ctypes.byref(dy))
    except AttributeError:
        pass
    return info,dx.value or 96


def _fit(area,x,y,width,height):
    width=min(width,area.right-area.left);height=min(height,area.bottom-area.top)
    x=max(area.left,min(x,area.right-width));y=max(area.top,min(y,area.bottom-height))
    return x,y,width,height


def visible_bounds(x,y,width,height):
    info,_=_monitor(x,y,width,height)
    return _fit(info.work,x,y,width,height)


def restore_bounds(saved):
    x,y,w,h=[int(saved[k]) for k in ('x','y','width','height')]
    old_dpi=int(saved.get('dpi',96))
    if not (100<=w<=20000 and 100<=h<=20000 and 48<=old_dpi<=960):
        raise ValueError('Invalid window dimensions')
    info,dpi=_monitor(x,y,w,h)
    # Old builds stored virtual 96-DPI coordinates relative to each monitor.
    # Native coordinates in newer saves already include the monitor offset.
    if 'dpi' not in saved:
        x=info.monitor.left+round((x-info.monitor.left)*dpi/96)
        y=info.monitor.top+round((y-info.monitor.top)*dpi/96)
    bounds=_fit(info.work,x,y,round(w*dpi/old_dpi),round(h*dpi/old_dpi))
    return bounds,dpi

class WindowState:
    def __init__(self,root,path,on_scale):
        self.root,self.path=root,path
        self.on_scale=on_scale
        self.dpi=system_dpi=round(root.winfo_fpixels('1i'))
        self.normal=None
        try:
            saved=json.loads(path.read_text(encoding='utf-8'))
            (x,y,w,h),self.dpi=restore_bounds(saved)
            self.normal=dict(x=x,y=y,width=w,height=h,dpi=self.dpi)
            root.geometry(f'{w}x{h}+{x}+{y}')
            if saved.get('maximized'):root.state('zoomed')
            elif self.dpi!=system_dpi:
                # Correct Tk's initial frame estimate once the HWND is mapped.
                def mapped(event):
                    if event.widget is root:
                        root.unbind('<Map>',binding)
                        root.after_idle(self.resize,self.dpi,w,h)
                binding=root.bind('<Map>',mapped,add='+')
        except (OSError,ValueError,KeyError,TypeError,OverflowError):
            root.geometry(f'{round(1180*self.dpi/96)}x{round(760*self.dpi/96)}')
        root.bind('<Configure>',self.changed,add='+')
    def changed(self,event):
        if event.widget is not self.root:return
        state=self.root.state()
        if state not in ('normal','zoomed'):return
        w,h=self.root.winfo_width(),self.root.winfo_height()
        if w<=1 or h<=1:return
        dpi=window_dpi(self.root)
        if dpi!=self.dpi:
            ratio=dpi/self.dpi
            self.dpi=dpi
            self.on_scale(dpi)
            if state=='normal':
                # The frame has already changed size by the first Configure.
                if self.normal:
                    w,h=self.normal['width'],self.normal['height']
                w,h=round(w*ratio),round(h*ratio)
                self.root.after_idle(self.resize,dpi,w,h)
        if state=='normal':
            self.normal=dict(x=self.root.winfo_x(),y=self.root.winfo_y(),width=w,height=h,dpi=dpi)
    def resize(self,dpi,w,h):
        if self.dpi==dpi and self.root.state()=='normal':
            resize_client(self.root,w,h)
    def save(self):
        if self.root.state()=='normal':
            self.changed(type('Event',(),{'widget':self.root})())
        if self.normal:
            data=dict(self.normal,maximized=self.root.state()=='zoomed')
            temporary=self.path.with_suffix('.tmp')
            temporary.write_text(json.dumps(data,indent=2),encoding='utf-8')
            temporary.replace(self.path)
