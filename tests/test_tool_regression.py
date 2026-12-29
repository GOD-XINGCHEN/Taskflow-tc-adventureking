"""Regression tests for host replies, tool results and skill descriptions."""
import hashlib
from http.client import HTTPResponse
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'p1' / 'codex' / 'plugins' / 'taskflow' / 'src'))
try:
    import attempt_sandbox
    import core
    import host_tools
    import provider
    import skill_source
    import work_runner
    import worker_discovery
    from planner import Refusal
finally:
    sys.path.pop(0)


class MailboxTests(unittest.TestCase):
    def invoke_at_deadline(self, reply):
        mailbox = host_tools.Mailbox()
        state = dict(id='job', v=1, phase='running', active={'node': {'id': 'attempt'}})
        clock = Mock()
        clock.monotonic.return_value = 0

        def check_access():
            # A poll missed the reply. The access check finishes at the deadline.
            if clock.monotonic.return_value == 0:
                clock.monotonic.return_value = 0.99
                if reply is not None:
                    request, = mailbox.pending(state)
                    result = mailbox.reply(state, dict(request, **reply))
                    self.assertEqual(result, dict(accepted=True, request=request['request']))
                clock.monotonic.return_value = 1
            return False

        access = SimpleNamespace(key='job', version=1, node={'id': 'node'},
                                 ticket='attempt', is_set=check_access)
        with patch.object(host_tools, 'time', clock), patch.object(
                host_tools.threading.Event, 'wait', side_effect=[False, True]):
            return mailbox.invoke(access, 'plugin', 'lookup', {}, 1)

    def test_accepted_reply_survives_deadline(self):
        self.assertEqual(self.invoke_at_deadline(dict(text='ok')), 'ok')

    def test_accepted_decline_survives_deadline(self):
        with self.assertRaisesRegex(Refusal, 'host_declined'):
            self.invoke_at_deadline(dict(decline=True))

    def test_missing_reply_still_times_out(self):
        with self.assertRaisesRegex(Refusal, 'host_timeout'):
            self.invoke_at_deadline(None)


