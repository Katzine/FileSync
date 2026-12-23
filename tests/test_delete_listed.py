import sys,tkinter as tk,tempfile,unittest,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from app import App
from engine import compare,execute
from devices import execute_devices

class DeleteListedTests(unittest.TestCase):
    def test_filtered_bulk_delete_both_sides_and_preserve_hidden_files(self):
        for device_backend in (False,True):
            with self.subTest(device_backend=device_backend),tempfile.TemporaryDirectory() as tmp:
                base=Path(tmp);l=base/'l';r=base/'r';l.mkdir();r.mkdir()
                for folder in (l,r):
                    (folder/'remove').write_text('same')
                    (folder/'keep').write_text('same')
                root=tk.Tk();root.withdraw()
                try:
                    app=App(root,monitor=False);app.only_diff.set(False)
                    app.plan=compare(l,r,mode='Two-way merge');app.search.set('remove');app.render()
                    app.set_all_actions('Delete listed')
                    self.assertEqual([x.action for x in app.plan.rows],['Skip','Remove both'])
                    if device_backend:_,backup=execute_devices(app.plan,base/'backups',threading.Event(),lambda _:None)
                    else:_,backup=execute(app.plan,base/'backups')
                    for folder,side in ((l,'left'),(r,'right')):
                        self.assertFalse((folder/'remove').exists())
                        self.assertTrue((folder/'keep').exists())
                        self.assertEqual((Path(backup)/side/'remove').read_text(),'same')
                finally:root.destroy()

    def test_skipped_folder_can_be_selected_for_deletion_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);l=base/'l';r=base/'r';l.mkdir();r.mkdir();(l/'folder').mkdir()
            root=tk.Tk();root.withdraw()
            try:
                app=App(root,monitor=False);app.plan=compare(l,r,mode='Two-way merge');app.render()
                app.tree.selection_set('0');app.set_selected_action('Skip')
                self.assertTrue(app.can_set_action('Remove left'))
                self.assertFalse(app.can_set_action('Remove right'))
                app.set_selected_action('Remove left')
                self.assertEqual(app.plan.rows[0].action,'Remove left')
            finally:root.destroy()
    def test_delete_both_can_be_restored_after_skip(self):
        from engine import Entry,Row,Plan
        root=tk.Tk();root.withdraw()
        try:
            app=App(root,monitor=False);app.only_diff.set(False)
            app.plan=Plan('left','right','Two-way merge','Size',[Row('file',Entry(3,1,''),Entry(3,2,''),'Equal','Remove both')])
            app.render();app.tree.selection_set('0');app.set_selected_action('Skip')
            self.assertTrue(app.can_set_action('Remove both'))
            app.set_selected_action('Remove both')
            self.assertEqual(app.plan.rows[0].action,'Remove both')
        finally:root.destroy()

if __name__=='__main__':unittest.main()
