import sys,tempfile,unittest,threading
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import engine,devices

class ComparePerformanceTests(unittest.TestCase):
    def test_same_exclusions_and_case_insensitive_conflicts_on_both_backends(self):
        with tempfile.TemporaryDirectory() as tmp:
            left=Path(tmp)/'left';right=Path(tmp)/'right'
            (left/'Album'/'Nested').mkdir(parents=True)
            (left/'Album'/'Nested'/'song.mp3').touch()
            (left/'Album'/'Nested'/'other.TmP').touch()
            (left/'Album'/'off.mp3').touch()
            (left/'Album extra').mkdir()
            (left/'Album extra'/'song.mp3').touch()
            right.mkdir();(right/'album').touch()
            args=(str(left),str(right),'Two-way merge','Size',r'*.tmp;album\OFF.MP3',threading.Event())
            local=engine.compare(*args)
            portable=devices.compare_devices(*args)
            self.assertEqual(local.rows,portable.rows)
            self.assertEqual({r.path:r.status for r in local.rows},{
                'Album':'Type conflict','Album/Nested':'Parent conflict',
                'Album/Nested/song.mp3':'Parent conflict','Album extra':'Left only',
                'Album extra/song.mp3':'Left only'})
            self.assertEqual([r.action for r in local.rows if 'conflict' in r.status],['Skip']*3)

    def test_equivalent_phone_paths_rejected_before_scan(self):
        with patch('devices.scan',side_effect=AssertionError('Should not read overlapping roots')):
            with self.assertRaisesRegex(ValueError,'overlap'):
                engine.compare('mtp://Phone/Internal/%4dusic','mtp://Phone/Internal/Music')

    def test_phone_exclusions_match_subtree_and_basename(self):
        store=devices.Store('mtp://Phone/Internal')
        def invoke(op,rel=''):
            if op=='stat':return dict(directory=True)
            if not rel:return [dict(name='Folder',directory=True),dict(name='.git',directory=True)]
            self.assertEqual(rel,'Folder')
            return [dict(name=n,directory=False,size=1,mtime=0) for n in ['one.mp3','skip.TMP','two.mp3']]
        with patch.object(store,'invoke',side_effect=invoke):
            self.assertEqual(list(devices.scan(store,['.git','*.tmp',r'folder\TWO.MP3'])),['folder','folder/one.mp3'])

    def test_metadata_compare_never_hashes_file_contents(self):
        with tempfile.TemporaryDirectory() as tmp:
            l=Path(tmp)/'l';r=Path(tmp)/'r';l.mkdir();r.mkdir()
            (l/'a').write_bytes(b'123');(r/'a').write_bytes(b'456')
            with patch('engine.fingerprint',side_effect=AssertionError('Unexpected content read')):
                engine.compare(l,r,method='Time and size')
    def test_content_reads_only_matching_sizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            l=Path(tmp)/'l';r=Path(tmp)/'r';l.mkdir();r.mkdir()
            (l/'missing').write_bytes(b'123')
            (l/'different').write_bytes(b'123');(r/'different').write_bytes(b'4567')
            with patch('engine.fingerprint',side_effect=AssertionError('Unexpected content read')):
                plan=engine.compare(l,r,method='Content')
            self.assertEqual([x.status for x in plan.rows],['Different','Left only'])
    def test_phone_scan_batches_metadata_and_never_downloads(self):
        store=devices.Store('mtp://Phone/Internal');store.device_id='phone-id'
        rows=[dict(name=str(i)+'.mp3',directory=False,size=100,mtime=1000) for i in range(1000)]
        def invoke(op,rel=''):
            if op=='stat':return {'directory':True}
            if op=='metadata':return rows
            raise AssertionError('Unexpected '+op)
        with patch.object(store,'invoke',side_effect=invoke) as calls,patch.object(store,'fp',side_effect=AssertionError('Unexpected download')):
            result=devices.scan(store,[])
            self.assertEqual(len(result),1000)
            self.assertEqual(calls.call_count,2)
    def test_fast_preview_sync_verifies_content_before_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);l=base/'l';r=base/'r';l.mkdir();r.mkdir()
            (l/'a').write_bytes(b'new');(r/'a').write_bytes(b'older')
            plan=engine.compare(l,r,method='Time and size')
            self.assertEqual(plan.rows[0].left.digest,'')
            _,backup=engine.execute(plan,base/'backup')
            self.assertEqual((r/'a').read_bytes(),b'new')
            self.assertEqual((Path(backup)/'right/a').read_bytes(),b'older')
    def test_phone_metadata_preview_executor_hydrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);l=base/'l';r=base/'r';l.mkdir();r.mkdir()
            (l/'a').write_bytes(b'new');(r/'a').write_bytes(b'older')
            plan=devices.compare_devices(str(l),str(r),'Update','Time and size','',threading.Event())
            devices.execute_devices(plan,base/'backup',threading.Event(),lambda _:None)
            self.assertEqual((r/'a').read_bytes(),b'new')

    def test_sync_reuses_verified_source_and_checks_metadata_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);l=base/'l';r=base/'r';l.mkdir();r.mkdir()
            for name in ('a','b'):(l/name).write_bytes(b'new')
            plan=devices.compare_devices(str(l),str(r),'Two-way merge','Time and size','',threading.Event())
            reads=[];messages=[];original=devices.Store.get
            def get(store,rel,local):
                reads.append((store.root,rel));return original(store,rel,local)
            with patch.object(devices.Store,'get',get):
                devices.execute_devices(plan,base/'backup',threading.Event(),messages.append)
            self.assertEqual(reads,[(str(l),'a'),(str(l),'b')])
            self.assertTrue(messages[0].startswith('Checking file metadata:'))
            self.assertLess(messages.index('Copy →  a'),messages.index('Verifying selected file: b'))
    def test_sync_content_change_still_rejected_even_with_same_metadata(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);l=base/'l';r=base/'r';l.mkdir();r.mkdir()
            (l/'a').write_bytes(b'new');(r/'a').write_bytes(b'old')
            plan=devices.compare_devices(str(l),str(r),'Update','Content','',threading.Event())
            stamp=(l/'a').stat().st_mtime_ns
            (l/'a').write_bytes(b'bad');os.utime(l/'a',ns=(stamp,stamp))
            with self.assertRaisesRegex(RuntimeError,'Folder changed'):
                devices.execute_devices(plan,base/'backup',threading.Event(),lambda _:None)
            self.assertEqual((r/'a').read_bytes(),b'old')

if __name__=='__main__':unittest.main()
