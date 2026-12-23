import sys,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from engine import compare,execute
from devices import execute_devices

class DeleteBackupTests(unittest.TestCase):
    def test_delete_both_sides_and_replace_with_optional_backups(self):
        for device_backend in (False,True):
            for keep in (False,True):
                with self.subTest(device_backend=device_backend,keep=keep),tempfile.TemporaryDirectory() as tmp:
                    base=Path(tmp);left=base/'left';right=base/'right';left.mkdir();right.mkdir()
                    (left/'old-left').write_text('left old');(right/'old-right').write_text('right old')
                    (left/'replace').write_text('new contents');(right/'replace').write_text('old contents')
                    plan=compare(left,right,mode='Two-way merge')
                    for row in plan.rows:
                        row.action={'old-left':'Remove left','old-right':'Remove right','replace':'Copy →'}[row.path]
                    with patch.dict('os.environ',{'LOCALAPPDATA':str(base/'appdata')}):
                        if device_backend:_,folder=execute_devices(plan,base/'backups',threading.Event(),lambda _:None,keep_backups=keep)
                        else:_,folder=execute(plan,base/'backups',keep_backups=keep)
                    self.assertFalse((left/'old-left').exists());self.assertFalse((right/'old-right').exists())
                    self.assertEqual((right/'replace').read_text(),'new contents')
                    session=Path(folder)
                    self.assertTrue((session/'operations.log').exists())
                    if keep:
                        self.assertEqual((session/'left/old-left').read_text(),'left old')
                        self.assertEqual((session/'right/old-right').read_text(),'right old')
                        self.assertEqual((session/'right/replace').read_text(),'old contents')
                    else:
                        self.assertEqual([p.name for p in session.rglob('*')],['operations.log'])
                        self.assertFalse((base/'backups').exists())

if __name__=='__main__':unittest.main()
