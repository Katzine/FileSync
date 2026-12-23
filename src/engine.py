"""FileSync engine. Standard library only; never follows Windows reparse points."""
import os, hashlib, shutil, tempfile, uuid, threading
from stat import S_ISLNK
from pathlib import Path
from dataclasses import dataclass, field, replace
from datetime import datetime
from exclusions import exclusion_filter, split_rules

@dataclass(frozen=True)
class Entry:
    size: int
    mtime: int
    digest: str
    directory: bool = False

@dataclass
class Row:
    path: str
    left: Entry | None
    right: Entry | None
    status: str
    action: str

@dataclass
class Plan:
    left: str
    right: str
    mode: str
    compare: str
    rows: list
    device_ids: dict = field(default_factory=dict)

def safe_path(root, relative=''):
    root = Path(os.path.abspath(root))
    if relative and (Path(relative).anchor or '..' in Path(relative).parts or os.path.isreserved(relative)):
        raise ValueError('Unsupported Windows relative path: ' + str(relative))
    path = root / relative
    if os.path.commonpath([str(root), str(path.absolute())]) != str(root):
        raise ValueError('Path escapes selected folder')
    for p in [path, *path.parents]:
        try:
            st = p.lstat()
        except FileNotFoundError:
            continue
        if S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Links and junctions are unsupported: ' + str(p))
    return path

def validate_backup_location(left, right, location):
    """Check the entered paths without doing disk or device I/O on the UI thread."""
    if not str(location).strip() or str(location).casefold().startswith('mtp://'):
        raise ValueError('Choose a PC or network folder for backups.')
    backup=os.path.normcase(os.path.abspath(location))
    for root in (left,right):
        if str(root).startswith('mtp://'):continue
        path=os.path.normcase(os.path.abspath(root))
        if backup==path or backup.startswith(path.rstrip('\\')+'\\') or path.startswith(backup.rstrip('\\')+'\\'):
            raise ValueError('Choose a backup folder outside both synchronized folders.')

def metadata(path, cancel=None):
    if cancel and cancel.is_set():raise InterruptedError('Cancelled')
    safe_path(path)
    try:st=path.stat()
    except FileNotFoundError:return None
    return Entry(0,0,'',True) if path.is_dir() else Entry(st.st_size,st.st_mtime_ns,'')

