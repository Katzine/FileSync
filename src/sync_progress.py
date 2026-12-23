import time
import tkinter as tk
from tkinter import ttk


class SyncProgress:
    """UI-thread-only live operation report; completion follows executor acknowledgements."""
    LOG_LINES = 500

    def __init__(self, parent, cancel):
        self.frame = ttk.Frame(parent, padding=(25, 4, 25, 2))
        self.title = tk.StringVar(value='Synchronization report')
        self.current = tk.StringVar(value='Ready')
        self.summary = tk.StringVar()
        self.started = None
        self.running = False
        self.elapsed = 0
        self._last_summary = None
        self._log_lines = 0
        self.completed = self.total = 0
        top = ttk.Frame(self.frame); top.pack(fill='x')
        self.cancel = ttk.Button(top, text='Cancel', command=cancel, padding=(10, 3), state='disabled')
        self.cancel.pack(side='right')
        self.details = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text='Status log', variable=self.details, command=self.toggle).pack(side='right', padx=8)
        self.title_label = ttk.Label(top, textvariable=self.title)
        self.title_label.pack(side='left')
        ttk.Label(top, textvariable=self.summary, foreground='#a8c1d4', width=1).pack(
            side='left', fill='x', expand=True, padx=(14, 0))
        style = 'Sync.Horizontal.TProgressbar'
        ttk.Style(parent).configure(style, troughcolor='#223342', background='#53b9ec',
                                    bordercolor='#223342', lightcolor='#53b9ec', darkcolor='#53b9ec',
                                    arrowsize=6, thickness=6)
        self.bar = ttk.Progressbar(self.frame, style=style, mode='determinate')
        self.bar.pack(fill='x', pady=(4, 2))
        # Let long paths use the available width without resizing the file list.
        # The log below wraps the full text, including multi-line errors.
        ttk.Label(self.frame, textvariable=self.current, width=1).pack(fill='x')
        self.log_frame = ttk.Frame(self.frame)
        self.scrollbar = ttk.Scrollbar(self.log_frame, orient='vertical')
        self.scrollbar.pack(side='right', fill='y')
        self.log = tk.Text(self.log_frame, height=4, width=1, wrap='word', bg='#14212d', fg='#dfe8f0',
                           selectbackground='#245777', selectforeground='#ffffff',
                           inactiveselectbackground='#245777', insertbackground='white',
                           highlightthickness=0, borderwidth=0, padx=8, pady=4,
                           state='disabled', yscrollcommand=self.scrollbar.set)
        self.log.tag_configure('time', foreground='#91a8bb')
        self.log.pack(fill='x', expand=True)
        self.scrollbar.configure(command=self.log.yview)
        self.set_scale(round(parent.winfo_fpixels('1i')))
        self.toggle()

    def set_scale(self, dpi):
        self.title_label.configure(font=('Segoe UI Semibold', -round(10*dpi/72)))
        self.log.configure(font=('Consolas', -round(9*dpi/72)))
        self.cancel.configure(padding=(round(10*dpi/96), round(3*dpi/96)))

    def toggle(self):
        if self.details.get(): self.log_frame.pack(fill='x', pady=(4, 0))
        else: self.log_frame.pack_forget()

    def begin(self, total):
        self.started = time.monotonic(); self.running = True
        self.completed = self.elapsed = self._log_lines = 0
        self.total = total
        self.title.set('Synchronizing')
        self.bar.configure(maximum=max(total, 1), value=0)
        self.cancel.configure(state='normal')
        self.log.configure(state='normal'); self.log.delete('1.0', 'end'); self.log.configure(state='disabled')
        self.message('Starting selected operations…')

    def message(self, text):
        self.current.set(' · '.join(text.splitlines()) if '\n' in text else text)
        if text.startswith(('Copy ←  ', 'Copy →  ', 'Remove left  ', 'Remove right  ', 'Kept nonempty directory: ')):
            self.completed += 1
            self.bar.configure(value=self.completed)
        # Tk keeps the same text in view when earlier lines are trimmed.
        # Follow new messages only when the reader is already at the bottom.
        follow = not self._log_lines or self.log.yview()[1] >= 1.0
        self.log.configure(state='normal')
        prefix = '\n' if self._log_lines else ''
        self.log.insert('end', prefix + time.strftime('%H:%M:%S') + '  ', 'time', text, ())
        self._log_lines += 1 + text.count('\n')
        if self._log_lines > self.LOG_LINES:
            self.log.delete('1.0', f'{self._log_lines - self.LOG_LINES + 1}.0')
            self._log_lines = self.LOG_LINES
        if follow: self.log.yview_moveto(1)
        self.log.configure(state='disabled')
        self.tick()

    def tick(self):
        if self.started is None: return
        if self.running: self.elapsed = int(time.monotonic() - self.started)
        state = (self.completed, self.total, self.elapsed)
        if state == self._last_summary: return
        self._last_summary = state
        self.summary.set(f'{self.completed:,} / {self.total:,} operations  ·  {self.completed / max(self.total, 1):.0%}  ·  Elapsed {self.elapsed // 60:02}:{self.elapsed % 60:02}')

    def finish(self, success, message):
        self.tick(); self.running = False
        self.title.set('Synchronization complete' if success else 'Synchronization stopped')
        self.cancel.configure(state='disabled')
        self.message(message)
