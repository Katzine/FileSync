import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from app import App
from engine import Entry, Plan, Row
from exclusions import make_rule, rule_value, split_rules


class ExclusionEditorTests(unittest.TestCase):
    def setUp(self):
        data = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch('app.DATA', Path(data)))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.app = App(root, monitor=False)
        self.exclude = self.app.vars['exclude']
        self.initial = '*.tmp; "album/photo;[1].jpg"; .git; "art/photo.jpg"'
        self.exclude.set(self.initial)
        file = Entry(10, 0, '')
        self.app.plan = Plan('left', 'right', 'Two-way merge', 'Size', [
            Row('cover.jpg', file, None, 'Left only', 'Copy →'),
            Row('album/song.mp3', file, file, 'Different', 'Copy ←'),
        ])
        self.app.render()

    def test_search_and_remove_several_then_cancel(self):
        plan = self.app.plan
        editor = self.app.manage_exclusions()
        editor.search.set('PHOTO')
        self.assertEqual(editor.tree.get_children(), ('1', '3'))
        self.assertEqual(editor.tree.set('1', 'value'), 'album/photo;[1].jpg')
        self.assertEqual(editor.tree.set('1', 'kind'), 'Exact path')
        editor.tree.selection_set(('1', '3'))
        editor.remove()
        self.assertEqual(editor.rules, ['*.tmp', '.git'])
        self.assertIn('clear', editor.note['text'])
        editor.win.destroy()
        self.assertEqual(self.exclude.get(), self.initial)
        self.assertIs(self.app.plan, plan)

    def test_edit_saved_rule_releases_old_path_and_requires_compare(self):
        editor = self.app.manage_exclusions()
        editor.tree.selection_set('1')
        change = editor.edit()
        self.assertEqual(change.kind.get(), 'Exact path')
        change.value.set(r'new\thumb;[2].jpg')
        change.accept()
        self.assertEqual(self.exclude.get(), self.initial)
        editor.save()
        self.assertEqual(self.exclude.get(), '*.tmp; "new/thumb;[2].jpg"; .git; "art/photo.jpg"')
        self.assertIsNone(self.app.plan)
        self.assertTrue(self.app.sync.instate(['disabled']))

    def test_add_validates_and_preserves_other_actions(self):
        editor = self.app.manage_exclusions()
        dialog = editor.add()
        for value in ('', '*.TMP', 'one; two'):
            dialog.value.set(value)
            dialog.accept()
            self.assertTrue(dialog.win.winfo_exists())
            self.assertEqual(len(editor.rules), 4)
        dialog.value.set('*.jpg')
        dialog.accept()
        self.assertEqual(self.exclude.get(), self.initial)
        editor.save()
        self.assertEqual(self.exclude.get(), self.initial + '; *.jpg')
        self.assertEqual([(r.path, r.action) for r in self.app.plan.rows], [('album/song.mp3', 'Copy ←')])
        self.assertEqual(self.app.review.replaced, 1)

    def test_removing_all_rules_and_busy_guard(self):
        self.app.busy = True
        self.assertIsNone(self.app.manage_exclusions())
        self.app.busy = False
        editor = self.app.manage_exclusions()
        editor.tree.selection_set(editor.tree.get_children())
        editor.remove()
        editor.save()
        self.assertEqual(self.exclude.get(), '')
        self.assertIsNone(self.app.plan)

    def test_roundtrip_literal_and_reject_invalid_edits(self):
        path = 'art/"odd";[*]?.jpg'
        rule = make_rule(path, exact=True)
        self.assertEqual(split_rules(f' ; *.tmp ; ; {rule} ; '), ['*.tmp', rule])
        self.assertEqual(rule_value(rule), path)
        for bad in ('../up', r'C:\art', '/art', 'art//cache'):
            with self.assertRaises(ValueError):
                make_rule(bad, exact=True)
        self.exclude.set('*.tmp; "unfinished')
        self.assertIsNone(self.app.manage_exclusions())
        self.assertIn('quotes', self.app.status.get())