class WorkerDiscoveryTests(unittest.TestCase):
    def test_windowsapps_checks_both_program_files_roots_in_order(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first, second = root / 'native', root / 'other'
            env = dict(SYSTEMROOT=str(root), ProgramW6432=str(first), ProgramFiles=str(second),
                       TF_ENABLE_CODEX_WORKER='1')
            windows = SimpleNamespace(name='nt', environ=env, getenv=env.get)
            relative = 'WindowsApps/OpenAI.Codex_1/app/resources/codex.exe'
            exe = second / relative
            exe.parent.mkdir(parents=True)
            exe.touch()
            with patch.multiple(worker_discovery, os=windows, _version=Mock(return_value='1'),
                                _codex_defaults=Mock(return_value=(None, None))), \
                    patch.object(worker_discovery.shutil, 'which', return_value=None):
                info = worker_discovery.codex_info()
                self.assertTrue(info['available'])
                self.assertEqual(info['source'], 'windowsapps')
                self.assertEqual(worker_discovery.resolve_codex(), exe)
                preferred = first / relative
                preferred.parent.mkdir(parents=True)
                preferred.touch()
                self.assertEqual(worker_discovery.resolve_codex(), preferred)


class ToolOutputTests(unittest.TestCase):
    def run_codex_tool(self, value, reads, files=()):
        root, jobdir = MagicMock(), MagicMock()
        (root / 'tool.py').read_bytes.return_value = b'tool'
        (jobdir / 'tf-write-probe').exists.return_value = False
        (jobdir / 'out' / 'a.txt').read_bytes.return_value = b'ok'
        payload = dict(exe='codex', task='lookup', files=list(files),
                       job=dict(data={}, contract={}, mail=[]),
                       metadata=dict(name='lookup', version='1', host='codex',
                                     sha256=hashlib.sha256(b'tool').hexdigest()))
        proc = Mock()
        preview = None
        commands = iter(['probe', 'tool'])

        def reply(timeout):
            nonlocal preview
            request = json.loads(proc.stdin.write.call_args.args[0])
            method, params = request['method'], request['params']
            result = {}
            if method == 'windowsSandbox/readiness':
                result = dict(status='ready')
            elif method == 'thread/start':
                result = dict(thread=dict(id='parent'))
            elif method == 'thread/inject_items':
                preview = params['items'][0]['content'][0]['text']
            elif method == 'thread/fork':
                result = dict(thread=dict(id='child', forkedFromId='parent', preview=preview))
            elif method == 'command/exec':
                if next(commands) == 'probe':
                    return dict(id=request['id'], error=dict(message='PermissionError: tf-write-probe'))
                marker = params['command'][-1]
                stdout = json.dumps(dict(value=value), ensure_ascii=False) + marker + json.dumps(reads)
                result = dict(exitCode=0, stdout=stdout)
            else:
                self.assertEqual(method, 'initialize')
            return dict(id=request['id'], result=result)

        scan = Mock(side_effect=[{}, {'out/' + key: 'digest' for key in files}])
        with patch.multiple(work_runner, root=root, jobdir=jobdir, scan=scan,
                            os=SimpleNamespace(name='nt', environ={}), contain=Mock(),
                            subprocess=Mock(), threading=Mock(), queue=Mock()):
            work_runner.subprocess.Popen.return_value = proc
            work_runner.queue.Queue.return_value.get.side_effect = reply
            return work_runner.execute(payload, {})

    def run_read_only(self, value, reads):
        return self.run_codex_tool(value, reads)

    def test_trace_does_not_count_toward_output_limit(self):
        overhead = len(json.dumps(dict(value='')).encode())
        for size, reads in [(127980, {}), (128000, {'inputs.json': 'a' * 64})]:
            with self.subTest(size=size):
                value = 'x' * (size - overhead)
                self.assertEqual(self.run_read_only(value, reads), value)

    def test_output_limit_still_counts_utf8_bytes(self):
        overhead = len(json.dumps(dict(value='')).encode())
        value = 'x' * (128001 - overhead - len('字'.encode())) + '字'
        with self.assertRaisesRegex(ValueError, 'tool_output'):
            self.run_read_only(value, {})

    def test_write_trace_does_not_count_toward_output_limit(self):
        overhead = len(json.dumps(dict(value='')).encode())
        for size, reads in [(127980, {}), (128000, {'inputs.json': 'a' * 64})]:
            with self.subTest(size=size):
                value = 'x' * (size - overhead)
                self.assertEqual(self.run_codex_tool(value, reads, ['a.txt']), {'a.txt': 'ok'})

    def test_write_output_limit_still_counts_utf8_bytes(self):
        overhead = len(json.dumps(dict(value='')).encode())
        value = 'x' * (128001 - overhead - len('字'.encode())) + '字'
        with self.assertRaisesRegex(ValueError, '^tool_output$'):
            self.run_codex_tool(value, {}, ['a.txt'])

    def run_local_write(self, root, files, actual, body=b''):
        (root / 'tool.py').write_bytes(b'tool')
        payload = dict(exe=None, task='write', files=files,
                       job=dict(data={}, contract={}, mail=[]),
                       metadata=dict(name='write', version='1', host='local',
                                     sha256=hashlib.sha256(b'tool').hexdigest()))

        def launch(cmd, cwd, **kwargs):
            for key, value in actual.items():
                path = cwd / 'out' / key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(value.encode())
            stdout = body + (cmd[-1] + '{}').encode()
            return Mock(returncode=0, communicate=Mock(return_value=(stdout, None)))

        with patch.multiple(work_runner, root=root, jobdir=root / 'workspace',
                            os=SimpleNamespace(name='nt'), contain=Mock(), subprocess=Mock()):
            work_runner.subprocess.Popen.side_effect = launch
            return work_runner.execute(payload, {})

    def test_local_write_limits_body_bytes_without_trace(self):
        overhead = len(json.dumps(dict(value='')).encode())
        files = {'a.txt': 'ok'}
        for size in (128000, 128001):
            with self.subTest(size=size), TemporaryDirectory() as directory:
                value = 'x' * (size - overhead - len('字'.encode())) + '字'
                body = json.dumps(dict(value=value), ensure_ascii=False).encode()
                if size == 128000:
                    self.assertEqual(self.run_local_write(Path(directory), list(files), files, body), files)
                else:
                    with self.assertRaisesRegex(ValueError, '^tool_output$'):
                        self.run_local_write(Path(directory), list(files), files, body)

    def test_local_write_rejects_unreadable_output_directory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            extra = root / 'workspace' / 'out' / 'extra'
            iterdir = Path.iterdir

            def restricted(path):
                if path == extra:
                    raise PermissionError('unreadable output directory')
                return iterdir(path)

            actual = {'a.txt': 'ok', 'extra/b.txt': 'extra'}
            with patch.object(Path, 'iterdir', restricted), self.assertRaises(PermissionError):
                self.run_local_write(root, ['a.txt'], actual)

    def test_local_write_preserves_declared_directory_spelling(self):
        with TemporaryDirectory() as directory:
            files = {'Docs/a.txt': 'A', 'docs/b.txt': 'B'}
            self.assertEqual(self.run_local_write(Path(directory), list(files), files), files)

    def test_local_write_requires_the_declared_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'Docs').mkdir()
            actual = {'Docs/b.txt': 'B'}
            if (root / 'docs').exists():
                self.assertEqual(self.run_local_write(root, ['docs/b.txt'], actual), {'docs/b.txt': 'B'})
            else:
                with self.assertRaisesRegex(ValueError, '^tool_outputs$'):
                    self.run_local_write(root, ['docs/b.txt'], actual)

    def test_local_write_rejects_extra_output(self):
        with TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, '^tool_outputs$'):
            self.run_local_write(Path(directory), ['Docs/a.txt'], {'Docs/a.txt': 'A', 'docs/b.txt': 'B'})


