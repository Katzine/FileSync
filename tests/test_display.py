import os
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import app
from window_state import restore_bounds


class DisplayTests(unittest.TestCase):
    def test_saved_bounds_migrate_once_relative_to_monitor(self):
        area = SimpleNamespace(left=5120, top=-200, right=7680, bottom=3000)
        info = SimpleNamespace(work=area, monitor=area)
        saved = dict(x=5180, y=-100, width=1180, height=1076)
        with patch('window_state._monitor', return_value=(info, 144)):
            bounds, dpi = restore_bounds(saved)
            self.assertEqual(bounds, (5210, -50, 1770, 1614))
            native = dict(zip(('x', 'y', 'width', 'height'), bounds), dpi=dpi)
            self.assertEqual(restore_bounds(native), (bounds, 144))
        with patch('window_state._monitor', return_value=(info, 96)):
            self.assertEqual(restore_bounds(native), ((5210, -50, 1180, 1076), 96))

    def test_live_controls_and_title_follow_display_scale(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, 'DATA', Path(folder)))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        ui = app.App(root, monitor=False)
        version = (ROOT / 'VERSION').read_text(encoding='ascii').strip()
        self.assertIn(f'FileSync v{version}', root.title())
        style = ttk.Style(root)
        widths = {}
        for dpi in (96, 144, 192, 96):
            ui.set_scale(dpi)
            root.update_idletasks()
            self.assertEqual(root.minsize(), (round(900*dpi/96), round(600*dpi/96)))
            self.assertEqual(ui.tree.column('action', 'width'), round(140*dpi/96))
            font = style.lookup('Treeview', 'font')
            line = root.tk.call('font', 'metrics', font, '-linespace')
            self.assertGreater(int(style.lookup('Treeview', 'rowheight')), line)
            if dpi in widths:
                self.assertEqual(widths[dpi], ui.find.winfo_reqwidth())
            widths[dpi] = ui.find.winfo_reqwidth()
        self.assertLess(widths[96], widths[144])
        self.assertLess(widths[144], widths[192])

    @unittest.skipUnless(os.name == 'nt' and sys.getwindowsversion().build >= 15063,
                         'Requires Windows per-monitor v2')
    def test_main_sets_native_dpi_before_creating_tk(self):
        # A fresh process is needed because DPI awareness persists after Tk exits.
        script = """
import ctypes, runpy, tkinter as tk
from unittest.mock import patch
user = ctypes.windll.user32
user.GetWindowDpiAwarenessContext.restype = ctypes.c_void_p
user.AreDpiAwarenessContextsEqual.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
def check(root):
    root.withdraw()
    context = user.GetWindowDpiAwarenessContext(ctypes.c_void_p(root.winfo_id()))
    assert user.AreDpiAwarenessContextsEqual(context, -4)
    root.destroy()
with patch.object(tk.Tk, 'mainloop', check):
    runpy.run_path('app.py', run_name='__main__')
"""
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT / 'src',
                                    env=dict(os.environ, LOCALAPPDATA=tmp), timeout=15,
                                    capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stderr)
