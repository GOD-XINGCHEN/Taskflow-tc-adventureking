"""Platform edge cases using synthetic process records and path metadata."""
import ctypes
import errno
import json
from pathlib import Path
import stat
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / "p1/codex/plugins/taskflow/src"
sys.path.insert(0, str(SRC))
import leases
import skill_source


class MacOSBirthTests(unittest.TestCase):
    def test_macos_incomplete_or_invalid_start_is_unknown(self):
        self.addCleanup(ctypes.set_errno, ctypes.get_errno())
        self.enterContext(patch.object(leases, 'sys', SimpleNamespace(platform='darwin')))
        libproc = self.enterContext(patch.object(ctypes, 'CDLL')).return_value

        def reply(pid, flavor, arg, buf, size):
            # Native status, PID and timeval start at offsets 4, 12 and 120.
            data = struct.pack('=4xI4xI104xQQ', status, pid, sec, usec)
            self.assertEqual(size, len(data))
            ctypes.memmove(buf, data, count)
            return count

        libproc.proc_pidinfo.side_effect = reply
        for count, status, sec, usec in (
            (16, 5, 0, 0),            # A partial zombie record cannot prove exit.
            (128, 2, 10, 1),          # Missing microseconds cannot default to zero.
            (136, 2, 0, 1),           # Require positive seconds even with nonzero usec.
            (136, 2, 2**64 - 1, 0),   # Reject the bit pattern of -1 seconds.
            (136, 2, 10, 2**32 + 1),  # Check the full width of tv_usec.
        ):
            with self.subTest(count=count, sec=sec, usec=usec):
                with self.assertRaises(OSError) as error:
                    leases.birth(42)
                self.assertEqual(error.exception.errno, errno.EIO)


class LeaseSweepTests(unittest.TestCase):
    def setUp(self):
        self.store = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cleanup = self.enterContext(patch.object(leases, 'cleanup_attempt_dirs'))

    def sweep(self, *attempts):
        active = {a['id']: a for a in attempts}
        for ticket in active:
            (self.store / 'run' / ticket / 'codex-home').mkdir(parents=True)
        db = Mock()
        db.execute.return_value = [('run', json.dumps({'active': active}))]
        leases.sweep_orphans(self.store, db)

    def test_windows_access_denied_preserves_active_lease(self):
        with (
            patch.object(leases, 'sys', SimpleNamespace(platform='win32')),
            patch.object(leases, 'os') as os_api,
            patch.object(leases, 'ctypes') as win,
        ):
            os_api.getpid.return_value = 1
            open_process = win.WinDLL.return_value.OpenProcess
            open_process.return_value = 0
            win.get_last_error.return_value = 5  # ERROR_ACCESS_DENIED
            win.WinError.return_value = PermissionError(errno.EACCES, 'denied')
            self.sweep(dict(id='busy', hostPid=42, hostBirth=10))
            open_process.assert_called_once()
            self.cleanup.assert_not_called()

    def test_reuse_requires_known_births_for_both_owners(self):
        # A missing original birth or a surviving worker still protects the attempt.
        with patch.object(leases, 'birth', return_value=30):
            self.sweep(
                dict(id='unknown-host', hostPid=41, hostBirth=None),
                dict(id='unknown-worker', hostPid=42, hostBirth=10, workerPid=43),
                dict(id='live-worker', hostPid=44, hostBirth=10, workerPid=45, workerBirth=30),
                dict(id='reused', hostPid=46, hostBirth=10, workerPid=47, workerBirth=20),
            )
        self.cleanup.assert_called_once_with(self.store, 'run', 'reused')

    def test_unknown_identity_blocks_reap_until_worker_exits(self):
        entry = dict(id='busy', hostPid=8, hostBirth=10, workerPid=9)
        state = dict(id='job', v=1, draining={'busy': entry}, events=[], attempts=[dict(entry)])
        for response in ([PermissionError()], [11, OSError()], [None, 20]):
            with patch.object(leases, 'birth', side_effect=response):
                leases.reap(state, self.store)
            self.assertIn('busy', state['draining'])
            self.cleanup.assert_not_called()
        with patch.object(leases, 'birth', return_value=None):
            leases.reap(state, self.store)
        self.assertFalse(state['draining'])
        self.cleanup.assert_called_once_with(self.store, 'job', 'busy')
        self.assertEqual(state['events'][0]['event'], 'orphan_exited')


class WindowsSkillPathTests(unittest.TestCase):
    def test_skill_directory_rejects_links_and_other_reparse_points(self):
        self.enterContext(patch.object(skill_source, 'os', SimpleNamespace(name='nt')))
        path = Mock(spec=Path)
        path.name = 'guides'
        directory = stat.FILE_ATTRIBUTE_DIRECTORY
        path.is_junction.return_value = False
        path.lstat.return_value = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=directory)
        self.assertIs(skill_source._inspect(path), path.lstat.return_value)

        # Each signal alone must block descent, including an unrecognized reparse tag.
        for mode, junction, attrs in (
            (stat.S_IFLNK, False, 0),
            (stat.S_IFDIR, True, directory),
            (stat.S_IFDIR, False, directory | stat.FILE_ATTRIBUTE_REPARSE_POINT),
        ):
            with self.subTest(mode=mode, junction=junction, attrs=attrs):
                path.is_junction.return_value = junction
                path.lstat.return_value = SimpleNamespace(st_mode=mode, st_file_attributes=attrs)
                with self.assertRaises(skill_source.Refusal):
                    skill_source._inspect(path)


if __name__ == '__main__':
    unittest.main()
