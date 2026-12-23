import json, os, queue, threading, time, tkinter as tk
from dataclasses import dataclass, replace
from urllib.parse import unquote, urlsplit
from tkinter import ttk, filedialog, messagebox, font
from pathlib import Path
from engine import compare, execute, validate_backup_location
from exclusions import make_rule, remaining_rows, rule_key, split_rules
from window_state import WindowState, enable_dpi_awareness, pixels

HOME = Path(__file__).resolve().parent.parent
VERSION = (HOME / 'VERSION').read_text(encoding='ascii').strip()
DATA = Path(os.environ.get('LOCALAPPDATA', HOME)) / 'FileSync'
DATA.mkdir(parents=True, exist_ok=True)


def device_key(path):
    path = str(path)
    if path.startswith('mtp://'):
        return ('phone', unquote(urlsplit(path).netloc).casefold())
    return ('drive', os.path.splitdrive(path)[0].casefold())


@dataclass
class Review:
    new: int = 0
    replaced: int = 0
    deleted: int = 0
    skipped: int = 0
    hidden: int = 0
    hidden_deletes: int = 0

    @property
    def total(self):
        return self.new + self.replaced + self.deleted

    def count(self, row, visible, change=1):
        if row.action in ('Skip', 'Conflict'):
            self.skipped += change
            return
        if row.action.startswith('Remove'):
            if row.action == 'Remove both':
                change *= 2
            self.deleted += change
            if not visible:
                self.hidden_deletes += change
        elif (row.left if row.action == 'Copy ←' else row.right) is None:
            self.new += change
        else:
            self.replaced += change
        if not visible:
            self.hidden += change

    def summary(self):
        hidden = f'  ·  {self.hidden:,} hidden' if self.hidden else ''
        return (f'{self.total:,} operations{hidden}  ·  {self.skipped:,} skipped\n'
                f'{self.new:,} new  ·  {self.replaced:,} replacements  ·  {self.deleted:,} deletions')

    def confirmation(self):
        text = (f'Apply {self.total:,} operations?\n\n'
                f'Create {self.new:,}  ·  Replace {self.replaced:,}  ·  Delete {self.deleted:,}')
        if self.hidden:
            text += (f'\n\nCurrent filters hide {self.hidden:,} of these operations, '
                     f'including {self.hidden_deletes:,} deletions. They will also run.')
        if self.deleted:
            text += '\n\nNonempty folders will be kept.'
        return text


