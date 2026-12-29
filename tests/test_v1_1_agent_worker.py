"""Threaded loopback OpenAI fixture. No live model or CLI."""
import json
import os
import socket
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'p1/codex/plugins/taskflow/src'))
import agent_worker
import core
import server
import worker_discovery as discovery
import test_v1_1_codex_worker as cli


def node(key='a', model='one', **kw):
    return dict(dict(id=key, task=key, model=model, provider='agent', who='worker',
                     files=[key], seconds=10), **kw)


def calls(*items):
    tools = [dict(id=str(i), type='function', function=dict(name=name, arguments=json.dumps(args)))
             for i, (name, args) in enumerate(items)]
    return dict(finish_reason='tool_calls', message=dict(role='assistant', tool_calls=tools))


def stop(text='{"ok":true}'):
    return dict(finish_reason='stop', message=dict(role='assistant', content=text))


LIST = calls(('list_files', {}))
FINISH = calls(('finish', dict(summary='done')))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        test = self.server.test
        start = time.monotonic()
        task = json.loads(body['messages'][1]['content'])['task']
        turn = sum(m['role'] == 'assistant' for m in body['messages'])
        test.requests.append((task, turn, body, self.headers.get('Authorization'), self.path))
        choice = test.reply(task, turn)
        usage = dict(prompt_tokens=3, completion_tokens=2, prompt_tokens_details=dict(cached_tokens=1),
                     total_tokens=5, credits=1)
        data = dict(model=body['model'], choices=[choice], usage=usage)
        test.modify(data, turn)
        payload = json.dumps(data).encode()
        test.times.append((task, start, time.monotonic()))
        try:
            self.send_response(test.status)
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except ConnectionError:
            # Only this cancellation fixture deliberately closes before the reply.
            if task != 'agent-slow':
                raise


