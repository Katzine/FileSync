import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import devices
import engine


class LocalSafeguards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.left, self.right, self.backups = base / 'left', base / 'right', base / 'versions'
        self.left.mkdir()
        self.right.mkdir()
        self.source = self.left / 'song'
        self.target = self.right / 'song'
        self.source.write_bytes(b'new music')
        self.cancel = threading.Event()

    def plan(self):
        return engine.compare(self.left, self.right, method='Size')

    def test_unsafe_windows_aliases_cannot_be_used_for_local_destinations(self):
        for name in ('../other', 'folder/../outside', 'song.mp3:stream', 'song.mp3.', 'NUL.txt'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                engine.safe_path(self.left, name)

    def test_broken_junction_is_never_used_as_a_target(self):
        # Junctions exercise real reparse-point attributes on Windows without
        # requiring the symbolic-link creation privilege.
        import _winapi
        other = self.right/'other'
        other.mkdir()
        _winapi.CreateJunction(str(other),str(self.target))
        try:
            other.rmdir()
            self.assertFalse(self.target.exists())
            with self.assertRaisesRegex(ValueError,'Links'):
                engine.safe_path(self.right, 'song')
        finally:
            self.target.rmdir()

    def test_fast_creation_preserves_file_added_after_compare(self):
        plan = self.plan()
        self.target.write_bytes(b'created after compare')
        with self.assertRaisesRegex(RuntimeError, 'Destination appeared'):
            engine.execute(plan, self.backups, unchecked=True)
        self.assertEqual(self.target.read_bytes(), b'created after compare')
        self.assertEqual(list(self.right.iterdir()), [self.target])

    def test_creation_race_after_final_check_preserves_other_writer(self):
        original = engine.commit_local

        def concurrent_write(tmp, dst, **kwargs):
            dst.write_bytes(b'other writer')
            original(tmp, dst, **kwargs)

        for backend in ('fast', 'local', 'device'):
            with self.subTest(backend=backend):
                self.target.unlink(missing_ok=True)
                plan = self.plan()
                with patch('engine.commit_local', side_effect=concurrent_write):
                    with self.assertRaisesRegex(RuntimeError, 'Destination appeared'):
                        if backend == 'device':
                            devices.execute_devices(plan, self.backups, self.cancel, lambda _: None)
                        else:
                            engine.execute(plan, self.backups, unchecked=backend == 'fast')
                self.assertEqual(self.target.read_bytes(), b'other writer')
                self.assertEqual(list(self.right.iterdir()), [self.target])

    def test_fast_short_backup_blocks_delete_and_replace(self):
        self.target.write_bytes(b'old music to preserve')
        for action in ('Remove right', 'Copy →'):
            with self.subTest(action=action):
                plan = self.plan()
                plan.rows[0].action = action
                with patch.object(devices.Store, 'get', side_effect=lambda rel, dst: dst.write_bytes(b'old')):
                    with self.assertRaisesRegex(RuntimeError, 'Backup size'):
                        engine.execute(plan, self.backups, unchecked=True)
                self.assertEqual(self.target.read_bytes(), b'old music to preserve')

    def test_cancel_during_backup_keeps_original(self):
        self.target.write_bytes(b'keep this file')
        copy = shutil.copy2

        def cancel_at_end(src, dst):
            copy(src, dst)
            self.cancel.set()

        for fast in (True, False):
            with self.subTest(fast=fast):
                self.cancel.clear()
                plan = self.plan()
                plan.rows[0].action = 'Remove right'
                with patch('shutil.copy2', side_effect=cancel_at_end):
                    with self.assertRaises(InterruptedError):
                        engine.execute(plan, self.backups, self.cancel, unchecked=fast)
                self.assertEqual(self.target.read_bytes(), b'keep this file')

    def test_cancel_prevents_local_directory_removal(self):
        self.target.mkdir()
        store = devices.Store(self.right, self.cancel)
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            store.remove('song', True)
        self.assertTrue(self.target.is_dir())


if __name__ == '__main__':
    unittest.main()
