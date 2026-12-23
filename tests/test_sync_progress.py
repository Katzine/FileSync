import sys, tempfile, tkinter as tk, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from sync_progress import SyncProgress
from engine import compare, execute

class SyncProgressTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk(); self.root.withdraw()
        self.report=SyncProgress(self.root, lambda:None)
    def tearDown(self):
        self.root.destroy()

    def test_log_scrollbar_and_toggle(self):
        report=self.report
        self.assertEqual(str(report.scrollbar.cget('orient')), 'vertical')
        self.assertTrue(report.log.cget('yscrollcommand'))
        self.assertTrue(report.scrollbar.cget('command'))
        report.details.set(False)
        report.toggle()
        self.assertFalse(report.log_frame.winfo_manager())
        report.begin(1)
        report.message('Still collecting messages')
        report.details.set(True)
        report.toggle()
        self.assertTrue(report.log_frame.winfo_manager())
        self.assertIn('Still collecting messages', report.log.get('1.0','end'))
        self.assertEqual(str(report.log.cget('state')), 'disabled')

    def test_reading_earlier_messages_survives_appends_and_trimming(self):
        report=self.report
        report.begin(3)
        report.message('\n'.join(f'line {i}' for i in range(499)))
        log=report.log
        self.assertEqual(log.yview()[1], 1)
        log.yview_moveto(.5)
        before=log.get('@0,0 linestart','@0,0 lineend')
        self.assertIn('line ',before)
        report.message('more\nmessages\narrived')
        self.assertEqual(log.get('@0,0 linestart','@0,0 lineend'),before)
        self.assertEqual(len(log.get('1.0','end-1c').splitlines()),500)
        self.assertEqual(log.get('1.0','1.end'),'line 2')
        log.yview_moveto(1)
        report.message('Newest line')
        self.assertEqual(log.yview()[1],1)
        self.assertIn('Newest line',log.get('end-1c linestart','end-1c'))
        log.yview_moveto(.25)
        report.begin(1)
        self.assertEqual(log.yview()[1],1)
        self.assertNotIn('Newest line',log.get('1.0','end'))

    def test_elapsed_resets_and_summary_updates_only_when_changed(self):
        report=self.report
        updates=[]
        report.summary.trace_add('write',lambda *_:updates.append(report.summary.get()))
        with patch('sync_progress.time.monotonic',return_value=100) as clock:
            report.begin(2)
            report.tick()
            report.message('Processing file')
            self.assertEqual(len(updates),1)
            report.message('Copy →  song')
            self.assertEqual(len(updates),2)
            clock.return_value=165
            report.finish(False,'Cancelled')
            self.assertEqual(len(updates),3)
            self.assertIn('01:05',updates[-1])
            clock.return_value=200
            report.tick()
            self.assertEqual(report.elapsed,65)
            report.begin(2)
            self.assertEqual(report.elapsed,0)
            self.assertIn('00:00',updates[-1])

    def test_long_path_and_multiline_error_do_not_enlarge_report(self):
        report=self.report
        report.frame.pack(fill='x')
        report.begin(1)
        self.root.update_idletasks()
        width=report.frame.winfo_reqwidth()
        height=report.frame.winfo_reqheight()
        message='Processing ' + 'very-long-folder/' * 80 + 'song\nDevice disconnected\nRetry later'
        report.message(message)
        self.root.update_idletasks()
        self.assertEqual(report.frame.winfo_reqwidth(),width)
        self.assertEqual(report.frame.winfo_reqheight(),height)
        self.assertIn(message,report.log.get('1.0','end'))

    def test_local_execution_counts_actual_completions(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); left=base/'left'; right=base/'right'
            left.mkdir(); right.mkdir(); (left/'song').write_text('music')
            plan=compare(left,right,'Two-way merge','Time and size')
            self.report.begin(1)
            logs, session=execute(plan,base/'backup',progress=self.report.message)
            self.assertEqual(self.report.completed,1)
            self.assertEqual((right/'song').read_text(),'music')
            self.assertIn('Processing Copy',self.report.log.get('1.0','end'))
            self.report.finish(True,'Session log: '+session)
            self.assertFalse(self.report.running)
    def test_waits_and_failure_do_not_claim_completion(self):
        self.report.begin(2)
        self.report.message('Processing Copy →: song')
        self.report.message('Waiting for Phone to reconnect…')
        self.assertEqual(self.report.completed,0)
        self.report.message('Copy →  song')
        self.report.finish(False,'Cancelled')
        self.assertEqual(self.report.completed,1)
        self.assertEqual(self.report.title.get(),'Synchronization stopped')
        self.report.begin(3)
        self.assertEqual(self.report.completed,0)
        self.assertNotIn('Cancelled',self.report.log.get('1.0','end'))
