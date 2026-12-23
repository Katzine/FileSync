import hashlib
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import devices
from engine import Entry, Plan, Row, execute


class ReplacementTests(unittest.TestCase):
    """Exercise the real Store retry logic with a phone held in memory."""
    def setUp(self):
        self.phone = {'song.mp3': b'original', '.filesync-new.mp3': b'new'}
        self.store = devices.Store('mtp://Phone/Internal')
        self.store.device_id = 'device-1'
        self.store.unchecked = True
        self.store.verify_contents = False
        self.ops = []
        self.log = []
        self.hook = lambda *args: None
        self.enterContext(patch('devices.call', side_effect=self.request))
        self.enterContext(patch('devices.RETRY_INTERVAL', 0))

    def request(self, op, cancel, **kw):
        self.assertEqual(kw['deviceId'], 'device-1')
        name = kw['path'].split('\\')[-1]
        self.ops.append((op, name))
        if op == 'rename':
            if kw['name'] in self.phone: raise FileExistsError('Destination already exists')
            self.phone[kw['name']] = self.phone.pop(name)
        elif op == 'delete-file':
            self.assertEqual(self.phone['song.mp3'], b'new')
            del self.phone[name]
        elif op == 'stat':
            if name not in self.phone: return None
            return dict(directory=False, size=len(self.phone[name]), mtime=1)
        elif op == 'download':
            Path(kw['local']).write_bytes(self.phone[name])
        elif op == 'metadata':
            return [dict(name=f, directory=False, size=len(data), mtime=1) for f,data in self.phone.items()]
        else: self.fail(op)
        self.hook(op, name, kw)
        return True

    def publish(self, validate=None):
        self.store.publish('.filesync-new.mp3', 'song.mp3', Entry(8, 1000000, ''),
                           lambda: hashlib.sha256(b'new').hexdigest(), self.log.append,
                           validate=validate)

    def test_original_still_exists_until_verified(self):
        def verify():
            self.assertCountEqual(self.phone.values(), [b'original', b'new'])
        self.publish(verify)
        self.assertEqual(self.phone, {'song.mp3': b'new'})
        self.assertEqual([op for op, _ in self.ops], ['rename', 'rename', 'delete-file'])
        self.assertIn('.filesync-old-', self.log[0])

    def test_cancel_between_renames_restores_original(self):
        def cancel(op, name, kw):
            if name == 'song.mp3': self.store.cancel.set()
            if name.startswith('.filesync-old-'): self.assertLessEqual(kw['request_timeout'], 4)
        self.hook = cancel
        with self.assertRaisesRegex(InterruptedError, 'Restored the original'):
            self.publish()
        self.assertEqual(self.phone['song.mp3'], b'original')
        self.assertNotIn('delete-file', [op for op, _ in self.ops])

    def test_lost_replies_for_all_three_mutations(self):
        def lose_reply(op, name, kw):
            if op in ('rename', 'delete-file'): raise devices.DeviceError('Lost reply')
        self.hook = lose_reply
        self.publish()
        self.assertEqual(self.phone, {'song.mp3': b'new'})
        self.assertEqual(sum(op == 'rename' for op, _ in self.ops), 2)
        self.assertEqual(sum(op == 'delete-file' for op, _ in self.ops), 1)

    def test_no_overwrite_if_another_file_appears_during_replacement(self):
        def other_writer(op, name, kw):
            if name == 'song.mp3': self.phone[name] = b'external'
        self.hook = other_writer
        with self.assertRaisesRegex(RuntimeError, 'Recovery could not be confirmed'):
            self.publish()
        self.assertEqual(self.phone['song.mp3'], b'external')
        self.assertIn(b'original', self.phone.values())
        self.assertNotIn('delete-file', [op for op, _ in self.ops])

    def test_changed_rollback_does_not_attempt_repair_by_name(self):
        transport = self.store.raw
        def changed(op, rel='', **kwargs):
            if op == 'rename' and rel == '.filesync-new.mp3':
                raise devices.PhoneItemChanged('Ambiguous original')
            return transport(op, rel, **kwargs)
        with patch.object(self.store, 'raw', changed):
            with self.assertRaisesRegex(RuntimeError, 'Ambiguous original'):
                self.publish()
        self.assertEqual(self.ops, [('rename', 'song.mp3')])
        self.assertIn('.filesync-old-', self.log[-1])
        self.assertIn('.filesync-new.mp3', self.log[-1])
        self.assertCountEqual(self.phone.values(), [b'original', b'new'])

    def test_failed_verification_preserves_both_files_and_records_recovery_path(self):
        with self.assertRaisesRegex(RuntimeError, 'failed verification'):
            self.publish(Mock(side_effect=RuntimeError('failed verification')))
        old = next(key for key in self.phone if key.startswith('.filesync-old-'))
        self.assertIn(old, self.log[-1])
        self.assertEqual(self.phone[old], b'original')

    def test_scan_omits_only_owned_temporary_names_even_without_exclusions(self):
        self.phone['.filesync-' + 'b'*32 + '.mp3'] = b'partial'
        self.phone['.filesync-old-' + 'a'*32] = b'old'
        with patch.object(self.store, 'meta', return_value={'directory': True}):
            files = devices.scan(self.store, [])
        self.assertEqual(set(files), {'song.mp3', '.filesync-new.mp3'})
        self.assertEqual(len(self.phone), 4)

    def test_truncated_download_never_replaces_local_file(self):
        with tempfile.TemporaryDirectory() as root:
            local = Path(root)/'left'
            local.mkdir()
            target = local/'song.mp3'
            target.write_bytes(b'original')
            row = Row(target.name, Entry(8,0,''), Entry(18,0,''), 'Different', 'Copy ←')
            plan = Plan(str(local), self.store.root, 'Two-way merge', 'Size', [row],
                        {self.store.root: self.store.device_id})
            with self.assertRaisesRegex(RuntimeError, 'download size'):
                execute(plan, Path(root)/'versions', unchecked=True)
            self.assertEqual(target.read_bytes(), b'original')

    def test_cancelled_park_while_offline_exposes_recovery_name(self):
        def disconnect(op, name, kw):
            if name == 'song.mp3':
                self.store.cancel.set()
                raise devices.DeviceError('Lost connection')
        self.hook = disconnect
        raw = devices.Store.raw
        def offline(store, *args, **kw):
            if store is not self.store: raise devices.DeviceError('Still disconnected')
            return raw(store, *args, **kw)
        with patch.object(devices.Store, 'raw', offline):
            with self.assertRaisesRegex(InterruptedError, 'filesync-old-'):
                self.publish()
        self.assertIn(b'original', self.phone.values())
        self.assertIn('Still disconnected', self.log[-1])


if __name__ == '__main__': unittest.main()
