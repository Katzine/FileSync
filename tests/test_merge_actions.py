import sys, tempfile, tkinter as tk, unittest, threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from app import App
from engine import compare, execute
from devices import execute_devices

class MergeActionTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();self.app=App(self.root,monitor=False)
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
        self.left=self.base/'left';self.right=self.base/'right';self.left.mkdir();self.right.mkdir()
    def tearDown(self):self.root.destroy();self.temp.cleanup()
    def load(self):
        self.app.plan=compare(self.left,self.right,mode='Two-way merge')
        self.app.original={i:r.action for i,r in enumerate(self.app.plan.rows)}
        self.app.render()
    def test_resolve_both_directions_and_skip_with_backup(self):
        for name in ('left.txt','right.txt','skip.txt'):
            (self.left/name).write_text('LEFT');(self.right/name).write_text('RIGHT')
        self.load()
        for name,action in [('left.txt','Copy ←'),('right.txt','Copy →'),('skip.txt','Skip')]:
            i=next(i for i,r in enumerate(self.app.plan.rows) if r.path==name)
            self.app.tree.selection_set(str(i));self.app.set_selected_action(action)
            self.assertEqual(self.app.plan.rows[i].action,action)
        self.assertIn('1 skipped',self.app.summary.get())
        self.assertEqual(str(self.app.sync['state']),'normal')
        _,backup=execute(self.app.plan,self.base/'backup')
        self.assertEqual((self.left/'left.txt').read_text(),'RIGHT')
        self.assertEqual((self.right/'right.txt').read_text(),'LEFT')
        self.assertEqual((self.left/'skip.txt').read_text(),'LEFT')
        self.assertEqual((self.right/'skip.txt').read_text(),'RIGHT')
        self.assertEqual((Path(backup)/'left/left.txt').read_text(),'LEFT')
        self.assertEqual((Path(backup)/'right/right.txt').read_text(),'RIGHT')
    def test_skip_can_be_changed_to_merge_and_applies_to_multiple_rows(self):
        for name in ('a','b'):
            (self.left/name).write_text('LEFT');(self.right/name).write_text('RIGHT')
        self.load();self.app.tree.selection_set(('0','1'))
        self.app.set_selected_action('Skip')
        self.assertTrue(all(r.action=='Skip' for r in self.app.plan.rows))
        self.app.set_selected_action('Copy ←')
        self.assertTrue(all(r.action=='Copy ←' for r in self.app.plan.rows))
        _,backup=execute_devices(self.app.plan,self.base/'backup',threading.Event(),lambda _:None)
        self.assertTrue(all((self.left/name).read_text()=='RIGHT' for name in ('a','b')))
    def test_type_conflicts_allow_skip_but_not_destructive_type_replacement(self):
        (self.left/'a').write_text('file');(self.right/'a').mkdir()
        self.load();self.app.tree.selection_set('0')
        self.assertFalse(self.app.can_set_action('Copy ←'))
        self.assertFalse(self.app.can_set_action('Copy →'))
        self.assertTrue(self.app.can_set_action('Skip'))
    def test_no_action_changes_during_transfer(self):
        (self.left/'a').write_text('LEFT');(self.right/'a').write_text('RIGHT')
        self.load();self.app.tree.selection_set('0');self.app.busy=True
        self.app.set_selected_action('Copy ←')
        self.assertEqual(self.app.plan.rows[0].action,'Skip')

if __name__=='__main__':unittest.main()
