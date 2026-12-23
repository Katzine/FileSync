import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from devices import BridgeSession,DeviceError

class TimingTests(unittest.TestCase):
    def test_upload_rate_includes_rename_and_other_session_time(self):
        messages=[]
        with patch('devices.time.perf_counter',return_value=10) as clock:
            session=BridgeSession(messages.append)
            session.timings={'upload':dict(count=2,failures=0,seconds=0.6,bytes=82500000),
                             'rename':dict(count=2,failures=0,seconds=0.4,bytes=0)}
            self.assertEqual(session.timing_snapshot()['upload_mb_per_second'],0)
            clock.return_value=11.5
            self.assertEqual(session.timing_snapshot()['upload_mb_per_second'],55)
            session.report(final=True)
            self.assertIn('82.5 MB · 55.0 MB/s over session',messages[-1])

    def test_upload_bytes_and_request_times_saved(self):
        messages=[];session=BridgeSession(messages.append)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source';source.write_bytes(b'12345')
            session.report_path=root/'timings.json'
            with patch.object(session,'_request',return_value=True):
                session.request('upload',None,None,local=str(source))
                session.request('stat',None,None)
            session.report(final=True)
            report=json.loads(session.report_path.read_text())
            self.assertEqual(report['operations']['upload']['bytes'],5)
            self.assertEqual(report['operations']['stat']['count'],1)
            self.assertEqual(report['operations']['upload']['failures'],0)
            self.assertGreaterEqual(report['elapsed_seconds'],report['request_seconds'])
            self.assertTrue(any('Timing report:' in s for s in messages))
    def test_count_only_committed_overwrites_and_uploads(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'data'
            source.write_bytes(b'12345')
            session=BridgeSession()
            with patch.object(session,'_request',side_effect=[True,False,True]):
                session.request('overwrite',None,None,local=str(source))
                session.request('overwrite',None,None,local=str(source))
                session.request('upload',None,None,local=str(source))
            snapshot=session.timing_snapshot()
            self.assertEqual(snapshot['uploaded'],10)
            self.assertEqual(snapshot['operations']['overwrite']['bytes'],5)

    def test_failed_request_is_counted_and_still_raises(self):
        session=BridgeSession()
        with patch.object(session,'_request',side_effect=DeviceError('offline')):
            with self.assertRaises(DeviceError):session.request('rename',None,None)
        self.assertEqual(session.timings['rename']['failures'],1)
    def test_report_write_failure_does_not_break_request(self):
        session=BridgeSession();session.report_path=Path('unused-timings.json')
        with patch.object(session,'_request',return_value=True),patch('devices.Path.write_text',side_effect=OSError('denied')):
            session.request('stat',None,None);session.report(final=True)

    def test_close_does_not_wait_for_stuck_driver(self):
        from unittest.mock import Mock
        import threading
        proc=Mock();proc.poll.return_value=None
        entered=threading.Event();release=threading.Event()
        def wait():
            entered.set();release.wait(2)
        proc.wait.side_effect=wait
        session=BridgeSession();session.proc=proc
        try:
            session.close()
            self.assertIsNone(session.proc)
            proc.kill.assert_called_once()
            self.assertTrue(entered.wait(1))
            self.assertFalse(release.is_set())
        finally:release.set()
