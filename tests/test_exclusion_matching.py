import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from engine import compare


class ExclusionMatchingTests(unittest.TestCase):
    def test_quoted_paths_are_literal_and_relative_to_each_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            left, right = Path(tmp)/'left', Path(tmp)/'right'
            for root in (left, right):
                (root/'Art').mkdir(parents=True)
                for name in ('Cover [2];A.jpg', 'Cover 2;A.jpg', 'Art/Cover [2];A.jpg',
                             'Art/Thumb [1].jpg', 'Art/Thumb 1.jpg', 'Art/old.TMP'):
                    (root/name).touch()
            plan = compare(left, right, method='Size',
                           exclude='"cover [2];a.jpg"; *.tmp; "art/Thumb [1].jpg"')
            self.assertEqual({r.path for r in plan.rows}, {
                'Art', 'Art/Cover [2];A.jpg', 'Cover 2;A.jpg', 'Art/Thumb 1.jpg'})

    def test_phone_skips_excluded_subtree_and_keeps_same_basename_elsewhere(self):
        def invoke(op, rel=''):
            if op == 'stat':
                return dict(directory=True)
            self.assertEqual(op, 'metadata')
            if not rel:
                return [dict(name='Cache; thumbnails', directory=True),
                        dict(name='Album', directory=True),
                        dict(name='Thumb.jpg', directory=False, size=1, mtime=0)]
            self.assertEqual(rel, 'Album', 'Should never enumerate the excluded folder')
            return [dict(name=name, directory=False, size=1, mtime=0)
                    for name in ('Thumb.jpg', 'draft.tmp', 'Cover [2];A.jpg')]

        with tempfile.TemporaryDirectory() as local, patch('devices.Store.invoke', side_effect=invoke):
            plan = compare(local, 'mtp://Phone/Internal', method='Size',
                           exclude='*.tmp; "cache; thumbnails"; "thumb.jpg"; "album/cover [2];a.jpg"')
            self.assertEqual([r.path for r in plan.rows], ['Album', 'Album/Thumb.jpg'])
