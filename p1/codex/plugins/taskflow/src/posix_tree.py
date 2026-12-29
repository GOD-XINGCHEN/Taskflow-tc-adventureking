"""Supervise an isolated process group on Linux and macOS.

The private pipe is held only by the MCP host. Cancellation and an abrupt host
exit both close it. The supervisor lives outside the worker's process group.
"""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import select
import signal
import subprocess
import sys


@contextmanager
def process_tree(args, **kwargs):
    read_fd, stop = os.pipe()
    proc = None
    try:
        try:
            # No shell, no user site packages and no implicit working-directory imports.
            proc = subprocess.Popen(
                [sys.executable, '-I', '-B', '-S', str(Path(__file__).resolve()), str(read_fd), *args],
                start_new_session=True, pass_fds=(read_fd,), **kwargs)
        finally:
            os.close(read_fd)
        yield proc
    finally:
        os.close(stop)
        if proc is not None:
            proc.wait(timeout=6)


def _kill_group(worker):
    try:
        os.killpg(worker.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    except PermissionError as exc:
        # Darwin can return EPERM for a group containing only the unreaped
        # leader. Reap an exited leader and verify that the group vanished.
        # Never send another terminating signal after releasing its PID.
        if sys.platform != 'darwin' or exc.errno != errno.EPERM or worker.poll() is None:
            raise
        try:
            os.killpg(worker.pid, 0)
        except ProcessLookupError:
            return
        raise


def supervise(fd, args):
    os.set_inheritable(fd, False)
    # The child gets a new process group in this private session. Keep the
    # group leader unreaped while killing descendants where waitid is available.
    if select.select([fd], [], [], 0)[0]:
        return 125
    worker = subprocess.Popen(args, process_group=0)
    try:
        while not select.select([fd], [], [], .025)[0]:
            if hasattr(os,'waitid') and hasattr(os,'WNOWAIT'):
                if os.waitid(os.P_PID, worker.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG):
                    break
            elif worker.poll() is not None:
                break
    finally:
        try:
            _kill_group(worker)
            worker.wait()
        finally:
            os.close(fd)
    code = worker.returncode
    return code if code >= 0 else 128-code


if __name__=='__main__':
    sys.exit(supervise(int(sys.argv[1]), sys.argv[2:]))
