import os,sys,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import engine,devices
class SizeOnlyTests(unittest.TestCase):
    def test_same_size_ignores_timestamps_and_different_contents_without_hashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            l=Path(tmp)/'l';r=Path(tmp)/'r';l.mkdir();r.mkdir()
            (l/'same').write_bytes(b'abc');(r/'same').write_bytes(b'xyz')
            os.utime(l/'same',(1600000000,1600000000));os.utime(r/'same',(1700000000,1700000000))
            (l/'different').write_bytes(b'1234');(r/'different').write_bytes(b'12345')
            with patch('engine.fingerprint',side_effect=AssertionError('No hashing')),patch('devices.Store.fp',side_effect=AssertionError('No download')):
                plans=[engine.compare(l,r,'Two-way merge','Size only'),devices.compare_devices(str(l),str(r),'Two-way merge','Size only','',threading.Event())]
            for plan in plans:
                rows={row.path:row for row in plan.rows}
                self.assertEqual(rows['same'].status,'Equal')
                self.assertEqual(rows['same'].action,'Skip')
                self.assertEqual(rows['different'].status,'Different')

    def test_independent_time_size_content_criteria(self):
        a=engine.Entry(3,10_000_000_000,'abc')
        same_size=engine.Entry(3,20_000_000_000,'xyz')
        same_time=engine.Entry(7,11_000_000_000,'xyz')
        same_content=engine.Entry(3,20_000_000_000,'abc')
        self.assertTrue(engine.entries_equal(a,same_size,'Size'))
        self.assertFalse(engine.entries_equal(a,same_size,'Time'))
        self.assertFalse(engine.entries_equal(a,same_size,'Content'))
        self.assertTrue(engine.entries_equal(a,same_time,'Time'))
        self.assertFalse(engine.entries_equal(a,same_time,'Size'))
        self.assertTrue(engine.entries_equal(a,same_content,'Content'))
        self.assertFalse(engine.entries_equal(engine.Entry(3,0,''),engine.Entry(3,0,''),'Time'))
