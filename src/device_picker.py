import queue, threading, tkinter as tk
from tkinter import ttk, filedialog
from pathlib import Path
from urllib.parse import unquote
from devices import locations, children, is_mtp
from window_state import pixels, visible_bounds

class FolderPicker:
    def __init__(self, app, key):
        self.app,self.key=app,key
        self.win=tk.Toplevel(app.root);self.win.title('Choose '+key+' folder — drives and phones')
        self.win.transient(app.root)
        def px(value):return pixels(app.root,value)
        x=app.root.winfo_rootx()+(app.root.winfo_width()-px(720))//2
        y=app.root.winfo_rooty()+(app.root.winfo_height()-px(520))//2
        x,y,w,h=visible_bounds(x,y,px(720),px(520))
        self.win.geometry(f'{w}x{h}+{x}+{y}')
        self.win.minsize(px(620),px(350))
        self.current='';self.items=[];self.results=queue.Queue();self.loading=False;self.generation=0
        self.cancel=threading.Event()
        self.win.protocol('WM_DELETE_WINDOW',self.close)
        self.label=tk.StringVar(value='This PC');self.message=tk.StringVar(value='Discovering devices…')
        bar=ttk.Frame(self.win,padding=12);bar.pack(fill='x')
        ttk.Button(bar,text='This PC',command=lambda:self.navigate('')).pack(side='left')
        ttk.Button(bar,text='Up',command=self.up).pack(side='left',padx=5)
        ttk.Button(bar,text='Refresh',command=self.refresh).pack(side='left')
        ttk.Button(bar,text='Local / network folder…',command=self.local).pack(side='right')
        ttk.Label(self.win,textvariable=self.label,wraplength=px(680)).pack(fill='x',padx=15,pady=8)
        area=ttk.Frame(self.win,padding=(12,0));area.pack(fill='both',expand=True)
        self.tree=ttk.Treeview(area,columns=('name','kind'),show='headings',selectmode='browse')
        self.tree.heading('name',text='Device or folder');self.tree.heading('kind',text='Type')
        self.tree.column('name',width=px(470));self.tree.column('kind',width=px(130))
        scroll=ttk.Scrollbar(area,orient='vertical',command=self.tree.yview);scroll.pack(side='right',fill='y')
        self.tree.configure(yscrollcommand=scroll.set);self.tree.pack(fill='both',expand=True)
        self.tree.bind('<Double-1>',self.enter)
        self.tree.bind('<Return>',self.enter)
        foot=ttk.Frame(self.win,padding=12);foot.pack(fill='x')
        self.choose=ttk.Button(foot,text='Use this folder',command=self.select,state='disabled');self.choose.pack(side='right')
        ttk.Label(foot,textvariable=self.message,wraplength=px(490)).pack(side='left')
        self.refresh();self.win.after(100,self.poll);self.win.after(3000,self.auto_refresh)
    def navigate(self,path):
        self.cancel.set();self.loading=False
        self.current=path;self.generation+=1
        self.label.set(unquote(path) if path else 'This PC · connected drives and phones')
        self.choose.configure(state='normal' if self.selectable() else 'disabled');self.tree.delete(*self.tree.get_children());self.items=[]
        self.refresh()
    def refresh(self):
        if self.loading:return
        self.loading=True;generation=self.generation;path=self.current
        self.cancel=threading.Event();cancel=self.cancel
        self.message.set('Reading folders…' if path else 'Checking connected devices…')
        def run():
            try:self.results.put((generation,locations(cancel) if not path else children(path,cancel),None))
            except Exception as e:self.results.put((generation,[],str(e)))
        threading.Thread(target=run,daemon=True).start()
    def auto_refresh(self):
        if not self.win.winfo_exists():return
        # Device discovery is cheap; repeatedly enumerating a large phone folder is not.
        if not self.current:self.refresh()
        self.win.after(3000,self.auto_refresh)
    def poll(self):
        if not self.win.winfo_exists():return
        try:
            while True:
                generation,items,error=self.results.get_nowait()
                if generation!=self.generation:continue
                self.loading=False
                if error:
                    self.choose.configure(state='normal' if self.selectable() else 'disabled')
                    self.message.set(error);continue
                selected=self.tree.selection()
                selected_path=self.items[int(selected[0])]['path'] if selected else None
                self.items=sorted(items,key=lambda x:x['name'].casefold())
                self.tree.delete(*self.tree.get_children())
                for i,item in enumerate(self.items):
                    self.tree.insert('','end',iid=str(i),values=(item['name'],item['kind']))
                    if item['path']==selected_path:self.tree.selection_set(str(i))
                # A phone itself is not a storage folder; enter Internal storage first.
                selectable=self.selectable()
                self.choose.configure(state='normal' if selectable else 'disabled')
                self.message.set('Double-click a subfolder, or use this folder. Files are not shown.' if items and self.current else ('No subfolders. You can use this folder; files are not shown.' if self.current and selectable else 'Double-click a device to open it. Devices refresh automatically.'))
        except queue.Empty:pass
        self.win.after(100,self.poll)
    def enter(self,event=None):
        selected=self.tree.selection()
        if selected:self.navigate(self.items[int(selected[0])]['path'])
    def up(self):
        if is_mtp(self.current):
            tail=self.current.split('://',1)[1].rstrip('/')
            self.navigate('mtp://'+tail.rsplit('/',1)[0]+'/' if '/' in tail else '')
        elif self.current:
            parent=str(Path(self.current).parent);self.navigate('' if parent==self.current else parent)
    def select(self):
        if self.selectable() and not self.app.busy:self.app.vars[self.key].set(self.current);self.close()
    def selectable(self):
        return bool(self.current) and (not is_mtp(self.current) or self.current.split('://',1)[1].strip('/').count('/')>0)
    def close(self):
        self.cancel.set();self.win.destroy()
    def local(self):
        value=filedialog.askdirectory(parent=self.win,mustexist=True)
        if value and not self.app.busy:self.app.vars[self.key].set(value);self.close()
