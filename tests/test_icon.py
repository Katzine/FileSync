import ctypes
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / 'assets' / 'FileSync.ico'
LAUNCHER = ROOT / 'FileSync.exe'
sys.path.insert(0, str(ROOT / 'src'))


@unittest.skipUnless(os.name == 'nt', 'Requires Windows shell and Tk')
class IconTests(unittest.TestCase):
    def test_launcher_contains_all_icon_sizes(self):
        data = ICON.read_bytes()
        exe = LAUNCHER.read_bytes()
        reserved, kind, count = struct.unpack_from('<HHH', data)
        self.assertEqual((reserved, kind), (0, 1))
        sizes = set()
        for i in range(count):
            width, height, size, offset = struct.unpack_from('<BB6xII', data, 6 + 16*i)
            self.assertEqual(width, height)
            self.assertGreater(size, 0)
            self.assertGreaterEqual(offset, 6 + 16*count)
            self.assertLessEqual(offset + size, len(data))
            self.assertTrue(data[offset:offset + size] in exe, f'Missing {width or 256}px launcher icon')
            sizes.add(width or 256)
        self.assertTrue({16, 20, 24, 32, 40, 48, 64, 96, 128, 256} <= sizes)
        # Confirm the shell can find an actual icon group, not just raw images.
        self.assertEqual(ctypes.windll.shell32.ExtractIconExW(str(LAUNCHER), -1, None, None, 0), 1)

    def test_main_window_and_new_dialog_have_custom_icons(self):
        import tkinter as tk
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'LOCALAPPDATA': tmp}))
        import app
        self.enterContext(patch.object(app, 'DATA', Path(tmp)))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        user = ctypes.WinDLL('user32')
        user.GetAncestor.restype = user.SendMessageW.restype = ctypes.c_void_p
        class_icon = user.GetClassLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user.GetClassLongW
        class_icon.restype = ctypes.c_void_p

        def icons(window):
            window.update_idletasks()
            self.assertFalse(window.winfo_viewable())
            hwnd = ctypes.c_void_p(user.GetAncestor(ctypes.c_void_p(window.winfo_id()), 2))  # GA_ROOT
            self.assertTrue(hwnd)
            # WM_GETICON may be empty when a window inherits its class icon.
            return tuple(user.SendMessageW(hwnd, 0x007F, kind, 0) or class_icon(hwnd, index)
                         for kind, index in ((0, -34), (1, -14)))

        stock = icons(root)
        app.App(root, monitor=False)
        dialog = tk.Toplevel(root)
        dialog.withdraw()
        for window in (root, dialog):
            with self.subTest(window=str(window)):
                current = icons(window)
                self.assertTrue(all(current))
                self.assertNotEqual(current, stock)


if __name__ == '__main__':
    unittest.main()
