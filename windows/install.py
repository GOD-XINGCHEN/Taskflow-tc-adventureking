"""Only operates on dedicated offline installations; does not touch global hosts."""
import argparse,json,os,shutil,hashlib,uuid,subprocess,sys,re,tempfile
from pathlib import Path
from contextlib import contextmanager
src=Path(__file__).resolve().parent
def need(ok,x):
    if not ok:raise RuntimeError(x)
def read(f):return json.loads(f.read_bytes())
def encoded(obj):return obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False,indent=2).encode()
def digest(obj):return hashlib.sha256(encoded(obj)).hexdigest()
def emit(f,obj,tmp=None):
    f.parent.mkdir(exist_ok=True,parents=True)
    if tmp is None:tmp=f.with_name(uuid.uuid4().hex)
    stream=tmp.open('xb')
    try:
        with stream:
            stream.write(encoded(obj))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp,f)
    finally:tmp.unlink(missing_ok=True)
def sha(f):return hashlib.sha256(f.read_bytes()).hexdigest()
def safe(p):
    for f in (p,*p.parents):need(not f.is_symlink() and not f.is_junction(),'linked directory')
    return p.resolve()
def manifest(d):
    return {p.relative_to(d).as_posix():sha(p) for p in d.rglob('*') if safe(p).is_file()}
def verify(d):
    for f,h in read(d/'bundle.json')['sha256'].items():
        target=safe(d/f)
        need(target.is_relative_to(d) and sha(target)==h,'corrupt '+f)
def command(d,m):
    return dict(command=str(d/'python/python.exe'),args=['-I','-B','-X','utf8',str(d/'src/server.py'),'--root',m['workspace'],'--store',m['data']])
JOURNAL='.taskflow-install.json'
ENTRIES=('mcp.json','.agents/plugins/marketplace.json','install.json')

