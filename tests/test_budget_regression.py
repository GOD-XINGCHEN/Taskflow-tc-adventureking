"""Budget admission, route previews and pinned verification on disposable ledgers."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'p1/codex/plugins/taskflow/src'
sys.path.insert(0, str(SRC))
from core import Engine
from controls import recovery
from lifecycle import can_afford, guard_tests, spent_decimal
from planner import Refusal
from routing import advice, outlook


def chat(key, price, **kw):
    return dict(id=key, who='worker', provider='chat', model='M', task='ok',
                seconds=1, credits=price, **kw)


def facts():
    return dict(history=[], resources=[dict(model=m, available=True, efforts=[])
                                       for m in ('M', 'N')])


class BudgetRegression(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = base/'project'
        self.project.mkdir()
        self.engine = Engine(self.project, base/'store', 'dsh/test', host='dsh')

    def call(self, op, run, **kw):
        return self.engine.call(op, dict(id=run['id'], v=run['v'], **kw))

    def test_display_rounding_cannot_admit_a_manual_ticket(self):
        plan = dict(budget=1, nodes=[dict(id='a', who='manager', seconds=1, credits=.2)])
        run = self.engine.call('propose', dict(plan=plan))
        for key, price in [('first', .7), ('second', .10000000000000002)]:
            self.call('usage', run, row=dict(key=key, role='manager', credits=price, final=True))
        preview = self.call('context', run)['outlook']
        self.assertEqual(preview['reported'], .8)
        self.assertTrue(preview['overBudget'])
        self.call('approve', run)
        status = self.call('status', run)
        self.assertEqual(status['phase'], 'budget')
        self.assertFalse(status['awaiting'])

    def test_exact_sum_includes_small_charges_and_ignores_unknowns(self):
        node = dict(id='a', seconds=1, credits=.2)
        state = dict(plan=dict(budget=1, nodes=[node]), attempts=[], active={}, done={},
                     usage=[dict(role='manager', key='m', credits=.8),
                            dict(role='route', key='r', credits=None)])
        self.assertTrue(can_afford(state, node))
        self.assertFalse(outlook(state, {}, {})['overBudget'])
        state['usage'].append(dict(role='node', key='t', credits=1e-30))
        spent = spent_decimal(state)
        self.assertIsInstance(spent, Decimal)
        self.assertEqual(spent, Decimal('0.800000000000000000000000000001'))
        self.assertFalse(can_afford(state, node))
        self.assertTrue(outlook(state, {}, {})['overBudget'])

    def test_preview_matches_live_batch_and_uses_only_selected_prices(self):
        a = chat('a', .6)
        b = chat('b', .6, fallbacks=[dict(model='N', credits=.4)])
        plan = dict(budget=1, authorizeModels=True, limit=2, explicit='multi', nodes=[a, b])
        with patch('routing.facts', return_value=facts()), patch.object(self.engine, 'launch'):
            preview = self.engine.call('context', dict(plan=plan))
            run = self.engine.call('start', dict(plan=plan))
            self.call('approve', run)
            status = self.call('status', run)
        live = {e['node']: e['selected'] for e in status['events'] if e['event']=='route'}
        self.assertEqual(live, dict(a=dict(model='M', credits=.6), b=dict(model='N', credits=.4)))
        self.assertEqual({i: r['selected'] for i, r in preview['routes'].items()}, live)
        self.assertEqual(preview['outlook']['pendingCredits'], 1)
        self.assertEqual(preview['outlook']['reserved'], 0)
        self.assertFalse(preview['outlook']['overBudget'])

    def test_budget_rejection_does_not_disappear_from_preview(self):
        plan = dict(budget=1, authorizeModels=True, nodes=[chat('a', 2)])
        with patch('routing.facts', return_value=facts()):
            preview = self.engine.call('context', dict(plan=plan))
        self.assertIsNone(preview['routes']['a']['selected'])
        self.assertEqual(preview['routes']['a']['comparison'][0]['excluded'], 'budget')
        self.assertEqual(preview['outlook']['unroutable'], ['a'])
        self.assertIsNone(preview['outlook']['pendingCredits'])
        self.assertTrue(preview['outlook']['overBudget'])

    def test_unavailable_or_unknown_price_is_not_proof_of_overspend(self):
        for model in ('M', 'offline'):
            node = chat('a', 2)
            node['model'] = model
            if model=='M':
                del node['credits']
            state = dict(plan=dict(nodes=[node], budget=1), v=1, attempts=[], usage=[], done={}, active={})
            routes = advice(state, facts())
            self.assertIsNone(routes['a']['selected'])
            self.assertFalse(outlook(state, {}, routes)['overBudget'])

    def test_live_reserves_and_ready_order_are_used_once(self):
        short = chat('short', .4, fallbacks=[dict(model='N', credits=.2)])
        del short['seconds']  # The projection supplies an estimate on its own copy.
        longer = dict(id='longer', who='manager', seconds=10, credits=.4)
        plan = dict(nodes=[short, longer, chat('busy', 2), chat('done', 3)], budget=1,
                    explicit='mixed:longer', limit=4)
        state = dict(plan=plan, v=1, done={'done': {}}, usage=[dict(key='m', role='manager', credits=.1)],
                     active=dict(busy=dict(id='live', role='worker', reserve=.2)),
                     draining=dict(old=dict(id='old', role='worker', reserve=.1)),
                     attempts=[dict(id='live', provider='chat', node='busy', v=1)])
        original = deepcopy(state)
        routes = advice(state, facts())
        self.assertEqual(list(routes), ['short'])
        self.assertEqual(routes['short']['selected'], dict(model='N', credits=.2))
        preview = outlook(state, {}, routes)
        self.assertEqual(preview['reserved'], .3)
        self.assertEqual(preview['pendingCredits'], .6)
        self.assertFalse(preview['overBudget'])
        self.assertEqual(state, original)

    def test_preview_revision_cannot_drop_or_redirect_required_visible_test(self):
        visible = dict(file='a.html', button='#go', watch='#out', expected='OK')
        node = dict(id='a', seconds=1, files=['a.html'], action='<p>BAD</p>')
        base = dict(nodes=[node], required=['final'], tests=[dict(id='final', checks=[
            dict(expr=dict(op='read', key='file:a.html'), expected=node['action'])])])
        plan = dict(base, visibleRequired=True, visible=visible)
        with patch('core.threading.Thread') as thread:
            run = self.engine.call('start', dict(plan=plan))
        self.engine.finish(*thread.call_args.kwargs['args'], result=dict(value=node['action']))
        self.assertEqual(self.call('status', run)['phase'], 'preview')

        for revised in (base, dict(plan, visibleRequired=False), dict(base, visibleRequired=True),
                        dict(plan, visible=dict(visible, button='#other')),
                        dict(plan, visible=dict(visible, expected='BAD'))):
            for op in ('context', 'revise'):
                with self.subTest(op=op, revised=revised), self.assertRaisesRegex(Refusal, 'weakened'):
                    self.call(op, run, plan=revised)

        revised = self.call('revise', run, plan=deepcopy(plan))
        self.call('approve', revised)
        self.assertEqual(self.call('status', revised)['phase'], 'preview')

    def test_required_visible_test_can_be_supplied_once(self):
        blocked = dict(nodes=[dict(id='a', files=['a.html', 'b.html'])], visibleRequired=True)
        visible = dict(file='a.html', button='#go', watch='#out', expected='OK')
        plan = dict(blocked, visible=visible)
        guard_tests(blocked, plan)
        for change in (dict(file='b.html'), dict(watch='#other')):
            with self.subTest(change=change), self.assertRaisesRegex(Refusal, 'weakened'):
                guard_tests(plan, dict(plan, visible=dict(visible, **change)))

    def test_suite_and_explicit_check_pin_the_verifier(self):
        suite = self.project/'present.py'
        suite.write_text("import unittest\nclass C(unittest.TestCase):\n"
                         "    def test_present(self): self.assertIn('v', INPUT)\n")
        (self.project/'x.txt').write_text('BAD')
        test = dict(id='result', suite='present', case='C.test_present',
                    sha256=hashlib.sha256(suite.read_bytes()).hexdigest(),
                    checks=[dict(expr=dict(op='read', key='v'), expected='OK')])
        node = dict(id='v', who='manager', kind='verify', seconds=1, read=['r'],
                    action=dict(op='read', key='ref:r'))
        plan = dict(refs=dict(r=dict(path='x.txt')), nodes=[node], tests=[test], required=['result'])
        with patch.dict(os.environ, TF_TEST_ROOT=str(self.project)):
            # Run the scheduled manager job synchronously before inspecting the ledger.
            with patch('core.threading.Thread') as thread:
                run = self.engine.call('start', dict(plan=plan))
            self.engine.launch(*thread.call_args.kwargs['args'])
            status = self.call('status', run)
            self.assertEqual((status['phase'], status['error']), ('conflict', 'failed:result'))
            revised = dict(plan, nodes=[dict(node, action='OK')])
            for op in ('context', 'revise'):
                with self.assertRaisesRegex(Refusal, 'weakened'):
                    self.call(op, run, plan=revised)

    def test_node_suite_without_checks_pins_self_and_its_reference(self):
        suite = self.project/'s.py'
        suite.write_text("import unittest\nclass C(unittest.TestCase):\n"
                         "    def test_value(self): self.assertEqual(INPUT['self'], 'OK')\n")
        (self.project/'x.txt').write_text('BAD')
        (self.project/'other.txt').write_text('OK')
        test = dict(id='t', suite='s', case='C.test_value',
                    sha256=hashlib.sha256(suite.read_bytes()).hexdigest())
        verify = dict(id='v', kind='verify', who='manager', seconds=1, read=['r'],
                      action=dict(op='read', key='ref:r'), tools=['unittest'],
                      tests=[test], required=['t'])
        last = dict(id='y', needs=['v'], seconds=1, action='ready')
        plan = dict(refs=dict(r=dict(path='x.txt')), nodes=[verify, last], required=['final'],
                    tests=[dict(id='final', checks=[
                        dict(expr=dict(op='read', key='y'), expected='ready')])])
        with patch.dict(os.environ, TF_TEST_ROOT=str(self.project)):
            with patch('core.threading.Thread') as thread:
                run = self.engine.call('start', dict(plan=plan))
            self.engine.launch(*thread.call_args.kwargs['args'])
            self.assertEqual(self.call('status', run)['phase'], 'repair')
            for revised in (dict(plan, nodes=[dict(verify, action='OK'), last]),
                            dict(plan, refs=dict(r=dict(path='other.txt')))):
                for op in ('context', 'revise'):
                    with self.subTest(op=op, revised=revised), self.assertRaisesRegex(Refusal, 'weakened'):
                        self.call(op, run, plan=revised)

    def test_node_suite_keeps_scoped_inputs_but_allows_producer_fix(self):
        test = dict(id='t', suite='s', case='C.test_value', sha256='a'*64)
        node = dict(id='a', action='BAD', files=['a.txt'], read=['r'],
                    tests=[test], required=['t'])
        plan = dict(refs=dict(r=dict(path='x.txt')), nodes=[node])
        guard_tests(plan, dict(plan, nodes=[dict(node, action='OK')]))
        for change in (dict(nodes=[dict(node, read=[])]),
                       dict(refs=dict(r=dict(path='other.txt')))):
            with self.subTest(change=change), self.assertRaisesRegex(Refusal, 'weakened'):
                guard_tests(plan, dict(plan, **change))

    def test_manual_verifier_cannot_be_replaced_by_explicit_null(self):
        verify = dict(id='v', kind='verify', who='manager', seconds=1)
        plan = dict(nodes=[verify], required=['final'], tests=[dict(id='final', checks=[
            dict(expr=dict(op='read', key='v'), expected=None)])])
        run = self.engine.call('start', dict(plan=plan))
        ticket = self.call('status', run)['awaiting']['v']
        self.call('commit', run, node='v', attempt=ticket, value='BAD')
        self.assertEqual(self.call('status', run)['phase'], 'conflict')
        revised = dict(plan, nodes=[dict(verify, action=None)])
        for op in ('context', 'revise'):
            with self.subTest(op=op), self.assertRaisesRegex(Refusal, 'weakened'):
                self.call(op, run, plan=revised)
        guard_tests(plan, deepcopy(plan))
        guard_tests(revised, deepcopy(revised))
        with self.assertRaisesRegex(Refusal, 'weakened'):
            guard_tests(revised, plan)

    def test_suite_self_check_preserves_observer_but_allows_producer_fix(self):
        test = dict(id='check', suite='present', case='C.test_present', sha256='a'*64,
                    checks=[dict(expr=dict(op='read', key='self'), expected='OK')])
        src = dict(id='src', action='BAD')
        verify = dict(id='v', kind='verify', needs=['src'], action=dict(op='read', key='src'),
                      tests=[test], required=['check'])
        old = dict(nodes=[src, verify])
        guard_tests(old, dict(nodes=[dict(src, action='OK'), verify]))
        with self.assertRaisesRegex(Refusal, 'weakened'):
            guard_tests(old, dict(nodes=[src, dict(verify, action='OK')]))

    def test_plan_suite_without_checks_pins_observers_and_their_inputs(self):
        test = dict(id='t', suite='s', case='C.test_value', sha256='a'*64)
        verify = dict(id='v', kind='verify', read=['r'], action=dict(op='read', key='ref:r'))
        src = dict(id='src', action='BAD')
        reader = dict(id='reader', needs=['src'], action=dict(op='read', key='src'))
        plan = dict(refs=dict(r=dict(path='x.txt')), nodes=[verify, src, reader],
                    tests=[test], required=['t'])
        guard_tests(plan, dict(plan, nodes=[verify, dict(src, action='OK'), reader]))
        for change in (dict(nodes=[dict(verify, action='OK'), src, reader]),
                       dict(nodes=[verify, src, dict(reader, action='OK')]),
                       dict(refs=dict(r=dict(path='other.txt')))):
            with self.subTest(change=change), self.assertRaisesRegex(Refusal, 'weakened'):
                guard_tests(plan, dict(plan, **change))

    def test_takeover_after_timeout_preserves_text_read_through_waits(self):
        (self.project/'x.txt').write_text('OK')
        action = dict(op='read', key='ref:r')
        self.check_timeout_takeover(action, read=['r'], refs=dict(r=dict(path='x.txt')))

    def test_takeover_after_timeout_preserves_get_text_through_waits(self):
        self.check_timeout_takeover(dict(op='get', args=[['OK'], 0]))

    def check_timeout_takeover(self, action, read=None, refs=None):
        for _ in range(4):
            action = dict(op='wait', args=[10, action])
        node = dict(id='a', who='worker', seconds=40, files=['a.txt'], read=read or [], action=action,
                    required=['local'], tests=[dict(id='local', checks=[
                        dict(expr=dict(op='read', key='self'), expected='OK')])])
        plan = dict(refs=refs or {}, nodes=[node], required=['final'],
                    tests=[dict(id='final', checks=[
                        dict(expr=dict(op='read', key='file:a.txt'), expected='OK')])])
        with patch('core.threading.Thread') as thread:
            run = self.engine.call('start', dict(plan=plan))
        # Complete the scheduled lease without sleeping or launching a worker.
        args = thread.call_args.kwargs['args']
        self.engine.finish(*args, result=dict(error='timeout'))
        with patch('time.sleep', side_effect=AssertionError('replayed wait')):
            revised = self.call('recover', run, action='takeover', node='a', ticket=args[2]['id'],
                                reason='timeout', edits={'a.txt': 'OK'})
        self.assertEqual(revised['phase'], 'approval')
        self.assertEqual(revised['plan']['nodes'][0]['action'], dict(op='literal', value='OK'))
        with patch('core.threading.Thread') as thread:
            self.call('approve', revised)
        self.engine.launch(*thread.call_args.kwargs['args'])
        status = self.call('status', revised)
        self.assertEqual(status['phase'], 'review')
        self.assertEqual(status['done']['a']['value'], 'OK')
        self.assertEqual(status['done']['a']['files'], {'a.txt': 'OK'})

    def test_takeover_resolves_nested_get_without_executing_wait_or_data(self):
        edits = {'a.txt': 'OK'}
        arg = dict(action='takeover', node='a', ticket='t', reason='timeout', edits=edits)
        source = dict(op='json', args=[dict(op='wait', args=[10, dict(op='read', key='ref:r')])])
        key = dict(op='wait', args=[10, dict(op='read', key='src')])
        items = dict(op='get', args=[source, key])
        data = dict(op='wait', args=[10, 'text'])
        for container, index, expected in [
                (items, 0, 'OK'), (items, 1, edits), (items, 2, edits),
                (dict(op='literal', value=[data]), 0, edits),
                (dict(op='read', key='hidden'), 0, edits)]:
            action = dict(op='get', args=[container, index])
            node = dict(id='a', files=['a.txt'], needs=['src'], read=['r'], action=action)
            state = dict(phase='repair', v=1, plan=dict(nodes=[dict(id='src'), node]),
                         attempts=[dict(v=1, node='a', id='t', error='timeout')],
                         refs=dict(r='{"values":["BAD",{"a.txt":"BAD"}]}'),
                         done=dict(src=dict(value='values'), hidden=dict(value=['BAD'])))
            with self.subTest(action=action), patch.object(self.engine, 'propose') as propose, \
                    patch('time.sleep', side_effect=AssertionError('replayed wait')):
                recovery(self.engine, state, arg)
                target = propose.call_args.args[1]['nodes'][1]
                self.assertEqual(target['action'], dict(op='literal', value=expected))

    def test_takeover_does_not_expand_unbounded_intermediate_text(self):
        from controls import _single_text
        text = '"'*1024
        for _ in range(12):
            text = dict(op='encode', args=[text])
        self.assertFalse(_single_text({}, dict(action=dict(op='get', args=[text,0]))))
        key = dict(op='sub', args=[2,1])
        self.assertTrue(_single_text({}, dict(action=dict(op='get', args=[[{},'text'],key]))))

    def test_takeover_uses_the_type_of_the_read_dependency(self):
        node = dict(id='a', files=['a.txt'], needs=['src'], action=dict(op='read', key='src'))
        edits = {'a.txt': 'OK'}
        arg = dict(action='takeover', node='a', ticket='t', reason='timeout', edits=edits)
        for value, expected in [('', 'OK'), ({'a.txt': 'BAD'}, edits)]:
            state = dict(phase='repair', v=1, plan=dict(nodes=[dict(id='src'), node]),
                         attempts=[dict(v=1, node='a', id='t', error='timeout')],
                         done=dict(src=dict(value=value)))
            with self.subTest(value=value), patch.object(self.engine, 'propose') as propose:
                recovery(self.engine, state, arg)
                target = propose.call_args.args[1]['nodes'][1]
                self.assertEqual(target['action'], dict(op='literal', value=expected))

    def test_agent_upgrade_prices_the_target_after_fallback_failure(self):
        node = dict(id='w', who='worker', provider='agent', model='A', credits=5,
                    fallbacks=[dict(model='B', credits=1), dict(model='C', credits=4)],
                    task='answer', seconds=1, required=['local'], tests=[dict(id='local', checks=[
                        dict(expr=dict(op='read', key='self'), expected='ok')])])
        state = dict(v=0, events=[], attempts=[], versions=[], usage=[])
        self.engine.propose(state, dict(authorizeModels=True, budget=20, nodes=[node]), True)
        state['phase'] = 'repair'
        for model in ('A', 'B'):
            state['attempts'].append(dict(v=1, node='w', id=model, provider='agent', model=model,
                                          error='failed:local'))
            state['usage'].append(dict(role='node', key=model, attempt=model, final=True, credits=1))
        arg = dict(action='upgrade', node='w', ticket='B', reason='retry')
        for change, model, price in [(dict(model='A'), 'A', 5), (dict(model='C'), 'C', 4),
                                     (dict(model='D', credits=3), 'D', 3),
                                     (dict(timeoutSeconds=400), 'B', 1)]:
            with self.subTest(change=change):
                trial = deepcopy(state)
                recovery(self.engine, trial, dict(arg, **change))
                self.assertEqual(trial['phase'], 'approval')
                target = trial['plan']['nodes'][0]
                self.assertEqual((target['model'], target['credits']), (model, price))
                self.assertNotIn('fallbacks', target)
                if 'timeoutSeconds' in change:
                    self.assertEqual(target['timeoutSeconds'], 400)

        for change, budget in [(dict(model='A'), 6), (dict(model='D'), 20), (dict(effort='high'), 20)]:
            with self.subTest(change=change, budget=budget), self.assertRaisesRegex(Refusal, 'budget'):
                trial = deepcopy(state)
                trial['plan']['budget'] = budget
                recovery(self.engine, trial, dict(arg, **change))

    def test_timeout_upgrade_keeps_price_for_default_implementer(self):
        node = dict(id='w', who='worker', provider='codex', model='M', task='answer', credits=1,
                    seconds=1, required=['local'], tests=[dict(id='local', checks=[
                        dict(expr=dict(op='read', key='self'), expected='ok')])])
        plan = dict(authorizeModels=True, budget=10, nodes=[node])
        state = dict(v=0, events=[], attempts=[], versions=[], usage=[])
        self.engine.propose(state, plan, True)
        state['phase'] = 'repair'
        state['attempts'].append(dict(v=1, node='w', id='t', provider='codex', model='M',
                                      error='failed:local'))
        state['usage'].append(dict(role='node', key='t', attempt='t', final=True, credits=1))
        recovery(self.engine, state, dict(action='upgrade', node='w', ticket='t',
                                          reason='more time', timeoutSeconds=400))
        self.assertEqual(state['phase'], 'approval')
        self.assertEqual(state['plan']['nodes'][0], dict(node, timeoutSeconds=400))

        for attrs in (dict(kind='verify'), dict(read=['r']), dict(needs=['src'])):
            observer = dict(node, **attrs)
            with self.subTest(attrs=attrs), self.assertRaisesRegex(Refusal, 'weakened'):
                guard_tests(dict(nodes=[observer]), dict(nodes=[dict(observer, timeoutSeconds=400)]))
