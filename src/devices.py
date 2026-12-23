"""Hidden Windows Portable Devices access; no Explorer or foreground input."""
import queue, re
import ctypes, json, subprocess, threading, os, tempfile, shutil, time, uuid
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from engine import Entry, Plan, fingerprint, safe_path, matches_snapshot, plan_rows, validate_backup_location
from exclusions import exclusion_filter, split_rules
from dataclasses import replace

BRIDGE=Path(__file__).resolve().parents[1]/'vendor'/'DeviceBridge-v6.exe'
RECONNECT_SECONDS=90
RETRY_INTERVAL=2
PHONE_TEMP=re.compile(r'\.filesync-(?:old-)?[0-9a-f]{32}(?:\.[^./\\]+)?',re.I)
class DeviceError(RuntimeError):pass
class PhoneItemChanged(RuntimeError):pass
class OverwriteNotStarted(DeviceError):pass
class UncertainOverwrite(RuntimeError):pass

_transport=threading.local()

class BridgeSession:
    """One serialized connection owned by a single worker."""
    def __init__(self,progress=lambda text:None):
        self.proc=None;self.progress=progress;self.started=time.perf_counter()
        self.last_report=self.started;self.timings={};self.report_path=None
    def timing_snapshot(self):
        elapsed=time.perf_counter()-self.started
        request_seconds=sum(item['seconds'] for item in self.timings.values())
        uploaded=sum(self.timings.get(op,{}).get('bytes',0) for op in ('upload','overwrite'))
        return dict(elapsed_seconds=elapsed,request_seconds=request_seconds,uploaded=uploaded,
                    upload_mb_per_second=uploaded/1_000_000/elapsed if elapsed>0 else 0.0,
                    other_seconds=max(0,elapsed-request_seconds),
                    operations={op:dict(item) for op,item in self.timings.items()})
    def report(self,final=False):
        if not self.timings:return
        now=time.perf_counter()
        if not final and now-self.last_report<5:return
        self.last_report=now
        data=self.timing_snapshot()
        if self.report_path:
            try:
                tmp=self.report_path.with_suffix('.tmp')
                tmp.write_text(json.dumps(data,indent=2),encoding='utf-8')
                os.replace(tmp,self.report_path)
            except OSError:pass  # Diagnostic output must not interrupt a transfer.
        if not self.timings:return
        parts=[f'{op}: {item["seconds"]:.1f}s ({item["count"]} calls)' for op,item in sorted(self.timings.items(),key=lambda pair:-pair[1]['seconds'])]
        uploaded=data['uploaded']
        if uploaded:
            parts.insert(0,f'Uploaded {uploaded/1_000_000:,.1f} MB · {data["upload_mb_per_second"]:.1f} MB/s over session')
        self.progress('Timing · '+' · '.join(parts)+f' · Other/waits: {data["other_seconds"]:.1f}s')
        if final and self.report_path:self.progress('Timing report: '+str(self.report_path))
    def close(self,graceful=False):
        proc=self.proc;self.proc=None
        if proc is None:return
        # Windows may retain a terminated MTP client until a driver call returns.
        # Never block cancellation/recovery on that process or its pipe reader.
        def terminate():
            if proc.poll() is None:
                try:proc.kill()
                except OSError:pass
        if not graceful:terminate()
        def reap():
            if graceful:
                # EOF lets the idle bridge release the WPD connection normally.
                try:
                    proc.stdin.close()
                    proc.wait(timeout=1)
                except (OSError,subprocess.TimeoutExpired):terminate()
            try:
                proc.wait()
                for stream in (proc.stdin,proc.stdout,proc.stderr):
                    if stream:stream.close()
            except OSError:pass
        threading.Thread(target=reap,daemon=True).start()
    def request(self,op,cancel,request_timeout,**args):
        started=time.perf_counter();success=False
        try:
            result=self._request(op,cancel,request_timeout,**args)
            success=True
            return result
        finally:
            duration=time.perf_counter()-started
            item=self.timings.setdefault(op,dict(count=0,failures=0,seconds=0.0,bytes=0))
            item['count']+=1;item['failures']+=int(not success);item['seconds']+=duration
            if success and (op in ('upload','download') or (op=='overwrite' and result is True)) and args.get('local'):
                try:item['bytes']+=Path(args['local']).stat().st_size
                except OSError:pass
            self.report()
    def _request(self,op,cancel,request_timeout,**args):
        if cancel and cancel.is_set():raise InterruptedError('Cancelled')
        if self.proc is None or self.proc.poll() is not None:
            self.close()
            self.proc=subprocess.Popen([str(BRIDGE),'--server'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            self.responses=queue.Queue()
            proc=self.proc;responses=self.responses
            def read():
                try:
                    for line in iter(proc.stdout.readline,b''):responses.put(line)
                finally:responses.put(None)
            threading.Thread(target=read,daemon=True).start()
        transfer=op in ('download','upload','overwrite')
        timeout=300 if transfer else 20
        if request_timeout is not None:timeout=min(timeout,max(0,request_timeout))
        started=time.monotonic()
        deadline=started+timeout
        next_update=started+5
        finishing=False
        transferred=0
        total=None
        if transfer:
            args['reportProgress']=True
            filename=Path(args.get('path','')).name
            if op=='upload' and PHONE_TEMP.fullmatch(filename) and args.get('local'):
                filename=Path(args['local']).name
        try:
            self.proc.stdin.write((json.dumps(dict(op=op,**args))+'\n').encode('utf-8'));self.proc.stdin.flush()
            while True:
                now=time.monotonic()
                if cancel and cancel.is_set():
                    if op!='overwrite':raise InterruptedError('Cancelled; compare again before continuing.')
                    if not finishing:
                        # Avoid killing a healthy in-place edit midway. Bound a stalled driver.
                        finishing=True
                        deadline=min(deadline,now+15)
                        self.progress('Cancelling after the current phone file finishes…')
                if now>=deadline:raise DeviceError(f'Phone {op} request timed out: {args.get("path", "")}')
                if now>=next_update and not finishing:
                    self.progress(f'Waiting for phone {op} · {int(now-started)}s elapsed · Cancel is available')
                    next_update=now+5
                try:line=self.responses.get(timeout=min(.1,max(.001,deadline-now)))
                except queue.Empty:continue
                if line is None:raise DeviceError('Phone service disconnected')
                response=json.loads(line.decode('utf-8-sig'))
                if 'progress' in response:
                    count=response['progress']
                    size=response.get('total')
                    if (not transfer or 'ok' in response or type(count) is not int or type(size) is not int
                            or not transferred<count<=size or (total is not None and size!=total)):
                        raise DeviceError('Invalid phone transfer progress')
                    transferred,total=count,size
                    now=time.monotonic()
                    # A slow file may take much longer than five minutes. Only
                    # acknowledged bytes buy more time, even after Cancel.
                    deadline=now+(15 if finishing else 300)
                    next_update=now+5
                    label='Finishing current file' if finishing else {
                        'overwrite':'Overwriting','upload':'Uploading','download':'Downloading'}[op]
                    self.progress(f'{label} · {count/1048576:,.1f} of {size/1048576:,.1f} MiB · '
                                  f'{count*100//size}% · {filename}')
                    continue
                if transferred and (response.get('ok') is not True or response.get('result') is not True):
                    # A started overwrite must never fall back or be retried by name.
                    raise DeviceError(response.get('error') or 'Phone did not confirm the transfer')
                if not response['ok']:
                    if op=='overwrite' and response.get('noSpace'):
                        raise PhoneItemChanged(response['error'])
                    if op=='overwrite' and response.get('sourceError'):
                        raise PhoneItemChanged('Cannot open the PC source: '+response['error'])
                    if op=='overwrite' and response.get('overwriteNotStarted'):
                        raise OverwriteNotStarted(response['error'])
                    if response.get('itemChanged'):
                        # A fresh lookup by name could select another file after a mismatch.
                        raise PhoneItemChanged(response['error'])
                    if response['error'].startswith('Destination already exists'):
                        raise FileExistsError(response['error'])
                    raise DeviceError(response['error'])
                return response['result']
        except (InterruptedError,FileExistsError,PhoneItemChanged):
            self.close();raise
        except Exception as error:
            self.close()
            if isinstance(error,DeviceError):raise
            raise DeviceError('Phone service failed: '+str(error)) from error

def call(op, cancel=None, request_timeout=None, **args):
    session=getattr(_transport,'session',None)
    if session is not None:return session.request(op,cancel,request_timeout,**args)
    # A one-off picker request must also return promptly if the Windows driver
    # holds the helper's pipes open after cancellation or a timeout.
    session=BridgeSession()
    try:return session.request(op,cancel,request_timeout,**args)
    finally:session.close(graceful=True)

def is_mtp(path):return str(path).startswith('mtp://')
def uri(device,path='/'):return 'mtp://'+quote(device,safe='')+'/'+quote(path.replace('\\','/').strip('/'),safe='/')
def split(value):
    u=urlsplit(value)
    if u.scheme!='mtp' or not u.netloc or u.query or u.fragment:raise ValueError('Invalid phone folder')
    parts=unquote(u.path).strip('/').split('/')
    if any(p in ('.','..') or '\\' in p for p in parts):raise ValueError('Invalid phone path')
    return unquote(u.netloc),'\\'+'\\'.join(p for p in parts if p)

def locations(cancel=None):
    result=[]
    mask=ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if mask & (1<<i):
            path=chr(65+i)+':\\'
            result.append(dict(name=path,path=path,kind='Drive'))
    for d in call('devices',cancel):result.append(dict(name=d['name'],path=uri(d['name']),kind='Phone'))
    return result

def children(value,cancel=None):
    if is_mtp(value):
        name,path=split(value)
        # Device roots contain storage objects, rather than ordinary directories.
        op='list' if path=='\\' else 'folders'
        return [dict(name=x['name'],path=value.rstrip('/')+'/'+quote(x['name'],safe=''),kind='Folder') for x in call(op,cancel,device=name,path=path) if x['directory']]
    return [dict(name=p.name,path=str(p),kind='Folder') for p in Path(value).iterdir() if p.is_dir()]

class Store:
    def __init__(self,root,cancel=None,progress=lambda text:None):
        self.root=str(root);self.cancel=cancel or threading.Event();self.remote=is_mtp(root)
        self.unchecked=False
        self.pinned_at_compare=False
        self.verify_contents=True
        self.known_directories=set()
        self.progress=progress;self.device_id=None;self.recovery_deadline=None
        if self.remote:self.device,self.path=split(root)
        else:self.root=str(safe_path(root))
    def check(self):
        if self.cancel.is_set():raise InterruptedError('Cancelled')
    def full(self,rel):
        if rel.startswith(('/','\\')) or any(p in ('.','..') for p in rel.replace('\\','/').split('/')):raise ValueError('Unsafe relative path')
        if self.remote:return self.path.rstrip('\\')+('\\'+rel.replace('/','\\') if rel else '') or '\\'
        return safe_path(self.root,rel)
    def recover(self,operation):
        owner=self.recovery_deadline is None
        try:
            while True:
                self.check()
                try:
                    result=operation()
                    if owner and self.recovery_deadline is not None:self.progress('Phone storage available again · resuming synchronization')
                    return result
                except DeviceError as error:
                    self.known_directories.clear()
                    if self.recovery_deadline is None:self.recovery_deadline=time.monotonic()+RECONNECT_SECONDS
                    remaining=self.recovery_deadline-time.monotonic()
                    if remaining<=0:raise RuntimeError('Phone storage did not recover within 90 seconds. The phone may still be connected, but Windows is not providing file access. Completed changes are retained; compare again. '+str(error)) from error
                    self.progress(f'Waiting for storage access to {self.device}… {int(remaining)}s remaining · {error} · Cancel is available')
                    if self.cancel.wait(min(RETRY_INTERVAL,remaining)):raise InterruptedError('Cancelled while waiting for phone')
        finally:
            if owner:self.recovery_deadline=None
    def raw(self,op,rel='',**args):
        self.check()
        remaining=None if self.recovery_deadline is None else max(0,self.recovery_deadline-time.monotonic())
        if remaining==0:raise DeviceError('Storage access recovery timed out')
        if self.device_id is None:
            devices=call('devices',self.cancel,request_timeout=remaining)
            matches=[d for d in devices if d['name']==self.device]
            if len(matches)!=1:raise DeviceError('Windows cannot access the selected phone storage, or its name is ambiguous. A USB connection alone does not guarantee file access.')
            self.device_id=matches[0]['id']
        remaining=None if self.recovery_deadline is None else max(0,self.recovery_deadline-time.monotonic())
        return call(op,self.cancel,request_timeout=remaining,device=self.device,deviceId=self.device_id,path=self.full(rel),**args)
    def invoke(self,op,rel='',**args):
        # Only idempotent reads are blindly retried. Mutations reconcile their postcondition.
        if op not in ('stat','list','metadata'):return self.raw(op,rel,**args)
        return self.recover(lambda:self.raw(op,rel,**args))
    def meta(self,rel=''):
        self.check()
        if self.remote:return self.invoke('stat',rel)
        p=self.full(rel)
        if not p.exists():return None
        return dict(directory=p.is_dir(),size=p.stat().st_size,mtime=p.stat().st_mtime_ns//1_000_000)
    def get(self,rel,local):
        if self.remote:
            local=Path(local)
            if local.exists():raise FileExistsError(str(local))
            def download():
                # This path belongs to this download; discard an incomplete attempt.
                if local.exists():local.unlink()
                return self.raw('download',rel,local=str(local))
            self.recover(download)
        else:shutil.copy2(self.full(rel),local)
    def snapshot(self,rel=''):
        meta=self.meta(rel)
        if meta is None:return None
        if meta['directory']:return Entry(0,0,'',True)
        if not self.remote:
            st=self.full(rel).stat()
            return Entry(st.st_size,st.st_mtime_ns,'')
        return Entry(meta['size'],meta['mtime']*1_000_000,'')
    def fp(self,rel='',retain=None):
        meta=self.meta(rel)
        if meta is None:return None
        if meta['directory']:return Entry(0,0,'',True)
        if retain is not None:
            self.get(rel,retain)
            value=fingerprint(Path(retain),self.cancel)
            if self.meta(rel)!=meta:raise RuntimeError('File changed during read: '+rel)
            stamp=meta['mtime']*1_000_000 if self.remote else self.full(rel).stat().st_mtime_ns
            return Entry(value.size,stamp,value.digest)
        if not self.remote:return fingerprint(self.full(rel),self.cancel)
        with tempfile.TemporaryDirectory(prefix='filesync-read-') as tmp:
            f=Path(tmp)/'file';self.get(rel,f);v=fingerprint(f,self.cancel)
        if v.size!=meta['size'] or self.meta(rel)!=meta:raise RuntimeError('Incomplete or changed phone file: '+rel)
        return Entry(v.size,meta['mtime']*1_000_000,v.digest)
    def checked(self,rel=''):
        return self.fp(rel) if self.verify_contents else self.snapshot(rel)
    def list(self,rel=''):
        if self.remote:return self.invoke('list',rel)
        return [dict(name=p.name,directory=p.is_dir()) for p in self.full(rel).iterdir()]
    def mkdir(self,rel):
        for i in range(1,len(rel.split('/'))+1):
            part='/'.join(rel.split('/')[:i])
            if part in self.known_directories:continue
            meta=self.meta(part)
            if meta:
                if not meta['directory']:raise RuntimeError('File blocks directory: '+part)
            elif self.remote:
                def create():
                    state=self.meta(part)
                    if state:
                        if not state['directory']:raise RuntimeError('File blocks directory: '+part)
                        return
                    self.raw('mkdir',part)
                self.recover(create)
            else:self.full(part).mkdir()
            self.known_directories.add(part)
    def remove(self,rel,directory,expected=None,prechecked=False):
        if directory:self.known_directories={p for p in self.known_directories if p!=rel and not p.startswith(rel.rstrip('/')+'/')}
        if self.remote:
            if expected is None:expected=self.checked(rel)
            first=True
            def remove():
                nonlocal first
                actual=expected if first and prechecked else self.checked(rel)
                first=False
                if actual is None:return # The previous request committed before disconnect.
                if actual!=expected:raise RuntimeError('Item changed during reconnect: '+rel)
                self.raw('delete-dir' if directory else 'delete-file',rel)
            self.recover(remove)
        else:
            path=self.full(rel)
            self.check()
            if directory:path.rmdir()
            else:path.unlink()
    def put(self,rel,local,*,replace_existing=False):
        parent=rel.rpartition('/')[0]
        if parent:self.mkdir(parent)
        if self.remote:
            if not rel.rpartition('/')[2].startswith('.filesync-'):raise ValueError('Phone uploads require an owned staging filename')
            digest=None
            first=True
            def upload():
                nonlocal first,digest
                existing=None if first and self.unchecked else self.fp(rel)
                if existing:
                    if first:raise RuntimeError('Staging name already exists')
                    if digest is None:digest=fingerprint(Path(local),self.cancel).digest
                    if not existing.directory and existing.digest==digest:return
                    # Only this attempt's unique staging object may be removed.
                    if existing.directory:raise RuntimeError('Directory blocks staging file')
                    self.remove(rel,False)
                first=False
                if parent:self.mkdir(parent)
                try:self.raw('upload',rel,local=str(local))
                except DeviceError as error:
                    if 'Destination already exists' in str(error):raise FileExistsError(str(error)) from error
                    raise
            self.recover(upload)
        else:
            dst=self.full(rel)
            fd,tmp=tempfile.mkstemp(prefix='.filesync-',dir=dst.parent);os.close(fd)
            try:
                from engine import commit_local, metadata
                before=None if self.unchecked else metadata(Path(local),self.cancel)
                shutil.copy2(local,tmp)
                self.check()
                if not self.unchecked and (metadata(Path(local),self.cancel)!=before or Path(tmp).stat().st_size!=before.size):
                    raise RuntimeError('File changed during copying: '+rel)
                commit_local(tmp,dst,replace_existing=replace_existing)
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
    def overwrite(self,rel,local,expected,record):
        """False means the device declined before any write. Never replay an uncertain edit."""
        self.check()
        record('Phone replacement started · '+rel)
        def attempt():
            try:return self.raw('overwrite',rel,local=str(local),expectedSize=expected.size)
            except OverwriteNotStarted:raise
            except DeviceError as error:raise UncertainOverwrite(str(error)) from error
        try:
            # Only a confirmed connection failure before the edit may be retried.
            result=self.recover(attempt)
            if result is True or result is False:return result
            raise UncertainOverwrite('Missing overwrite acknowledgement')
        except UncertainOverwrite as error:
            self.progress('Checking an interrupted phone overwrite by content: '+rel)
            try:
                self.check()
                actual=self.fp(rel)
                source=fingerprint(Path(local),self.cancel)
                if source and actual and not actual.directory and not source.directory and source.digest and source.digest==actual.digest:
                    record('Confirmed phone overwrite after reconnect: '+rel)
                    return True
            except Exception as check_error:
                error=check_error
            detail=f'Phone file may be incomplete: {rel}. Compare by Content before retrying. The PC source is unchanged.'
            record(detail)
            kind=InterruptedError if self.cancel.is_set() else RuntimeError
            raise kind(f'{detail}\n{error}') from error

    def commit(self,pending,target,digest,verified=None):
        first=True
        def rename():
            nonlocal first
            # First attempt can use the already checked staging snapshot. After an
            # uncertain rename, reconcile content rather than assuming success.
            if first and self.unchecked:
                first=False
                self.raw('rename',pending,name=target.rpartition('/')[2]);return
            if first and verified is not None:
                first=False
                staged=self.snapshot(pending) if self.verify_contents else replace(verified,digest='')
                final=self.snapshot(target)
                if staged!=replace(verified,digest=''):raise RuntimeError('Staged phone file changed')
                if final is not None:raise RuntimeError('Destination changed before rename')
                self.raw('rename',pending,name=target.rpartition('/')[2]);return
            first=False
            staged=self.fp(pending);final=self.fp(target)
            expected_digest=digest() if callable(digest) else digest
            if staged is None and final and not final.directory and final.digest==expected_digest:return
            if final is not None:raise RuntimeError('Destination changed during reconnect: '+target)
            if staged is None or staged.digest!=expected_digest:raise RuntimeError('Staged phone file changed; compare again')
            self.raw('rename',pending,name=target.rpartition('/')[2])
        self.recover(rename)

    def publish(self,pending,target,expected,digest,record,verified=None,validate=None):
        """Keep the previous phone file until its replacement is acknowledged."""
        if expected is None:
            self.commit(pending,target,digest,verified)
            if validate:validate()
            return
        self.check()
        old=target.rpartition('/')[0]
        old=(old+'/' if old else '')+'.filesync-old-'+uuid.uuid4().hex+Path(target).suffix
        # A record survives even if Windows or the app exits between renames.
        record(f'Phone replacement · {target} · original {old} · incoming {pending}')
        first=True
        def park():
            nonlocal first
            if not first:
                # After a lost reply, never repeat a rename against a changed file.
                previous=self.checked(old)
                current=self.checked(target)
                if previous is not None:
                    if current is None and matches_snapshot(previous,expected):return
                    raise RuntimeError('Unexpected phone file during replacement: '+target)
                if not matches_snapshot(current,expected):
                    raise RuntimeError('Original phone file changed: '+target)
            first=False
            self.raw('rename',target,name=old.rpartition('/')[2])
        try:
            try:self.recover(park)
            except FileExistsError:
                # The pre-existing rollback name belongs to someone else.
                first=True
                raise
            self.commit(pending,target,digest,verified)
            if validate:validate()
        except Exception as error:
            if first:raise
            if isinstance(error,PhoneItemChanged):
                # The saved name is no longer known to refer to the original.
                # Even a no-overwrite repair could move somebody else's file.
                detail=f'Check {target}, the saved original at {old}, and the incoming file at {pending}.'
                record(detail)
                raise RuntimeError(f'{error}\n{detail}') from error
            # A cancelled transfer may have completed either rename. Use one
            # bounded no-overwrite rename on the pinned device, never a delete.
            repair=Store(self.root)
            repair.device_id=self.device_id
            repair.recovery_deadline=time.monotonic()+4
            try:
                repair.raw('rename',old,name=target.rpartition('/')[2])
            except Exception as recovery:
                detail=f'Check {target} and the original under {old}. Recovery could not be confirmed ({recovery}).'
            else:
                detail=f'Restored the original phone file {target}.'
            record(detail)
            kind=InterruptedError if isinstance(error,InterruptedError) else RuntimeError
            raise kind(f'{error}\n{detail}\nIncoming file may remain as {pending}.') from error
        try:
            self.remove(old,False,expected,prechecked=True)
        except Exception as error:
            detail=f'Replacement saved at {target}. Check for an old copy at {old}.'
            record(detail)
            kind=InterruptedError if isinstance(error,InterruptedError) else RuntimeError
            raise kind(f'{detail}\n{error}') from error

def scan(store,patterns):
    if not store.remote:
        from engine import scan as local_scan
        if not Path(store.root).is_dir():raise ValueError('Folder unavailable')
        return local_scan(Path(store.root),patterns,store.cancel)
    result={}
    excluded=exclusion_filter(patterns)
    def walk(rel=''):
        store.progress('Reading folder metadata: '+(rel or store.root))
        for item in store.invoke('metadata',rel):
            store.check()
            name=item['name']
            if not name or '/' in name or '\\' in name or name in ('.','..'):raise ValueError('Unsupported device filename')
            path=rel+'/'+name if rel else name
            if not item['directory'] and PHONE_TEMP.fullmatch(name):
                store.progress('Ignored temporary phone file from an interrupted transfer: '+path)
                continue
            key=path.casefold()
            if patterns and excluded(key,name.casefold()):continue
            if key in result:raise ValueError('Case collision: '+path)
            entry=Entry(0,0,'',True) if item['directory'] else Entry(item['size'],item['mtime']*1_000_000,'')
            result[key]=(path,entry)
            if item['directory']:walk(path)
    if not (store.meta() or {}).get('directory'):raise ValueError('Folder unavailable; reconnect and unlock the phone')
    walk()
    return result

def compare_devices(left,right,mode,method,exclude,cancel,progress=lambda text:None):
    # Keep the connection through recursive enumeration and content reads.
    # Each comparison owns its helper so concurrent pickers stay independent.
    previous=getattr(_transport,'session',None)
    session=BridgeSession(progress);_transport.session=session
    try:return _compare_devices(left,right,mode,method,exclude,cancel,progress)
    finally:
        _transport.session=previous
        session.close(graceful=True)

def _compare_devices(left,right,mode,method,exclude,cancel,progress):
    if left.rstrip('/').casefold()==right.rstrip('/').casefold():raise ValueError('Choose distinct folders')
    if is_mtp(left) and is_mtp(right):
        a,b=split(left),split(right)
        x,y=(p[1].casefold().rstrip('\\')+'\\' for p in (a,b))
        if a[0].casefold()==b[0].casefold() and (x.startswith(y) or y.startswith(x)):
            raise ValueError('Phone folders must not overlap')
    patterns=split_rules(exclude)
    stores=[Store(left,cancel,progress),Store(right,cancel,progress)]
    l,r=scan(stores[0],patterns),scan(stores[1],patterns)
    if method=='Content':
        for key in l.keys() & r.keys():
            a,b=l[key][1],r[key][1]
            if a.directory or b.directory or a.size!=b.size:continue
            progress('Comparing content: '+l[key][0])
            for store,table,expected in ((stores[0],l,a),(stores[1],r,b)):
                entry=store.fp(table[key][0])
                if not matches_snapshot(entry,expected):raise RuntimeError('File changed during comparison')
                table[key]=(table[key][0],entry)
    rows=plan_rows(l,r,mode,method,cancel)
    return Plan(left,right,mode,method,rows,{s.root:s.device_id for s in stores if s.remote})

def execute_devices(plan,backup_root,cancel,progress,keep_backups=True,verify_contents=True,unchecked=False):
    previous=getattr(_transport,'session',None)
    session=BridgeSession(progress);_transport.session=session
    try:
        with tempfile.TemporaryDirectory(prefix='filesync-source-') as tmp:
            return _execute_devices(plan,backup_root,cancel,progress,keep_backups,Path(tmp)/'source',verify_contents,unchecked)
    finally:
        try:session.report(final=True)
        finally:session.close(graceful=True);_transport.session=previous

def _execute_devices(plan,backup_root,cancel,progress,keep_backups,source_file,verify_contents,unchecked):
    from engine import expand_deletions
    plan=expand_deletions(plan)
    from datetime import datetime
    import uuid
    if not keep_backups:backup_root=Path(os.environ.get('LOCALAPPDATA',tempfile.gettempdir()))/'FileSync'/'Logs'
    validate_backup_location(plan.left,plan.right,backup_root)
    backup=safe_path(backup_root)
    stores=[Store(plan.left,cancel,progress),Store(plan.right,cancel,progress)]
    for store in stores:
        store.unchecked=unchecked
        store.verify_contents=not unchecked and (verify_contents or plan.compare=='Content')
        if store.remote:
            store.device_id=plan.device_ids.get(store.root)
            store.pinned_at_compare=bool(store.device_id)
    for store in stores:
        if not unchecked and not (store.meta() or {}).get('directory'):raise RuntimeError('Selected folder is unavailable')
    if stores[0].verify_contents:
        # Cheap preflight for the whole plan; full content verification happens per file.
        for row in plan.rows:
            if row.action in ('Skip','Conflict'):continue
            progress('Checking file metadata: '+row.path)
            for store,expected in zip(stores,(row.left,row.right)):
                if not matches_snapshot(store.snapshot(row.path),replace(expected,digest='') if expected else None):
                    raise RuntimeError('Folder changed; compare again: '+row.path)
    session=backup/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);session.mkdir(parents=True)
    transport=getattr(_transport,'session',None)
    if transport is not None:transport.report_path=session/'timings.json'
    log=[]
    def record(msg):
        log.append(msg)
        with (session/'operations.log').open('a',encoding='utf-8') as f:f.write(msg+'\n')
        progress(msg)
    active=[r for r in plan.rows if r.action not in ('Skip','Conflict')]
    for row in sorted(active,key=lambda r:(r.action in ('Remove left','Remove right'),-r.path.count('/') if r.action in ('Remove left','Remove right') else r.path.count('/'))):
        if unchecked:
            _unchecked_row(row,stores,session,keep_backups,source_file,record)
            continue
        progress(('Verifying selected file: ' if stores[0].verify_contents else 'Processing file: ')+row.path)
        if source_file.exists():source_file.unlink()
        staged=source_file
        source_index=1 if row.action=='Copy ←' else 0
        target_index=0 if row.action=='Remove left' else 1
        entries=[]
        for index,(store,expected) in enumerate(zip(stores,(row.left,row.right))):
            if row.action.startswith('Remove') and index!=target_index:
                entries.append(expected);continue
            if (row.action.startswith('Copy') and index!=source_index and store.remote and not store.verify_contents and not keep_backups):
                # Validate this destination once, immediately before replacement.
                entries.append(expected);continue
            retain=source_file if row.action.startswith('Copy') and index==source_index and expected and not expected.directory else None
            if retain and not store.verify_contents:
                actual=store.snapshot(row.path)
                if actual is None:raise FileNotFoundError('File not found: '+row.path)
                if not matches_snapshot(actual,expected):raise RuntimeError('File changed since comparison: '+row.path)
                if store.remote:
                    store.get(row.path,retain)
                    if Path(retain).stat().st_size!=actual.size or store.snapshot(row.path)!=actual:
                        raise RuntimeError('File changed during copying: '+row.path)
                else:staged=store.full(row.path)
            else:actual=store.fp(row.path,retain=retain) if retain else store.checked(row.path)
            if expected is not None and actual is None:raise FileNotFoundError('File not found: '+row.path)
            if not matches_snapshot(actual,expected):raise RuntimeError('Folder changed; compare again: '+row.path)
            entries.append(actual)
        row=replace(row,left=entries[0],right=entries[1])
        progress('Processing '+row.action+': '+row.path)
        to_left=row.action in ('Copy ←','Remove left');src,dst=(stores[1],stores[0]) if to_left else stores
        expected_src=row.right if to_left else row.left;expected_dst=row.left if to_left else row.right
        archived=None
        if keep_backups and expected_dst and not expected_dst.directory:
            archived=safe_path(session,('left/' if to_left else 'right/')+row.path);archived.parent.mkdir(parents=True,exist_ok=True)
            dst.get(row.path,archived)
            saved=fingerprint(archived) if dst.verify_contents else Entry(archived.stat().st_size,0,'')
            if saved.size!=expected_dst.size or (expected_dst.digest and saved.digest!=expected_dst.digest):raise RuntimeError('Backup verification failed')
            if dst.checked(row.path)!=expected_dst:raise RuntimeError('Destination changed during backup')
        if row.action in ('Remove left','Remove right'):
            if expected_dst.directory and dst.list(row.path):record('Kept nonempty directory: '+row.path);continue
            if dst.checked(row.path)!=expected_dst:raise RuntimeError('Destination changed: '+row.path)
            dst.remove(row.path,expected_dst.directory,expected_dst)
        elif expected_src.directory:dst.mkdir(row.path)
        else:
            if src.verify_contents and fingerprint(staged).digest!=expected_src.digest:raise RuntimeError('Source changed: '+row.path)
            if staged==source_file and expected_src.mtime:os.utime(staged,ns=(expected_src.mtime,expected_src.mtime))
            if not dst.remote and dst.checked(row.path)!=expected_dst:raise RuntimeError('Destination changed: '+row.path)
            try:
                if dst.remote:
                    parent=row.path.rpartition('/')[0]
                    pending=(parent+'/' if parent else '')+'.filesync-'+uuid.uuid4().hex+Path(row.path).suffix
                    dst.put(pending,staged)
                    uploaded=dst.checked(pending)
                    if uploaded is None or uploaded.directory or uploaded.size!=expected_src.size or (dst.verify_contents and uploaded.digest!=expected_src.digest):raise RuntimeError('Phone staging verification failed')
                    if not src.verify_contents and src.snapshot(row.path)!=expected_src:raise RuntimeError('File changed during copying: '+row.path)
                    if dst.checked(row.path)!=expected_dst:raise RuntimeError('Destination changed before replacement')
                    def verify_copy():
                        actual=dst.checked(row.path)
                        if not actual or actual.directory or actual.size!=expected_src.size or actual.digest!=expected_src.digest:
                            raise RuntimeError('Copied content failed verification')
                    dst.publish(pending,row.path,expected_dst,expected_src.digest or (lambda:fingerprint(staged,src.cancel).digest),
                                record,verified=uploaded,validate=verify_copy if dst.verify_contents else None)
                else:
                    if not src.verify_contents and src.snapshot(row.path)!=expected_src:raise RuntimeError('File changed during copying: '+row.path)
                    dst.put(row.path,staged,replace_existing=expected_dst is not None)
                    actual=dst.checked(row.path)
                    if actual is None or actual.directory or actual.size!=expected_src.size or (dst.verify_contents and actual.digest!=expected_src.digest):raise RuntimeError('Copied content failed verification')
            except InterruptedError:raise
            except Exception as error:
                note=('\nBackup saved at '+str(archived)) if archived else ''
                record('Incomplete copy: '+row.path+note)
                raise RuntimeError('Transfer stopped: '+str(error)+note) from error
        record(row.action+'  '+row.path)
    return log,str(session)


def _unchecked_row(row,stores,session,keep_backups,source_file,record):
    to_left=row.action in ('Copy ←','Remove left')
    src,dst=(stores[1],stores[0]) if to_left else stores
    src.check();dst.check()
    source=row.right if to_left else row.left
    target=row.left if to_left else row.right
    dst.progress('Processing '+row.action+': '+row.path)
    if keep_backups and target and not target.directory:
        archived=safe_path(session,('left/' if to_left else 'right/')+row.path)
        archived.parent.mkdir(parents=True,exist_ok=True)
        dst.get(row.path,archived)
        if archived.stat().st_size!=target.size:
            raise RuntimeError('Backup size differs from comparison. Compare again: '+row.path)
    if row.action.startswith('Remove'):
        if target is None:return
        if target.directory and dst.list(row.path):
            record('Kept nonempty directory: '+row.path);return
        dst.remove(row.path,target.directory,replace(target,digest=''),prechecked=True)
    elif source.directory:dst.mkdir(row.path)
    else:
        staged=src.full(row.path)
        if src.remote:
            if source_file.exists():source_file.unlink()
            src.get(row.path,source_file);staged=source_file
            if staged.stat().st_size!=source.size:
                raise RuntimeError('Phone download size differs from comparison. Compare again: '+row.path)
            if source.mtime:os.utime(staged,ns=(source.mtime,source.mtime))
        if dst.remote:
            if (not keep_backups and not src.remote and target and not target.directory and
                    dst.pinned_at_compare and dst.overwrite(row.path,staged,target,record)):
                record(row.action+'  '+row.path)
                return
            parent=row.path.rpartition('/')[0]
            pending=(parent+'/' if parent else '')+'.filesync-'+uuid.uuid4().hex+Path(row.path).suffix
            dst.put(pending,staged)
            original=replace(target,digest='') if target else None
            dst.publish(pending,row.path,original,lambda:fingerprint(Path(staged),src.cancel).digest,record)
        else:dst.put(row.path,staged,replace_existing=target is not None)
    record(row.action+'  '+row.path)