def fingerprint(path, cancel=None):
    if not path.exists():
        return None
    safe_path(path)
    st = path.stat()
    if path.is_dir():
        return Entry(0, 0, '', True)
    h = hashlib.sha256()
    with path.open('rb') as f:
        while block := f.read(1024 * 1024):
            if cancel and cancel.is_set():
                raise InterruptedError('Cancelled')
            h.update(block)
    end = path.stat()
    if (st.st_size, st.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
        raise RuntimeError('File changed during scan: ' + str(path))
    return Entry(st.st_size, st.st_mtime_ns, h.hexdigest())

def matches_snapshot(actual, expected):
    if actual is None or expected is None:return actual is expected
    return (actual.directory,actual.size,actual.mtime)==(expected.directory,expected.size,expected.mtime) and (not expected.digest or actual.digest==expected.digest)

def commit_local(tmp, dst, *, replace_existing):
    if replace_existing:
        os.replace(tmp, dst)
        return
    try:
        # On Windows rename fails atomically if another writer got there first.
        # Both callers remove any remaining temporary name in their finally block.
        if os.name == 'nt':
            os.rename(tmp, dst)
        else:
            os.link(tmp, dst)
    except FileExistsError as error:
        raise RuntimeError('Destination appeared since comparison. Compare again: ' + str(dst)) from error

def scan(root, excludes, cancel):
    result = {}
    excluded=exclusion_filter(excludes)
    def walk(folder, prefix=''):
        with os.scandir(folder) as items:
            for item in items:
                if cancel.is_set(): raise InterruptedError('Cancelled')
                rel = prefix + item.name
                key = rel.casefold()
                if excludes and excluded(key,item.name.casefold()):continue
                st=item.stat(follow_symlinks=False)
                if item.is_symlink() or getattr(st,'st_file_attributes',0)&0x400:raise ValueError('Links and junctions are unsupported: '+item.path)
                directory=item.is_dir(follow_symlinks=False)
                if key in result: raise ValueError('Case collision: ' + rel)
                result[key] = (rel, Entry(0,0,'',True) if directory else Entry(st.st_size,st.st_mtime_ns,''))
                if directory: walk(item.path, rel + '/')
    walk(root)
    return result

def entries_equal(a,b,method):
    if a.directory or b.directory:return a.directory and b.directory
    if method=='Content':return a.size==b.size and bool(a.digest) and a.digest==b.digest
    if method in ('Size','Size only'):return a.size==b.size
    same_time=bool(a.mtime and b.mtime) and abs(a.mtime-b.mtime)<=2_000_000_000
    if method=='Time':return same_time
    if method=='Time and size':return a.size==b.size and same_time
    raise ValueError('Unknown comparison')

def compare(left, right, mode='Update', method='Content', exclude='', cancel=None, progress=lambda text:None):
    cancel = cancel or threading.Event()
    if mode not in ('Update', 'Mirror', 'Two-way merge'): raise ValueError('Unknown mode')
    if method not in ('Time', 'Size', 'Content', 'Time and size', 'Size only'): raise ValueError('Unknown comparison')
    if not str(left).strip() or not str(right).strip(): raise ValueError('Choose both folders first')
    if str(left).startswith('mtp://') or str(right).startswith('mtp://'):
        from devices import compare_devices
        return compare_devices(str(left),str(right),mode,method,exclude,cancel,progress)
    left, right = safe_path(left), safe_path(right)
    if not left.is_dir() or not right.is_dir(): raise ValueError('Select two existing folders')
    a, b = str(left).casefold(), str(right).casefold()
    if a == b or a.startswith(b.rstrip('\\') + '\\') or b.startswith(a.rstrip('\\') + '\\'):
        raise ValueError('Folders must be distinct and must not overlap')
    patterns = split_rules(exclude)
    l, r = scan(left, patterns, cancel), scan(right, patterns, cancel)
    if method=='Content':
        for key in l.keys() & r.keys():
            a,b=l[key][1],r[key][1]
            if a.directory or b.directory or a.size!=b.size:continue
            if cancel.is_set():raise InterruptedError('Cancelled')
            progress('Comparing content: '+l[key][0])
            for root,table,expected in ((left,l,a),(right,r,b)):
                entry=fingerprint(root/table[key][0],cancel)
                if not matches_snapshot(entry,expected):raise RuntimeError('File changed during comparison')
                table[key]=(table[key][0],entry)
    return Plan(str(left), str(right), mode, method, plan_rows(l,r,mode,method,cancel))

def plan_rows(l,r,mode,method,cancel):
    rows = []
    blocked=set()
    for key in sorted(l.keys() | r.keys()):
        if cancel and cancel.is_set():raise InterruptedError('Cancelled')
        path = (l.get(key) or r[key])[0]
        x, y = l.get(key, ('', None))[1], r.get(key, ('', None))[1]
        action = 'Skip'
        if key.rpartition('/')[0] in blocked:
            status = 'Parent conflict'
            blocked.add(key)
        elif x and y:
            if x.directory != y.directory:
                status, action = 'Type conflict', 'Skip'
                blocked.add(key)
            elif entries_equal(x,y,method):
                status = 'Equal'
            else:
                status = 'Different'
                if mode == 'Two-way merge':
                    # Without a historical database neither side can safely be preferred.
                    action = 'Skip'
                else: action = 'Copy →'
        elif x:
            status, action = 'Left only', 'Copy →'
        else:
            status = 'Right only'
            action = 'Remove right' if mode == 'Mirror' else ('Copy ←' if mode == 'Two-way merge' else 'Skip')
        rows.append(Row(path, x, y, status, action))
    return rows

def _execute(plan, backup_root, cancel=None, progress=lambda text: None, keep_backups=True, verify_contents=True):
    cancel = cancel or threading.Event()
    validate_backup_location(plan.left,plan.right,backup_root)
    backup_root = safe_path(backup_root)
    active = [r for r in plan.rows if r.action not in ('Skip', 'Conflict')]
    checked=fingerprint if verify_contents else metadata
    if verify_contents:
        for row in plan.rows:
            for root, expected in ((plan.left, row.left), (plan.right, row.right)):
                if checked(safe_path(root, row.path), cancel) != expected:
                    raise RuntimeError('Folder changed; compare again: ' + row.path)
    session = backup_root / (datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8])
    log = []
    session.mkdir(parents=True, exist_ok=True)
    def record(message):
        log.append(message)
        with (session / 'operations.log').open('a', encoding='utf-8') as stream:
            stream.write(message + '\n')
            stream.flush()
            os.fsync(stream.fileno())
    def archive(dst, side, rel):
        if not keep_backups:return
        if dst.is_file():
            target = safe_path(session, side + '/' + rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            before=metadata(dst,cancel)
            shutil.copy2(dst, target)
            if metadata(dst,cancel)!=before or target.stat().st_size!=before.size:raise IOError('File changed during backup')
            if verify_contents and fingerprint(target).digest != fingerprint(dst).digest: raise IOError('Backup verification failed')
    # Parents first for creation; children first for removal.
    ordered = sorted(active, key=lambda r: (r.action in ('Remove left','Remove right'), -r.path.count('/') if r.action in ('Remove left','Remove right') else r.path.count('/')))
    for row in ordered:
        progress('Processing '+row.action+': '+row.path)
        if cancel.is_set(): raise InterruptedError('Cancelled; completed operations remain applied')
        to_left = row.action in ('Copy ←','Remove left')
        src_root, dst_root = (plan.right, plan.left) if to_left else (plan.left, plan.right)
        src, dst = safe_path(src_root, row.path), safe_path(dst_root, row.path)
        expected_src = row.right if to_left else row.left
        expected_dst = row.left if to_left else row.right
        if checked(dst, cancel) != expected_dst:
            raise RuntimeError('Destination changed; compare again: ' + row.path)
        if row.action in ('Remove left','Remove right'):
            if dst.is_dir():
                # Never recursively remove: excluded or newly arrived files prevent removal.
                if cancel.is_set(): raise InterruptedError('Cancelled')
                try: dst.rmdir()
                except OSError:
                    record('Kept nonempty directory: ' + row.path)
                    progress('Kept nonempty directory: ' + row.path)
                    continue
            else:
                archive(dst, 'left' if to_left else 'right', row.path)
                if cancel.is_set(): raise InterruptedError('Cancelled')
                dst.unlink()
        else:
            current=checked(src,cancel)
            if current is None:raise FileNotFoundError('File not found: '+row.path)
            if current != expected_src: raise RuntimeError('File changed since comparison: ' + row.path)
            if expected_src.directory:
                dst.mkdir(parents=True, exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix='.filesync-', dir=dst.parent)
                os.close(fd)
                try:
                    with src.open('rb') as source, open(tmp, 'wb') as target:
                        while block := source.read(1024 * 1024):
                            if cancel.is_set(): raise InterruptedError('Cancelled')
                            target.write(block)
                        target.flush()
                        os.fsync(target.fileno())
                    if verify_contents:
                        if fingerprint(Path(tmp), cancel).digest != expected_src.digest:raise RuntimeError('Source changed while copying')
                    elif metadata(src,cancel)!=expected_src or Path(tmp).stat().st_size!=expected_src.size:
                        raise RuntimeError('File changed during copying: '+row.path)
                    shutil.copystat(src, tmp)
                    archive(dst, 'left' if to_left else 'right', row.path)
                    if checked(dst, cancel) != expected_dst: raise RuntimeError('Destination changed while copying')
                    if cancel.is_set(): raise InterruptedError('Cancelled')
                    commit_local(tmp, dst, replace_existing=expected_dst is not None)
                finally:
                    if os.path.exists(tmp): os.unlink(tmp)
        message = row.action + '  ' + row.path
        record(message)
        progress(message)
    session.mkdir(parents=True, exist_ok=True)
    (session / 'operations.log').write_text('\n'.join(log), encoding='utf-8')
    return log, str(session)


def expand_deletions(plan):
    rows=[]
    for row in plan.rows:
        if row.action=='Remove both':
            if row.left is not None:rows.append(replace(row,action='Remove left'))
            if row.right is not None:rows.append(replace(row,action='Remove right'))
        else:rows.append(row)
    return replace(plan,rows=rows)

def execute(plan, backup_root, cancel=None, progress=lambda text: None, keep_backups=True, verify_contents=True, unchecked=False):
    import msvcrt
    plan=expand_deletions(plan)
    if not keep_backups:backup_root=Path(os.environ.get('LOCALAPPDATA',tempfile.gettempdir()))/'FileSync'/'Logs'
    if not str(backup_root).strip(): raise ValueError('Choose a version backup folder')
    handles = []
    lock_dir = Path(tempfile.gettempdir()) / 'FileSync-locks'
    lock_dir.mkdir(exist_ok=True)
    try:
        from devices import is_mtp, split
        def lock_key(root):
            return 'mtp:'+split(root)[0].casefold() if is_mtp(root) else str(Path(root)).casefold()
        for root in sorted({lock_key(plan.left),lock_key(plan.right)}):
            key = hashlib.sha256(root.encode('utf-8')).hexdigest()
            handle = (lock_dir / key).open('a+b')
            handle.seek(0)
            try: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                handle.close()
                raise RuntimeError('Another FileSync operation is using this folder')
            handles.append(handle)
        if unchecked or is_mtp(plan.left) or is_mtp(plan.right):
            from devices import execute_devices
            return execute_devices(plan,backup_root,cancel,progress,keep_backups,verify_contents,unchecked)
        if not verify_contents and plan.compare!='Content':
            active=[replace(row,left=replace(row.left,digest='') if row.left else None,right=replace(row.right,digest='') if row.right else None) for row in plan.rows if row.action not in ('Skip','Conflict')]
            return _execute(replace(plan,rows=active),backup_root,cancel,progress,keep_backups,verify_contents=False)
        # Hydrate only approved operations immediately before execution. Preview scans
        # contain metadata; transfer verification still uses full content digests.
        active=[]
        for row in plan.rows:
            if row.action in ('Skip','Conflict'):continue
            entries=[]
            progress('Verifying before synchronization: '+row.path)
            for root,expected in ((plan.left,row.left),(plan.right,row.right)):
                actual=fingerprint(safe_path(root,row.path),cancel)
                if not matches_snapshot(actual,expected):raise RuntimeError('Folder changed; compare again: '+row.path)
                entries.append(actual)
            active.append(replace(row,left=entries[0],right=entries[1]))
        return _execute(replace(plan,rows=active), backup_root, cancel, progress,keep_backups)
    finally:
        for handle in reversed(handles):
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            handle.close()
