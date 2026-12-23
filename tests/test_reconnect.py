import sys, unittest, tempfile, threading
from pathlib import Path
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from devices import Store, DeviceError
from engine import Entry, fingerprint

class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.interval=patch('devices.RETRY_INTERVAL',0);self.interval.start()
        self.s=Store('mtp://Phone/Internal');self.s.device_id='original'
    def tearDown(self):self.interval.stop()
    def test_read_recovers_and_keeps_device_identity(self):
        updates=[];self.s.progress=updates.append
        with patch('devices.call',side_effect=[DeviceError('disconnect'),{'directory':True}]) as call:
            self.assertTrue(self.s.meta()['directory'])
            self.assertEqual(call.call_args.kwargs['deviceId'],'original')
        self.assertTrue(any('Waiting for storage access' in x and 'disconnect' in x for x in updates))
        self.assertTrue(any('storage available again' in x for x in updates))
    def test_cancel_during_reconnect(self):
        self.s.progress=lambda _:self.s.cancel.set()
        with patch.object(self.s,'raw',side_effect=DeviceError('offline')):
            with self.assertRaises(InterruptedError):self.s.meta()
    def test_timeout_is_bounded(self):
        with patch('devices.RECONNECT_SECONDS',0),patch.object(self.s,'raw',side_effect=DeviceError('offline')):
            with self.assertRaisesRegex(RuntimeError,'did not recover'):self.s.meta()
    def test_failed_download_restarts_without_partial_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/'download';attempts=[]
            def raw(*args,**kwargs):
                self.assertFalse(file.exists())
                attempts.append(1)
                file.write_bytes(b'partial' if len(attempts)==1 else b'complete')
                if len(attempts)==1:raise DeviceError('offline')
            with patch.object(self.s,'raw',side_effect=raw):self.s.get('file',file)
            self.assertEqual(file.read_bytes(),b'complete')
    def test_delete_acknowledgement_lost_does_not_repeat(self):
        original=Entry(4,1,'hash')
        with patch.object(self.s,'fp',side_effect=[original,original,None]),patch.object(self.s,'raw',side_effect=DeviceError('ack lost')) as raw:
            self.s.remove('file',False)
            self.assertEqual(raw.call_count,1)
    def test_delete_changed_file_is_rejected(self):
        original=Entry(4,1,'hash');changed=Entry(4,2,'different')
        with patch.object(self.s,'fp',side_effect=[original,original,changed]),patch.object(self.s,'raw',side_effect=DeviceError('offline')) as raw:
            with self.assertRaisesRegex(RuntimeError,'changed'):self.s.remove('file',False)
            self.assertEqual(raw.call_count,1)
    def test_mkdir_acknowledgement_lost(self):
        with patch.object(self.s,'meta',side_effect=[None,None,{'directory':True}]),patch.object(self.s,'raw',side_effect=DeviceError('ack lost')) as raw:
            self.s.mkdir('new')
            self.assertEqual(raw.call_count,1)
    def test_upload_acknowledgement_lost_verified_not_duplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/'file';f.write_bytes(b'complete');entry=fingerprint(f)
            with patch.object(self.s,'fp',side_effect=[None,entry]),patch.object(self.s,'raw',side_effect=DeviceError('ack lost')) as raw:
                self.s.put('.filesync-owned',f)
                self.assertEqual(raw.call_count,1)
    def test_partial_upload_only_retries_owned_staging_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/'file';f.write_bytes(b'complete')
            with patch.object(self.s,'fp',side_effect=[None,Entry(1,0,'partial')]),patch.object(self.s,'remove') as remove,patch.object(self.s,'raw',side_effect=[DeviceError('offline'),True]) as raw:
                self.s.put('.filesync-owned',f)
                remove.assert_called_once_with('.filesync-owned',False)
                self.assertEqual(raw.call_count,2)
    def test_rename_acknowledgement_lost_is_reconciled(self):
        entry=Entry(4,1,'hash')
        with patch.object(self.s,'fp',side_effect=[entry,None,None,entry]),patch.object(self.s,'raw',side_effect=DeviceError('ack lost')) as raw:
            self.s.commit('.filesync-owned','final','hash')
            self.assertEqual(raw.call_count,1)
    def test_rename_does_not_overwrite_changed_destination(self):
        entry=Entry(4,1,'hash')
        with patch.object(self.s,'fp',side_effect=[entry,None,entry,Entry(3,2,'other')]),patch.object(self.s,'raw',side_effect=DeviceError('offline')) as raw:
            with self.assertRaisesRegex(RuntimeError,'changed'):self.s.commit('.filesync-owned','final','hash')
            self.assertEqual(raw.call_count,1)

    def test_verified_rename_lost_ack_uses_content_reconciliation(self):
        entry=Entry(4,1,'hash');metadata=Entry(4,1,'')
        with patch.object(self.s,'snapshot',side_effect=[metadata,None]),patch.object(self.s,'fp',side_effect=[None,entry]) as fp,patch.object(self.s,'raw',side_effect=DeviceError('ack lost')) as raw:
            self.s.commit('.filesync-owned','final','hash',verified=entry)
            self.assertEqual(raw.call_count,1)
            self.assertEqual(fp.call_count,2)
    def test_verified_rename_rejects_metadata_change(self):
        entry=Entry(4,1,'hash')
        with patch.object(self.s,'snapshot',side_effect=[Entry(5,1,''),None]),patch.object(self.s,'raw') as raw:
            with self.assertRaisesRegex(RuntimeError,'changed'):
                self.s.commit('.filesync-owned','final','hash',verified=entry)
            raw.assert_not_called()

    def test_prechecked_delete_rechecks_after_uncertain_acknowledgement(self):
        entry=Entry(4,1,'hash')
        with patch.object(self.s,'checked',return_value=None) as checked,patch.object(self.s,'raw',side_effect=DeviceError('ack lost')) as raw:
            self.s.remove('file',False,entry,prechecked=True)
            raw.assert_called_once()
            checked.assert_called_once_with('file')

    def test_unchecked_rename_lost_ack_still_checks_content(self):
        self.s.unchecked=True
        entry=Entry(4,1,'hash')
        with patch.object(self.s,'fp',side_effect=[None,entry]) as fp,patch.object(self.s,'raw',side_effect=DeviceError('ack lost')) as raw:
            self.s.commit('.filesync-owned','final',lambda:'hash')
            raw.assert_called_once()
            self.assertEqual(fp.call_count,2)

if __name__=='__main__':unittest.main(verbosity=2)
