import sys
import time
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from app import App
from engine import Entry, Plan, Row


FILE = Entry(1234, 1, '')
DIR = Entry(0, 0, '', True)


class ReviewScreenTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        data = patch('app.DATA', Path(folder.name))
        data.start()
        self.addCleanup(data.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = App(self.root, monitor=False)

    def show(self, rows):
        self.app.plan = Plan('D:/mock/left', 'mtp://My%20Phone/Internal/Music',
                             'Two-way merge', 'Size', rows)
        self.app.render()

    def test_filtered_confirmation_counts_sides_and_hidden_actions(self):
        app = self.app
        self.show([Row('new', FILE, None, 'Left only', 'Copy →'),
                   Row('replace', FILE, FILE, 'Different', 'Copy ←'),
                   Row('equal', FILE, FILE, 'Equal', 'Remove both'),
                   Row('ignore', None, FILE, 'Right only', 'Skip')])
        app.search.set('new')
        self.assertEqual(app.tree.get_children(), ('0',))
        self.assertIn('4 operations', app.summary.get())
        self.assertIn('3 hidden', app.summary.get())
        self.assertIn('1 skipped', app.summary.get())
        with patch('app.messagebox.askyesno', return_value=False) as ask:
            app.start_sync()
        text = ask.call_args.args[1]
        for part in ('4 operations', 'Create 1', 'Replace 1', 'Delete 2', 'hide 3', '2 deletions'):
            self.assertIn(part, text)
        app.set_all_actions('Delete listed')
        self.assertEqual(app.review.deleted, 3)
        self.assertEqual(app.review.hidden_deletes, 2)
        app.set_all_actions('Skip')
        self.assertEqual((app.review.total, app.review.hidden, app.review.skipped), (0, 0, 4))
        self.assertEqual(str(app.sync['state']), 'disabled')

    def test_direct_edit_notice_only_for_unverified_replacement_on_phone(self):
        app = self.app
        with patch('app.messagebox.askyesno', return_value=False) as ask:
            for action, verify, warn in [('Copy →', False, True), ('Copy ←', False, False), ('Copy →', True, False)]:
                app.keep_backups.set(False)
                app.careful_sync.set(verify)
                self.show([Row('song.mp3', FILE, FILE, 'Different', action)])
                app.start_sync()
                self.assertEqual('partial file' in ask.call_args.args[1], warn)

    def test_changing_backups_preserves_review(self):
        app = self.app
        self.show([Row('song.mp3', FILE, FILE, 'Different', 'Copy ←')])
        plan = app.plan
        app.keep_backups.set(False)
        self.assertTrue(app.backup_path.instate(['disabled']))
        self.assertTrue(app.backup_browse.instate(['disabled']))
        app.keep_backups.set(True)
        self.assertTrue(app.backup_path.instate(['!disabled']))
        app.vars['backup'].set('X:/versions')
        self.assertIs(app.plan, plan)
        self.assertEqual(app.review.replaced, 1)
        app.search.set('no matches')
        self.assertFalse(app.tree.get_children())
        app.search.set('')
        self.assertEqual(app.tree.set('0','action'), 'Merge left ←')

    def test_overlapping_backup_can_be_fixed_without_losing_choices(self):
        app = self.app
        self.show([Row('song', FILE, FILE, 'Different', 'Copy →')])
        plan = app.plan
        app.keep_backups.set(True)
        app.vars['backup'].set('D:/mock/left/backups')
        with patch('app.messagebox.askyesno',return_value=False) as ask:
            app.start_sync()
            ask.assert_not_called()
            self.assertIn('outside',app.status.get())
            self.assertIs(app.plan, plan)
            app.vars['backup'].set('D:/mock/backups')
            app.start_sync()
            ask.assert_called_once()
            self.assertIn('Replace 1',ask.call_args.args[1])
            self.assertEqual(ask.call_args.kwargs['default'],'no')

    def test_time_comparison_displays_modification_times_and_unavailable_dates(self):
        app = self.app
        app.vars['method'].set('Time')
        stamp = 1700000000
        file = Entry(40,stamp * 1_000_000_000,'')
        row = Row('file',file,Entry(40,0,''),'Different','Skip')
        app.plan = Plan('L','R','Two-way merge','Time',[row])
        app.render()
        self.assertEqual(app.tree.heading('left','text'),'Left modified')
        self.assertEqual(app.tree.set('0','left'),time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(stamp)))
        self.assertEqual(app.tree.set('0','right'),'Unknown')
        self.assertTrue(app.unit_control.instate(['disabled']))
        app.vars['method'].set('Size')
        self.assertIsNone(app.plan)
        self.assertEqual(app.tree.heading('right','text'),'Right size')
        self.assertTrue(app.unit_control.instate(['readonly','!disabled']))

    def test_close_persists_settings_atomically_even_if_old_settings_exist(self):
        import app as module
        old = module.DATA/'last-job.json'
        old.write_text('{}')
        self.app.vars['method'].set('Time')
        with patch.object(self.root,'destroy'),patch.object(self.app.window_state,'save'):
            self.app.close()
        self.assertIn('"Time"',old.read_text())
        self.assertEqual(list(module.DATA.glob('*.tmp')),[])

    def test_cycling_changes_only_clicked_row_and_keeps_selection(self):
        app = self.app
        self.show([Row(str(i), FILE, FILE, 'Different', 'Skip') for i in range(1200)])
        app.tree.selection_set('750')
        app.tree.focus('750')
        app.tree.yview_moveto(0.6)
        before = app.tree.yview()
        with patch.object(app.tree, 'identify_column', return_value='#4'), \
             patch.object(app.tree, 'identify_row', return_value='750'), \
             patch.object(app.tree, 'insert', side_effect=AssertionError('Unexpected rebuild')), \
             patch.object(app.tree, 'delete', side_effect=AssertionError('Unexpected rebuild')):
            app.toggle(SimpleNamespace(x=0, y=0))
        self.assertEqual(app.tree.selection(), ('750',))
        self.assertEqual(app.tree.focus(), '750')
        self.assertEqual(app.tree.yview(), before)
        self.assertEqual(app.tree.set('750', 'action'), 'Delete left')
        self.assertEqual((app.review.deleted, app.review.skipped), (1, 1199))
        app.size_unit.set('KB')
        self.assertEqual(app.tree.selection(), ('750',))
        self.assertEqual(app.tree.focus(), '750')
        self.assertEqual(app.tree.set('750', 'left'), '1 KB')
        self.show([Row('other', FILE, None, 'Left only', 'Copy →') for _ in range(800)])
        self.assertEqual(app.tree.selection(), ())
        self.assertEqual(app.review.deleted, 0)

    def test_folder_skip_updates_descendants_and_summary(self):
        app = self.app
        self.show([Row('Music', DIR, None, 'Left only', 'Copy →'),
                   Row('music/song', FILE, None, 'Left only', 'Copy →')])
        app.search.set('music')
        app.tree.selection_set('0')
        app.set_selected_action('Skip')
        self.assertEqual(app.tree.set('1', 'action'), 'Skip')
        self.assertEqual((app.review.total, app.review.skipped), (0, 2))

    def test_search_keeps_matching_rows_and_clears_hidden_selection(self):
        app = self.app
        self.show([Row(path, FILE, None, 'Left only', 'Copy →')
                   for path in ('first', 'second', 'third')])
        app.tree.selection_set(('0', '1'))
        with patch.object(app.tree, 'insert', side_effect=AssertionError('Unexpected rebuild')):
            app.search.set('second')
        self.assertEqual(app.tree.selection(), ('1',))
        self.assertEqual(app.tree.get_children(), ('1',))
        app.set_all_actions('Delete listed')
        app.search.set('')
        self.assertEqual(app.tree.get_children(), ('0', '1', '2'))
        self.assertEqual(app.tree.selection(), ('1',))
        self.assertEqual([row.action for row in app.plan.rows], ['Copy →', 'Remove left', 'Copy →'])
        app.search.set('no match')
        self.assertFalse(app.tree.selection())
        self.assertEqual(str(app.bulk_buttons['Delete listed']['state']), 'disabled')
        self.assertEqual((app.review.hidden, app.review.hidden_deletes), (3, 1))

    def test_device_changes_only_invalidate_relevant_roots(self):
        app = self.app
        drive = dict(name='D', path='D:/', kind='Drive')
        extra = dict(name='E', path='E:/', kind='Drive')
        phone = dict(name='My Phone', path='mtp://My%20Phone/', kind='Phone')
        for removed in (drive, phone):
            self.show([Row('song', FILE, None, 'Left only', 'Copy →')])
            plan = app.plan
            app.device_items = [drive, phone]
            app.devices_changed([extra, phone, drive])
            self.assertIs(app.plan, plan)
            app.devices_changed([drive, phone])
            self.assertIs(app.plan, plan)
            app.devices_changed([item for item in (drive, phone) if item != removed])
            self.assertIsNone(app.plan)
            self.assertFalse(app.tree.get_children())
            self.assertEqual(str(app.sync['state']), 'disabled')

    def test_confirmation_cannot_use_an_invalidated_plan(self):
        app = self.app
        self.show([Row('song', FILE, None, 'Left only', 'Copy →')])
        def invalidate(*args, **kwargs):
            app.invalidate()
            return True
        with patch('app.messagebox.askyesno', side_effect=invalidate), patch.object(app, 'work') as work:
            app.start_sync()
            work.assert_not_called()

    def test_progress_bursts_yield_without_losing_completions(self):
        app = self.app
        self.show([Row('folder', DIR, DIR, 'Equal', 'Remove both')])
        app.only_diff.set(False)
        app.render()
        with patch('app.messagebox.askyesno', return_value=True), patch.object(app, 'work'):
            app.start_sync()
        app.busy = True
        self.assertEqual(app.sync_report.total, 2)
        for i in range(230):
            app.events.put(('progress', f'Processing {i}'))
        app.events.put(('progress', 'Kept nonempty directory: folder'))
        app.events.put(('progress', 'Remove right  folder'))
        app.poll()
        self.assertFalse(app.events.empty())
        while not app.events.empty():
            app.poll()
        self.assertFalse(app.pending_rows)
        self.assertEqual(app.sync_report.completed, 2)
        self.assertEqual(app.tree.set('0', 'action'), 'Folder kept')
        app.events.put(('done', (['extra log entry'] * 3, 'log')))
        app.poll()
        self.assertIn('2 operations', app.status.get())
        self.assertIsNone(app.plan)
        for button in app.bulk_buttons.values():
            self.assertEqual(str(button['state']), 'disabled')

    def test_compare_discards_old_rows_and_error_clears_actions(self):
        app = self.app
        self.show([Row('song', FILE, None, 'Left only', 'Copy →')])
        app.sync_report.frame.pack()
        with patch('app.threading.Thread'):
            app.start_compare()
        self.assertFalse(app.sync_report.frame.winfo_manager())
        self.assertFalse(app.tree.get_children())
        app.events.put(('progress', 'old message'))
        app.events.put(('error', 'disconnected'))
        with patch('app.messagebox.showerror'):
            app.poll()
        self.assertIn('disconnected', app.status.get())
        self.assertIn('compare again', app.summary.get())
        self.assertFalse(app.busy)
        for button in app.bulk_buttons.values():
            self.assertEqual(str(button['state']), 'disabled')
