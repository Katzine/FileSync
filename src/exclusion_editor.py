"""Browse and edit exclusions without changing the comparison until Save."""
import tkinter as tk
from tkinter import ttk

from exclusions import make_rule, rule_key, rule_value
from window_state import pixels, visible_bounds


def dialog(parent, title, width, height):
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg='#101923')
    win.transient(parent)
    width, height = pixels(parent, width), pixels(parent, height)
    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    x, y, w, h = visible_bounds(x, y, width, height)
    win.geometry(f'{w}x{h}+{x}+{y}')
    win.grab_set()
    return win


def kind(rule):
    return 'Exact path' if rule.startswith('"') else 'Pattern'


class ExclusionEditor:
    def __init__(self, app, rules):
        self.app = app
        self.rules = list(rules)
        self.win = dialog(app.root, 'Manage exclusions', 760, 510)
        self.win.minsize(pixels(self.win, 560), pixels(self.win, 340))
        self.win.bind('<Escape>', lambda _: self.win.destroy())
        body = ttk.Frame(self.win, padding=16)
        body.pack(fill='both', expand=True)
        bar = ttk.Frame(body)
        bar.pack(fill='x', pady=(0, 10))
        ttk.Label(bar, text='Find').pack(side='left', padx=(0, 8))
        self.search = tk.StringVar(self.win)
        find = ttk.Entry(bar, textvariable=self.search)
        find.pack(side='left', fill='x', expand=True)
        ttk.Button(bar, text='Clear', width=6, command=lambda: self.search.set('')).pack(side='left', padx=6)
        self.count = ttk.Label(bar, style='Sub.TLabel')
        self.count.pack(side='right')
        self.win.bind('<Control-f>', lambda _: (find.focus_set(), find.selection_range(0, 'end')))

        buttons = ttk.Frame(body)
        buttons.pack(side='bottom', fill='x')
        ttk.Button(buttons, text='Add…', width=7, command=self.add).pack(side='left')
        self.edit_button = ttk.Button(buttons, text='Edit…', width=7, command=self.edit)
        self.edit_button.pack(side='left', padx=6)
        self.remove_button = ttk.Button(buttons, text='Remove', width=9, command=self.remove)
        self.remove_button.pack(side='left')
        ttk.Button(buttons, text='Save changes', style='Accent.TButton', command=self.save).pack(side='right')
        ttk.Button(buttons, text='Cancel', width=8, command=self.win.destroy).pack(side='right', padx=6)
        self.note = ttk.Label(body, style='Sub.TLabel', wraplength=pixels(self.win, 510))
        self.note.pack(side='bottom', anchor='w', pady=10)

        area = ttk.Frame(body)
        area.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(area, columns=('value', 'kind'), show='headings', selectmode='extended')
        self.tree.heading('value', text='Relative path or pattern', anchor='w')
        self.tree.heading('kind', text='Type')
        self.tree.column('kind', width=pixels(self.win, 128), stretch=False, anchor='center')
        vertical = ttk.Scrollbar(area, orient='vertical', command=self.tree.yview)
        horizontal = ttk.Scrollbar(area, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        self.tree.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        self.tree.bind('<<TreeviewSelect>>', self.selection_changed)
        self.tree.bind('<Double-1>', lambda e: self.edit() if self.tree.identify_row(e.y) else None)
        self.tree.bind('<Return>', lambda _: self.edit())
        self.tree.bind('<Delete>', lambda _: self.remove())
        self.search.trace_add('write', lambda *_: self.render())
        self.original = {rule_key(rule) for rule in rules}
        self.render()
        find.focus_set()

    def render(self):
        self.tree.delete(*self.tree.get_children())
        query = self.search.get().casefold()
        shown = 0
        width = pixels(self.win, 260)
        text_font = ttk.Style(self.win).lookup('Treeview', 'font')
        for i, rule in enumerate(self.rules):
            value = rule_value(rule)
            if query in value.casefold():
                self.tree.insert('', 'end', iid=str(i), values=(value, kind(rule)))
                width = max(width, self.win.tk.call('font', 'measure', text_font, value) + 24)
                shown += 1
        self.tree.column('value', width=width)
        self.count.configure(text=f'{shown:,} of {len(self.rules):,}')
        removed = self.original - {rule_key(rule) for rule in self.rules}
        if removed and self.app.plan:
            text = 'Saving will clear the current plan. Compare again to include previously excluded items.'
        else:
            text = 'Exclusions apply to both sides. Excluding a folder also excludes its contents.'
        self.note.configure(text=text)
        self.selection_changed()

    def selection_changed(self, event=None):
        count = len(self.tree.selection())
        self.edit_button.configure(state='normal' if count == 1 else 'disabled')
        self.remove_button.configure(state='normal' if count else 'disabled')

    def add(self):
        return RuleDialog(self, None)

    def edit(self):
        selection = self.tree.selection()
        if len(selection) == 1:
            return RuleDialog(self, int(selection[0]))

    def remove(self):
        for index in sorted(map(int, self.tree.selection()), reverse=True):
            del self.rules[index]
        self.render()

    def save(self):
        self.app.apply_exclusions(self.rules)
        self.win.destroy()


class RuleDialog:
    def __init__(self, editor, index):
        self.editor, self.index = editor, index
        rule = editor.rules[index] if index is not None else ''
        title = 'Add exclusion' if index is None else 'Edit exclusion'
        self.win = dialog(editor.win, title, 610, 222)
        self.win.minsize(pixels(self.win, 530), pixels(self.win, 222))
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.win.bind('<Escape>', lambda _: self.close())
        self.win.bind('<Return>', lambda _: self.accept())
        body = ttk.Frame(self.win, padding=16)
        body.pack(fill='both', expand=True)
        bar = ttk.Frame(body)
        bar.pack(fill='x')
        self.kind = tk.StringVar(self.win, kind(rule))
        ttk.Combobox(bar, textvariable=self.kind, state='readonly', width=12,
                     values=('Pattern', 'Exact path')).pack(side='left', padx=(0, 8))
        self.value = tk.StringVar(self.win, rule_value(rule))
        entry = ttk.Entry(bar, textvariable=self.value)
        entry.pack(side='left', expand=True, fill='x')
        entry.focus_set()
        entry.selection_range(0, 'end')
        self.help = ttk.Label(body, style='Sub.TLabel', wraplength=pixels(self.win, 488))
        self.help.pack(anchor='w', pady=10)
        self.kind.trace_add('write', self.hint)
        self.hint()
        buttons = ttk.Frame(body)
        buttons.pack(side='bottom', fill='x')
        ttk.Button(buttons, text='Add' if index is None else 'Update', style='Accent.TButton',
                   command=self.accept).pack(side='right')
        ttk.Button(buttons, text='Cancel', command=self.close).pack(side='right', padx=6)

    def hint(self, *_):
        text = ('Match only this location, e.g. Album/cover.jpg. Enter the path without quotes.'
                if self.kind.get() == 'Exact path' else
                'Match names or paths in any folder, e.g. Thumbs.db or *.tmp.')
        self.help.configure(text=text, foreground='#a6bdcf')

    def accept(self):
        try:
            rule = make_rule(self.value.get(), self.kind.get() == 'Exact path')
            rules = self.editor.rules
            if any(i != self.index and rule_key(other) == rule_key(rule) for i, other in enumerate(rules)):
                raise ValueError('This exclusion is already on the list.')
        except ValueError as error:
            self.help.configure(text=str(error), foreground='#ffb085')
            return
        if self.index is None:
            self.index = len(rules)
            rules.append(rule)
        else:
            rules[self.index] = rule
        self.editor.search.set('')
        self.editor.tree.selection_set(str(self.index))
        self.editor.tree.see(str(self.index))
        self.close()

    def close(self):
        self.win.destroy()
        self.editor.win.grab_set()
        self.editor.tree.focus_set()
