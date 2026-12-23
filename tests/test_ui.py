import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import tkinter as tk
from app import App
from engine import compare

class UiTests(unittest.TestCase):
    def test_discovery_does_not_cancel_active_transfer(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root,monitor=False);app.busy=True
            app.device_items=[dict(name='Phone',path='mtp://Phone/',kind='Phone')]
            app.events.put(('devices',[]));app.poll()
            self.assertFalse(app.cancel.is_set())
            self.assertTrue(app.busy)
        finally:root.destroy()
    def test_build_render_selection_and_save_load(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root,monitor=False)
            with tempfile.TemporaryDirectory() as tmp:
                base=Path(tmp);l=base/'left';r=base/'right';l.mkdir();r.mkdir()
                (l/'folder').mkdir();(l/'folder/a').write_text('test')
                app.vars['left'].set(str(l));app.vars['right'].set(str(r))
                app.plan=compare(l,r)
                app.original={i:r.action for i,r in enumerate(app.plan.rows)}
                app.render();root.update_idletasks()
                self.assertEqual(len(app.tree.get_children()),2)
                self.assertEqual(str(app.sync['state']),'normal')
                app.search.set('folder/a')
                self.assertEqual(len(app.tree.get_children()),1)
                app.vars['exclude'].set('*.txt')
                self.assertIsNone(app.plan)
                self.assertEqual(str(app.sync['state']),'disabled')
        finally:root.destroy()

    def test_close_waits_for_worker_then_exits_without_error_dialog(self):
        from unittest.mock import patch
        for kind,value in [('error','Cancelled'),('done',([], 'session'))]:
            with self.subTest(kind=kind):
                root=tk.Tk();root.withdraw()
                try:
                    app=App(root,monitor=False);app.busy=True
                    with patch.object(root,'destroy') as destroy, patch.object(app.window_state,'save'), patch('app.Path.write_text'), patch('app.Path.replace'), patch('app.messagebox.showerror') as error:
                        app.close()
                        self.assertTrue(app.cancel.is_set())
                        destroy.assert_not_called()
                        app.events.put(('progress','Stopping'))
                        app.poll()
                        destroy.assert_not_called()
                        app.events.put((kind,value))
                        app.poll()
                        destroy.assert_called_once()
                        error.assert_not_called()
                finally:root.destroy()

    def test_discovery_defers_while_worker_busy(self):
        from unittest.mock import patch
        root=tk.Tk();root.withdraw()
        try:
            app=App(root,monitor=False);app.busy=True
            with patch('app.threading.Thread') as thread:
                app.refresh_devices()
                thread.assert_not_called()
                self.assertIsNotNone(app.device_timer)
                self.assertFalse(app.device_scan_running)
        finally:root.destroy()

if __name__=='__main__':unittest.main(verbosity=2)
