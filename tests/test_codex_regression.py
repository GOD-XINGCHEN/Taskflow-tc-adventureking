"""Regression tests for the Codex worker and its private attempt directory."""
from contextlib import nullcontext
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SRC = Path(__file__).resolve().parents[1] / "p1/codex/plugins/taskflow/src"


def setUpModule():
    global sandbox, worker, discovery
    # Worker functions also import core and the process tree at call time.
    unittest.enterModuleContext(patch.object(sys, 'path', [str(SRC), *sys.path]))
    import attempt_sandbox as sandbox
    import codex_worker as worker
    import worker_discovery as discovery


class CodexRegressionTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.'))).resolve()
        self.root = self.base / 'project'
        self.root.mkdir()

    def run_worker(self, stdout, *, job=None, upstream=None, interrupt=None, inspect=None, files=()):
        proc = SimpleNamespace(pid=123, stdout=io.BytesIO(stdout), returncode=0,
                               poll=Mock(return_value=None if interrupt else 0))
        cancel = Mock()
        cancel.is_set.return_value = False
        cancel.wait.return_value = interrupt == 'cancelled'
        node = dict(task='Compare versions', files=list(files), timeoutSeconds=0 if interrupt == 'timeout' else 300)

        def launch(args, *, cwd, stdin, **kwargs):
            if inspect:
                inspect(cwd, stdin.read().decode('utf8'))
            return nullcontext(proc)

        tree = 'codex_worker._windows_tree' if os.name == 'nt' else 'posix_tree.process_tree'
        with (patch(tree, side_effect=launch),
              patch.object(worker.leases, 'birth', return_value=1),
              patch.object(worker, '_prepare_codex_home'),
              patch.object(discovery, 'resolve_codex', return_value='codex'),
              patch.object(discovery, '_codex_defaults', return_value=(None, None))):
            return worker.run_codex_task(self.root, self.base, 'run', 'attempt', node,
                                         job or {}, upstream or {}, cancel)

    def test_long_reference_survives_upstream_overlay(self):
        original = 'old-' + 'x' * 16001 + '-end'
        job = dict(data={'ref:old': original, 'ref:other': 'unchanged', 'ref:lines': 'excerpt',
                         'previous': 'y' * 17000},
                   refPaths={'ref:old': 'doc.txt', 'ref:other': 'other.txt'},
                   refFiles={'doc.txt': original, 'other.txt': 'unchanged'})

        def inspect(directory, prompt):
            self.assertEqual((directory / 'doc.txt').read_text(), 'new')
            context = prompt.split('\nUpstream and references: ', 1)[1]
            refs, preview = context.split('\nUpstream preview: ', 1)
            self.assertEqual(json.loads(refs), {'ref:old': original, 'ref:lines': 'excerpt',
                                                'ref:other': {'mountedFile': 'other.txt'}})
            self.assertIn(' [truncated]\nUpstream files:', preview)

        result = self.run_worker(b'compared\n', job=job, upstream={'doc.txt': 'new'}, inspect=inspect)
        self.assertEqual(result['value'], 'compared')
        self.assertEqual(result['usage'], {'requests': 1})
        self.assertEqual(result['workerMeta']['ignoredChanges'], [])

    def test_failed_turn_with_zero_exit_does_not_return_baseline(self):
        stdout = (b'{"type":"turn.started"}\n'
                  b'{"type":"turn.failed","error":{"message":"failed"}}\n')
        result = self.run_worker(stdout, files=['out.txt'], job=dict(outputBases={'out.txt': 'old'}))
        self.assertEqual(result['error'], 'codex_exit')
        self.assertNotIn('value', result)
        self.assertNotIn('notSent', result)
        self.assertEqual(result['workerMeta']['exitCode'], 0)
        self.assertEqual(result['workerMeta']['diagnostic'], 'failed')

    def test_later_completed_turn_recovers_from_failure(self):
        stdout = (b'{"type":"turn.started"}\n'
                  b'{"type":"turn.failed","message":"retry"}\n'
                  b'{"type":"turn.started"}\n'
                  b'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n'
                  b'{"type":"turn.completed"}\n')
        result = self.run_worker(stdout)
        self.assertNotIn('error', result)
        self.assertEqual(result['value'], 'ok')
        self.assertEqual(result['usage'], dict(requests=2))

    def test_incomplete_turn_usage_does_not_invent_a_total(self):
        for first, second in [(dict(input_tokens=10), dict(output_tokens=5)),
                              (dict(input_tokens=10, output_tokens=5), None),
                              (dict(input_tokens=10, output_tokens=False), dict(input_tokens=0, output_tokens=5))]:
            with self.subTest(first=first, second=second):
                events = [dict(type='turn.started'), dict(type='turn.completed', usage=first),
                          dict(type='turn.started'), dict(type='turn.completed', usage=second)]
                stdout = b''.join(json.dumps(event).encode() + b'\n' for event in events)
                result = self.run_worker(stdout)
                self.assertEqual(result['usage'], dict(requests=2, input=10, output=5))
                self.assertEqual(result['workerMeta']['turns'], 2)
                self.assertNotIn('tokensUsed', result['workerMeta'])

    def test_completed_turn_usage_survives_cancellation_and_timeout(self):
        events = [
            dict(type='thread.started', thread_id='thread-1'),
            dict(type='turn.started'),
            dict(type='turn.completed', usage=dict(input_tokens=10, cached_input_tokens=3, output_tokens=2)),
            dict(type='turn.started'),
            dict(type='turn.completed', turn_id='last', usage=dict(input_tokens=7, output_tokens=4)),
        ]
        stdout = b''.join(json.dumps(event).encode() + b'\n' for event in events)
        for reason in ('cancelled', 'timeout', None):
            with self.subTest(reason=reason):
                result = self.run_worker(stdout, interrupt=reason)
                self.assertEqual(result.get('error'), reason)
                self.assertNotIn('notSent', result)
                self.assertEqual(result['usage'], dict(requests=2, input=17, cached=3, output=6, total=23))
                meta = result['workerMeta']
                self.assertEqual(meta['tokensUsed'], 23)
                self.assertEqual(meta['threadId'], 'thread-1')
                self.assertEqual(meta['turnId'], 'last')

    def test_interrupted_before_usage_does_not_invent_tokens(self):
        result = self.run_worker(b'{"type":"turn.started"}\n'
                                 b'{"type":"item.completed","item":{"type":"command_execution"}}\n',
                                 interrupt='cancelled')
        self.assertEqual(result['error'], 'cancelled')
        self.assertNotIn('usage', result)
        self.assertNotIn('tokensUsed', result['workerMeta'])
        self.assertEqual(result['workerMeta']['turns'], 1)
        self.assertEqual(result['workerMeta']['toolCalls'], 1)

    def test_windows_apps_uses_native_program_files(self):
        with patch.dict(os.environ, {'ProgramFiles':str(self.base)}, clear=True):
            self.assertEqual(discovery._windows_apps(), self.base/'WindowsApps')

    def test_timeout_after_sending_is_a_transport_error(self):
        import provider
        with (patch.dict(os.environ,TF_CHAT_PORT='1'),
              patch.object(provider.routing,'catalog',return_value={}),
              patch.object(provider.routing,'supports',return_value=True),
              patch.object(provider.http.client,'HTTPConnection') as http):
            http.return_value.getresponse.side_effect=TimeoutError
            result=provider.request({},dict(task='ping',provider='chat',model='mock'))
        self.assertEqual(result,dict(error='model_transport',usage=dict(requests=1)))

    def test_explicit_binary_recovers_after_version_timeout(self):
        exe = self.base / ('codex.exe' if os.name == 'nt' else 'codex')
        exe.touch(mode=0o700)
        args = [str(exe), '--version']
        probes = [subprocess.TimeoutExpired(args, 5),
                  subprocess.CompletedProcess(args, 0, stdout=b'codex-cli 1.2.3\n')]
        self.addCleanup(discovery._version.cache_clear)
        with (patch.dict(os.environ, TF_CODEX_BIN=str(exe), TF_ENABLE_CODEX_WORKER='1'),
              patch.object(discovery, '_codex_defaults', return_value=(None, None)),
              patch.object(discovery.subprocess, 'run', side_effect=probes) as run):
            self.assertEqual(discovery.codex_info()['reason'], 'version_failed')
            self.assertEqual(discovery.resolve_codex(), exe)
            self.assertEqual(discovery.codex_info()['version'], '1.2.3')
            self.assertEqual(run.call_count, 2)

    def test_move_mounted_template_to_declared_output(self):
        directory = self.base / 'sandbox'
        paths = ['result.txt']
        baseline = sandbox.prepare_sandbox(self.root, directory, {}, {'template.txt': 'body', 'keep.txt': 'keep'},
                                           declared_files=paths)
        (directory / 'template.txt').rename(directory / 'result.txt')
        files, ignored = sandbox.collect_outputs(directory, paths, baseline)
        self.assertEqual(files, {'result.txt': 'body'})
        self.assertEqual(ignored, ['template.txt'])

    def test_deleted_and_existing_changes_share_limit(self):
        directory = self.base / 'sandbox'
        directory.mkdir()
        (directory / 'added.txt').write_bytes(b'new')
        baseline = {f'gone{i}.txt': 'missing' for i in range(70)}
        files, ignored = sandbox.collect_outputs(directory, [], baseline)
        self.assertEqual(files, {})
        self.assertEqual(len(ignored), 64)
        self.assertIn('added.txt', ignored)
        self.assertEqual(len(set(ignored) & baseline.keys()), 63)


if __name__ == '__main__':
    unittest.main()
