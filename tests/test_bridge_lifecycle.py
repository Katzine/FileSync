import json
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import devices


class BridgeLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.transport=threading.local()
        self.enterContext(patch.object(devices,'_transport',self.transport))
        self.proc=Mock()
        self.proc.poll.return_value=None
        self.launch=self.enterContext(patch('devices.subprocess.Popen',return_value=self.proc))
        self.output=queue.Queue()
        self.proc.stdout.readline.side_effect=self.output.get
        self.proc.stdin.close.side_effect=lambda:self.output.put(b'')
        self.closed=threading.Event()
        self.proc.stdout.close.side_effect=self.closed.set
        self.addCleanup(self.output.put,b'')

    def reply(self,value):
        self.output.put(json.dumps(dict(ok=True,result=value)).encode()+b'\n')

    def scripted_request(self,op,events,cancel_after_send=False):
        """Deliver bridge frames at virtual times, skipping empty polling intervals."""
        self.messages=[]
        session=devices.BridgeSession(self.messages.append)
        session.proc=self.proc
        cancel=threading.Event()
        if cancel_after_send:self.proc.stdin.flush.side_effect=cancel.set
        frames=iter(events)
        pending=next(frames,None)
        now=0
        def get(timeout):
            nonlocal now,pending
            if pending is None:return None  # EOF without a final reply
            due,frame=pending
            if due>now:
                now=due
                raise queue.Empty
            pending=next(frames,None)
            return json.dumps(frame).encode()+b'\n'
        session.responses=Mock(get=get)
        try:
            with patch('devices.time.monotonic',new=lambda:now):
                return session.request(op,cancel,None)
        finally:session.close(graceful=True)

    def test_recursive_content_compare_uses_one_helper_then_restores_session(self):
        previous=self.transport.session=Mock()
        operations=[]
        file=dict(name='song',directory=False,size=5,mtime=1000)
        def respond(payload):
            request=json.loads(payload)
            op=request['op']
            operations.append(op)
            if op=='devices':
                self.reply([dict(name='Phone',id='original')])
                return
            self.assertEqual(request['deviceId'],'original')
            if op=='stat':
                self.reply(file if request['path'].endswith('song') else dict(directory=True))
            elif op=='metadata':
                self.reply([file] if request['path'].endswith('Music') else [dict(name='Music',directory=True)])
            elif op=='download':
                Path(request['local']).write_bytes(b'music')
                self.reply(True)
            else:self.fail(op)
        self.proc.stdin.write.side_effect=respond
        with tempfile.TemporaryDirectory() as tmp,patch.object(devices,'RECONNECT_SECONDS',0):
            music=Path(tmp)/'Music'
            music.mkdir()
            (music/'song').write_bytes(b'music')
            plan=devices.compare_devices(tmp,'mtp://Phone/Internal','Two-way merge','Content','',threading.Event())
        self.assertEqual([row.status for row in plan.rows],['Equal','Equal'])
        self.assertEqual(operations,['devices','stat','metadata','metadata','stat','download','stat'])
        self.launch.assert_called_once()
        self.assertIn('--server',self.launch.call_args.args[0])
        self.assertIs(self.transport.session,previous)
        previous.request.assert_not_called()
        self.assertTrue(self.closed.wait(1))
        self.proc.kill.assert_not_called()

    def test_comparison_failure_closes_helper_and_restores_session(self):
        previous=self.transport.session=Mock()
        self.proc.stdin.write.side_effect=lambda _:self.reply([dict(name='Phone',id='original')])
        def fail(store,patterns):
            devices.call('devices')
            raise InterruptedError('cancelled')
        with patch.object(devices,'scan',side_effect=fail):
            with self.assertRaises(InterruptedError):
                devices.compare_devices('mtp://Phone/One','mtp://Phone/Two','Two-way merge','Size','',threading.Event())
        self.assertIs(self.transport.session,previous)
        self.assertTrue(self.closed.wait(1))

    def test_standalone_timeout_does_not_wait_for_wedged_driver(self):
        entered=threading.Event()
        release=threading.Event()
        def wait():
            entered.set()
            release.wait(2)
        self.proc.wait.side_effect=wait
        try:
            with self.assertRaisesRegex(devices.DeviceError,'timed out'):
                devices.call('folders',request_timeout=.01)
            self.assertTrue(entered.wait(1))
            self.assertFalse(self.closed.is_set())
            self.proc.kill.assert_called_once()
            self.proc.communicate.assert_not_called()
        finally:release.set()

    def test_standalone_cancellation_interrupts_reader(self):
        cancel=threading.Event()
        self.proc.stdin.flush.side_effect=cancel.set
        with self.assertRaises(InterruptedError):devices.call('devices',cancel)
        self.proc.kill.assert_called_once()
        self.assertTrue(self.closed.wait(1))

    def test_cancel_during_direct_edit_allows_current_reply(self):
        cancel=threading.Event()
        def pending():
            cancel.set()
            self.reply(True)
        self.proc.stdin.flush.side_effect=pending
        self.assertTrue(devices.call('overwrite',cancel))
        self.proc.kill.assert_not_called()
        self.proc.stdin.write.assert_called_once()

    def test_cancel_before_direct_edit_sends_nothing(self):
        cancel=threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):devices.call('overwrite',cancel)
        self.launch.assert_not_called()

    def test_cancel_cannot_wait_forever_on_direct_edit(self):
        with self.assertRaisesRegex(devices.DeviceError,'timed out'):
            self.scripted_request('overwrite',[(16,dict(ok=True,result=True))],cancel_after_send=True)
        self.proc.kill.assert_called_once()

    def test_progress_extends_large_transfers_past_five_minutes(self):
        # Throttled progress can omit the tail. Only the final acknowledgement commits.
        for op in ('overwrite','upload','download'):
            with self.subTest(op=op):
                events=[(10*i,dict(progress=i<<28,total=9<<30)) for i in range(1,33)]
                events.append((325,dict(ok=True,result=True)))
                self.assertIs(self.scripted_request(op,events),True)
                self.assertIs(json.loads(self.proc.stdin.write.call_args.args[0])['reportProgress'],True)
                self.assertTrue(any('MiB' in m for m in self.messages))
        self.proc.kill.assert_not_called()

    def test_cancel_keeps_waiting_while_current_file_advances(self):
        events=[(10*i,dict(progress=i<<30,total=5<<30)) for i in range(1,6)]
        events.append((54,dict(ok=True,result=True)))
        self.assertIs(self.scripted_request('overwrite',events,cancel_after_send=True),True)
        self.proc.kill.assert_not_called()
        self.proc.stdin.write.assert_called_once()

    def test_cancel_times_out_after_progress_stalls(self):
        events=[(10,dict(progress=10,total=30)),(20,dict(progress=20,total=30)),
                (36,dict(ok=True,result=True))]
        with self.assertRaisesRegex(devices.DeviceError,'timed out'):
            self.scripted_request('overwrite',events,cancel_after_send=True)
        self.proc.kill.assert_called_once()

    def test_transfer_still_times_out_if_no_more_bytes_arrive(self):
        with self.assertRaisesRegex(devices.DeviceError,'timed out'):
            self.scripted_request('upload',[(1,dict(progress=50,total=100)),
                                            (302,dict(ok=True,result=True))])
        self.proc.kill.assert_called_once()

    def test_progress_never_commits_an_overwrite(self):
        for response in (None,dict(ok=False,error='EndEdit failed'),dict(ok=True,result=False)):
            with self.subTest(response=response):
                events=[(1,dict(progress=100,total=100))]
                if response is not None:events.append((2,response))
                with self.assertRaises(devices.DeviceError):
                    self.scripted_request('overwrite',events)

    def test_started_overwrite_never_allows_a_retry_by_name(self):
        events=[(1,dict(progress=10,total=100)),
                (2,dict(ok=False,error='Lost connection',overwriteNotStarted=True))]
        with self.assertRaises(devices.DeviceError) as result:
            self.scripted_request('overwrite',events)
        self.assertNotIsInstance(result.exception,devices.OverwriteNotStarted)

    def test_insufficient_space_is_a_preflight_error_without_retry(self):
        with self.assertRaisesRegex(devices.PhoneItemChanged, 'Insufficient free space'):
            self.scripted_request('overwrite',[(1,dict(ok=False,noSpace=True,error='Insufficient free space'))])
        self.proc.stdin.write.assert_called_once()

    def test_only_transfers_can_report_byte_progress(self):
        with self.assertRaises(devices.DeviceError):
            self.scripted_request('rename',[(1,dict(progress=1,total=2)),(2,dict(ok=True,result=True))])

    def test_invalid_progress_stops_the_request(self):
        for frame in (dict(progress=0,total=100),dict(progress=-1,total=100),
                      dict(progress=101,total=100),dict(progress=1,total=0),
                      dict(progress=True,total=100),dict(progress=1,total=True),
                      dict(progress=1.5,total=100),dict(progress=1,total=100.0),
                      dict(progress='10',total=100),dict(progress=1),dict(total=100),
                      dict(progress=100,total=100,ok=True,result=True)):
            with self.subTest(frame=frame),self.assertRaises(devices.DeviceError):
                self.scripted_request('overwrite',[(1,frame),(2,dict(ok=True,result=True))])
        for progress,total in ((30,100),(29,100),(31,101),(31,99)):
            with self.subTest(progress=progress,total=total),self.assertRaises(devices.DeviceError):
                self.scripted_request('overwrite',[(1,dict(progress=30,total=100)),
                    (2,dict(progress=progress,total=total)),(3,dict(ok=True,result=True))])

    def test_stalled_request_reports_elapsed_time_without_extra_commands(self):
        self.assertTrue(self.scripted_request('upload',[(6,dict(ok=True,result=True))]))
        self.assertEqual(len(self.messages),1)
        self.assertIn('phone upload',self.messages[0])
        self.assertIn('6s elapsed',self.messages[0])
        self.proc.stdin.write.assert_called_once()

    def test_collision_fails_without_replaying_a_mutation(self):
        def collide(_):
            self.output.put(json.dumps(dict(ok=False,error='Destination already exists: song')).encode()+b'\n')
        self.proc.stdin.write.side_effect=collide
        with self.assertRaises(FileExistsError):
            devices.call('rename',name='song')
        self.proc.stdin.write.assert_called_once()

    def test_cleanup_identity_mismatch_is_not_retried_by_path(self):
        def changed(_):
            self.output.put(json.dumps(dict(ok=False,itemChanged=True,error='Old copy changed')).encode()+b'\n')
        self.proc.stdin.write.side_effect=changed
        store=devices.Store('mtp://Phone/Internal/Music')
        store.device_id='phone'
        with self.assertRaisesRegex(devices.PhoneItemChanged,'Old copy changed'):
            store.remove('old.bin',False,object(),prechecked=True)
        self.proc.stdin.write.assert_called_once()

    def test_standalone_success_bounds_slow_disconnect(self):
        self.proc.stdin.write.side_effect=lambda _:self.reply([])
        self.proc.wait.side_effect=[subprocess.TimeoutExpired('bridge',1),0]
        self.assertEqual(devices.call('devices'),[])
        self.assertTrue(self.closed.wait(1))
        self.proc.kill.assert_called_once()
