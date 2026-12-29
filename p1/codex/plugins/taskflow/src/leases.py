"""An invalid result token does not terminate its underlying work."""
import ctypes
import errno
import os
import sys
import time
from pathlib import Path
from uuid import UUID


def _linux_birth(pid):
    # Keep boot ID failures separate from the missing-PID case below.
    boot_path = Path('/proc/sys/kernel/random/boot_id')
    try:
        boot = UUID(boot_path.read_text(encoding='ascii').strip()).int
    except ValueError as exc:
        raise OSError(errno.EIO, 'Invalid Linux boot ID') from exc
    if not boot:
        raise OSError(errno.EIO, 'Invalid Linux boot ID')

    path = Path(f'/proc/{pid:d}/stat')
    try:
        stat = path.read_bytes()
    except (FileNotFoundError, ProcessLookupError):
        return None

    # comm may contain parentheses, newlines and arbitrary non-UTF-8 bytes.
    # After its final ')' the state is field 3 and starttime is field 22.
    name, _, tail = stat.rpartition(b')')
    fields = tail.split()
    if (not name.startswith(f'{pid} ('.encode()) or len(fields) < 20
            or len(fields[0]) != 1 or not fields[19].isdigit()):
        raise OSError(errno.EIO, f'Invalid process data in {path}')
    if fields[0] in (b'Z', b'X', b'x'):
        return None

    ticks = int(fields[19])
    if ticks >= 1 << 64:
        raise OSError(errno.EIO, f'Invalid start time in {path}')
    # Kernel ticks can start at zero and repeat on the next boot.
    return (boot << 64) | ticks


_PROC_PIDTBSDINFO = 3


class _ProcBsdInfo(ctypes.Structure):
    _fields_ = [
        ('pbi_flags', ctypes.c_uint32),
        ('pbi_status', ctypes.c_uint32),
        ('pbi_xstatus', ctypes.c_uint32),
        ('pbi_pid', ctypes.c_uint32),
        ('_ppid_through_rfu_1', ctypes.c_uint32 * 8),
        ('pbi_comm', ctypes.c_char * 16),
        ('pbi_name', ctypes.c_char * 32),
        ('_nfiles_through_nice', ctypes.c_uint32 * 6),
        ('pbi_start_tvsec', ctypes.c_uint64),
        ('pbi_start_tvusec', ctypes.c_uint64),
    ]


def _macos_birth(pid):
    proc_pidinfo = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True).proc_pidinfo
    proc_pidinfo.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                             ctypes.c_void_p, ctypes.c_int)
    proc_pidinfo.restype = ctypes.c_int
    info = _ProcBsdInfo()
    size = ctypes.sizeof(info)
    ctypes.set_errno(0)
    count = proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(info), size)
    if count <= 0:
        error = ctypes.get_errno() or errno.EIO
        if error == errno.ESRCH:
            return None
        raise OSError(error, f'proc_pidinfo({pid}) failed ({os.strerror(error)})')
    if count != size:
        raise OSError(errno.EIO, f'Incomplete proc_pidinfo result for PID {pid}')
    if info.pbi_pid != pid:
        raise OSError(errno.EIO, f'Mismatched proc_pidinfo result for PID {pid}')
    if info.pbi_status == 5:  # SZOMB
        return None
    if not 0 < info.pbi_start_tvsec < 1 << 63 or info.pbi_start_tvusec >= 1_000_000:
        raise OSError(errno.EIO, f'Invalid start time for PID {pid}')
    return info.pbi_start_tvsec * 1_000_000 + info.pbi_start_tvusec