class SandboxOutputTests(unittest.TestCase):
    def test_upstream_directory_spelling_does_not_create_changes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            sandbox = root / 'sandbox'
            upstream = {'Docs/a.txt': 'A', 'docs/b.txt': 'B'}
            baseline = attempt_sandbox.prepare_sandbox(root / 'project', sandbox, upstream, declared_files=[])
            self.assertEqual(attempt_sandbox.collect_outputs(sandbox, [], baseline), ({}, []))
            second = sandbox / 'docs/b.txt'
            second.write_bytes(b'changed')
            entry = 'Docs/b.txt' if (sandbox / 'Docs/b.txt').exists() else 'docs/b.txt'
            self.assertEqual(attempt_sandbox.collect_outputs(sandbox, [], baseline), ({}, [entry]))
            second.unlink()
            self.assertEqual(attempt_sandbox.collect_outputs(sandbox, [], baseline), ({}, ['docs/b.txt']))

    def test_upstream_case_variant_requires_same_file(self):
        with TemporaryDirectory() as directory:
            sandbox = Path(directory).resolve()
            (sandbox / 'Report.txt').write_bytes(b'old')
            baseline = {'report.txt': hashlib.sha256(b'old').hexdigest()}
            expected = [] if (sandbox / 'report.txt').exists() else ['Report.txt', 'report.txt']
            self.assertEqual(attempt_sandbox.collect_outputs(sandbox, [], baseline), ({}, expected))
            (sandbox / 'report.txt').write_bytes(b'old')
            self.assertEqual(attempt_sandbox.collect_outputs(sandbox, [], baseline), ({}, expected[:1]))

    def test_case_variant_on_current_volume(self):
        with TemporaryDirectory() as directory:
            sandbox = Path(directory).resolve()
            original = sandbox / 'report.txt'
            other = sandbox / 'Report.txt'
            original.write_bytes(b'old')
            alias = other.exists()
            other.write_bytes(b'new')
            baseline = {'report.txt': hashlib.sha256(b'old').hexdigest()}
            files, ignored = attempt_sandbox.collect_outputs(sandbox, ['report.txt'], baseline)
            self.assertEqual(files, {'report.txt': 'new' if alias else 'old'})
            self.assertEqual(ignored, [] if alias else ['Report.txt'])

    def test_declared_alias_with_different_directory_entry(self):
        with TemporaryDirectory() as directory:
            sandbox = Path(directory).resolve()
            actual = sandbox / 'Report.txt'
            actual.write_bytes(b'new')
            # Simulate a case-insensitive lookup even on a case-sensitive test volume.
            with patch.object(core, 'clean', return_value=actual):
                result = attempt_sandbox.collect_outputs(sandbox, ['report.txt'], {})
            self.assertEqual(result, ({'report.txt': 'new'}, []))


