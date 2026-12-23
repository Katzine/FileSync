import sys, unittest, tempfile, threading
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import devices
from engine import compare

class DeviceTests(unittest.TestCase):
    def test_uri_roundtrip(self):
        name="Katzine's S24"
        self.assertEqual(devices.split(devices.uri(name,'Internal storage/Music')), (name,'\\Internal storage\\Music'))
    def test_reject_traversal(self):
        with self.assertRaises(ValueError):devices.split('mtp://Phone/Internal/%2E%2E')
    def test_newly_connected_phone_is_discovered(self):
        with patch('devices.call',side_effect=[[],[dict(name='Phone',id='one')],[]]):
            self.assertFalse(any(x['kind']=='Phone' for x in devices.locations()))
            self.assertTrue(any(x['name']=='Phone' for x in devices.locations()))
            self.assertFalse(any(x['kind']=='Phone' for x in devices.locations()))
    def test_phone_storage_navigation(self):
        with patch('devices.call',return_value=[dict(name='Internal storage',directory=True),dict(name='file',directory=False)]):
            items=devices.children(devices.uri('Phone'))
            self.assertEqual(len(items),1)
            self.assertEqual(devices.split(items[0]['path']),('Phone','\\Internal storage'))
    def test_phone_overlap_rejected(self):
        with self.assertRaises(ValueError):compare('mtp://Phone/Internal','mtp://Phone/Internal/sub')
    def test_disconnect_propagates(self):
        with patch('devices.call',side_effect=RuntimeError('Disconnected')):
            with self.assertRaisesRegex(RuntimeError,'Disconnected'):devices.Store('mtp://Phone/Internal').meta()
    def test_device_transfer_engine_with_temporary_stores(self):
        # Exercise the portable-device planner/executor using a filesystem transport.
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);left=base/'left';right=base/'right';left.mkdir();right.mkdir()
            (left/'test').write_text('new');(right/'test').write_text('old')
            p=devices.compare_devices(str(left),str(right),'Update','Content','',threading.Event())
            log,backup=devices.execute_devices(p,base/'backup',threading.Event(),lambda _:None)
            self.assertEqual((right/'test').read_text(),'new')
            self.assertEqual((Path(backup)/'right/test').read_text(),'old')

if __name__=='__main__':unittest.main(verbosity=2)