def birth(pid):
    # Process identity across MCP restarts. Unknown access fails closed.
    if sys.platform.startswith('linux'):
        return _linux_birth(pid)
    if sys.platform == 'darwin':
        return _macos_birth(pid)
    if sys.platform != 'win32':
        raise NotImplementedError(f'Process identity unavailable on {sys.platform}')

    from ctypes import wintypes as w
    dll=ctypes.WinDLL('kernel32',use_last_error=True)
    dll.OpenProcess.restype=w.HANDLE
    h=dll.OpenProcess(0x101000,False,pid)
    if not h:
        error=ctypes.get_last_error()
        # ERROR_ACCESS_DENIED does not prove that the process exited.
        if pid!=os.getpid() and error==87:return None
        raise ctypes.WinError(error)
    handle=w.HANDLE(h)
    try:
        status=dll.WaitForSingleObject(handle,0)
        if status==0:return None
        if status!=258:raise ctypes.WinError(ctypes.get_last_error())  # expected WAIT_TIMEOUT
        stamps=[ctypes.c_ulonglong() for _ in range(4)]
        if not dll.GetProcessTimes(handle,*map(ctypes.byref,stamps)):raise ctypes.WinError(ctypes.get_last_error())
        return stamps[0].value
    finally:dll.CloseHandle(handle)

def revoke(s,nodes,reason):
    for i in nodes:
        a=s['active'].pop(i,None)
        if not a:continue
        row=next(x for x in s['attempts'] if x['id']==a['id'])
        row.update(revoked=time.time(),error=reason)
        if not a.get('manual') and a.get('hostPid'):
            s.setdefault('draining',{})[a['id']]=a
        else:row.update(end=time.time())

def cleanup_attempt_dirs(store,run_id,ticket):
    import attempt_sandbox as sandbox
    base=Path(store)/run_id/ticket
    for name in ('codex-home','sandbox','tmp'):
        target=base/name
        if target.exists():sandbox.cleanup_sandbox(target)

def may_be_alive(attempt, role):
    """Retain an attempt until absence or PID reuse is positively observed."""
    pid = attempt.get(role + 'Pid')
    if not pid:
        return role == 'host'  # Not all tasks spawn a worker process.
    try:
        current = birth(pid)
    except OSError:
        return True
    recorded = attempt.get(role + 'Birth')
    return current is not None and (recorded is None or current == recorded)


def sweep_orphans(store,db):
    # Remove leftover attempt credential/sandbox dirs from hard-crashed runs.
    root=Path(store)
    live=set()
    for run_id,body in db.execute('select id,body from runs'):
        try:
            import json
            s=json.loads(body)
        except Exception:continue
        for a in [*s.get('active',{}).values(),*s.get('draining',{}).values()]:
            if may_be_alive(a, 'host') or may_be_alive(a, 'worker'):
                live.add((run_id,a['id']))
    for item in root.glob('*/*/codex-home'):
        attempt_dir=item.parent
        key=(attempt_dir.parent.name,attempt_dir.name)
        if key not in live:
            cleanup_attempt_dirs(root,key[0],key[1])

def reap(s,store=None):
    # A live host owns the final usage and late callback. If the host died,
    # a child may survive it and must exit before its slot can be reused.
    retired=s.get('draining',{})
    for ticket,a in list(retired.items()):
        if may_be_alive(a, 'host') or may_be_alive(a, 'worker'):continue
        del retired[ticket]
        if store is not None:cleanup_attempt_dirs(store,s['id'],ticket)
        row=next(x for x in s['attempts'] if x['id']==ticket)
        row.update(end=time.time(),exitObservedAfterRestart=True)
        s['events'].append(dict(event='orphan_exited',at=time.time(),v=s['v'],attempt=ticket))

def reap_stopped(db,store,owner):
    # Stopped runs never enter pump() again. Reap only confirmed exits under
    # the same write lock as a restart or thread switch, preserving live leases.
    import json
    for key,body in db.execute('select id,body from runs where owner=?',(owner,)):
        s=json.loads(body)
        if s['phase'] not in ('stopped','rejected','rolled_back','delivered') or not s.get('draining'):
            continue
        count=len(s['draining'])
        reap(s,store)
        if len(s['draining'])!=count:
            db.execute('update runs set body=? where id=? and owner=?',
                       (json.dumps(s,ensure_ascii=False,separators=(',',':')),key,owner))