class ProviderResponseTests(unittest.TestCase):
    def request(self, body, length=None, status=200):
        header = f'Content-Length: {length}\r\n' if length is not None else ''
        sock = Mock()
        sock.makefile.return_value = BytesIO(
            f'HTTP/1.1 {status} Response\r\n{header}\r\n'.encode() + body)
        with HTTPResponse(sock) as response, patch.dict(provider.os.environ, TF_CHAT_PORT='1234'), \
                patch.multiple(provider.routing, catalog=Mock(), supports=Mock(return_value=True)), \
                patch.object(provider.http.client, 'HTTPConnection') as connection:
            response.begin()
            connection.return_value.getresponse.return_value = response
            return provider.request({}, dict(provider='chat', model='demo', task='test'))

    def test_short_body_and_complete_invalid_json(self):
        body = b'{"choices":['
        self.assertEqual(self.request(body, 100), dict(error='model_transport', usage=dict(requests=1)))
        self.assertEqual(self.request(body, len(body))['error'], 'invalid_generation')
        self.assertEqual(self.request(body, 100, 503)['error'], 'model_http_503')

    def test_response_size_and_truncation_with_valid_json(self):
        choice = dict(finish_reason='stop', message=dict(content='{"value":"ok"}'))
        body = json.dumps(dict(model='demo', choices=[choice])).encode()
        self.assertEqual(self.request(body, len(body) + 1)['error'], 'model_transport')
        full = body.ljust(4_000_000)
        self.assertEqual(self.request(full, len(full))['value'], 'ok')
        for length in (None, len(full) + 1):
            with self.subTest(length=length):
                self.assertEqual(self.request(full + b' ', length)['error'], 'model_transport')


class SkillDescriptionTests(unittest.TestCase):
    def read_description(self, quoted):
        path = Path('demo/SKILL.md')
        data = f'---\nname: demo\ndescription: {quoted}\n---\nBody'.encode()
        with patch.object(skill_source, '_read_source', return_value=(path, data)):
            return skill_source.read_skill(path)['description']

    def test_multiline_escaped_quotes(self):
        cases = [
            ("'Read ''one''\n  and two'", "Read 'one' and two"),
            ('"Read \\"one\\"\n  and two"', 'Read "one" and two'),
            ("'\n  Read ''one'''", "Read 'one'"),
            ('"Read \\\\\\"\n  and two"', 'Read \\" and two'),
            ('"Read\n  path\\\\"', 'Read path\\'),
            ('"con\\\n  tinued"', 'continued'),
        ]
        for quoted, expected in cases:
            with self.subTest(quoted=quoted):
                self.assertEqual(self.read_description(quoted), expected)

    def test_escaped_quote_does_not_close_description(self):
        for quoted in ("'Read ''one''", '"Read \\"one\\"'):
            with self.subTest(quoted=quoted), self.assertRaisesRegex(Refusal, 'skill_frontmatter'):
                self.read_description(quoted)

    def test_doubled_apostrophes_follow_outer_quotes(self):
        path = Path('sql/SKILL.md')
        for quote, expected in [('"', "SQL '' 表示空串"), ("'", "SQL ' 表示空串")]:
            quoted = f"{quote}SQL '' 表示空串{quote}"
            with self.subTest(quoted=quoted):
                data = f'---\nname: sql\ndescription: {quoted}\n---\n'.encode()
                with patch.object(skill_source, '_read_source', return_value=(path, data)):
                    self.assertEqual(skill_source.read_skill(path)['description'], expected)


if __name__ == '__main__':
    unittest.main()
