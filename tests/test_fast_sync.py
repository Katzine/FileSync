import sys, tempfile, threading, shutil, unittest, os
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import devices
from engine import Entry,Row,Plan,fingerprint

class FastSyncTests(unittest.TestCase):
    def transfer(self,verify=False,existing=False,keep=True,stats=None,change_target=False,unchecked=False):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);left=base/'left';phone=base/'phone';left.mkdir();phone.mkdir()
            (left/'song').write_bytes(b'new music')
            if existing:(phone/'song').write_bytes(b'old music')
            downloads=[]
            def meta(p):
                if not p.exists():return None
                return dict(directory=p.is_dir(),size=p.stat().st_size,mtime=p.stat().st_mtime_ns//1000000)
            def bridge(op,cancel=None,**kw):
                if op=='devices':return [dict(name='Phone',id='id')]
                p=phone.joinpath(*kw['path'].strip('\\').split('\\')[1:])
                if op=='stat':
                    if stats is not None and p!=phone:stats.append(p.name)
                    return meta(p)
                if op=='download':downloads.append(p.name);shutil.copy2(p,kw['local']);return True
                if op=='overwrite':return False  # Test the fallback on a phone without direct editing.
                if op=='upload':
                    shutil.copy2(kw['local'],p)
                    if change_target:(phone/'song').write_bytes(b'changed externally during upload')
                    return True
                if op=='rename':p.rename(p.with_name(kw['name']));return True
                if op=='delete-file':p.unlink();return True
                raise AssertionError(op)
            with patch('devices.call',side_effect=bridge),patch.dict(os.environ,{'LOCALAPPDATA':str(base)}):
                right=devices.Store('mtp://Phone/Internal').snapshot('song')
                if stats is not None:stats.clear()
                a=fingerprint(left/'song');a=Entry(a.size,a.mtime,'')
                plan=Plan(str(left),'mtp://Phone/Internal','Two-way merge','Time and size',[Row('song',a,right,'Different','Copy →')],{'mtp://Phone/Internal':'id'})
                with ExitStack() as checks:
                    if not verify:checks.enter_context(patch('devices.fingerprint',side_effect=AssertionError('Fast mode must not hash')) )
                    _,backup=devices.execute_devices(plan,base/'backups',threading.Event(),lambda _:None,verify_contents=verify,keep_backups=keep,unchecked=unchecked)
            self.assertEqual((phone/'song').read_bytes(),b'new music')
            self.assertEqual([p.name for p in phone.iterdir()],['song'])
            if existing and keep:self.assertEqual((Path(backup)/'right/song').read_bytes(),b'old music')
            return downloads
    def test_fast_new_upload_needs_no_download(self):
        self.assertEqual(self.transfer(),[])
    def test_fast_overwrite_downloads_only_backup(self):
        self.assertEqual(self.transfer(existing=True),['song'])
    def test_verified_upload_downloads_for_content_check(self):
        self.assertGreater(len(self.transfer(verify=True)),0)
    def test_transport_cancel_closes_helper(self):
        event=threading.Event();event.set()
        session=devices.BridgeSession()
        with self.assertRaises(InterruptedError):session.request('devices',event,None)
        self.assertIsNone(session.proc)

    def test_fast_local_copies_and_backs_up_without_hashing(self):
        import engine
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);l=base/'l';r=base/'r';l.mkdir();r.mkdir()
            (l/'song').write_bytes(b'new music');(r/'song').write_bytes(b'old')
            plan=engine.compare(l,r,method='Time and size')
            with patch('engine.fingerprint',side_effect=AssertionError('Unexpected hash')):
                _,backup=engine.execute(plan,base/'backup',verify_contents=False)
            self.assertEqual((r/'song').read_bytes(),b'new music')
            self.assertEqual((Path(backup)/'right/song').read_bytes(),b'old')
    def test_fast_starts_first_copy_before_inspecting_later_missing_file(self):
        import engine
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);l=base/'l';r=base/'r';l.mkdir();r.mkdir()
            for name in ('a','b'):(l/name).write_bytes(b'new')
            plan=engine.compare(l,r,method='Time and size');(l/'b').unlink()
            with self.assertRaisesRegex(FileNotFoundError,'File not found: b'):
                engine.execute(plan,base/'backup',verify_contents=False)
            self.assertEqual((r/'a').read_bytes(),b'new')
            self.assertFalse((r/'b').exists())
    def test_local_destination_preserved_if_source_changes_during_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);src=base/'source';src.write_bytes(b'new');dest=base/'dest';dest.mkdir()
            (dest/'file').write_bytes(b'old');store=devices.Store(dest)
            original=shutil.copy2
            def changed(source,target):
                result=original(source,target);src.write_bytes(b'changed source');return result
            with patch('devices.shutil.copy2',side_effect=changed):
                with self.assertRaisesRegex(RuntimeError,'changed during copying'):store.put('file',src)
            self.assertEqual((dest/'file').read_bytes(),b'old')

    def test_parent_folders_checked_once_per_connection(self):
        store=devices.Store('mtp://Phone/Internal')
        with patch.object(store,'meta',return_value={'directory':True}) as meta:
            store.mkdir('Music/Albums');store.mkdir('Music/Albums')
            self.assertEqual(meta.call_count,2)
    def test_parent_cache_cleared_on_disconnect(self):
        store=devices.Store('mtp://Phone/Internal');store.known_directories.add('Music')
        with patch.object(store.cancel,'wait',return_value=False),patch.object(store,'check'),patch('devices.RETRY_INTERVAL',0):
            operation=iter([devices.DeviceError('disconnect'),True])
            def attempt():
                result=next(operation)
                if isinstance(result,Exception):raise result
                return result
            self.assertTrue(store.recover(attempt))
        self.assertEqual(store.known_directories,set())

    def test_fast_no_backup_limits_metadata_requests(self):
        for existing in (False,True):
            with self.subTest(existing=existing):
                stats=[]
                self.assertEqual(self.transfer(existing=existing,keep=False,stats=stats),[])
                self.assertEqual(len(stats),4)
    def test_fast_no_backup_rejects_destination_changed_during_upload(self):
        with self.assertRaisesRegex(RuntimeError,'Destination changed before replacement'):
            self.transfer(existing=True,keep=False,change_target=True)

    def test_unchecked_has_zero_routine_metadata_requests(self):
        for existing in (False,True):
            with self.subTest(existing=existing):
                stats=[]
                self.assertEqual(self.transfer(existing=existing,keep=False,stats=stats,unchecked=True),[])
                self.assertEqual(stats,[])
    def test_unchecked_keeps_optional_backup(self):
        self.assertEqual(self.transfer(existing=True,keep=True,unchecked=True),['song'])
    def test_unchecked_local_transfer_does_not_hash(self):
        import engine
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);left=base/'l';right=base/'r';left.mkdir();right.mkdir()
            (left/'file').write_bytes(b'new')
            plan=engine.compare(left,right,method='Size')
            with patch('devices.Store.snapshot',side_effect=AssertionError('No metadata validation')),patch('devices.fingerprint',side_effect=AssertionError('No hash')):
                engine.execute(plan,base/'backup',unchecked=True)
            self.assertEqual((right/'file').read_bytes(),b'new')