class App:
    def __init__(self, root, monitor=True):
        self.root = root
        root.title(f'FileSync v{VERSION} — Compare · Review · Synchronize')
        icon = HOME / 'assets' / 'FileSync.ico'
        if os.name == 'nt' and icon.is_file():
            root.iconbitmap(default=str(icon))
        root.configure(bg='#101923')
        self.completed_rows=set()
        self.retained_rows=set()
        self.pending_rows={}
        self.visible_rows=set()
        self.review=Review()
        self.rendered_plan=None
        self.plan = None
        self.busy = False
        self.close_requested = False
        self.cancel = threading.Event()
        self.events = queue.Queue()
        self.vars = {k: tk.StringVar(value=v) for k,v in dict(left='',right='',method='Size',exclude='*.tmp; .git; .filesync-*',backup=str(DATA/'Versions')).items()}
        self.search = tk.StringVar()
        self.size_unit = tk.StringVar(value='B')
        self.keep_backups = tk.BooleanVar(value=True)
        self.careful_sync = tk.BooleanVar(value=False)
        self.only_diff = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value='Choose two folders, then compare to preview every operation.')
        self.summary = tk.StringVar(value='Ready to compare')
        self.inputs = []
        self.device_status = tk.StringVar(value='Checking connected drives and phones…')
        self.device_scan_running = False
        self.device_items = None
        self.device_timer = None
        self.restore_settings()
        self.make_style()
        self.window_state=WindowState(root,DATA/'window-state.json',self.set_scale)
        self.set_scale(self.window_state.dpi)
        self.build()
        for key in ('left','right','method','exclude'):
            self.vars[key].trace_add('write', self.invalidate)
        self.keep_backups.trace_add('write',self.update_backup_fields)
        self.search.trace_add('write', lambda *args: self.render())
        self.size_unit.trace_add('write', lambda *args: self.render())
        self.update_backup_fields()
        self.update_columns()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(80, self.poll)
        if monitor:self.device_timer=root.after(100, self.refresh_devices)
    def make_style(self):
        s = ttk.Style()
        s.theme_use('clam')
        for scrollbar in ('Vertical.TScrollbar','Horizontal.TScrollbar'):
            s.configure(scrollbar,background='#36566e',troughcolor='#101923',
                        bordercolor='#101923',lightcolor='#36566e',darkcolor='#36566e',
                        arrowcolor='#dfe8f0',gripcount=0)
            s.map(scrollbar,
                  background=[('disabled','#223342'),('pressed','#5383a3'),('active','#456d89')],
                  lightcolor=[('disabled','#223342'),('pressed','#5383a3'),('active','#456d89')],
                  darkcolor=[('disabled','#223342'),('pressed','#5383a3'),('active','#456d89')],
                  arrowcolor=[('disabled','#6d7d8b'),('!disabled','#dfe8f0')])
        s.configure('.', background='#182532', foreground='#e0e9f2')
        s.configure('TFrame', background='#101923')
        s.configure('Card.TFrame', background='#182532')
        s.configure('TLabel', background='#101923', foreground='#e0e9f2')
        s.configure('Title.TLabel', foreground='#ffffff')
        s.configure('Sub.TLabel', foreground='#a6bdcf')
        s.configure('TButton', background='#263c50', borderwidth=0)
        s.map('TButton', background=[('active','#36566e')], foreground=[('disabled','#6d7d8b')])
        s.configure('Accent.TButton', background='#237cbe', foreground='white')
        s.map('Accent.TButton', background=[('active','#339bdf')])
        s.configure('TEntry', fieldbackground='#223342', foreground='#edf4fa')
        s.map('TEntry',fieldbackground=[('disabled','#192634')],foreground=[('disabled','#8ca2b5')])
        s.configure('TCombobox', fieldbackground='#223342', foreground='#edf4fa')
        s.map('TCombobox', fieldbackground=[('readonly','#223342')], foreground=[('readonly','#edf4fa')])
        s.configure('Treeview', background='#14212d', fieldbackground='#14212d', foreground='#dfe8f0', borderwidth=0)
        s.configure('Treeview.Heading', background='#243747', foreground='#c1d5e5')
        s.map('Treeview.Heading',background=[('active','#304e65')])
        s.configure('Horizontal.TProgressbar',background='#53b9ec',troughcolor='#223342',
                    bordercolor='#223342',lightcolor='#53b9ec',darkcolor='#53b9ec')
        s.map('Treeview', background=[('selected','#245777')])
        s.configure('TCheckbutton',background='#101923',foreground='#f1f5f9',
                    indicatorbackground='#223342',indicatorforeground='#ffffff',
                    upperbordercolor='#8ba4b8',lowerbordercolor='#8ba4b8',
                    focuscolor='#73c7ff',focusthickness=1,embossed=False)
        s.map('TCheckbutton',
              background=[('disabled','#101923'),('pressed','#29445a'),('active','#223342'),('focus','#1b2d3d'),('!disabled','#101923')],
              foreground=[('disabled','#a5b4c4'),('!disabled','#ffffff')],
              indicatorbackground=[('disabled','selected','#3b5266'),('disabled','#223342'),
                                   ('pressed','selected','#185f96'),('selected','#237cbe'),
                                   ('alternate','#237cbe'),('pressed','#36566e'),('active','#36566e'),('!disabled','#223342')],
              indicatorforeground=[('disabled','#d4dfe8'),('!disabled','#ffffff')],
              upperbordercolor=[('disabled','#617587'),('focus','#73c7ff'),('active','#73c7ff'),('!disabled','#8ba4b8')],
              lowerbordercolor=[('disabled','#617587'),('focus','#73c7ff'),('active','#73c7ff'),('!disabled','#8ba4b8')],
              focuscolor=[('disabled','#617587'),('!disabled','#73c7ff')])
    def set_scale(self,dpi):
        # Tk 8.6 caches fonts across monitor changes. Reconfigure named fonts
        # and use pixel sizes on the themed widgets to force a native redraw.
        root=self.root
        root.tk.call('tk','scaling',dpi/72)
        def px(n):return round(n*dpi/96)
        def points(n):return -round(n*dpi/72)
        root.minsize(px(900),px(600))
        for name in ('TkDefaultFont','TkTextFont','TkHeadingFont','TkMenuFont'):
            font.nametofont(name,root=root).configure(size=points(9))
        s=ttk.Style(root)
        s.configure('.',font=('Segoe UI',points(10)))
        s.configure('Title.TLabel',font=('Segoe UI Semibold',points(16)))
        s.configure('TButton',padding=(px(12),px(6)))
        s.configure('Swap.TButton',font=('Segoe UI Symbol',points(24)),padding=(px(12),0))
        s.configure('TEntry',padding=px(5))
        s.configure('TCombobox',padding=px(5),arrowsize=px(14))
        s.configure('TCheckbutton',padding=(px(4),px(3)),indicatorsize=px(13))
        for scrollbar in ('Vertical.TScrollbar','Horizontal.TScrollbar'):
            s.configure(scrollbar,arrowsize=px(16))
        s.configure('Treeview',rowheight=px(29))
        s.configure('Treeview.Heading',padding=px(6))
        if hasattr(self,'tree'):
            self.update_columns()
            self.sync_report.set_scale(dpi)
    def button(self, parent, text, cmd, accent=False):
        w=ttk.Button(parent,text=text,command=cmd,style='Accent.TButton' if accent else 'TButton')
        self.inputs.append((w,'normal'))
        return w
    def entry(self, parent, key):
        w=ttk.Entry(parent,textvariable=self.vars[key])
        self.inputs.append((w,'normal'))
        return w
    def build(self):
        top=ttk.Frame(self.root,padding=(25,10,25,5)); top.pack(fill='x')
        ttk.Label(top,text='FileSync',style='Title.TLabel').pack(side='left')
        ttk.Button(top,text='Refresh devices',command=self.refresh_devices).pack(side='right')
        ttk.Label(top,textvariable=self.device_status,style='Sub.TLabel',width=1,anchor='e').pack(side='right',fill='x',expand=True,padx=16)
        paths=ttk.Frame(self.root,padding=(25,4)); paths.pack(fill='x')
        paths.columnconfigure((0,2),weight=1,uniform='folder')
        for col,key,title in ((0,'left','Left folder'),(2,'right','Right folder')):
            pane=ttk.Frame(paths); pane.grid(row=0,column=col,sticky='ew')
            ttk.Label(pane,text=title,style='Sub.TLabel').pack(anchor='w',pady=(0,3))
            line=ttk.Frame(pane); line.pack(fill='x')
            self.entry(line,key).pack(side='left',fill='x',expand=True)
            self.button(line,'Browse',lambda k=key:self.browse(k)).pack(side='left',padx=(6,0))
        swap=self.button(paths,'⇄',self.swap)
        swap.configure(style='Swap.TButton',width=3)
        swap.grid(row=0,column=1,padx=12,pady=(20,0))
        opts=ttk.Frame(self.root,padding=(25,5)); opts.pack(fill='x')
        ttk.Label(opts,text='Compare by',style='Sub.TLabel').pack(side='left',padx=(0,8))
        method=ttk.Combobox(opts,textvariable=self.vars['method'],values=('Time','Size','Content'),state='readonly',width=10)
        method.pack(side='left');self.inputs.append((method,'readonly'))
        ttk.Label(opts,text='Exclude',style='Sub.TLabel').pack(side='left',padx=(18,8))
        careful=ttk.Checkbutton(opts,text='Verify file contents (slower)',variable=self.careful_sync)
        careful.pack(side='right',padx=(12,0));self.inputs.append((careful,'normal'))
        self.manage_button=self.button(opts,'Manage exclusions…',self.manage_exclusions)
        self.manage_button.pack(side='right',padx=(6,0))
        self.exclude_entry=self.entry(opts,'exclude')
        self.exclude_entry.configure(width=8)
        self.exclude_entry.pack(side='left',fill='x',expand=True)
        vers=ttk.Frame(self.root,padding=(25,2,25,5));vers.pack(fill='x')
        keep=ttk.Checkbutton(vers,text='Keep backups',variable=self.keep_backups)
        keep.pack(side='left',padx=(0,12));self.inputs.append((keep,'normal'))
        self.backup_path=self.entry(vers,'backup')
        self.backup_path.pack(side='left',fill='x',expand=True)
        self.backup_browse=self.button(vers,'Browse',lambda:self.browse('backup'))
        self.backup_browse.pack(side='left',padx=(6,0))
        bar=ttk.Frame(self.root,padding=(25,4,25,6));bar.pack(fill='x')
        self.button(bar,'Compare',self.start_compare,True).pack(side='left')
        self.sync=self.button(bar,'Synchronize',self.start_sync,True);self.sync.pack(side='left',padx=8);self.sync.configure(state='disabled')
        self.stop=ttk.Button(bar,text='Cancel',command=self.cancel.set,state='disabled');self.stop.pack(side='left')
        ttk.Label(bar,textvariable=self.summary,style='Sub.TLabel',justify='right').pack(side='right')
        filterbar=ttk.Frame(self.root,padding=(25,0,25,6));filterbar.pack(fill='x')
        ttk.Checkbutton(filterbar,text='Differences only',variable=self.only_diff,command=self.render).pack(side='left')
        ttk.Label(filterbar,text='Find',style='Sub.TLabel').pack(side='left',padx=(24,8))
        self.find=ttk.Entry(filterbar,textvariable=self.search,width=26)
        self.find.pack(side='left',padx=(0,6))
        self.find.bind('<Escape>',lambda _:self.search.set(''))
        self.root.bind('<Control-f>',self.focus_search)
        ttk.Button(filterbar,text='Clear',width=6,command=lambda:self.search.set('')).pack(side='left')
        ttk.Label(filterbar,text='Double-click a planned action to change it',style='Sub.TLabel').pack(side='right')
        bulk=ttk.Frame(self.root,padding=(25,0,25,8));bulk.pack(fill='x')
        self.bulk_buttons={}
        for action,label in [('Copy ←','Merge left all  ←'),('Copy →','Merge right all  →'),('Skip','Skip all'),('Delete listed','Delete all')]:
            button=self.button(bulk,label,lambda a=action:self.set_all_actions(a))
            button.pack(side='left',padx=(0,6));button.configure(state='disabled')
            self.bulk_buttons[action]=button
        self.unit_control=ttk.Combobox(bulk,textvariable=self.size_unit,values=('B','KB','MB','GB'),state='readonly',width=5)
        self.unit_control.pack(side='right')
        ttk.Label(bulk,text='Size unit',style='Sub.TLabel').pack(side='right',padx=(8,6))
        from sync_progress import SyncProgress
        self.sync_report=SyncProgress(self.root,self.cancel.set)
        foot=ttk.Frame(self.root,padding=(25,6,25,8));foot.pack(side='bottom',fill='x')
        self.progress=ttk.Progressbar(foot,mode='indeterminate',length=100)
        ttk.Label(foot,textvariable=self.status,width=1,anchor='w').pack(side='left',fill='x',expand=True)
        area=ttk.Frame(self.root,padding=(25,0));area.pack(fill='both',expand=True)
        self.results_area=area
        cols=('path','left','status','action','right')
        self.tree=ttk.Treeview(area,columns=cols,show='headings',selectmode='extended')
        for col,title in [('path','Relative path'),('status','Comparison'),('action','Planned action')]:
            self.tree.heading(col,text=title)
        for col in cols:
            self.tree.column(col,stretch=col=='path',anchor='w' if col=='path' else 'center')
        scroll=ttk.Scrollbar(area,orient='vertical',command=self.tree.yview)
        xscroll=ttk.Scrollbar(area,orient='horizontal',command=self.tree.xview)
        def horizontal(first,last):
            xscroll.set(first,last)
            if float(first)>0 or float(last)<1:xscroll.grid()
            else:xscroll.grid_remove()
        self.tree.configure(yscrollcommand=scroll.set,xscrollcommand=horizontal)
        area.rowconfigure(0,weight=1);area.columnconfigure(0,weight=1)
        scroll.grid(row=0,column=1,sticky='ns')
        xscroll.grid(row=1,column=0,sticky='ew');xscroll.grid_remove()
        self.tree.grid(row=0,column=0,sticky='nsew')
        for tag,color in [('copy','#85d4ff'),('remove','#ffb085'),('conflict','#f1ca75'),('equal','#a0b3c4')]:
            self.tree.tag_configure(tag,foreground=color)
        self.tree.bind('<Double-1>',self.toggle)
        self.tree.bind('<Button-3>',self.action_menu)
    def focus_search(self,event=None):
        self.find.focus_set()
        self.find.selection_range(0,'end')
        return 'break'
    def update_backup_fields(self,*_):
        state='normal' if self.keep_backups.get() and not self.busy else 'disabled'
        self.backup_path.configure(state=state)
        self.backup_browse.configure(state=state)
    def update_columns(self):
        self.show_times=self.vars['method'].get()=='Time'
        self.unit_control.configure(state='disabled' if self.show_times else 'readonly')
        self.tree.column('path',minwidth=pixels(self.root,160))
        for col,width in [('status',130),('action',140)]:
            self.tree.column(col,width=pixels(self.root,width),minwidth=pixels(self.root,width))
        for side in ('left','right'):
            title=side.title()+(' modified' if self.show_times else ' size')
            self.tree.heading(side,text=title)
            self.tree.column(side,width=pixels(self.root,155 if self.show_times else 119),minwidth=pixels(self.root,110))
    def invalidate(self,*_):
        if not self.busy:
            self.update_columns()
            self.clear_plan('Settings changed · compare again')
    def clear_plan(self,summary):
        self.plan=self.rendered_plan=None
        self.review=Review()
        self.completed_rows.clear();self.retained_rows.clear()
        self.pending_rows.clear();self.visible_rows.clear()
        self.tree.delete(*self.tree.get_children())
        self.sync.configure(state='disabled')
        self.summary.set(summary)
        self.update_action_buttons()
    def browse(self,key):
        if key in ('left','right'):
            from device_picker import FolderPicker
            FolderPicker(self,key)
            return
        p=filedialog.askdirectory(title='Choose '+key+' folder',initialdir=self.vars[key].get() or None)
        if p:self.vars[key].set(p)
    def refresh_devices(self):
        if self.device_scan_running:return
        if self.device_timer:
            self.root.after_cancel(self.device_timer);self.device_timer=None
        if self.busy:
            self.device_timer=self.root.after(3000,self.refresh_devices)
            return
        self.device_scan_running=True
        def run():
            try:
                from devices import locations
                self.events.put(('devices',locations()))
            except Exception as e:self.events.put(('device_error',str(e)))
        threading.Thread(target=run,daemon=True).start()
    def swap(self):
        a,b=self.vars['left'].get(),self.vars['right'].get()
        self.vars['left'].set(b);self.vars['right'].set(a)
    def settings(self):return dict({k:v.get() for k,v in self.vars.items()},size_unit=self.size_unit.get(),keep_backups=self.keep_backups.get(),careful_sync=self.careful_sync.get())
    def restore_settings(self):
        try:
            data=json.loads((DATA/'last-job.json').read_text(encoding='utf-8'))
            for k in self.vars:
                if isinstance(data.get(k),str):self.vars[k].set(data[k])
            if self.vars['method'].get() not in ('Time','Size','Content'):self.vars['method'].set('Size')
            if data.get('size_unit') in ('B','KB','MB','GB'):self.size_unit.set(data['size_unit'])
            self.keep_backups.set(data.get('keep_backups',True) is not False)
            self.careful_sync.set(data.get('careful_sync',data.get('sync_mode')=='Verified' or data.get('verify_contents',False) is True) is True)
        except (OSError, ValueError, TypeError, AttributeError):
            pass  # Missing or invalid settings leave the defaults in place.
    def work(self,fn,kind):
        self.busy=True;self.cancel.clear()
        for w,_ in self.inputs:w.configure(state='disabled')
        self.stop.configure(state='normal')
        if kind=='plan':
            self.progress.pack(side='right')
            self.progress.start(18)
        def run():
            try:self.events.put((kind,fn()))
            except Exception as e:self.events.put(('error',str(e)))
        threading.Thread(target=run,daemon=True).start()
    def start_compare(self):
        if self.busy:return
        s=self.settings()
        self.sync_report.frame.pack_forget()
        self.clear_plan('Comparing folders…')
        self.status.set('Reading folder metadata…')
        self.work(lambda:compare(s['left'],s['right'],'Two-way merge',s['method'],s['exclude'],self.cancel,lambda text:self.events.put(('progress',text))),'plan')
    def start_sync(self):
        if self.busy or not self.plan or not self.review.total:return
        plan=self.plan
        keep=self.keep_backups.get()
        if keep:
            try:validate_backup_location(plan.left,plan.right,self.vars['backup'].get())
            except (OSError,ValueError) as error:
                self.status.set(str(error)+' Your planned actions are unchanged.')
                self.backup_path.focus_set()
                self.backup_path.selection_range(0,'end')
                return
        backup_note=('Replaced and removed files are backed up to:\n'+self.vars['backup'].get()) if keep else 'Backups are OFF. Deleted and overwritten files cannot be restored by FileSync.'
        if (not keep and not self.careful_sync.get() and self.review.replaced and
                str(plan.left).startswith('mtp://') != str(plan.right).startswith('mtp://')):
            to_phone='Copy ←' if str(plan.left).startswith('mtp://') else 'Copy →'
            if any(r.action==to_phone and r.left and r.right and not r.left.directory and not r.right.directory for r in plan.rows):
                backup_note+='\n\nSupported phones overwrite files in place. Cancel waits for the current write. A disconnect can leave a partial file. Use Content comparison after an interruption.'
        if not messagebox.askyesno('Review synchronization',self.review.confirmation()+'\n\n'+backup_note,
                                   parent=self.root,default='no' if self.review.deleted or self.review.replaced else 'yes'):return
        # A device change can invalidate this plan while the modal dialog is open.
        if self.plan is not plan or self.busy:return
        self.sync_report.frame.pack(side='bottom',fill='x',before=self.results_area)
        self.completed_rows.clear();self.retained_rows.clear()
        self.pending_rows={r.path:[i,2 if r.action=='Remove both' else 1] for i,r in enumerate(plan.rows) if r.action not in ('Skip','Conflict')}
        self.sync_report.begin(self.review.total)
        self.status.set('You can cancel at any time. Completed changes will stay in place.')
        backup=self.vars['backup'].get();verify=self.careful_sync.get();unchecked=not verify
        self.work(lambda:execute(plan,backup,self.cancel,lambda s:self.events.put(('progress',s)),keep_backups=keep,verify_contents=verify,unchecked=unchecked),'done')
    def devices_changed(self,items):
        self.device_status.set('Connected: '+', '.join(item['name'] for item in items))
        previous,self.device_items=self.device_items,items
        if self.busy or not self.plan or previous is None or items==previous:return
        before={device_key(item['path']) for item in previous}
        after={device_key(item['path']) for item in items}
        used={device_key(self.plan.left),device_key(self.plan.right)}
        if (before ^ after) & used:
            self.clear_plan('Selected device changed · compare again')
            self.status.set('Reconnect the selected device if needed, then compare again.')
    def poll(self):
        # Yield to Tk between bursts so large jobs cannot starve Cancel or Close.
        deadline=time.monotonic()+0.008
        latest=None
        try:
            for _ in range(100):
                kind,value=self.events.get_nowait()
                if kind=='progress':
                    latest=value
                    if self.sync_report.running:
                        self.sync_report.message(value)
                        self.mark_completed(value)
                    if time.monotonic()>=deadline:break
                    continue
                if kind=='reveal':
                    opened,errors=value
                    if not self.busy:self.status.set(('Opened: '+', '.join(opened)+'. ' if opened else '')+' '.join(errors))
                    continue
                if kind in ('devices','device_error'):
                    self.device_scan_running=False
                    if kind=='devices':self.devices_changed(value)
                    else:self.device_status.set('Device check failed: '+value)
                    self.device_timer=self.root.after(3000,self.refresh_devices)
                    continue
                latest=None
                if self.sync_report.running:
                    self.sync_report.finish(kind=='done', ('Session log: '+value[1]) if kind=='done' else str(value))
                self.busy=False
                if self.close_requested:
                    self.close()
                    return
                for w,state in self.inputs:w.configure(state=state)
                self.update_backup_fields()
                self.stop.configure(state='disabled');self.progress.stop();self.progress.pack_forget()
                if kind=='plan':
                    self.plan=value
                    self.render()
                    self.status.set('Right-click a row for more actions or press Ctrl+F to find a file.')
                else:
                    if kind=='error':
                        self.clear_plan('Stopped · compare again')
                        self.status.set('Stopped · '+' '.join(value.splitlines()))
                        messagebox.showerror('FileSync stopped',value+'\n\nCompare again before continuing. Completed changes, if any, remain applied.')
                    else:
                        self.clear_plan('Synchronization complete')
                        self.status.set(f'{self.sync_report.completed:,} operations processed. Session log: {value[1]}')
        except queue.Empty:pass
        if latest is not None and not self.close_requested and not self.sync_report.running:self.status.set(latest)
        if self.sync_report.running:self.sync_report.tick()
        self.root.after(80 if self.events.empty() else 1,self.poll)
    def mark_completed(self,message):
        kept='Kept nonempty directory: '
        prefixes=('Copy ←  ','Copy →  ','Remove left  ','Remove right  ',kept)
        prefix=next((p for p in prefixes if message.startswith(p)),None)
        if prefix is None:return
        path=message[len(prefix):]
        pending=self.pending_rows.get(path)
        if pending is None:return
        index=pending[0]
        if prefix==kept:self.retained_rows.add(index)
        pending[1]-=1
        if pending[1]>0:return
        self.completed_rows.add(index)
        self.refresh_row(index)
        del self.pending_rows[path]
    def row_display(self,i):
        row=self.plan.rows[i]
        def size(entry):
            if entry is None:return '—'
            if entry.directory:return 'Folder'
            if self.show_times:
                if not entry.mtime:return 'Unknown'
                try:return time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(entry.mtime//1_000_000_000))
                except (ValueError,OverflowError,OSError):return 'Unknown'
            return f'{entry.size//self.divisor:,} {self.unit}'
        status,action=row.status,row.action
        if i in self.completed_rows:
            status=action='Folder kept' if i in self.retained_rows else 'Completed'
            tag='equal'
        elif action.startswith('Copy'):
            tag='copy'
            if self.plan.mode=='Two-way merge':
                action='Merge left ←' if action=='Copy ←' else 'Merge right →'
        elif action.startswith('Remove'):
            tag='remove';action=action.replace('Remove','Delete')
        else:
            tag='conflict' if row.status in ('Type conflict','Parent conflict','Different') else 'equal'
        return dict(values=(row.path,size(row.left),status,action,size(row.right)),tags=(tag,))
    def refresh_row(self,i):
        if i in self.visible_rows:
            self.tree.item(str(i),**self.row_display(i))
    def change_action(self,i,action):
        row=self.plan.rows[i]
        if row.action==action:return
        visible=i in self.visible_rows
        self.review.count(row,visible,-1)
        row.action=action
        self.review.count(row,visible)
        self.refresh_row(i)
    def update_summary(self):
        self.summary.set(self.review.summary())
        self.sync.configure(state='normal' if self.review.total and not self.busy else 'disabled')
    def render(self):
        if not self.plan:return
        same=self.plan is self.rendered_plan
        unit=self.size_unit.get()
        resize=same and unit!=self.unit
        if not same:
            self.completed_rows.clear();self.retained_rows.clear();self.pending_rows.clear()
            self.tree.delete(*self.tree.get_children())
            self.visible_rows.clear()
        self.rendered_plan=self.plan
        self.unit=unit
        self.divisor={'B':1,'KB':1000,'MB':1000000,'GB':1000000000}[self.unit]
        only_diff=self.only_diff.get()
        search=self.search.get().casefold()
        self.review=Review()
        visible=[]
        for i,row in enumerate(self.plan.rows):
            show=not (only_diff and row.status=='Equal') and search in row.path.casefold()
            self.review.count(row,show)
            if show:visible.append(i)
        # Keep matching items in Tk while the search changes. Reordering once is
        # cheaper than inserting at individual indices and preserves selection.
        current=set(visible)
        removed=self.visible_rows-current
        if removed:self.tree.delete(*map(str,removed))
        for i in visible:
            if i not in self.visible_rows:
                self.tree.insert('','end',iid=str(i),**self.row_display(i))
            elif resize:
                self.refresh_row(i)
        if self.visible_rows and current-self.visible_rows:
            self.tree.set_children('',*map(str,visible))
        if current!=self.visible_rows:self.tree.yview_moveto(0)
        self.visible_rows=current
        self.update_summary()
        self.update_action_buttons()
    def can_set_action(self,action):
        if self.busy or not self.plan or not self.tree.selection():return False
        if action=='Skip':return True
        if action in ('Remove left','Remove right','Remove both'):
            for ident in self.tree.selection():
                row=self.plan.rows[int(ident)]
                if action=='Remove both':
                    if row.left is None or row.right is None:return False
                elif (row.left if action=='Remove left' else row.right) is None:return False
            return True
        if self.plan.mode!='Two-way merge':return False
        for ident in self.tree.selection():
            row=self.plan.rows[int(ident)]
            if not self.row_can_merge(row,action):return False
        return True
    @staticmethod
    def row_can_merge(row,action):
        source=row.right if action=='Copy ←' else row.left
        return source is not None and not source.directory and row.status not in ('Equal','Type conflict','Parent conflict')
    def set_all_actions(self,action):
        if action not in ('Copy ←','Copy →','Skip','Delete listed') or self.busy or not self.plan:return
        if action=='Delete listed':
            for i in self.visible_rows:
                row=self.plan.rows[i]
                self.change_action(i,'Remove both' if row.left is not None and row.right is not None else ('Remove left' if row.left is not None else 'Remove right'))
            self.update_summary()
            self.status.set(f'{len(self.visible_rows)} listed rows queued for deletion on all existing sides. Hidden rows unchanged. Nonempty folders are retained. Synchronize to confirm.')
            return
        if action!='Skip' and self.plan.mode!='Two-way merge':return
        if action=='Skip':
            for i in range(len(self.plan.rows)):self.change_action(i,'Skip')
            self.update_summary();self.status.set('All comparison rows set to Skip, including hidden rows.')
            return
        count=0
        for i,row in enumerate(self.plan.rows):
            eligible=self.row_can_merge(row,action)
            self.change_action(i,action if eligible else 'Skip')
            count+=eligible
        self.update_summary()
        direction='right → left' if action=='Copy ←' else 'left → right'
        self.status.set(f'{count} files set to merge {direction}. {len(self.plan.rows)-count} ineligible items skipped. Review, then Synchronize to apply.')
    def update_action_buttons(self):
        for action,button in self.bulk_buttons.items():
            enabled=not self.busy and self.plan and bool(self.plan.rows) and (action=='Skip' or (action=='Delete listed' and bool(self.visible_rows)) or (action!='Delete listed' and self.plan.mode=='Two-way merge' and any(self.row_can_merge(row,action) for row in self.plan.rows)))
            button.configure(state='normal' if enabled else 'disabled')
    def set_selected_action(self,action):
        if action not in ('Copy ←','Copy →','Skip','Remove left','Remove right','Remove both') or not self.can_set_action(action):return
        selected=[int(i) for i in self.tree.selection()]
        for i in selected:
            row=self.plan.rows[i];self.change_action(i,action)
            if action=='Skip' and ((row.left and row.left.directory) or (row.right and row.right.directory)):
                prefix=row.path.rstrip('/').casefold()+'/'
                for j,child in enumerate(self.plan.rows):
                    if child.path.casefold().startswith(prefix):self.change_action(j,'Skip')
        self.update_summary()
        text={'Copy ←':'Merge left: copy the right file onto the left.',
              'Copy →':'Merge right: copy the left file onto the right.',
              'Remove left':'Selected left-side items will be deleted when you synchronize. Nonempty folders are retained.',
              'Remove right':'Selected right-side items will be deleted when you synchronize. Nonempty folders are retained.',
              'Remove both':'Selected items will be deleted on both sides. Nonempty folders are retained.',
              'Skip':'Selected items will not be synchronized.'}
        self.status.set(text[action])
    def manage_exclusions(self):
        if self.busy:return
        from exclusion_editor import ExclusionEditor
        try:
            rules=split_rules(self.vars['exclude'].get())
        except ValueError as error:
            self.status.set(str(error))
            self.exclude_entry.focus_set()
            return
        return ExclusionEditor(self,rules)
    def apply_exclusions(self,rules):
        if self.busy:return
        old=split_rules(self.vars['exclude'].get())
        if rules==old:return
        previous={rule_key(rule) for rule in old}
        current={rule_key(rule) for rule in rules}
        additions=[rule for rule in rules if rule_key(rule) not in previous]
        # Removing a rule can reveal files we never scanned. Additions only
        # shrink the plan, so keep the other reviewed actions without any I/O.
        plan=self.plan
        position=self.tree.yview()[0]
        self.vars['exclude'].set('; '.join(rules))
        if plan and not previous-current:
            kept=remaining_rows(plan.rows,additions)
            self.plan=replace(plan,rows=kept)
            self.render()
            self.tree.yview_moveto(position)
            count=len(plan.rows)-len(kept)
            self.status.set(f'Excluded {count:,} {"item" if count==1 else "items"} from both sides. Other planned actions are unchanged.')
        else:
            self.status.set('Exclusions updated. Compare again to see the changes.')
    def exclude_selected(self):
        if self.busy or not self.plan:return
        selected=self.tree.selection()
        if not selected:return
        rules=split_rules(self.vars['exclude'].get())
        seen={rule_key(rule) for rule in rules}
        for ident in selected:
            rule=make_rule(self.plan.rows[int(ident)].path,exact=True)
            key=rule_key(rule)
            if key not in seen:
                rules.append(rule)
                seen.add(key)
        self.apply_exclusions(rules)
        self.exclude_entry.xview_moveto(1)
    def action_menu(self,event):
        if self.busy or not self.plan:return
        ident=self.tree.identify_row(event.y)
        if not ident:return
        if ident not in self.tree.selection():self.tree.selection_set(ident)
        menu=tk.Menu(self.root,tearoff=False,font='TkMenuFont')
        menu.add_command(label='Open file location (each available side)',command=lambda:self.open_location(int(ident)))
        menu.add_command(label='Add to exclude list',command=self.exclude_selected)
        menu.add_separator()
        for action,label in [('Copy ←','Merge left — right overwrites left'),('Copy →','Merge right — left overwrites right'),('Skip','Skip'),('Remove left','Delete left item'),('Remove right','Delete right item'),('Remove both','Delete both sides')]:
            menu.add_command(label=label,state='normal' if self.can_set_action(action) else 'disabled',command=lambda a=action:self.set_selected_action(a))
        try:menu.tk_popup(event.x_root,event.y_root)
        finally:menu.grab_release()
    def open_location(self,index):
        if self.busy or not self.plan:return
        plan=self.plan;row=plan.rows[index]
        self.status.set('Opening file location in Explorer…')
        def run():
            from reveal import reveal_row
            self.events.put(('reveal',reveal_row(plan,row)))
        threading.Thread(target=run,daemon=True).start()
    def toggle(self,event):
        if self.busy or not self.plan:return
        if self.tree.identify_column(event.x)!='#4':return
        ident=self.tree.identify_row(event.y)
        if not ident:return
        if self.plan.mode=='Two-way merge':
            self.tree.selection_set(ident)
            choices=[a for a in ('Copy ←','Copy →','Skip','Remove left','Remove right','Remove both') if self.can_set_action(a)]
            current=self.plan.rows[int(ident)].action
            if choices:
                next_action=choices[(choices.index(current)+1)%len(choices)] if current in choices else choices[0]
                self.set_selected_action(next_action)
            return 'break'
    def close(self):
        self.close_requested=True
        if self.busy:
            self.cancel.set();self.status.set('Cancelling… FileSync will close automatically when the active operation stops.');return
        try:
            tmp=DATA/f'last-job-{os.getpid()}.tmp'
            tmp.write_text(json.dumps(self.settings(),indent=2),encoding='utf-8')
            tmp.replace(DATA/'last-job.json')
            self.window_state.save()
        except OSError as error:
            messagebox.showwarning('FileSync settings','Could not save the last settings.\n'+str(error),parent=self.root)
        finally:self.root.destroy()

if __name__=='__main__':
    if os.name == 'nt':
        import ctypes
        enable_dpi_awareness()
        # Group the running window under FileSync instead of the Python host.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Katzy.FileSync.Desktop')
    root=tk.Tk()
    App(root)
    root.mainloop()