class Test(unittest.TestCase):
    start, call, wait = cli.Test.start, cli.Test.call, cli.Test.wait
    status = 200

    def setUp(self):
        cli.Test.setUp(self)
        self.requests, self.times = [], []
        http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        http.test = self
        self.addCleanup(http.server_close)
        threading.Thread(target=http.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(http.shutdown)
        self.url = f'http://127.0.0.1:{http.server_port}/v1/chat/completions'
        env = self.enterContext(patch.dict(os.environ, TF_ENABLE_CODEX_WORKER='0', TF_ENABLE_MODEL='1',
                                          TF_CHAT_PORT=str(http.server_port), TF_CHAT_MODEL='one',
                                          TF_ENABLE_AGENT_WORKER='1', TF_AGENT_API_KEY='private'))
        for k in ('TF_CHAT_CATALOG', 'TF_CHAT_MODELS', 'TF_AGENT_MODELS', 'TF_AGENT_MODEL', 'TF_AGENT_ENDPOINT'):
            env.pop(k, None)

    def endpoint(self):
        os.environ.update(TF_AGENT_ENDPOINT=self.url, TF_AGENT_MODELS=json.dumps(
            [dict(model='one'), dict(model='two', efforts=['high']), dict(model='off', available=False)]))

    def reply(self, task, turn):
        return LIST

    def modify(self, data, turn):
        pass

    def test_discovery(self):
        self.assertEqual(discovery.agent_info()['source'], 'chat_loopback')
        self.assertEqual(discovery.resolve_agent_endpoint(), self.url)
        self.endpoint()
        os.environ['TF_AGENT_ENDPOINT'] = 'https://user:password@localhost/path?token=secret'
        info = discovery.discover()['agent']
        self.assertEqual(info['source'], 'endpoint')
        self.assertEqual(info['models'], ['one', 'two'])
        self.assertNotRegex(str(info), 'private|password|secret|localhost')
        for url in ('', 'ftp://localhost', 'http:///x', 'https://a:99999', 'http://a b', 'http://a\nb'):
            os.environ['TF_AGENT_ENDPOINT'] = url
            self.assertEqual(discovery.agent_info()['reason'], 'invalid_endpoint')
            self.assertIsNone(discovery.resolve_agent_endpoint())
        self.endpoint()
        os.environ['TF_AGENT_MODELS'] = '[{"model":" bad"}]'
        self.assertFalse(discovery.agent_info()['available'])
        del os.environ['TF_AGENT_MODELS']
        os.environ['TF_AGENT_MODEL'] = 'single'
        self.assertEqual(discovery.agent_info()['models'], ['single'])
        os.environ['TF_ENABLE_AGENT_WORKER'] = '0'
        self.assertEqual(discovery.agent_info()['reason'], 'disabled')
        self.start(node())
        self.assertEqual(self.wait('blocked')['error'], 'agent_unavailable')
        self.assertFalse(self.requests)

    def test_concurrency(self):
        self.endpoint()
        for name in 'ab':
            (self.root/name).write_text('old')
        def reply(task, turn):
            time.sleep(.2)
            write = ('write_file', dict(path='a', content='A')) if task == 'a' else (
                'patch_file', dict(path='b', find='old', replace='B'))
            return [LIST, calls(('read_file', dict(path=task))), calls(write), FINISH][turn]
        self.reply = reply
        start = time.monotonic()
        self.start(node(), node('b', 'two', effort='high'), explicit='multi')
        s = self.wait()
        elapsed = time.monotonic() - start
        serial = sum(end-begin for _, begin, end in self.times)
        print(f'parallel {elapsed:.3f}s, serial HTTP time {serial:.3f}s')
        self.assertLess(elapsed, serial)
        self.assertTrue(any(x != y and max(a,c) < min(b,d) for x,a,b in self.times for y,c,d in self.times))
        for task, turn, body, auth, path in self.requests:
            self.assertEqual(auth, 'Bearer private')
            self.assertEqual(path, '/v1/chat/completions')
            self.assertEqual(len(body['tools']), 5)
            if turn == 2:
                self.assertEqual(json.loads(body['messages'][-1]['content'])['content'], 'old')
            if task == 'b':
                self.assertEqual(body['reasoning_effort'], 'high')
        for name in 'ab':
            self.assertEqual(s['done'][name]['files'][name], name.upper())
            self.assertEqual((self.root/name).read_text(), 'old')
        self.assertEqual(s['meter']['reported']['requests'], 8)

    def test_boundary(self):
        (self.root/'.env.dev').write_text('sensitive value')
        (self.root/'a').write_text('old')
        self.reply = lambda task, turn: [calls(
            ('write_file', dict(path='unowned.txt', content='bad')),
            ('patch_file', dict(path='../escape.py', find='x', replace='y')),
            ('read_file', dict(path='.env.dev')),
            ('write_file', dict(path='a', content='new'))), FINISH][turn]
        self.start(node())
        s = self.wait()
        self.assertIsNone(self.requests[0][3])
        errors = [json.loads(m['content']).get('error') for m in self.requests[1][2]['messages'] if m['role']=='tool']
        self.assertEqual(errors, ['path_not_declared', 'path_not_declared', 'sensitive', None])
        self.assertNotIn('sensitive value', str(self.requests))
        self.assertEqual(s['attempts'][0]['workerMeta']['blockedWrites'], ['unowned.txt', '../escape.py'])
        self.assertFalse(list(self.store.rglob('sandbox')))
        self.assertEqual((self.root/'a').read_text(), 'old')
        self.call('merge', revision=s['revision'])
        self.assertEqual((self.root/'a').read_text(), 'new')
        self.assertEqual({p.name for p in self.root.iterdir()}, {'a', '.env.dev'})
        self.call('rollback')
        self.assertEqual((self.root/'a').read_text(), 'old')

    def test_unrelated_chat_file_not_visible(self):
        (self.root/'a').write_text('approved')
        (self.root/'unrelated.txt').write_text('private chat text')
        self.reply=lambda task,turn: [calls(
            ('read_file',dict(path='unrelated.txt')),
            ('write_file',dict(path='a',content='new'))),FINISH][turn]
        self.start(node())
        self.wait()
        responses=[json.loads(m['content']) for m in self.requests[1][2]['messages'] if m['role']=='tool']
        self.assertTrue(responses[0].get('error'))
        self.assertNotIn('private chat text',str(self.requests))

    def test_upstream(self):
        (self.root/'a').write_text('stale')
        def reply(task, turn):
            if task == 'c':
                return [calls(*[('read_file', dict(path=k)) for k in 'ab']), stop()][turn]
            return [calls(('write_file', dict(path=task, content=task.upper()))), FINISH][turn]
        self.reply = reply
        self.start(node(), node('b', needs=['a']), node('c', needs=['b'], files=[], kind='research'))
        self.assertEqual(self.wait()['done']['c']['value'], {'ok': True})
        self.assertEqual([json.loads(m['content'])['content'] for m in self.requests[-1][2]['messages']
                          if m['role']=='tool'], ['A', 'B'])
        self.assertEqual((self.root/'a').read_text(), 'stale')

    def test_turns_recovery(self):
        self.endpoint()
        self.start(node(maxTurns=2))
        for count, opts in [(2, dict(maxTurns=1)), (1, dict(model='two')), (1, dict(edits={'a':'fixed'}))]:
            s = self.wait('repair')
            failure = s['decisionRequest']['failures'][-1]
            self.assertEqual(failure['error'], 'agent_max_turns')
            u = s['usage'][-1]
            self.assertEqual([u[k] for k in ('requests','input','cached','output','total','credits')],
                             [count*x for x in (1,3,1,2,5,1)])
            self.assertTrue(u['final'])
            self.s = self.call('recover', node='a', ticket=failure['ticket'], reason='fix',
                               action='takeover' if 'edits' in opts else 'upgrade', **opts)
            self.assertEqual(self.s['phase'], 'approval')
            self.call('approve')
        s = self.wait()
        self.assertNotIn('maxTurns', s['plan']['nodes'][0])
        self.assertEqual(s['done']['a']['files']['a'], 'fixed')
        self.assertEqual(self.requests[-1][2]['model'], 'two')

    def test_budget(self):
        self.endpoint()
        self.start(node(credits=1, fallbacks=[dict(model='two', credits=1)]), budget=1.5)
        s = self.wait('budget')
        self.assertEqual(s['error'], 'budget_exceeded')
        self.assertEqual(len(s['attempts']), 1)
        self.assertEqual(s['meter']['reported']['credits'], 2)
        self.assertEqual(s['attempts'][0]['workerMeta'], dict(turns=2, toolCalls=1, blockedWrites=[], ignoredChanges=[], sandboxFiles=0))

    def test_no_request_after_last_credit(self):
        self.endpoint()
        self.reply = lambda task, turn: LIST if turn == 0 else FINISH
        self.start(node(files=[], credits=1), budget=1)
        self.assertEqual(self.wait('budget')['error'], 'budget_exceeded')
        self.assertEqual(len(self.requests), 1)

    def test_write_failure_cannot_finish_as_success(self):
        self.reply = lambda *_: calls(('write_file', dict(path='a', content='new')),
                                     ('finish', dict(summary='finished')))
        (self.root/'a').write_text('previous')
        with patch.object(core.os, 'replace', side_effect=OSError('write failed')):
            result = agent_worker.run_agent_task(
                self.root, self.store, 'r', 'io', node(), {'outputBases':{'a':'previous'}}, {},
                threading.Event())
        self.assertEqual(result.get('error'), 'sandbox_io')
        self.assertNotIn('value', result)
        self.assertEqual((self.root/'a').read_text(), 'previous')

    def test_failed_patch_defers_finish_until_model_can_retry(self):
        self.reply = lambda task, turn: [
            calls(('write_file', dict(path='a', content='A')),
                  ('patch_file', dict(path='b', find='old', replace='B')),
                  ('finish', dict(summary='premature'))),
            calls(('patch_file', dict(path='b', find='old old', replace='B')),
                  ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'retry', node(files=['a', 'b']),
            dict(outputBases=dict(a='previous', b='old old')), {}, threading.Event())
        self.assertEqual(result.get('value'), dict(a='A', b='B'))
        self.assertEqual(result['message'], 'fixed')
        responses = self.requests[1][2]['messages'][-3:]
        self.assertEqual([m['tool_call_id'] for m in responses], ['0', '1', '2'])
        self.assertEqual([json.loads(m['content']).get('error') for m in responses],
                         [None, 'find_not_unique', 'write_failed'])

    def test_each_failed_patch_on_one_file_needs_a_retry(self):
        self.reply = lambda task, turn: [
            calls(('patch_file', dict(path='a.txt', find='title', replace='new title')),
                  ('patch_file', dict(path='a.txt', find='body', replace='new body'))),
            calls(('patch_file', dict(path='a.txt', find='title title', replace='new title')),
                  ('finish', dict(summary='premature'))),
            stop('still premature'),
            calls(('patch_file', dict(path='a.txt', find='body body', replace='new body')),
                  ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'two_patches', node(files=['a.txt'], maxTurns=4),
            dict(outputBases={'a.txt':'title title, body body'}), {}, threading.Event())
        self.assertEqual(result.get('value'), {'a.txt':'new title, new body'})
        self.assertEqual(result['message'], 'fixed')
        messages = self.requests[-1][2]['messages']
        self.assertEqual([json.loads(m['content']).get('error') for m in messages if m['role']=='tool'],
                         ['find_not_unique', 'find_not_unique', None, 'write_failed'])
        self.assertEqual(json.loads(messages[-1]['content'])['error'], 'write_failed')

    def test_exact_retry_only_resolves_the_matching_nested_find(self):
        def edit(path, find):
            return ('patch_file', dict(path=path, find=find, replace='done'))
        failures = [edit('a.txt', 'title'), edit('./a.txt', 'subtitle')]
        for i, pair in enumerate((failures, failures[::-1])):
            self.reply = lambda task, turn: [
                calls(*pair),
                calls(edit('a.txt', 'subtitle'), ('finish', dict(summary='premature'))),
                calls(edit('a.txt', 'title'), ('finish', dict(summary='fixed')))][turn]
            result = agent_worker.run_agent_task(
                self.root, self.store, 'r', 'nested'+str(i), node(files=['a.txt'], maxTurns=3),
                dict(outputBases={'a.txt':'title\nsubtitle'}), {}, threading.Event())
            self.assertEqual(result.get('value'), {'a.txt':'done\ndone'})
            self.assertEqual(result['message'], 'fixed')
            self.assertEqual(json.loads(self.requests[-1][2]['messages'][-1]['content'])['error'], 'write_failed')

    def test_substring_of_another_word_is_not_a_retry(self):
        def edit(find):
            return ('patch_file', dict(path='a', find=find, replace='done'))
        self.reply = lambda task, turn: [
            calls(edit('title')),
            calls(edit('subtitle'), ('finish', dict(summary='premature'))),
            calls(edit('title'), ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'suffix', node(maxTurns=3),
            dict(outputBases=dict(a='title\nsubtitle')), {}, threading.Event())
        self.assertEqual(result.get('value'), dict(a='done\ndone'))
        self.assertEqual(result['message'], 'fixed')

    def test_unrelated_patch_cannot_resolve_missing_find_by_replacement(self):
        for i, replacement in enumerate(('', 'done\n')):
            def edit(find):
                return ('patch_file', dict(path='a', find=find, replace=replacement))
            self.reply = lambda task, turn: [
                calls(edit('footer!\n')),
                calls(edit('intro\n'), ('finish', dict(summary='premature'))),
                calls(edit('footer\n'), ('finish', dict(summary='fixed')))][turn]
            result = agent_worker.run_agent_task(
                self.root, self.store, 'r', 'footer'+str(i), node(maxTurns=3),
                dict(outputBases=dict(a='intro\nmain\nfooter\n')), {}, threading.Event())
            self.assertEqual(result.get('value'), dict(a=replacement+'main\n'+replacement))
            self.assertEqual(result['message'], 'fixed')
            self.assertEqual(json.loads(self.requests[-1][2]['messages'][-1]['content'])['error'], 'write_failed')

    def test_widened_retry_can_patch_a_later_or_overlapping_occurrence(self):
        for i, (base, find, updated) in enumerate((('old old', 'old', 'old new'), ('aaa', 'aa', 'anew'))):
            self.reply = lambda task, turn: [
                calls(('patch_file', dict(path='a', find=find, replace='new'))),
                calls(('patch_file', dict(path='a', find=base, replace=updated)),
                      ('finish', dict(summary='fixed'))), FINISH][turn]
            result = agent_worker.run_agent_task(
                self.root, self.store, 'r', 'later'+str(i), node(maxTurns=3),
                dict(outputBases=dict(a=base)), {}, threading.Event())
            self.assertEqual(result.get('value'), dict(a=updated))
            self.assertEqual(result['workerMeta']['turns'], 2)

    def test_equally_matching_widened_retry_resolves_neither_failure(self):
        failed = {}
        def edit(path, find, output):
            args = dict(path=path, find=find, replace='done')
            agent_worker._track_write(failed, {}, ['a'], 'patch_file', args, output)
        for find in ('left', 'right'):
            edit('./a', find, dict(error='path_not_declared'))
        edit('a', 'left right', dict(ok=True))
        self.assertEqual({key[0] for key in failed['a']}, {'left', 'right'})

    def test_exact_operation_on_unknown_path_precedes_widened_find(self):
        def edit(path, find):
            return ('patch_file', dict(path=path, find=find, replace='done'))
        self.reply = lambda task, turn: [
            calls(edit('a', 'title'), edit('typo', 'subtitle')),
            calls(edit('a', 'subtitle'), ('finish', dict(summary='premature'))),
            calls(edit('a', 'title'), ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'mixed_find', node(files=['a', 'b'], maxTurns=3),
            dict(outputBases=dict(a='title\nsubtitle', b='unchanged')), {}, threading.Event())
        self.assertEqual(result.get('value'), dict(a='done\ndone', b='unchanged'))
        self.assertEqual(result['message'], 'fixed')

    def test_repeated_patch_failure_and_another_edit_with_same_replacement(self):
        title = ('patch_file', dict(path='a', find='title', replace='updated'))
        self.reply = lambda task, turn: [
            calls(title, ('patch_file', dict(path='a', find='missing', replace='updated'))),
            calls(title, ('patch_file', dict(path='a', find='title title', replace='updated')),
                  ('finish', dict(summary='premature'))),
            calls(('patch_file', dict(path='a', find='body', replace='updated')),
                  ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'same_replace', node(maxTurns=3),
            dict(outputBases=dict(a='title title, body')), {}, threading.Event())
        self.assertEqual(result.get('value'), dict(a='updated, updated'))
        self.assertEqual(result['message'], 'fixed')
        self.assertEqual(json.loads(self.requests[-1][2]['messages'][-1]['content'])['error'], 'write_failed')

    def test_failed_patch_survives_finish_stop_and_other_writes(self):
        self.reply = lambda task, turn: [
            calls(('patch_file', dict(path='a', find='old', replace='new'))),
            FINISH,
            calls(('write_file', dict(path='b', content='B'))),
            stop('done'),
            calls(('write_file', dict(path='a', content='A')), ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'retry_later', node(files=['a', 'b']),
            dict(outputBases=dict(a='old old', b='previous')), {}, threading.Event())
        self.assertEqual(result.get('value'), dict(a='A', b='B'))
        self.assertEqual(result['message'], 'fixed')
        for turn, error in [(1, 'find_not_unique'), (2, 'write_failed'), (4, 'write_failed')]:
            self.assertEqual(json.loads(self.requests[turn][2]['messages'][-1]['content'])['error'], error)

    def test_unfixed_write_cannot_deliver_original(self):
        for i, final in enumerate((FINISH, stop('done'))):
            self.reply = lambda task, turn: final if turn else calls(
                ('patch_file', dict(path='a', find='old', replace='new')))
            result = agent_worker.run_agent_task(
                self.root, self.store, 'r', 'unfixed'+str(i), node(maxTurns=2),
                dict(outputBases=dict(a='old old')), {}, threading.Event())
            self.assertEqual(result.get('error'), 'agent_max_turns')
            self.assertNotIn('value', result)

    def test_finish_before_write_requires_a_new_summary(self):
        self.reply = lambda task, turn: [
            calls(('finish', dict(summary='premature')),
                  ('write_file', dict(path='out.txt', content='new'))), FINISH][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'early', node(files=['out.txt'], maxTurns=2),
            dict(outputBases={'out.txt':'old'}), {}, threading.Event())
        self.assertEqual(result.get('value'), {'out.txt':'new'})
        self.assertEqual(result['message'], 'done')
        self.assertEqual(result['workerMeta']['toolCalls'], 3)
        replies = self.requests[1][2]['messages'][-2:]
        self.assertEqual([m['tool_call_id'] for m in replies], ['0', '1'])
        self.assertEqual(json.loads(replies[0]['content'])['error'], 'finish_not_last')
        self.assertEqual(json.loads(replies[1]['content']), dict(ok=True))

    def test_finish_before_failed_patch_still_requires_retry(self):
        self.reply = lambda task, turn: [
            calls(('finish', dict(summary='early')),
                  ('patch_file', dict(path='a', find='missing', replace='new'))),
            FINISH,
            calls(('finish', dict(summary='still early')),
                  ('patch_file', dict(path='a', find='old', replace='new')),
                  ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'late_patch', node(maxTurns=3),
            dict(outputBases=dict(a='old')), {}, threading.Event())
        self.assertEqual(result.get('value'), dict(a='new'))
        self.assertEqual(result['message'], 'fixed')
        self.assertEqual(result['workerMeta']['toolCalls'], 6)
        replies = [json.loads(m['content']) for m in self.requests[2][2]['messages'] if m['role']=='tool']
        self.assertEqual([r['error'] for r in replies], ['finish_not_last', 'find_not_found', 'write_failed'])
        self.assertEqual(replies[-1]['message'], 'Review the failed write and retry before finishing.')

    def test_unrelated_write_does_not_resolve_wrong_path(self):
        bases = {'a.txt':'A0', 'b.txt':'B0'}
        other = ('write_file', dict(path='b.txt', content='B1'))
        finish = ('finish', dict(summary='premature'))
        fix = calls(('write_file', dict(path='a.txt', content='A1')), ('finish', dict(summary='fixed')))
        for i, path in enumerate(('./a.txt', 'A.TXT', r'.\A.txt', 'wrong/a.txt', 'wrong.txt')):
            with self.subTest(path=path):
                wrong = ('write_file', dict(path=path, content='A1'))
                turns = [calls(wrong), calls(other, finish), fix] if i % 2 == 0 else [
                    calls(wrong, other, finish), fix]
                self.reply = lambda task, turn: turns[turn]
                result = agent_worker.run_agent_task(
                    self.root, self.store, 'r', 'alias'+str(i), node(files=list(bases), maxTurns=len(turns)),
                    dict(outputBases=bases), {}, threading.Event())
                self.assertEqual(result.get('value'), {'a.txt':'A1', 'b.txt':'B1'})
                self.assertEqual(result['message'], 'fixed')
                self.assertEqual(result['workerMeta']['blockedWrites'], [path])
                messages = self.requests[-1][2]['messages']
                self.assertEqual([json.loads(m['content']).get('error') for m in messages if m['role']=='tool'],
                                 ['path_not_declared', None, 'write_failed'])

    def test_misspelled_write_can_be_corrected(self):
        self.reply = lambda task, turn: [
            calls(('write_file', dict(path='otu.txt', content='new'))),
            calls(('write_file', dict(path='out.txt', content='new')), ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'typo', node(files=['out.txt'], maxTurns=2),
            dict(outputBases={'out.txt':'old'}), {}, threading.Event())
        self.assertEqual(result.get('value'), {'out.txt':'new'})
        self.assertEqual(result['workerMeta']['blockedWrites'], ['otu.txt'])
        self.assertEqual(json.loads(self.requests[1][2]['messages'][-1]['content'])['error'], 'path_not_declared')

    def test_corrected_path_does_not_require_rewriting_other_outputs(self):
        bases = {'a.txt':'old', 'b.txt':'unchanged'}
        for i, path in enumerate(('./A.txt', 'wrong/a.txt', 'typo.txt')):
            with self.subTest(path=path):
                self.reply = lambda task, turn: [
                    calls(('patch_file', dict(path=path, find='old', replace='new'))),
                    calls(('patch_file', dict(path='a.txt', find='old', replace='new')),
                          ('finish', dict(summary='fixed')))][turn]
                result = agent_worker.run_agent_task(
                    self.root, self.store, 'r', 'correct'+str(i), node(files=list(bases), maxTurns=2),
                    dict(outputBases=bases), {}, threading.Event())
                self.assertEqual(result.get('value'), {'a.txt':'new', 'b.txt':'unchanged'})
                self.assertEqual(result['workerMeta']['blockedWrites'], [path])

    def test_known_alias_needs_its_own_retry_even_for_identical_content(self):
        bases = {'a.txt':'old', 'b.txt':'old'}
        self.reply = lambda task, turn: [
            calls(('write_file', dict(path='./A.txt', content='new')),
                  ('write_file', dict(path='b.txt', content='new'))),
            stop('premature'),
            calls(('write_file', dict(path='a.txt', content='corrected')), ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'same', node(files=list(bases), maxTurns=3),
            dict(outputBases=bases), {}, threading.Event())
        self.assertEqual(result.get('value'), {'a.txt':'corrected', 'b.txt':'new'})
        self.assertEqual(json.loads(self.requests[2][2]['messages'][-1]['content'])['error'], 'write_failed')

    def test_known_retry_does_not_clear_matching_misspelling(self):
        bases = {'a.txt':'v1', 'b.txt':'v1'}
        def update(path):
            return ('patch_file', dict(path=path, find='v1', replace='v2'))
        self.reply = lambda task, turn: [
            calls(update('a.tx'), update('./b.txt')),
            calls(update('b.txt'), ('finish', dict(summary='premature'))),
            stop('still premature'),
            calls(update('a.txt'), ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'mixed', node(files=list(bases), maxTurns=4),
            dict(outputBases=bases), {}, threading.Event())
        self.assertEqual(result.get('value'), {'a.txt':'v2', 'b.txt':'v2'})
        self.assertEqual(result['message'], 'fixed')
        self.assertEqual(result['workerMeta']['blockedWrites'], ['a.tx', './b.txt'])
        for turn in (2, 3):
            self.assertEqual(json.loads(self.requests[turn][2]['messages'][-1]['content'])['error'], 'write_failed')

    def test_repeated_write_to_one_path_cannot_deliver_other_original(self):
        bases = {'a.txt':'old', 'b.txt':'old'}
        def write(path):
            return ('write_file', dict(path=path, content='new'))
        for i, path in enumerate(('./b.txt', 'b.tx')):
            with self.subTest(path=path):
                self.reply = lambda task, turn: [
                    calls(write('a.tx'), write(path), write('b.txt')),
                    calls(write('b.txt'), ('finish', dict(summary='premature')))][turn]
                with patch.object(agent_worker.sandbox, 'collect_outputs') as collect:
                    result = agent_worker.run_agent_task(
                        self.root, self.store, 'r', 'repeat'+str(i), node(files=list(bases), maxTurns=2),
                        dict(outputBases=bases), {}, threading.Event())
                collect.assert_not_called()
                self.assertEqual(result.get('error'), 'agent_max_turns')
                self.assertNotIn('value', result)

    def test_misspelled_patch_can_retry_after_another_edit_to_same_file(self):
        bases = {'a.txt':'old title, old body', 'b.txt':'B0'}
        def body(path):
            return ('patch_file', dict(path=path, find='old body', replace='new body'))
        self.reply = lambda task, turn: [
            calls(('write_file', dict(path='b.txt', content='B1')), body('a.tx')),
            calls(('patch_file', dict(path='a.txt', find='old title', replace='new title')),
                  body('a.txt'), ('finish', dict(summary='done'))), FINISH][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'body_retry', node(files=list(bases), maxTurns=3),
            dict(outputBases=bases), {}, threading.Event())
        self.assertEqual(result.get('value'), {'a.txt':'new title, new body', 'b.txt':'B1'})
        self.assertEqual(result['workerMeta']['turns'], 2)
        self.assertEqual(result['workerMeta']['blockedWrites'], ['a.tx'])

    def test_unrelated_patch_cannot_complete_wrong_path_retry(self):
        bases = {'a.txt':'old title, old body', 'b.txt':'B0'}
        for i, path in enumerate(('a.tx', 'unknown.txt')):
            with self.subTest(path=path):
                self.reply = lambda task, turn: [
                    calls(('patch_file', dict(path=path, find='old body', replace='new body')),
                          ('write_file', dict(path='b.txt', content='B1'))),
                    calls(('patch_file', dict(path='a.txt', find='old title', replace='new title')),
                          ('finish', dict(summary='premature'))),
                    calls(('patch_file', dict(path='a.txt', find='old body', replace='new body')),
                          ('finish', dict(summary='fixed')))][turn]
                result = agent_worker.run_agent_task(
                    self.root, self.store, 'r', 'partial'+str(i), node(files=list(bases), maxTurns=3),
                    dict(outputBases=bases), {}, threading.Event())
                self.assertEqual(result.get('value'), {'a.txt':'new title, new body', 'b.txt':'B1'})
                self.assertEqual(result['message'], 'fixed')
                self.assertEqual(json.loads(self.requests[-1][2]['messages'][-1]['content'])['error'], 'write_failed')

    def test_rewriting_all_candidates_resolves_multiple_failed_patches(self):
        bases = {'a.txt':'A0', 'b.txt':'B0'}
        for i, (a, b) in enumerate((('a.tx', 'b.tx'), ('first.txt', 'second.txt'))):
            with self.subTest(paths=(a, b)):
                self.reply = lambda task, turn: [
                    calls(('patch_file', dict(path=a, find='A0', replace='A1')),
                          ('patch_file', dict(path=b, find='B0', replace='B1'))),
                    calls(('write_file', dict(path='a.txt', content='A1')),
                          ('write_file', dict(path='b.txt', content='B1')),
                          ('finish', dict(summary='fixed'))), FINISH][turn]
                result = agent_worker.run_agent_task(
                    self.root, self.store, 'r', 'rewrites'+str(i), node(files=list(bases), maxTurns=3),
                    dict(outputBases=bases), {}, threading.Event())
                self.assertEqual(result.get('value'), {'a.txt':'A1', 'b.txt':'B1'})
                self.assertEqual(result['workerMeta']['turns'], 2)
                self.assertEqual(result['workerMeta']['blockedWrites'], [a, b])

    def test_same_patch_retried_through_multiple_path_aliases(self):
        bases = {'a.txt':'old body', 'b.txt':'B0'}
        def body(path):
            return ('patch_file', dict(path=path, find='old body', replace='new body'))
        self.reply = lambda task, turn: [
            calls(('write_file', dict(path='b.txt', content='B1')), body('a.tx')),
            calls(body('./a.txt')),
            calls(body('a.txt'), ('finish', dict(summary='fixed'))), FINISH][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'aliases', node(files=list(bases), maxTurns=4),
            dict(outputBases=bases), {}, threading.Event())
        self.assertEqual(result.get('value'), {'a.txt':'new body', 'b.txt':'B1'})
        self.assertEqual(result['workerMeta']['turns'], 3)
        self.assertEqual(result['workerMeta']['blockedWrites'], ['a.tx', './a.txt'])

    def test_rewriting_all_candidates_can_resolve_changed_operation(self):
        bases = {'a.txt':'old', 'b.txt':'old'}
        self.reply = lambda task, turn: [
            calls(('patch_file', dict(path='a.tx', find='old', replace='new')),
                  ('write_file', dict(path='./b.txt', content='B'))),
            calls(('write_file', dict(path='b.txt', content='B')),
                  ('write_file', dict(path='a.txt', content='A')), ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'rewrite', node(files=list(bases), maxTurns=2),
            dict(outputBases=bases), {}, threading.Event())
        self.assertEqual(result.get('value'), {'a.txt':'A', 'b.txt':'B'})

    def test_one_retry_cannot_clear_two_different_misspellings(self):
        def write(path):
            return ('write_file', dict(path=path, content='new'))
        self.reply = lambda task, turn: [
            calls(write('first.txt'), write('second.txt'), write('a'), ('finish', dict(summary='early'))),
            calls(write('b'), ('finish', dict(summary='fixed')))][turn]
        result = agent_worker.run_agent_task(
            self.root, self.store, 'r', 'typos', node(files=['a', 'b'], maxTurns=2),
            dict(outputBases=dict(a='old', b='old')), {}, threading.Event())
        self.assertEqual(result.get('value'), dict(a='new', b='new'))
        self.assertEqual(result['message'], 'fixed')
        self.assertEqual(json.loads(self.requests[1][2]['messages'][-1]['content'])['error'], 'write_failed')

    def test_read_only_task_can_answer_after_blocked_write(self):
        for i, final in enumerate((stop('analysis'), calls(('finish', dict(summary='analysis'))))):
            self.reply = lambda task, turn: final if turn else calls(
                ('write_file', dict(path='report.txt', content='bad')))
            result = agent_worker.run_agent_task(
                self.root, self.store, 'r', 'readonly'+str(i), node(files=[], maxTurns=2), {}, {}, threading.Event())
            self.assertEqual(result.get('value'), 'analysis')
            self.assertEqual(result['workerMeta']['blockedWrites'], ['report.txt'])
            self.assertEqual(result['workerMeta']['ignoredChanges'], [])
            self.assertEqual(json.loads(self.requests[-1][2]['messages'][-1]['content'])['error'], 'path_not_declared')

    def test_list_files_in_sandbox(self):
        nested = self.root/'nested'
        nested.mkdir()
        (nested/'source.txt').write_text('data')
        for args in ({}, {'path':'nested'}):
            self.assertEqual(agent_worker._tool(self.root, [], {}, 'list_files', args),
                             {'files':['nested/source.txt']})

    def test_list_files_continues_in_stable_filtered_order(self):
        folder = self.root/'nested'
        folder.mkdir()
        names = [f'nested/f{i:03}.txt' for i in range(1, 258)]
        for name in reversed(names):
            (self.root/name).write_bytes(b'x')
        (folder/'.env').write_bytes(b'private')
        schema = next(t['function'] for t in agent_worker.TOOLS if t['function']['name'] == 'list_files')
        def page(args):
            return agent_worker._tool(self.root, [], {}, 'list_files', args)
        for args in ({}, dict(path='nested')):
            first = page(args)
            self.assertTrue(first['truncated'])
            self.assertEqual(first['files'], names[:256])
            self.assertLessEqual(set(first['next']), set(schema['parameters']['properties']))
            self.assertEqual(first['next']['path'], args.get('path', ''))
            self.assertEqual(page(first['next']), dict(files=names[256:]))
        for offset in (0, -1, True, '2'):
            self.assertEqual(page(dict(offset=offset)), dict(error='range'))
        (self.root/names[-1]).unlink()
        self.assertEqual(page({}), dict(files=names[:-1]))

    def test_missing_credits(self):
        self.modify = lambda data, turn: data['usage'].pop('credits') if turn == 1 else None
        self.start(node(maxTurns=3))
        u = self.wait('repair')['usage'][0]
        self.assertFalse(u.get('final'))
        self.assertEqual(u['requests'], 3)

    def cancel(self, op, phase):
        received, release = threading.Event(), threading.Event()
        def reply(task, turn):
            if turn:
                received.set()
                release.wait(3)
            return LIST
        self.reply = reply
        self.start(node('agent-1'))
        self.assertTrue(received.wait(3))
        host = self.e if op == 'stop' else core.Engine(self.root, self.store, 'test')
        host.call(op, dict(id=self.s['id'], v=1, node='agent-1', confirm=True))
        release.set()
        s = self.wait(phase)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(s['attempts'][0]['workerMeta']['toolCalls'], 1)
        self.assertFalse(self.e._cancels)
        self.assertFalse(list(self.store.rglob('sandbox')))

    def test_stop(self):
        self.cancel('stop', 'stopped')

    def test_peer_hold(self):
        self.cancel('hold', 'held')

    def test_validation(self):
        with self.assertRaisesRegex(core.Refusal, 'model_authorization'):
            self.e.call('start', dict(nodes=[node()]))
        for turns, provider in [(0,'agent'), (25,'agent'), (True,'agent'), (1,'chat'), (1,'codex')]:
            with self.assertRaisesRegex(core.Refusal, 'max_turns_bounds' if provider=='agent' else 'max_turns_scope'):
                self.e.call('start', dict(nodes=[node(provider=provider, maxTurns=turns)]))
        self.assertFalse(self.requests)

    def test_protocol(self):
        for status, change, error in [(429, {}, 'model_http_429'), (200, dict(model='other'), 'model_mismatch'),
                                      (200, dict(model='one-2025-03-24'), 'model_mismatch'),
                                      (200, dict(usage={'credits':True}), 'invalid_usage')]:
            self.status = status
            self.modify = lambda data, turn: data.update(change)
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'a', node(), {}, {}, threading.Event())
            self.assertEqual(result['error'], error)
        self.status = 200
        self.endpoint()
        for snap in ('one-2025-03-24', 'one-20250324', 'one-v2', 'one-latest', 'openai/one-2025-03-24'):
            self.modify = lambda data, turn, m=snap: data.update(model=m)
            self.reply = lambda task, turn: stop('ok')
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'ok-'+snap.replace('/','_'),
                                                 node(files=[]), {}, {}, threading.Event())
            self.assertNotIn('error', result, snap)
        for bad in ('one-mini', 'one-nano', 'two'):
            self.modify = lambda data, turn, m=bad: data.update(model=m)
            self.reply = lambda task, turn: stop('ok')
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'bad-'+bad,
                                                 node(files=[]), {}, {}, threading.Event())
            self.assertEqual(result['error'], 'model_mismatch', bad)

    def test_oversized_integer_credits_keep_request_count(self):
        self.reply = lambda *_: stop()
        self.modify = lambda data, turn: data['usage'].update(credits=10**400)
        result = agent_worker.run_agent_task(self.root, self.store, 'r', 'overflow', node(files=[]),
                                             {}, {}, threading.Event())
        self.assertEqual(result.get('error'), 'invalid_usage')
        self.assertEqual(result['usage'], dict(requests=1))
        self.assertNotIn('value', result)

    def test_unsent(self):
        event = threading.Event()
        args = (self.root, self.store, 'run', 'attempt', node(), {}, {}, event)
        result = agent_worker.run_agent_task(*args, budget_limit=0)
        self.assertEqual(result['error'], 'budget_exceeded')
        self.assertEqual(result['usage']['requests'], 0)
        with patch('http.client.HTTPConnection.connect', side_effect=ConnectionRefusedError):
            result = agent_worker.run_agent_task(*args)
        self.assertEqual(result['error'], 'model_transport')
        self.assertTrue(result['notSent'])
        event.set()
        result = agent_worker.run_agent_task(*args)
        self.assertEqual(result['error'], 'cancelled')
        self.assertTrue(result['notSent'])
        self.assertFalse(self.requests)

    def test_cancel_after_response_keeps_usage(self):
        cancel = threading.Event()
        usage = dict(prompt_tokens=9, prompt_tokens_details=dict(cached_tokens=2),
                     completion_tokens=4, total_tokens=13, credits=0.25)
        with patch('http.client.HTTPConnection') as connection:
            conn = connection.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = json.dumps(dict(usage=usage, choices=[LIST])).encode()
            # The helper has published the result but has not signalled done yet.
            conn.close.side_effect = cancel.set
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'paid', node(), {}, {}, cancel)
        self.assertEqual(result['error'], 'cancelled')
        self.assertEqual(result['usage'], dict(requests=1, input=9, cached=2, output=4, total=13,
                                               credits=0.25, final=True))
        self.assertEqual(result['workerMeta']['toolCalls'], 0)

    def test_oversized_dsh_open_is_rejected_before_sending(self):
        _, info = discovery._agent()
        endpoint = 'http://127.0.0.1:8123/worker'
        limit = agent_worker.MAX_CONTEXT_BYTES
        with patch.dict(os.environ, TF_DSH_SESSION='1'), patch.object(
                discovery, '_agent', return_value=(endpoint, info)), patch.object(
                agent_worker, '_request', return_value=(dict(threadId='opened'), None)) as request:
            for i, task in enumerate(('x'*(limit+1), '界'*(limit//3), '"'*(limit//2))):
                result = agent_worker.run_agent_task(self.root, self.store, 'r', 'open'+str(i),
                                                     node(task=task), {}, {}, threading.Event())
                self.assertEqual(result.get('error'), 'context_budget_exceeded')
                self.assertTrue(result['notSent'])
                self.assertEqual(result['workerMeta']['turns'], 0)
                self.assertNotIn('threadId', result)
                request.assert_not_called()

    def test_oversized_dsh_thread_id_cannot_send_oversized_close(self):
        _, info = discovery._agent()
        endpoint = 'http://127.0.0.1:8123/worker'
        reply = dict(threadId='x'*agent_worker.MAX_CONTEXT_BYTES)
        with patch.dict(os.environ, TF_DSH_SESSION='1'), patch.object(
                discovery, '_agent', return_value=(endpoint, info)), patch.object(
                agent_worker, '_request', return_value=(reply, None)) as request:
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'close', node(),
                                                 {}, {}, threading.Event())
        request.assert_called_once()
        self.assertEqual(json.loads(request.call_args.args[2])['op'], 'open')
        self.assertEqual(result.get('error'), 'context_budget_exceeded')
        self.assertEqual(result['workerMeta']['sessionCloseError'], 'session_close_failed')

    def test_cancel_after_dsh_open_still_closes_session(self):
        cancel = threading.Event()
        _, info = discovery._agent()
        with patch.dict(os.environ, TF_DSH_SESSION='1'), patch.object(
                discovery, '_agent', return_value=('http://127.0.0.1/worker', info)), patch(
                'http.client.HTTPConnection') as connection:
            conn = connection.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.side_effect = [b'{"threadId":"opened"}', b'{}']
            conn.close.side_effect = cancel.set
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'session', node(), {}, {}, cancel)
        self.assertEqual(result['error'], 'cancelled')
        self.assertTrue(result['notSent'])
        self.assertEqual(result['threadId'], 'opened')
        requests = [json.loads(call.args[2]) for call in conn.request.call_args_list]
        self.assertEqual([req['op'] for req in requests], ['open', 'close'])
        self.assertEqual(requests[1], dict(op='close', threadId='opened', model='one', ok=False))

    def test_fallback(self):
        self.endpoint()
        self.reply = lambda task, turn: LIST if len(self.requests) == 1 else stop('plain text')
        self.start(node(files=[], kind='research', maxTurns=1, fallbacks=[dict(model='two')]))
        s = self.wait()
        self.assertEqual(s['done']['a']['value'], 'plain text')
        self.assertEqual([a['model'] for a in s['attempts']], ['one', 'two'])

    def test_tool_bounds(self):
        directory = self.base/'private'
        directory.mkdir()
        meta = dict(blockedWrites=[])
        def tool(name, **args):
            return agent_worker._tool(directory, ['a'], meta, name, dict(path='a', **args))
        self.assertTrue(tool('write_file', content='aa\nsecond\n'+'界'*24000)['ok'])
        self.assertEqual(tool('read_file', start=2, count=1)['content'], 'second\n')
        self.assertLessEqual(len(tool('read_file')['content'].encode()), 65536)
        for find, error in [('a','find_not_unique'), ('absent','find_not_found')]:
            self.assertEqual(tool('patch_file', find=find, replace='x')['error'], error)
        self.assertEqual(tool('write_file', content='x'*4_000_001)['error'], 'size')
        denied = agent_worker._tool(directory, [], meta, 'write_file', dict(path='a', content='bad'))
        self.assertEqual(denied['error'], 'path_not_declared')
        self.assertEqual(meta['blockedWrites'], ['a'])
        self.assertEqual(tool('read_file', count=1)['content'], 'aa\n')
        self.assertTrue(agent_worker._tool(directory, ['outputs/report.txt'], meta, 'write_file',
                                           dict(path='outputs/report.txt', content='ok'))['ok'])

    def test_read_file_continues_inside_utf8_line(self):
        line = '{"data":"' + '界'*48000 + '","tail":"old"}'
        (self.root/'a').write_bytes(('first\n'+line+'\nlast').encode())
        schema = next(t['function'] for t in agent_worker.TOOLS if t['function']['name'] == 'read_file')
        args = dict(path='a', start=2, count=1)
        chunks = []
        for _ in range(4):
            page = agent_worker._tool(self.root, ['a'], {}, 'read_file', args)
            self.assertLessEqual(len(page['content'].encode()), 65536)
            chunks.append(page['content'])
            if not page.get('truncated'):
                break
            args = page['next']
            self.assertLessEqual(set(args), set(schema['parameters']['properties']))
        self.assertEqual(''.join(chunks), line+'\nlast')
        self.assertNotIn('next', page)
        result = agent_worker._tool(self.root, ['a'], {}, 'patch_file',
                                    dict(path='a', find='"tail":"old"', replace='"tail":"new"'))
        self.assertTrue(result['ok'])
        self.assertIn('"tail":"new"', (self.root/'a').read_text(encoding='utf8'))

    def test_manifest(self):
        self.assertEqual(json.loads((ROOT/'windows/pack/dsh/tools.json').read_bytes()),
                         [server.tool(k) for k in server.ops])

    def test_complete_total_survives_missing_components_in_either_turn(self):
        full = dict(prompt_tokens=10, completion_tokens=2, total_tokens=12,
                    prompt_tokens_details=dict(cached_tokens=3))
        self.reply = lambda task, turn: FINISH if turn else LIST
        for i in (0, 1):
            self.modify = lambda data, turn: data.update(usage=full if turn == i else dict(total_tokens=15))
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'usage'+str(i),
                                                 node(files=[]), {}, {}, threading.Event())
            self.assertNotIn('error', result)
            self.assertEqual(result['usage'], dict(requests=2, total=27))

    def test_total_combines_components_and_total_only_in_either_order(self):
        components = dict(prompt_tokens=10, completion_tokens=2, prompt_tokens_details=dict(cached_tokens=3))
        self.reply = lambda task, turn: FINISH if turn else LIST
        for i in (0, 1):
            self.modify = lambda data, turn: data.update(usage=components if turn == i else dict(total_tokens=7))
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'combined'+str(i),
                                                 node(files=[]), {}, {}, threading.Event())
            self.assertNotIn('error', result)
            self.assertEqual(result['usage'], dict(requests=2, total=19))

    def test_missing_component_without_total_leaves_attempt_total_unknown(self):
        self.reply = lambda task, turn: FINISH if turn else LIST
        for i in (0, 1):
            self.modify = lambda data, turn: data.update(usage=dict(prompt_tokens=10, credits=.5)) if turn == i else None
            result = agent_worker.run_agent_task(self.root, self.store, 'r', 'partial'+str(i),
                                                 node(files=[]), {}, {}, threading.Event())
            self.assertNotIn('error', result)
            self.assertEqual(result['usage'], dict(requests=2, input=13, credits=1.5, final=True))

    def test_inconsistent_single_turn_total_keeps_components(self):
        self.reply = lambda *_: FINISH
        self.modify = lambda data, turn: data['usage'].update(total_tokens=25)
        result = agent_worker.run_agent_task(self.root, self.store, 'r', 'reasoning',
                                             node(files=[]), {}, {}, threading.Event())
        self.assertEqual(result['usage'], dict(requests=1, input=3, cached=1, output=2, credits=1, final=True))

    def test_nonaligned_and_reasoning_usage(self):
        def modify(data, turn):
            if turn == 0:
                data['usage'] = dict(prompt_tokens=10, completion_tokens=5, total_tokens=25, credits=1)
            else:
                data['usage'] = dict(prompt_tokens=8, total_tokens=12, credits=1)
        self.modify = modify
        self.reply = lambda task, turn: [LIST, calls(('write_file', dict(path='a', content='A'))), FINISH][turn]
        self.start(node())
        s = self.wait('review')
        self.assertEqual(s['done']['a']['files']['a'], 'A')
        u = s['usage'][-1]
        self.assertEqual(u['requests'], 3)
        self.assertEqual(u['input'], 26)
        self.assertNotIn('total', u)

    def test_blocking_http_cancel_fast(self):
        entered, unblock = threading.Event(), threading.Event()
        def reply(task, turn):
            entered.set()
            unblock.wait(30)
            return FINISH
        self.reply = reply
        self.start(node('agent-slow'))
        self.assertTrue(entered.wait(3))
        t0 = time.monotonic()
        self.call('stop', confirm=True)
        s = self.wait('stopped')
        elapsed = time.monotonic() - t0
        unblock.set()
        self.assertLess(elapsed, 1.5, f'stop took {elapsed:.2f}s while HTTP blocked')
        self.assertEqual(s['phase'], 'stopped')
        self.assertFalse(s['draining'])

    def test_short_content_length_body_is_transport_failure_before_json_parsing(self):
        def respond(handler):
            handler.rfile.read(int(handler.headers['Content-Length']))
            handler.send_response(200)
            handler.send_header('Content-Length', str(length))
            handler.send_header('Connection', 'close')
            handler.end_headers()
            handler.wfile.write(payload)
        partial = b'{"choices":['
        valid = json.dumps(dict(choices=[stop('done')])).encode()
        cases = [(partial, 100, 'model_transport'), (valid, len(valid)+1, 'model_transport'),
                 (partial, len(partial), 'invalid_generation')]
        with patch.object(Handler, 'do_POST', respond):
            for i, (payload, length, error) in enumerate(cases):
                result = agent_worker.run_agent_task(self.root, self.store, 'r', 'short'+str(i),
                                                     node(files=[]), {}, {}, threading.Event())
                self.assertEqual(result.get('error'), error)
                self.assertNotIn('value', result)
                self.assertEqual(result['usage'], dict(requests=1))

    def test_cancel_interrupts_detached_response_body(self):
        cancel, release, exited = threading.Event(), threading.Event(), threading.Event()
        def slow_body(handler):
            handler.rfile.read(int(handler.headers['Content-Length']))
            handler.send_response(200)
            handler.send_header('Connection', 'close')
            handler.send_header('Content-Length', '100')
            handler.end_headers()
            handler.wfile.write(b'{')
            release.wait(5)
        read = agent_worker.http.client.HTTPResponse.read
        def read_body(response, amount):
            cancel.set()
            try:
                return read(response, amount)
            finally:
                exited.set()
        with patch.object(Handler, 'do_POST', slow_body), patch('http.client.HTTPResponse.read', read_body):
            try:
                result = agent_worker.run_agent_task(self.root, self.store, 'r', 'body', node(), {}, {}, cancel)
                self.assertEqual(result['error'], 'cancelled')
                self.assertTrue(exited.is_set(), 'body reader still blocked after cancellation')
            finally:
                release.set()

    def test_compaction_preserves_latest_read_after_large_writes(self):
        def reply(task, turn):
            if turn < 9:
                return calls(('write_file', dict(path='a', content=str(turn)*29000)))
            return calls(('read_file', dict(path='b'))) if turn == 9 else FINISH
        self.reply = reply
        result = agent_worker.run_agent_task(self.root, self.store, 'r', 'large', node(), {},
                                             {'b':'keep this'}, threading.Event())
        self.assertEqual(result.get('value'), {'a':'8'*29000})
        self.assertEqual(len(self.requests), 11)
        for _, _, body, _, _ in self.requests:
            self.assertLessEqual(len(core.dump(body['messages']).encode()), agent_worker.MAX_CONTEXT_BYTES)
            self.assertLessEqual(len(core.dump(body).encode()), agent_worker.MAX_CONTEXT_BYTES)
        messages = self.requests[-1][2]['messages']
        self.assertEqual(json.loads(messages[-1]['content']), dict(content='keep this'))
        self.assertEqual(messages[-1]['tool_call_id'], messages[-2]['tool_calls'][0]['id'])

    def test_compaction_counts_tools_even_when_messages_fit(self):
        def write(text):
            return calls(('write_file', dict(path='a', content=text)))
        def reply(task, turn):
            if turn:
                return FINISH
            body = self.requests[-1][2]
            messages = body['messages'] + [dict(write('')['message'], content=None),
                                          dict(role='tool', tool_call_id='0', content=core.dump(dict(ok=True)))]
            size = agent_worker.MAX_CONTEXT_BYTES - 500 - len(core.dump(messages).encode())
            return write('x'*size)
        self.reply = reply
        result = agent_worker.run_agent_task(self.root, self.store, 'r', 'envelope', node(maxTurns=2),
                                             {}, {}, threading.Event())
        self.assertGreater(len(result['value']['a']), 250000)
        self.assertEqual(len(self.requests), 2)
        body = self.requests[1][2]
        self.assertLessEqual(len(core.dump(body).encode()), agent_worker.MAX_CONTEXT_BYTES)
        call = body['messages'][-2]['tool_calls'][0]
        self.assertEqual(json.loads(call['function']['arguments'])['notice'], 'tool_arguments_omitted')
        self.assertEqual(body['messages'][-1]['tool_call_id'], call['id'])
        self.assertEqual(json.loads(body['messages'][-1]['content']), dict(ok=True))

    def test_full_request_at_limit_and_one_byte_over(self):
        self.reply = lambda *_: FINISH
        def run(key, text):
            return agent_worker.run_agent_task(self.root, self.store, 'r', key, node(files=[], task=text),
                                               {}, {}, threading.Event())
        self.assertNotIn('error', run('measure', 'x'))
        size = len(core.dump(self.requests[0][2]).encode())
        task = 'x' * (agent_worker.MAX_CONTEXT_BYTES - size + 1)
        self.assertNotIn('error', run('exact', task))
        self.assertEqual(len(core.dump(self.requests[1][2]).encode()), agent_worker.MAX_CONTEXT_BYTES)
        result = run('over', task+'x')
        self.assertEqual(result.get('error'), 'context_budget_exceeded')
        self.assertTrue(result['notSent'])
        self.assertEqual(len(self.requests), 2)

    def test_escaped_mounted_reference_can_be_read_in_pages(self):
        source = '"' * 100000 + 'tail'
        self.assertLess(len(source.encode()), 192000)
        self.assertGreater(len(core.dump(core.dump(source)).encode()), agent_worker.MAX_CONTEXT_BYTES)
        job = dict(data={'ref:src': source, 'ref:excerpt': 'tail'}, refFiles={'src.txt': source},
                   refPaths={'ref:src':'src.txt'})
        chunks = []
        def reply(task, turn):
            if not turn:
                return calls(('read_file', dict(path='src.txt')))
            page = json.loads(self.requests[-1][2]['messages'][-1]['content'])
            chunks.append(page['content'])
            return calls(('read_file', page['next'])) if page.get('truncated') else FINISH
        self.reply = reply
        result = agent_worker.run_agent_task(self.root, self.store, 'r', 'mounted',
                                             node(files=[]), job, {}, threading.Event())
        self.assertNotIn('error', result)
        self.assertEqual(''.join(chunks), source)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(job['data']['ref:src'], source)
        data = json.loads(self.requests[0][2]['messages'][1]['content'])['context']['data']
        self.assertEqual(data['ref:src'], dict(tool='read_file', path='src.txt'))
        self.assertEqual(data['ref:excerpt'], 'tail')
        for _, _, body, _, _ in self.requests:
            self.assertLessEqual(len(core.dump(body['messages']).encode()), agent_worker.MAX_CONTEXT_BYTES)
            self.assertLessEqual(len(core.dump(body).encode()), agent_worker.MAX_CONTEXT_BYTES)

    def test_overlaid_reference_keeps_original_text(self):
        source = 'old' * 30000
        job = dict(data={'ref:src': source}, refFiles={'src.txt': source})
        self.reply = lambda task, turn: FINISH if turn else calls(('read_file', dict(path='src.txt')))
        result = agent_worker.run_agent_task(self.root, self.store, 'r', 'overlay', node(files=[]),
                                             job, {'src.txt': 'new'}, threading.Event())
        self.assertNotIn('error', result)
        messages = self.requests[-1][2]['messages']
        self.assertEqual(json.loads(messages[1]['content'])['context']['data']['ref:src'], source)
        self.assertEqual(json.loads(messages[-1]['content']), dict(content='new'))

    def test_oversized_task_is_not_sent(self):
        result = agent_worker.run_agent_task(self.root, self.store, 'r', 'oversize',
                                             node(task='x'*agent_worker.MAX_CONTEXT_BYTES), {}, {}, threading.Event())
        self.assertEqual(result['error'], 'context_budget_exceeded')
        self.assertTrue(result['notSent'])
        self.assertFalse(self.requests)

    def test_observer_guard_and_context_compaction(self):
        self.reply = lambda task, turn: stop('{"ok":true}')
        plan = dict(
            authorizeModels=True,
            nodes=[node('obs', files=[], kind='verify', maxTurns=6, timeoutSeconds=90,
                        tests=[dict(id='t1', checks=[dict(expr=dict(op='read', key='self'), expected={'ok': True})])],
                        required=['t1'])],
        )
        s = self.e.call('propose', dict(plan=plan))
        for field, val in [('maxTurns', 2), ('timeoutSeconds', 30)]:
            weak = json.loads(json.dumps(plan))
            weak['nodes'][0][field] = val
            with self.assertRaisesRegex(core.Refusal, 'weakened'):
                self.e.call('revise', dict(id=s['id'], v=s['v'], plan=weak))
        msgs = [dict(role='system', content='s'), dict(role='user', content='u')]
        for i in range(6):
            msgs.append(dict(role='tool', tool_call_id=str(i), content='x' * 60_000))
            agent_worker._compact_messages(msgs, max_bytes=120_000)
        self.assertLessEqual(len(core.dump(msgs).encode()), 120_000)
        self.assertTrue(any('earlier_tool_output_omitted' in m['content'] for m in msgs if m['role'] == 'tool'))

    def test_cancel_during_tls_handshake_closes_peer(self):
        self.endpoint()
        cancel = threading.Event()
        result = {}
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            listener.settimeout(5)
            os.environ['TF_AGENT_ENDPOINT'] = f'https://127.0.0.1:{listener.getsockname()[1]}/worker'
            task = threading.Thread(target=lambda: result.update(agent_worker.run_agent_task(
                self.root, self.store, 'r', 'tls', node(timeoutSeconds=60), {}, {}, cancel)))
            task.start()
            try:
                peer, _ = listener.accept()
                with peer:
                    peer.settimeout(2)
                    # Receive the TLS ClientHello but never send a ServerHello.
                    self.assertTrue(peer.recv(4096))
                    cancel.set()
                    task.join(2)
                    self.assertFalse(task.is_alive())
                    self.assertEqual(result.get('error'), 'cancelled')
                    self.assertTrue(result.get('notSent'))
                    try:
                        while peer.recv(4096):
                            pass
                    except ConnectionResetError:
                        pass
            finally:
                cancel.set()
                task.join(2)

    def test_cancel_during_connect_sends_no_post(self):
        in_connect, release_connect = threading.Event(), threading.Event()
        cancel = threading.Event()
        connecting = []
        orig_connect = agent_worker.http.client.HTTPConnection.connect
        def slow_connect(conn):
            connecting.append(threading.current_thread())
            in_connect.set()
            release_connect.wait(5)
            return orig_connect(conn)
        result = {}
        with patch.object(agent_worker.http.client.HTTPConnection, 'connect', slow_connect):
            t = threading.Thread(target=lambda: result.update(agent_worker.run_agent_task(
                self.root, self.store, 'rc', 'ac', node(), {}, {}, cancel)))
            t.start()
            self.assertTrue(in_connect.wait(3))
            cancel.set()
            try:
                t.join(.75)
                self.assertFalse(t.is_alive(), 'cancellation waited for an unsent request')
            finally:
                release_connect.set()
                t.join(5)
                connecting[0].join(5)
            self.assertFalse(connecting[0].is_alive())
        self.assertEqual(result.get('error'), 'cancelled')
        self.assertTrue(result.get('notSent'))
        self.assertEqual(self.requests, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
