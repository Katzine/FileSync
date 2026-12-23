import sys, tempfile, unittest, threading, os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from engine import compare, execute

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.l=self.base/'left';self.r=self.base/'right';self.b=self.base/'versions'
        self.l.mkdir();self.r.mkdir()
    def tearDown(self):self.temp.cleanup()
    def write(self,root,name,text):
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text);return p
    def plan(self,mode='Update',exclude=''):return compare(self.l,self.r,mode,exclude=exclude)
    def test_update_and_backup(self):
        self.write(self.l,'nested/new','hello')
        self.write(self.l,'changed','new');self.write(self.r,'changed','old')
        self.write(self.r,'keep','keep')
        log,folder=execute(self.plan(),self.b)
        self.assertEqual((self.r/'nested/new').read_text(),'hello')
        self.assertEqual((self.r/'changed').read_text(),'new')
        self.assertEqual((Path(folder)/'right/changed').read_text(),'old')
        self.assertTrue((self.r/'keep').exists())
    def test_mirror_archives_removals(self):
        self.write(self.r,'old/sub/file','old')
        log,folder=execute(self.plan('Mirror'),self.b)
        self.assertFalse((self.r/'old').exists())
        self.assertEqual((Path(folder)/'right/old/sub/file').read_text(),'old')
    def test_content_detects_same_size_and_time(self):
        a=self.write(self.l,'file','abc');b=self.write(self.r,'file','xyz')
        st=a.stat();os.utime(b,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.assertEqual(self.plan().rows[0].status,'Different')
        self.assertEqual(compare(self.l,self.r,method='Time and size').rows[0].status,'Equal')
    def test_stale_preview_rejected_before_copy(self):
        self.write(self.l,'a','one');self.write(self.l,'z','two')
        plan=self.plan();self.write(self.l,'z','modified')
        with self.assertRaises(RuntimeError):execute(plan,self.b)
        self.assertFalse((self.r/'a').exists())
    def test_two_way_conflicts(self):
        self.write(self.l,'left','one');self.write(self.r,'right','two')
        self.write(self.l,'conflict','a');self.write(self.r,'conflict','b')
        p=self.plan('Two-way merge');execute(p,self.b)
        self.assertEqual((self.l/'right').read_text(),'two')
        self.assertEqual((self.r/'left').read_text(),'one')
        self.assertEqual((self.l/'conflict').read_text(),'a')
        self.assertEqual((self.r/'conflict').read_text(),'b')
    def test_excluded_files_prevent_directory_removal(self):
        self.write(self.r,'old/keep.tmp','keep');self.write(self.r,'old/remove','remove')
        execute(self.plan('Mirror','*.tmp'),self.b)
        self.assertTrue((self.r/'old/keep.tmp').exists())
        self.assertFalse((self.r/'old/remove').exists())
    def test_overlap_rejected(self):
        sub=self.l/'sub';sub.mkdir()
        with self.assertRaises(ValueError):compare(self.l,sub)
    def test_backup_overlap_rejected(self):
        self.write(self.l,'a','a')
        with self.assertRaises(ValueError):execute(self.plan(),self.r/'versions')
    def test_cancel(self):
        event=threading.Event();event.set()
        self.write(self.l,'a','a')
        with self.assertRaises(InterruptedError):compare(self.l,self.r,cancel=event)
    def test_type_conflict(self):
        self.write(self.l,'same','file');(self.r/'same').mkdir()
        self.assertEqual(self.plan().rows[0].action,'Skip')
    def test_conflicting_parent_blocks_children(self):
        self.write(self.l,'same/child','data');self.write(self.r,'same','file')
        p=self.plan()
        self.assertTrue(all(row.action=='Skip' for row in p.rows))
        execute(p,self.b)
        self.assertEqual((self.r/'same').read_text(),'file')
    def test_blank_paths_rejected(self):
        with self.assertRaises(ValueError):compare('',self.r)
    def test_concurrent_writer_rejected(self):
        self.write(self.l,'a','a');self.write(self.l,'b','b')
        p=self.plan()
        attempted=[]
        def during(_):
            if not attempted:
                attempted.append(True)
                with self.assertRaisesRegex(RuntimeError,'Another FileSync'):execute(p,self.b)
        execute(p,self.b,progress=during)
        self.assertTrue(attempted)
    def test_empty_directories(self):
        (self.l/'empty').mkdir();execute(self.plan(),self.b)
        self.assertTrue((self.r/'empty').is_dir())
    def test_junction_rejected(self):
        import subprocess
        target=self.base/'elsewhere';target.mkdir()
        result=subprocess.run(['cmd','/c','mklink','/J',str(self.l/'junction'),str(target)],capture_output=True)
        if result.returncode:self.skipTest('Junction creation unavailable')
        try:
            with self.assertRaises(ValueError):self.plan()
        finally:os.rmdir(self.l/'junction')

if __name__=='__main__':unittest.main(verbosity=2)
