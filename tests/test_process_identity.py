import ctypes
import errno
import os
from pathlib import Path
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'p1/codex/plugins/taskflow/src'
sys.path.insert(0, str(SRC))
import leases


class ProcessIdentityTests(unittest.TestCase):
    def test_process_identity(self):
        own = leases.birth(os.getpid())
        self.assertIs(type(own), int)
        self.assertGreater(own, 0)
        self.assertEqual(leases.birth(os.getpid()), own)

        # Keep the child alive on stdin while two interpreters identify it.
        script = """
import os, sys
sys.path.insert(0, sys.argv[1])
import leases
print(leases.birth(os.getpid()))
sys.stdin.read()
"""
        with subprocess.Popen(
            [sys.executable, '-I', '-B', '-S', '-c', script, str(SRC)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        ) as child:
            observed = leases.birth(child.pid)
            output, _ = child.communicate(timeout=15)
        self.assertEqual(child.returncode, 0)
        self.assertIs(type(observed), int)
        self.assertGreater(observed, 0)
        self.assertEqual(observed, int(output))
        self.assertIsNone(leases.birth(child.pid))

    @unittest.skipUnless(sys.platform == 'win32', 'Requires Windows ctypes')
    def test_windows_exit_and_unknown_error(self):
        with patch.object(ctypes, 'WinDLL') as load:
            api = load.return_value
            api.OpenProcess.return_value = 123
            api.WaitForSingleObject.return_value = 0
            self.assertIsNone(leases.birth(42))
            api.GetProcessTimes.assert_not_called()
            api.CloseHandle.assert_called_once()
            api.WaitForSingleObject.return_value = -1
            with patch.object(ctypes, 'get_last_error', return_value=6):
                with self.assertRaises(OSError):
                    leases.birth(42)
            api.GetProcessTimes.assert_not_called()
            self.assertEqual(api.CloseHandle.call_count, 2)
            api.OpenProcess.return_value = 0
            with patch.object(ctypes, 'get_last_error', return_value=6):
                with self.assertRaises(OSError):
                    leases.birth(42)


class LinuxBirthTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, 'platform', 'linux'))
        self.boot = self.enterContext(patch.object(Path, 'read_text', autospec=True))
        self.boot.return_value = 'a5c83015-bd66-46ab-98bd-f2e2898a6330\n'
        self.stat = self.enterContext(patch.object(Path, 'read_bytes', autospec=True))

    @staticmethod
    def record(ticks=b'12345', state=b'S'):
        middle = b' '.join(str(i).encode() for i in range(4, 22))
        return b'42 (a ) R (b\n\xff)c) ' + state + b' ' + middle + b' ' + ticks + b' 23 24\n'

    def test_linux_start_ticks_and_reboot(self):
        self.stat.return_value = self.record()
        first = leases.birth(42)
        self.stat.assert_called_once_with(Path('/proc/42/stat'))
        self.boot.assert_called_once_with(Path('/proc/sys/kernel/random/boot_id'), encoding='ascii')
        self.assertIs(type(first), int)
        self.assertGreater(first, 0)
        self.stat.return_value = self.record(state=b'R')
        self.assertEqual(first, leases.birth(42))
        self.stat.return_value = self.record(ticks=b'12346')
        self.assertNotEqual(first, leases.birth(42))
        self.stat.return_value = self.record()
        self.boot.return_value = '5c852328-dd88-4457-8aab-e75260b4c05f'
        self.assertNotEqual(first, leases.birth(42))
        self.stat.return_value = self.record(ticks=b'0')
        self.assertGreater(leases.birth(42), 0)

    def test_linux_exited(self):
        for state in (b'Z', b'X', b'x'):
            self.stat.return_value = self.record(state=state)
            self.assertIsNone(leases.birth(42))
        for error in (FileNotFoundError, ProcessLookupError):
            self.stat.side_effect = error
            self.assertIsNone(leases.birth(42))

    def test_linux_unreadable_or_invalid(self):
        for stat in (b'', b'42 (short) S 4', self.record(b'bad'), self.record(b'-1')):
            self.stat.return_value = stat
            with self.subTest(stat=stat), self.assertRaises(OSError):
                leases.birth(42)
        self.stat.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            leases.birth(42)

    def test_linux_boot_id_errors(self):
        self.stat.return_value = self.record()
        for invalid in ('', 'bad', '00000000-0000-0000-0000-000000000000'):
            self.boot.return_value = invalid
            with self.subTest(boot=invalid), self.assertRaises(OSError):
                leases.birth(42)
        self.boot.side_effect = FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            leases.birth(42)


class MacOSBirthTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, 'platform', 'darwin'))
        self.addCleanup(ctypes.set_errno, ctypes.get_errno())
        self.load = self.enterContext(patch.object(ctypes, 'CDLL'))
        self.pidinfo = self.load.return_value.proc_pidinfo

    def reply(self, status=2, sec=4_500_000_001, usec=123_456, count=136, reported_pid=None):
        def write_info(pid, flavor, arg, buf, size):
            self.assertEqual((pid, flavor, arg, size), (42, 3, 0, 136))
            # Use the native ABI offsets independently of the ctypes definition.
            data = bytearray(size)
            struct.pack_into('=I', data, 4, status)
            struct.pack_into('=I', data, 12, pid if reported_pid is None else reported_pid)
            struct.pack_into('=QQ', data, 120, sec, usec)
            ctypes.memmove(buf, bytes(data), size)
            return count
        self.pidinfo.side_effect = write_info

    def test_macos_start_time_and_zombie(self):
        self.reply()
        self.assertEqual(leases.birth(42), 4_500_000_001_123_456)
        self.load.assert_called_once_with('/usr/lib/libproc.dylib', use_errno=True)
        self.reply(status=5)
        self.assertIsNone(leases.birth(42))
        for sec, usec in ((0, 0), (1, 1_000_000)):
            self.reply(sec=sec, usec=usec)
            with self.assertRaises(OSError):
                leases.birth(42)

    def test_macos_exit_and_errors(self):
        def missing(*args):
            ctypes.set_errno(errno.ESRCH)
            return 0

        self.pidinfo.side_effect = missing
        self.assertIsNone(leases.birth(42))
        # A second failure without errno must not reuse the previous ESRCH.
        self.pidinfo.side_effect = None
        self.pidinfo.return_value = 0
        with self.assertRaises(OSError):
            leases.birth(42)

        def denied(*args):
            ctypes.set_errno(errno.EPERM)
            return -1

        self.pidinfo.side_effect = denied
        with self.assertRaises(PermissionError):
            leases.birth(42)
        self.reply(count=135)
        with self.assertRaises(OSError):
            leases.birth(42)
        self.reply(reported_pid=99, status=5)
        with self.assertRaises(OSError):
            leases.birth(42)


if __name__ == '__main__':
    unittest.main()
