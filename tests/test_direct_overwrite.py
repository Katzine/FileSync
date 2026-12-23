import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import devices
from engine import Entry, Plan, Row, metadata


class DirectOverwriteTests(unittest.TestCase):
    """Use the real synchronization pipeline with an in-memory, pinned phone."""

    root = 'mtp://S24/Internal'
    name = 'song.mp3'
    new = b'new music'
    old = b'older song'

    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pc = base / 'pc'
        self.pc.mkdir()
        self.versions = base / 'versions'
        self.phone = {self.name: self.old}
        self.cancel = threading.Event()
        self.ops = []
        self.behavior = 'success'
        self.enterContext(patch.dict(os.environ, {'LOCALAPPDATA': str(base / 'appdata')}))
        self.enterContext(patch('devices.call', side_effect=self.bridge))
        self.enterContext(patch('devices.RETRY_INTERVAL', 0))

    def bridge(self, op, cancel=None, **args):
        if op == 'devices':
            self.assertEqual(self.behavior, 'unpinned')
            self.ops.append(op)
            return [dict(name='S24', id='pinned-s24')]
        if args['device'] == 'Source':
            self.assertEqual(args['deviceId'], 'pinned-source')
            self.assertEqual(op, 'download')
            self.assertEqual(args['path'], r'\Internal\song.mp3')
            self.ops.append(op)
            Path(args['local']).write_bytes(self.new)
            return True
        self.assertEqual(args['deviceId'], 'pinned-s24')
        self.assertEqual(args['device'], 'S24')
        path = args['path']
        self.assertTrue(path == r'\Internal' or path.startswith('\\Internal\\'))
        name = path.split('\\')[-1]
        self.ops.append(op)
        if op == 'overwrite':
            self.assertIn(name, self.phone)
            self.assertEqual(args['expectedSize'], len(self.phone[name]))
            self.assertEqual(Path(args['local']), self.pc / name)
            if self.behavior == 'unsupported':
                return False
            if self.behavior == 'not_started' and self.ops.count('overwrite') == 1:
                raise devices.OverwriteNotStarted('No storage session')
            if self.behavior == 'changed':
                raise devices.PhoneItemChanged('Different file at destination')
            payload = Path(args['local']).read_bytes()
            if self.behavior in ('lost', 'corrupt', 'offline'):
                self.assertEqual(self.ops.count(op), 1, 'Replayed an uncertain overwrite')
                self.phone[name] = b'!' * len(payload) if self.behavior == 'corrupt' else payload
                raise devices.DeviceError('Lost reply after overwrite')
            self.phone[name] = payload
            if self.behavior == 'missing_ack':
                return None
            if self.behavior == 'cancel':
                self.cancel.set()
        elif op == 'stat':
            if self.behavior == 'offline' and self.ops.count('stat') == 1:
                raise devices.DeviceError('Phone still reconnecting')
            if path == r'\Internal':
                return dict(directory=True, size=0, mtime=0)
            if name not in self.phone:
                return None
            return dict(directory=False, size=len(self.phone[name]), mtime=1)
        elif op == 'download':
            Path(args['local']).write_bytes(self.phone[name])
        elif op == 'upload':
            self.assertNotIn(name, self.phone)
            self.assertTrue(name.startswith('.filesync-'))
            self.phone[name] = Path(args['local']).read_bytes()
        elif op == 'rename':
            self.assertNotIn(args['name'], self.phone)
            self.phone[args['name']] = self.phone.pop(name)
        elif op == 'delete-file':
            self.assertTrue(name.startswith('.filesync-old-'))
            self.assertEqual(self.phone[self.name], self.new)
            del self.phone[name]
        else:
            self.fail('Unexpected phone operation: ' + op)
        return True

    def sync(self, *, backups=False, unchecked=True, phone_left=False, names=None):
        rows = []
        for name in names or [self.name]:
            source = self.pc / name
            source.write_bytes(self.new)
            local = metadata(source)
            target = Entry(len(self.phone[name]), 1_000_000, '') if name in self.phone else None
            if phone_left:
                rows.append(Row(name, target, local, 'Different' if target else 'Right only', 'Copy ←'))
            else:
                rows.append(Row(name, local, target, 'Different' if target else 'Left only', 'Copy →'))
        left, right = (self.root, str(self.pc)) if phone_left else (str(self.pc), self.root)
        ids = {} if self.behavior == 'unpinned' else {self.root: 'pinned-s24'}
        plan = Plan(left, right, 'Two-way merge', 'Size', rows, ids)
        return devices.execute_devices(plan, self.versions, self.cancel, lambda _: None,
                                       keep_backups=backups, verify_contents=not unchecked, unchecked=unchecked)

    def test_fast_replacement_uses_one_direct_request(self):
        for phone_left in (False, True):
            with self.subTest(phone_left=phone_left):
                self.ops.clear()
                self.phone[self.name] = self.old
                self.sync(phone_left=phone_left)
                self.assertEqual(self.ops, ['overwrite'])
                self.assertEqual(self.phone, {self.name: self.new})
                self.assertFalse(self.versions.exists())

    def test_unsupported_phone_falls_back_to_staged_replacement(self):
        self.behavior = 'unsupported'
        self.sync()
        self.assertEqual(self.ops, ['overwrite', 'upload', 'rename', 'rename', 'delete-file'])
        self.assertEqual(self.phone, {self.name: self.new})

    def test_new_file_skips_overwrite(self):
        self.phone.clear()
        self.sync()
        self.assertEqual(self.ops, ['upload', 'rename'])
        self.assertEqual(self.phone, {self.name: self.new})

    def test_unpinned_phone_never_starts_a_direct_overwrite(self):
        self.behavior = 'unpinned'
        self.phone['second.mp3'] = self.old
        self.sync(names=[self.name, 'second.mp3'])
        self.assertEqual(self.ops, ['devices'] + ['upload', 'rename', 'rename', 'delete-file'] * 2)
        self.assertEqual(self.phone, {self.name: self.new, 'second.mp3': self.new})

    def test_backup_keeps_staged_replacement(self):
        _, session = self.sync(backups=True)
        self.assertEqual(self.ops, ['download', 'upload', 'rename', 'rename', 'delete-file'])
        self.assertEqual((Path(session) / 'right' / self.name).read_bytes(), self.old)
        self.assertEqual(self.phone, {self.name: self.new})

    def test_verified_replacement_never_edits_in_place(self):
        self.sync(unchecked=False)
        self.assertNotIn('overwrite', self.ops)
        self.assertIn('upload', self.ops)
        self.assertEqual(self.phone, {self.name: self.new})

    def test_download_only_replaces_the_local_file(self):
        local = self.pc / self.name
        local.write_bytes(self.new)
        row = Row(self.name, metadata(local), Entry(len(self.old), 1_000_000, ''), 'Different', 'Copy ←')
        plan = Plan(str(self.pc), self.root, 'Two-way merge', 'Size', [row], {self.root: 'pinned-s24'})
        devices.execute_devices(plan, self.versions, self.cancel, lambda _: None,
                                keep_backups=False, verify_contents=False, unchecked=True)
        self.assertEqual(self.ops, ['download'])
        self.assertEqual(local.read_bytes(), self.old)
        self.assertEqual(self.phone, {self.name: self.old})

    def test_phone_to_phone_copy_keeps_staging(self):
        source = 'mtp://Source/Internal'
        row = Row(self.name, Entry(len(self.new), 1_000_000, ''), Entry(len(self.old), 1_000_000, ''),
                  'Different', 'Copy →')
        plan = Plan(source, self.root, 'Two-way merge', 'Size', [row],
                    {source: 'pinned-source', self.root: 'pinned-s24'})
        devices.execute_devices(plan, self.versions, self.cancel, lambda _: None,
                                keep_backups=False, verify_contents=False, unchecked=True)
        self.assertEqual(self.ops, ['download', 'upload', 'rename', 'rename', 'delete-file'])
        self.assertEqual(self.phone, {self.name: self.new})

    def test_reconnect_before_any_write_can_retry(self):
        self.behavior = 'not_started'
        self.sync()
        self.assertEqual(self.ops, ['overwrite', 'overwrite'])
        self.assertEqual(self.phone, {self.name: self.new})

    def test_lost_reply_reconciles_by_content_without_replaying(self):
        self.behavior = 'lost'
        self.sync()
        self.assertEqual(self.ops, ['overwrite', 'stat', 'download', 'stat'])
        self.assertEqual(self.phone, {self.name: self.new})

    def test_reconnecting_phone_retries_the_read_only(self):
        self.behavior = 'offline'
        self.sync()
        self.assertEqual(self.ops, ['overwrite', 'stat', 'stat', 'download', 'stat'])
        self.assertEqual(self.phone, {self.name: self.new})

    def test_missing_ack_is_not_unsupported(self):
        self.behavior = 'missing_ack'
        self.sync()
        self.assertEqual(self.ops, ['overwrite', 'stat', 'download', 'stat'])
        self.assertEqual(self.phone, {self.name: self.new})

    def test_identity_change_is_not_an_unsupported_device(self):
        self.behavior = 'changed'
        with self.assertRaises(RuntimeError):
            self.sync()
        self.assertEqual(self.ops, ['overwrite'])
        self.assertEqual(self.phone, {self.name: self.old})

    def test_corrupt_same_length_result_stops_without_fallback(self):
        self.behavior = 'corrupt'
        with self.assertRaisesRegex(RuntimeError, 'Content'):
            self.sync()
        self.assertEqual(self.ops, ['overwrite', 'stat', 'download', 'stat'])
        self.assertEqual(self.phone, {self.name: b'!' * len(self.new)})
        self.assertEqual((self.pc / self.name).read_bytes(), self.new)

    def test_cancel_during_overwrite_prevents_next_row(self):
        self.behavior = 'cancel'
        self.phone['second.mp3'] = self.old
        with self.assertRaises(InterruptedError):
            self.sync(names=[self.name, 'second.mp3'])
        self.assertEqual(self.ops, ['overwrite'])
        self.assertEqual(self.phone, {self.name: self.new, 'second.mp3': self.old})


if __name__ == '__main__':
    unittest.main()
