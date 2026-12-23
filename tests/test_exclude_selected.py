import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from app import App
from engine import compare


class ExcludeSelectedTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('app.DATA', base))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.app = App(root, monitor=False)
        self.left, self.right = base / 'left', base / 'right'
        for key, folder in [('left', self.left), ('right', self.right)]:
            folder.mkdir()
            self.app.vars[key].set(str(folder))
        self.app.vars['exclude'].set('*.tmp')

    def compare(self):
        return compare(self.left, self.right, 'Two-way merge', 'Size',
                       self.app.vars['exclude'].get())

    def select(self, *paths):
        ids = {r.path: str(i) for i, r in enumerate(self.app.plan.rows)}
        self.app.tree.selection_set([ids[p] for p in paths])

    def test_menu_excludes_three_exact_paths_and_remembers_them(self):
        app = self.app
        selected = ['thumb.jpg', 'thumb[1].jpg', 'album/thumb;cover.jpg']
        (self.left / 'album').mkdir()
        for path in [*selected, 'thumb1.jpg', 'album/thumb.jpg', 'cover.jpg', 'skip.tmp']:
            (self.left / path).touch()
        (self.right / 'THUMB.JPG').write_text('other')
        app.plan = self.compare()
        app.render()
        self.select('cover.jpg')
        app.set_selected_action('Remove left')
        app.search.set('thumb')
        self.select(*selected)
        with patch.object(app.tree, 'identify_row', return_value=app.tree.selection()[1]), \
             patch('app.tk.Menu') as menu:
            app.action_menu(SimpleNamespace(y=1, x_root=0, y_root=0))
            commands = {c.kwargs['label']: c.kwargs['command']
                        for c in menu.return_value.add_command.call_args_list}
            commands['Add to exclude list']()
        expected = {'album', 'thumb1.jpg', 'album/thumb.jpg', 'cover.jpg'}
        remaining = {r.path: r.action for r in app.plan.rows}
        self.assertEqual(set(remaining), expected)
        self.assertEqual(remaining['cover.jpg'], 'Remove left')
        self.assertEqual((app.review.total, app.review.hidden_deletes), (4, 1))
        self.assertEqual(app.search.get(), 'thumb')
        self.assertEqual({app.tree.set(i, 'path') for i in app.tree.get_children()},
                         {'thumb1.jpg', 'album/thumb.jpg'})
        with patch.object(app.root, 'destroy'), patch.object(app.window_state, 'save'):
            app.close()
        app.vars['exclude'].set('')
        app.restore_settings()
        self.assertEqual({r.path for r in self.compare().rows}, expected)

    def test_excluding_folder_removes_child_deletions_and_preserves_sibling(self):
        app = self.app
        for root in (self.left, self.right):
            (root / 'cache').mkdir()
            (root / 'cache/thumb.jpg').touch()
        (self.left / 'cache2').touch()
        app.only_diff.set(False)
        app.plan = self.compare()
        app.render()
        self.select('cache/thumb.jpg')
        app.set_selected_action('Remove both')
        (self.left / 'cache/new.jpg').touch()
        self.select('cache')
        app.exclude_selected()
        self.assertEqual([r.path for r in app.plan.rows], ['cache2'])
        self.assertEqual((app.review.total, app.review.deleted), (1, 0))
        self.assertEqual([r.path for r in self.compare().rows], ['cache2'])

    def test_busy_guard_and_excluding_last_row(self):
        app = self.app
        (self.right / 'thumb.jpg').touch()
        app.plan = self.compare()
        app.render()
        self.select('thumb.jpg')
        app.busy = True
        app.exclude_selected()
        self.assertEqual(app.vars['exclude'].get(), '*.tmp')
        self.assertEqual(app.review.total, 1)
        app.busy = False
        app.exclude_selected()
        self.assertFalse(app.tree.get_children())
        self.assertEqual(app.review.total, 0)
        self.assertTrue(app.sync.instate(['disabled']))
