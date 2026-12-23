import sys,tkinter as tk,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from device_picker import FolderPicker

class PickerTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw()
        self.app=SimpleNamespace(root=self.root,busy=False,vars={'right':tk.StringVar()})
        self.thread=patch('device_picker.threading.Thread');self.thread.start()
        self.p=FolderPicker(self.app,'right');self.p.win.withdraw()
    def tearDown(self):
        self.thread.stop();self.root.destroy()
    def test_folder_selectable_while_listing_pending(self):
        self.p.navigate('mtp://Phone/Internal/Music')
        self.assertTrue(self.p.loading)
        self.assertEqual(str(self.p.choose['state']),'normal')
        self.p.select()
        self.assertEqual(self.app.vars['right'].get(),'mtp://Phone/Internal/Music')
        self.assertTrue(self.p.cancel.is_set())
    def test_navigation_cancels_old_request_and_ignores_stale_result(self):
        old_cancel=self.p.cancel
        self.p.navigate('mtp://Phone/Internal/Music')
        self.assertTrue(old_cancel.is_set())
        self.p.results.put((0,[],None));self.p.poll()
        self.assertTrue(self.p.loading)
        self.assertEqual(str(self.p.choose['state']),'normal')
    def test_empty_folder_message_is_not_connection_error(self):
        self.p.navigate('mtp://Phone/Internal/Music')
        self.p.results.put((self.p.generation,[],None));self.p.poll()
        self.assertIn('No subfolders',self.p.message.get())
        self.assertEqual(str(self.p.choose['state']),'normal')
    def test_auto_refresh_does_not_rescan_current_folder(self):
        self.p.navigate('mtp://Phone/Internal/Music')
        with patch.object(self.p,'refresh') as refresh:
            self.p.auto_refresh();refresh.assert_not_called()
        self.p.current=''
        with patch.object(self.p,'refresh') as refresh:
            self.p.auto_refresh();refresh.assert_called_once()
    def test_phone_root_cannot_be_selected(self):
        self.p.navigate('mtp://Phone/')
        self.assertEqual(str(self.p.choose['state']),'disabled')

if __name__=='__main__':unittest.main()