@contextmanager
def install_guard(dest):
    # A second installer must not recover a transaction that is still running.
    # The OS releases the lock on process exit, including forced termination.
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        api=ctypes.WinDLL('kernel32',use_last_error=True)
        api.CreateMutexW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR]
        api.CreateMutexW.restype=wintypes.HANDLE
        api.CloseHandle.argtypes=[wintypes.HANDLE]
        name='Local\\TaskFlow.Install.'+digest(os.path.normcase(str(dest)).encode())
        mutex=api.CreateMutexW(None,False,name)
        err=ctypes.get_last_error()
        if not mutex:raise ctypes.WinError(err)
        try:
            need(err!=183,'install busy')
            yield
        finally:api.CloseHandle(mutex)
    else:
        import fcntl
        parent=dest.parent
        fd=os.open(parent,os.O_RDONLY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield
        finally:os.close(fd)

def snapshot(f):
    safe(f)
    return f.read_bytes() if f.exists() else None
def relative_file(k):
    p=Path(k)
    return bool(p.parts) and not p.anchor and '..' not in p.parts and p.as_posix()==k
def scratch(dest,checksum):return dest/('.taskflow-'+checksum+'.tmp')
def release_dirs(dest,m):
    names=set()
    for r in m['releases']:
        name=r['dir']
        need(Path(name).name==name and name.startswith('bundle-') and safe(dest/name).parent==dest,'invalid path')
        names.add(name)
    return names
def recover(dest,action=None):
    # install.json is written last. Until then undo only recorded changes.
    log=dest/JOURNAL
    raw=snapshot(log)
    if raw is None:return
    record=json.loads(raw)
    t=record['transaction'];checksum=digest(t)
    need(raw==encoded(dict(transaction=t,sha256=checksum)) and
         t['target']==str(dest) and t['product']=='taskflow-rewrite','invalid transaction')
    tmp=scratch(dest,checksum)
    safe(tmp)
    need(not tmp.exists() or tmp.is_file(),'invalid scratch')
    current=[snapshot(dest/k) for k in ENTRIES]
    prior=[None if x is None else bytes.fromhex(x) for x in t['prior']]
    after=t['after']
    need(len(prior)==2 and len(after)==3 and all(re.fullmatch('[0-9a-f]{64}',h) for h in after),'invalid transaction')
    installed=current[-1]
    committed=installed is not None and digest(installed)==after[-1]
    first=t['before'] is None
    need(committed or (None if installed is None else digest(installed))==t['before'],'installation changed')
    for i,old in enumerate(prior):
        need((not committed and current[i]==old) or
             (current[i] is not None and digest(current[i])==after[i]),'entry changed')
    release=t['release']
    if installed is not None:
        m=json.loads(installed)
        need(m['product']=='taskflow-rewrite' and m['active'] in [r['dir'] for r in m['releases']],'wrong product')
        if release:
            matches=[r for r in m['releases'] if Path(r['dir'])==Path(release['dir'])]
            need(matches==([release] if committed else []),'release conflict')
    if first:
        need(release and prior==[None,None] and all(Path(t[k]).is_absolute() for k in ('workspace','data')),'invalid install')
        if not committed and action:
            need(action in ('install','repair'),'incomplete install')
            if action=='repair':need(read(src/'bundle.json')['version']==t['version'],'use matching bundle')
            verify(src)
    # Earlier releases can contain runtime files. Check their directory names
    # against install.json, leaving their contents outside this transaction.
    bundles=set() if first else release_dirs(dest,m)
    if release:bundles.add(release['dir'])
    allowed={JOURNAL,tmp.name,*ENTRIES}
    for parent in (dest,dest/'.agents',dest/'.agents/plugins'):
        if not parent.exists():continue
        for p in parent.iterdir():
            rel=p.relative_to(dest).as_posix()
            safe(p)
            if rel in ('.agents','.agents/plugins') or (parent==dest and p.name in bundles):
                need(p.is_dir(),'invalid directory')
            else:need(rel in allowed and p.is_file(),'unowned '+rel)
    # Check the entire new release before touching any entry, including empty directories.
    if release:
        name=release['dir'];files=release['files']
        need(re.fullmatch('bundle-[0-9a-f]{12}',name) and
             {'bundle.json','dsh/runtime.json','codex/.mcp.json'}<=files.keys() and
             all(relative_file(k) and re.fullmatch('[0-9a-f]{64}',h) for k,h in files.items()),'invalid release')
        d=dest/name
        need(safe(d).parent==dest and (not d.exists() or d.is_dir()),'invalid release')
        dirs={p.as_posix() for k in files for p in Path(k).parents}
        items=[]
        for p in d.rglob('*'):
            rel=p.relative_to(d).as_posix()
            safe(p)
            need((rel in dirs if p.is_dir() else p.is_file() and files.get(rel)==sha(p)),'unowned '+rel)
            items.append(p)
        if committed:need(manifest(d)==files,'release differs')
    tmp.unlink(missing_ok=True)
    if not committed:
        for i,old in enumerate(prior):
            if current[i]==old:continue
            f=dest/ENTRIES[i]
            if old is None:f.unlink()
            else:emit(f,old,tmp)
        if first:
            for p in (dest/'.agents/plugins',dest/'.agents'):
                if p.exists():p.rmdir()
        if release and d.exists():
            for p in sorted(items,key=lambda p:len(p.parts),reverse=True):
                if p.is_dir():p.rmdir()
                else:p.unlink()
            d.rmdir()
    log.unlink()
    if first and not committed:return t
def marketplace(m):
    return dict(name='taskflow-rewrite-local',plugins=[dict(name='taskflow-rewrite',
        source=dict(source='local',path='./'+m['active']+'/codex'),
        policy=dict(installation='AVAILABLE',authentication='ON_INSTALL'),category='Developer Tools')])
def entry(dest,m,cfg,generated=None):
    d=dest/m['active']
    targets=[cfg,marketplace(m),m]
    dest.mkdir(exist_ok=True,parents=True)
    old=[snapshot(dest/k) for k in ENTRIES]
    release=m['releases'][-1] if generated else None
    t=dict(product=m['product'],target=str(dest),workspace=m['workspace'],data=m['data'],version=m['version'],
           before=None if old[-1] is None else digest(old[-1]),release=release,
           prior=[None if x is None else x.hex() for x in old[:2]],after=list(map(digest,targets)))
    checksum=digest(t);tmp=scratch(dest,checksum)
    need(not os.path.lexists(tmp),'scratch exists')
    log=dest/JOURNAL
    # A partial journal must never be mistaken for a live transaction. Stage
    # outside a fresh target so a crash before publication leaves it empty.
    stream=tempfile.NamedTemporaryFile(dir=dest.parent,prefix='.taskflow-init-',delete=False)
    stage=Path(stream.name)
    try:
        with stream:
            stream.write(encoded(dict(transaction=t,sha256=checksum)))
            stream.flush()
            os.fsync(stream.fileno())
        if os.name=='nt':os.rename(stage,log)
        else:os.link(stage,log)
    finally:stage.unlink(missing_ok=True)
    try:
        if generated:
            try:d.mkdir()
            except FileExistsError:
                # A competing creator owns this directory.
                log.unlink()
                raise
            for k,h in release['files'].items():
                f=d/k
                need(safe(f).is_relative_to(d) and not f.exists(),'invalid path')
                if k in generated:emit(f,generated[k],tmp)
                else:
                    f.parent.mkdir(exist_ok=True,parents=True)
                    need(not os.path.lexists(tmp),'scratch exists')
                    shutil.copyfile(src/k,tmp)
                    with tmp.open('r+b') as copied:
                        need(digest(copied.read())==h,'corrupt '+k)
                        os.fsync(copied.fileno())
                    os.replace(tmp,f)
            need(manifest(d)==release['files'],'release differs')
            data=safe(Path(m['data']));data.mkdir(parents=True,exist_ok=True);safe(data/'.taskflow-data').touch()
        verify(d)
        for k,obj,prior in zip(ENTRIES,targets,old):
            need(snapshot(dest/k)==prior,'entry changed')
            emit(dest/k,obj,tmp)
    except BaseException:
        recover(dest)
        raise
    log.unlink()
    print(json.dumps(dict(version=m['version'],path=str(d),store=m['data'],codex=str(dest/'mcp.json'),dsh=str(d/'dsh'))))
def main():
    a=argparse.ArgumentParser()
    a.add_argument('action',choices=['install','repair','upgrade','rollback','verify','uninstall','archive-beta','inspect-beta','restore-beta','grant-tool','revoke-tool'])
    a.add_argument('target',type=Path)
    a.add_argument('--workspace',type=Path);a.add_argument('--data',type=Path)
    a.add_argument('--run',type=Path)
    a.add_argument('--archive')
    a.add_argument('--output',type=Path)
    a.add_argument('--tool')
    a.add_argument('--script',type=Path)
    a.add_argument('--access',choices=['read','write'])
    a.add_argument('--codex',type=Path)
    opt=a.parse_args();dest=safe(opt.target.absolute())
    need(dest!=dest.parent and not src.is_relative_to(dest) and not dest.is_relative_to(src),'dedicated destination')
    if opt.action=='install':dest.parent.mkdir(parents=True,exist_ok=True)
    with install_guard(dest):
        operate(dest,opt)

def operate(dest,opt):
    action=opt.action
    interrupted=recover(dest,action)
    if interrupted:
        opt.workspace=opt.workspace or Path(interrupted['workspace'])
        opt.data=opt.data or Path(interrupted['data'])
        action='install'
    elif action=='repair' and dest.is_dir() and not any(dest.iterdir()):
        # A crash before journal publication leaves no trusted paths to recover.
        # Never infer them from partial files in the parent directory.
        need(opt.workspace and opt.data,
             'empty target: retry repair with the original --workspace and --data')
        action='install'
    if action=='install':
        need(opt.workspace and opt.data,'install requires --workspace and --data')
        need(not dest.exists() or not any(dest.iterdir()),'nonempty')
        root=safe(opt.workspace.absolute());data=safe(opt.data.absolute())
        need(root.is_dir() and (not data.exists() or not any(data.iterdir()) or (data/'.taskflow-data').is_file()),'data')
        paths=[root,data,dest]
        need(not any(x.is_relative_to(y) for i,x in enumerate(paths) for j,y in enumerate(paths) if i!=j),'overlap')
        m=dict(product='taskflow-rewrite',workspace=str(root),data=str(data),releases=[],history=[])
    else:
        m=read(dest/'install.json')
        need(m['product']=='taskflow-rewrite','wrong product')
        need(m['active'] in release_dirs(dest,m),'active')
        need(not Path(m['data']).resolve().is_relative_to(dest),'data overlap')
        for x in dest.rglob('*'):safe(x)
        # Never redirect a verified installation or a subsequent upgrade to a
        # workspace or data directory that disagrees with the active runtime.
        if action!='uninstall':
            active=next(r for r in m['releases'] if r['dir']==m['active'])
            need(active['files'].get('dsh/runtime.json')==digest(command(dest/m['active'],m)),
                 'installation paths differ')
    if action.endswith(('-beta','-tool')):
        d=dest/m['active']
        verify(d)
        need(manifest(d)==next(r['files'] for r in m['releases'] if r['dir']==m['active']),'release differs')
        sys.path.insert(0,str(src/'src'))
        if action.endswith('-tool'):
            import workspace
            print(json.dumps(workspace.install(opt,m,emit)))
            return
        from beta_archive import handle
        print(json.dumps(handle(action,opt,safe(Path(m['data'])),safe(Path(m['workspace'])),dest),ensure_ascii=True))
        return
    if action=='uninstall':
        allowed={'install.json','mcp.json','.agents/plugins/marketplace.json'}
        for r in m['releases']:
            allowed.update(r['dir']+'/'+k for k in r['files'])
        dirs={p.as_posix() for k in allowed for p in Path(k).parents}
        for x in dest.rglob('*'):
            rel=x.relative_to(dest).as_posix()
            need(rel in (dirs if x.is_dir() else allowed),'unowned '+rel)
        shutil.rmtree(dest);print('Removed only managed installation. Retained',m['data']);return
    if action=='rollback':
        need(m['history'],'no previous version')
        previous=m['history'][-1]
        release=next((r for r in m['releases'] if r['dir']==previous),None)
        need(release and manifest(dest/previous)==release['files'],'release differs')
        m['active']=m['history'].pop()
        m['version']=read(dest/m['active']/'bundle.json')['version']
    elif action=='verify':
        d=dest/m['active'];verify(d)
        need(manifest(d)==next(r['files'] for r in m['releases'] if r['dir']==m['active']),'release differs')
        need(read(dest/'mcp.json')==read(d/'codex/.mcp.json'),'config')
        need(read(dest/'.agents/plugins/marketplace.json')==marketplace(m),'registration')
        print('verified',d,m['version']);return
    else:
        verify(src);b=read(src/'bundle.json')
        if action=='repair':need(m['version']==b['version'],'use matching bundle')
        if action=='upgrade':m['history'].append(m['active'])
        new='bundle-'+uuid.uuid4().hex[:12];d=dest/new
        need(not os.path.lexists(d) and all(Path(r['dir'])!=Path(new) for r in m['releases']),'release exists')
        cmd=command(d,m)
        cfg={'mcpServers':{'taskflow-rewrite':dict(command=cmd['command'],args=cmd['args']+['--codex'],
            tool_timeout_sec=510,env_vars=['TF_ENABLE_MODEL','TF_CHAT_PORT','TF_CHAT_MODEL','TF_CHAT_MODELS','TF_CHAT_CATALOG','TF_ENABLE_CODEX_WORKER','TF_CODEX_BIN','CODEX_HOME','TF_ENABLE_AGENT_WORKER','TF_AGENT_ENDPOINT','TF_AGENT_MODEL','TF_AGENT_MODELS','TF_AGENT_API_KEY','HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY','SSL_CERT_FILE','TF_TEST_ROOT'])}}
        generated={'dsh/runtime.json':cmd,'codex/.mcp.json':cfg}
        files=dict(b['sha256'])
        need(all(relative_file(k) for k in files),'invalid path')
        files['bundle.json']=sha(src/'bundle.json')
        files.update({k:digest(v) for k,v in generated.items()})
        m['releases'].append(dict(dir=new,files=files))
        m.update(active=new,version=b['version'])
        entry(dest,m,cfg,generated)
        return
    entry(dest,m,read(dest/m['active']/'codex/.mcp.json'))
if __name__=='__main__':main()
