"""Functional regression checks using disposable project files and real ledgers."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'p1/codex/plugins/taskflow/src'
sys.path.insert(0, str(SRC))
from core import Engine
from planner import Refusal


def plan(name='run.sh', value='updated'):
    return dict(nodes=[dict(id='a', who='manager', files=[name], seconds=1, action=value)],
                tests=[dict(id='result', checks=[dict(
                    expr=dict(op='read', key='file:'+name), expected=value)])],
                required=['result'])


class DeliveryRegression(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = base/'project'
        self.project.mkdir()
        self.engine = Engine(self.project, base/'store', 'dsh/test', host='dsh')

    def call(self, op, run, **kw):
        return self.engine.call(op, dict(id=run['id'], v=run['v'], **kw))

    def ready(self, run):
        until = time.monotonic() + 12
        while run['phase'] == 'running' and time.monotonic() < until:
            time.sleep(.02)
            run = self.call('status', run)
        self.assertEqual(run['phase'], 'review', run.get('error'))
        return run

    def deliver(self, run):
        ready = self.ready(run)
        result = self.call('merge', ready, revision=ready['revision'])
        self.assertEqual(result['phase'], 'delivered')
        return result

    def interrupted(self,source='input.txt'):
        (self.project/source).write_text('prior')
        spec=plan('a.txt','A')
        spec.update(refs=dict(src=dict(path=source)))
        spec['nodes'][0]['read']=['src']
        spec['nodes'].append(dict(id='b', who='manager', files=['b.txt'], action='B', seconds=1))
        spec['tests'][0]['checks'].append(dict(expr=dict(op='read',key='file:b.txt'),expected='B'))
        run=self.ready(self.engine.call('start',dict(plan=spec)))
        from core import write

        def fail(path, text):
            if path.name=='b.txt':
                raise OSError('busy')
            write(path,text)

        with patch('core.write',side_effect=fail):
            result=self.call('merge',run,revision=run['revision'])
        self.assertEqual((result['phase'],result['error']),('interrupted','busy'))
        self.assertEqual((self.project/'a.txt').read_text(),'A')
        return result

    def pair(self,second='b.txt'):
        values={'a.txt':'A',second:'B'}
        spec=plan('a.txt','A')
        spec['nodes'][0].update(files=list(values),action=dict(op='literal',value=values))
        spec['tests'][0]['checks'].append(dict(expr=dict(op='read',key='file:'+second),expected='B'))
        return self.ready(self.engine.call('start',dict(plan=spec)))

    def busy(self,name):
        from core import write
        def fail(path,text):
            if path.name==name:raise OSError('busy')
            write(path,text)
        return patch('core.write',side_effect=fail)

    def reconnect(self):
        self.engine=Engine(self.project,self.engine.store,'dsh/test',host='dsh')

    def test_partial_replacement_is_not_owned_after_reconnect(self):
        run=self.interrupted()
        a=self.project/'a.txt'
        a.rename(self.project/'saved.txt')
        a.write_text('A')
        self.reconnect()
        for op in ('recover','rollback'):
            result=self.call(op,run,confirm=True)
            self.assertEqual((result['phase'],result['error']),('interrupted','conflict'))
            self.assertEqual(a.read_text(),'A')
            self.assertEqual((self.project/'saved.txt').read_text(),'A')
            self.assertFalse((self.project/'b.txt').exists())

    def test_original_merge_and_full_rollback_check_file_identity(self):
        a=self.project/'a.txt'
        a.write_text('prior')
        run=self.ready(self.engine.call('start',dict(plan=plan('a.txt','A'))))
        saved=a.rename(self.project/'original.txt')
        a.write_text('prior')
        with self.assertRaisesRegex(Refusal,'conflict'):
            self.call('merge',run,revision=run['revision'])
        self.assertEqual(a.read_text(),'prior')
        a.unlink()
        saved.rename(a)
        delivered=self.deliver(run)
        self.assertNotIn('baseIds',delivered)
        report=self.project/'output.md'
        original=report.rename(self.project/'saved.md')
        report.write_bytes(original.read_bytes())
        self.reconnect()
        with self.assertRaisesRegex(Refusal,'conflict'):
            self.call('rollback',delivered,confirm=True)
        self.assertEqual(report.read_bytes(),original.read_bytes())
        self.assertEqual(a.read_text(),'A')

    def test_unwritten_replacement_blocks_recovery_but_not_undo(self):
        b=self.project/'b.txt'
        b.write_text('old')
        run=self.interrupted()
        b.rename(self.project/'saved.txt')
        b.write_text('old')
        result=self.call('recover',run,confirm=True)
        self.assertEqual((result['phase'],result['error']),('interrupted','conflict'))
        self.assertEqual(self.call('rollback',run,confirm=True)['phase'],'rolled_back')
        self.assertEqual(b.read_text(),'old')
        self.assertFalse((self.project/'a.txt').exists())

    def test_full_rollback_preserves_edits_to_unchanged_outputs(self):
        a,b=self.project/'a.txt',self.project/'b.txt'
        a.write_text('old')
        b.write_text('B')
        run=self.deliver(self.pair())
        self.assertEqual(a.read_text(),'A')
        b.write_text('user')
        self.reconnect()
        self.assertEqual(self.call('status',run)['phase'],'drift')
        self.assertEqual(self.call('rollback',run,confirm=True)['phase'],'rolled_back')
        self.assertEqual(a.read_text(),'old')
        self.assertEqual(b.read_text(),'user')
        self.assertFalse((self.project/'output.md').exists())

    def test_full_rollback_still_checks_replaced_original_with_unchanged_peer(self):
        a,b=self.project/'a.txt',self.project/'b.txt'
        a.write_text('old')
        b.write_text('B')
        run=self.deliver(self.pair())
        saved=a.rename(self.project/'saved.txt')
        a.write_text('A')
        with self.assertRaisesRegex(Refusal,'conflict'):
            self.call('rollback',run,confirm=True)
        self.assertEqual(a.read_text(),'A')
        self.assertEqual(saved.read_text(),'A')
        self.assertTrue((self.project/'output.md').exists())

    def test_legacy_rollback_skips_unchanged_output_with_blocked_parent(self):
        sub=self.project/'sub'
        sub.mkdir()
        (sub/'b.txt').write_text('B')
        a=self.project/'a.txt'
        a.write_text('old')
        run=self.deliver(self.pair('sub/b.txt'))
        with self.busy('a.txt'):
            partial=self.call('rollback',run,confirm=True)
        self.assertEqual((partial['phase'],partial['error']),('interrupted','busy'))
        with self.engine.tx() as db:
            state=self.engine.get(db,run['id'])
            for side in ('before','after'):
                state['pending'][side]['sub/b.txt']='B'
            self.engine.save(db,state)
        sub.rename(self.project/'backup')
        sub.write_text('user')
        self.reconnect()
        self.assertEqual(self.call('recover',partial,confirm=True)['phase'],'rolled_back')
        self.assertEqual(a.read_text(),'old')
        self.assertEqual(sub.read_text(),'user')
        self.assertEqual((self.project/'backup/b.txt').read_text(),'B')

    def test_partial_undo_ignores_blocked_unwritten_parent(self):
        sub=self.project/'sub'
        sub.mkdir()
        (sub/'b.txt').write_text('old')
        a=self.project/'a.txt'
        a.write_text('old')
        run=self.pair('sub/b.txt')
        with self.busy('b.txt'):
            partial=self.call('merge',run,revision=run['revision'])
        self.assertEqual(partial['phase'],'interrupted')
        self.assertEqual(a.read_text(),'A')
        sub.rename(self.project/'backup')
        sub.write_text('manual')
        self.reconnect()
        self.assertEqual(self.call('rollback',partial,confirm=True)['phase'],'rolled_back')
        self.assertEqual(a.read_text(),'old')
        self.assertEqual(sub.read_text(),'manual')
        self.assertEqual((self.project/'backup/b.txt').read_text(),'old')

    def test_full_rollback_recovery_skips_completed_deletion(self):
        b=self.project/'b.txt'
        b.write_text('old')
        run=self.deliver(self.pair())
        with self.busy('b.txt'):
            partial=self.call('rollback',run,confirm=True)
        self.assertEqual((partial['phase'],partial['error']),('interrupted','busy'))
        a=self.project/'a.txt'
        self.assertFalse(a.exists())
        a.write_text('A')
        self.reconnect()
        with self.busy('a.txt'):
            result=self.call('recover',partial,confirm=True)
        self.assertEqual(result['phase'],'rolled_back',result.get('error'))
        self.assertEqual(a.read_text(),'A')
        self.assertEqual(b.read_text(),'old')
        self.assertFalse((self.project/'output.md').exists())
        self.assertFalse(list(self.engine.store.glob('.delivery-*')))

    def test_partial_rollback_recovery_skips_completed_restore_after_exit(self):
        a=self.project/'a.txt'
        a.write_text('old')
        run=self.pair()
        with self.busy('output.md'):
            result=self.call('merge',run,revision=run['revision'])
        self.assertEqual(result['phase'],'interrupted')
        child='''
import os,sys
src,root,store,key,version=sys.argv[1:]
sys.path.insert(0,src)
import core
engine=core.Engine(root,store,'dsh/test',host='dsh')
write=core.write
def crash(path,text):
    write(path,text)
    if path.name=='a.txt':os._exit(72)
core.write=crash
engine.call('rollback',dict(id=key,v=int(version),confirm=True))
'''
        child_result=subprocess.run([sys.executable,'-B','-I','-c',child,str(SRC),str(self.project),
                                     str(self.engine.store),run['id'],str(run['v'])],timeout=15)
        self.assertEqual(child_result.returncode,72)
        self.assertEqual(a.read_text(),'old')
        self.assertEqual((self.project/'b.txt').read_text(),'B')
        a.rename(self.project/'restored.txt')
        a.write_text('A')
        self.reconnect()
        with self.busy('a.txt'):
            result=self.call('recover',run,confirm=True)
        self.assertEqual(result['phase'],'rolled_back',result.get('error'))
        self.assertEqual(a.read_text(),'A')
        self.assertFalse((self.project/'b.txt').exists())
        self.assertFalse(list(self.engine.store.glob('.delivery-*')))

    def test_recovery_revalidates_references_and_keeps_rollback_available(self):
        partial=self.interrupted()
        (self.project/'input.txt').write_text('changed')
        result=self.call('recover',partial,confirm=True)
        self.assertEqual((result['phase'],result['error']),('interrupted','stale_input'))
        self.assertFalse((self.project/'b.txt').exists())
        self.assertEqual(self.call('rollback',result,confirm=True)['phase'],'rolled_back')
        self.assertFalse((self.project/'a.txt').exists())

    def test_recovery_revalidates_grants_before_writing(self):
        partial=self.interrupted()
        with patch('core.node_catalog.check',side_effect=Refusal('changed_plugin')):
            result=self.call('recover',partial,confirm=True)
        self.assertEqual(result['error'],'changed_plugin')
        self.assertFalse((self.project/'b.txt').exists())
        self.assertEqual(self.call('recover',partial,confirm=True)['phase'],'delivered')

    def test_recovery_can_finish_an_in_place_edit(self):
        partial=self.interrupted(source='a.txt')
        delivered=self.call('recover',partial,confirm=True)
        self.assertEqual(delivered['phase'],'delivered',delivered.get('error'))
        self.assertEqual((self.project/'b.txt').read_text(),'B')
        self.call('rollback',delivered,confirm=True)
        self.assertEqual((self.project/'a.txt').read_text(),'prior')

    def test_partial_rollback_preserves_edits_to_untouched_files(self):
        partial=self.interrupted()
        (self.project/'b.txt').write_text('manual')
        self.assertEqual(self.call('rollback',partial,confirm=True)['phase'],'rolled_back')
        self.assertFalse((self.project/'a.txt').exists())
        self.assertEqual((self.project/'b.txt').read_text(),'manual')

    def test_after_exit_rollback_does_not_claim_matching_user_files(self):
        from core import write
        spec=plan('a.txt','A')
        for name in ('b','c'):
            spec['nodes'].append(dict(id=name,who='manager',files=[name+'.txt'],action=name.upper(),seconds=1))
            spec['tests'][0]['checks'].append(dict(expr=dict(op='read',key='file:'+name+'.txt'),expected=name.upper()))
        run=self.ready(self.engine.call('start',dict(plan=spec)))
        def crash(path,value):
            if path.name=='b.txt':raise SystemExit()
            write(path,value)
        with patch('core.write',side_effect=crash),self.assertRaises(SystemExit):
            self.call('merge',run,revision=run['revision'])
        self.assertEqual((self.project/'a.txt').read_text(),'A')
        for name in ('b','c'):
            (self.project/(name+'.txt')).write_text(name.upper())
        self.engine=Engine(self.project,self.engine.store,'dsh/test',host='dsh')
        result=self.call('recover',run,confirm=True)
        self.assertEqual((result['phase'],result['error']),('interrupted','conflict'))
        self.assertEqual(self.call('rollback',result,confirm=True)['phase'],'rolled_back')
        self.assertFalse((self.project/'a.txt').exists())
        for name in ('b','c'):
            self.assertEqual((self.project/(name+'.txt')).read_text(),name.upper())
        self.assertFalse(list(self.engine.store.glob('.delivery-*')))

    def test_contains_empty_literal_does_not_cover_a_file(self):
        from core import integration_gap
        spec=plan('a.txt','')
        check=spec['tests'][0]['checks'][0]
        check.update(expr=dict(op='contains',args=[check['expr'],dict(op='literal',value='')]),expected=True)
        self.assertEqual(integration_gap(spec),'integration_missing:file:a.txt')

    def test_text_containing_itself_does_not_cover_its_inputs(self):
        from core import final, integration_gap, review_node
        spec=plan('a.txt','')
        check=spec['tests'][0]['checks'][0]
        read=check['expr']
        check.update(expr=dict(op='contains',args=[read,read]),expected=True)
        state=dict(plan=spec,v=1,events=[],reviewNode=review_node(spec),
                   done=dict(a=dict(value='',files={'a.txt':''})))
        final(state,mandatory=True)
        self.assertTrue(state['checks'][0]['ok'])
        self.assertEqual((state['phase'],state['error']),('conflict','integration_missing:file:a.txt'))
        self.assertNotIn('report',state)
        upper=dict(op='upper',args=[read])
        with patch('unit.time.sleep',side_effect=AssertionError('static analysis')):
            for value in (read,upper,dict(op='encode',args=[read])):
                other=dict(op='wait',args=[10,dict(value,title='ignored')])
                check.update(expr=dict(op='contains',args=[value,other]),expected=True)
                self.assertEqual(integration_gap(spec),'integration_missing:file:a.txt')
            check['expr']=dict(op='contains',args=[upper,read])
            self.assertIsNone(integration_gap(spec))

    def test_nested_json_constants_and_empty_lookups_are_static(self):
        from core import integration_gap
        spec=plan('a.txt','')
        check=spec['tests'][0]['checks'][0]
        read=check['expr']
        def expr(op,*args):
            return dict(op=op,args=list(args))
        nested=expr('json',expr('concat','{"x":','["ok",""]}'))
        needles=[expr('get',expr('json','[""]'),0),
                 expr('json',expr('encode','')),
                 expr('json',expr('concat',expr('encode',''),'')),
                 expr('get',expr('json','["ok",""]'),expr('sub',2,1)),
                 expr('get',expr('get',nested,'x'),expr('int','1')),
                 expr('upper',expr('json',expr('wait',10,expr('encode',''))))]
        with patch('core.run',side_effect=AssertionError('static analysis')), \
             patch('unit.time.sleep',side_effect=AssertionError('static analysis')):
            for needle in needles:
                check.update(expr=expr('contains',read,needle),expected=True)
                self.assertEqual(integration_gap(spec),'integration_missing:file:a.txt',needle)
            check['expr']=expr('contains',read,expr('get',expr('get',nested,'x'),0))
            self.assertIsNone(integration_gap(spec))
            encoded='"'
            for _ in range(36):
                encoded=expr('encode',encoded)
            with patch('core.json.dumps',side_effect=AssertionError('expanded encoding')):
                check['expr']=expr('contains',read,encoded)
                self.assertIsNone(integration_gap(spec))

    def test_expression_identity_distinguishes_nested_json_types(self):
        from core import integration_gap
        spec=plan('a.txt','true')
        check=spec['tests'][0]['checks'][0]
        decoded=dict(op='json',args=[check['expr']])
        def compare(value):
            return dict(op='equal',args=[decoded,value])
        for left,right in ((True,1),(False,0),(1,1.0),({'x':[True]},{'x':[1]})):
            check.update(expr=dict(op='equal',args=[compare(left),compare(right)]),expected=False)
            self.assertIsNone(integration_gap(spec))
        check['expr']=dict(op='equal',args=[compare({'x':[True]}),compare({'x':[True]})])
        self.assertEqual(integration_gap(spec),'integration_missing:file:a.txt')
        check['expr']=dict(op='equal',args=[compare(True),compare(1)])
        self.ready(self.engine.call('start',dict(plan=spec)))

    def test_reference_and_lookup_result_types_for_empty_membership(self):
        from core import integration_gap
        spec=plan()
        spec['refs']=dict(r=dict(path='x.txt'))
        node=spec['nodes'][0]
        del node['files']
        node.update(who='worker',read=['r'],action=dict(op='read',key='ref:r'))
        check=spec['tests'][0]['checks'][0]
        check.update(expr=dict(op='contains',args=[dict(op='read',key='a'),'']),expected=True)
        self.assertEqual(integration_gap(spec),'integration_missing:a')
        node['checkout']=True
        self.assertIsNone(integration_gap(spec,dict(r={'':1})))
        self.assertEqual(integration_gap(spec,dict(r='BAD')),'integration_missing:a')
        del node['checkout']
        for selected in ('BAD',[''],{'':1}):
            node['action']=dict(op='get',args=[[selected],0])
            self.assertEqual(integration_gap(spec),'integration_missing:a' if isinstance(selected,str) else None)
        node['action']=dict(op='get',args=[dict(op='json',args=['{"k":"BAD"}']),'k'])
        self.assertEqual(integration_gap(spec),'integration_missing:a')
        node['action']=dict(op='literal',value=['text',{'':1}])
        for index,expected in ((0,'integration_missing:a'),(1,None)):
            item=dict(op='get',args=[dict(op='read',key='a'),index])
            check['expr']=dict(op='contains',args=[item,''])
            self.assertEqual(integration_gap(spec),expected)

    def test_contains_computed_empty_text_does_not_cover_a_file(self):
        from core import integration_gap
        spec=plan('a.txt','')
        check=spec['tests'][0]['checks'][0]
        read=check['expr']
        empty=dict(op='concat',args=['',''])
        nested=dict(op='upper',args=[dict(op='wait',args=[10,empty])])
        with patch('core.run',side_effect=AssertionError('static analysis')), \
             patch('unit.time.sleep',side_effect=AssertionError('static analysis')):
            for needle in (empty,dict(op='concat',args=[]),dict(op='concat',args=[nested,'']),
                           dict(op='json',args=[' "" ']),dict(op='get',args=[[''],0]),
                           dict(op='get',args=[dict(op='get',args=[{'k':['']},'k']),0])):
                check.update(expr=dict(op='contains',args=[read,needle]),expected=True)
                self.assertEqual(integration_gap(spec),'integration_missing:file:a.txt',needle)
            check['expr']=dict(op='contains',args=[read,dict(op='concat',args=['','x'])])
            self.assertIsNone(integration_gap(spec))

    def test_contains_empty_string_checks_json_elements_and_keys(self):
        for text,expected in [('["ok"]',False),('[""]',True),('{"ok":1}',False),('{"":1}',True)]:
            with self.subTest(text=text):
                spec=plan('a.txt',text)
                check=spec['tests'][0]['checks'][0]
                container=dict(op='json',args=[check['expr']])
                check.update(expr=dict(op='contains',args=[container,'']),expected=expected)
                self.ready(self.engine.call('start',dict(plan=spec)))

    def test_contains_empty_string_distinguishes_node_text_and_containers(self):
        from core import integration_gap
        spec=plan()
        node=spec['nodes'][0]
        del node['files']
        read=dict(op='read',key='a')
        check=spec['tests'][0]['checks'][0]
        check.update(expr=dict(op='contains',args=[read,'']),expected=True)
        for value in ('text',[''],{'':1}):
            node['action']=dict(op='literal',value=value)
            self.assertEqual(integration_gap(spec),'integration_missing:a' if isinstance(value,str) else None)
        check['expr']=dict(op='contains',args=[dict(op='encode',args=[read]),''])
        self.assertEqual(integration_gap(spec),'integration_missing:a')

    def test_coverage_follows_only_effective_nested_arguments(self):
        from core import integration_gap
        spec=plan('a.txt','')
        check=spec['tests'][0]['checks'][0]
        read=check['expr']
        def wait(value,delay=0):
            return dict(op='wait',args=[delay,value])
        empty=dict(op='contains',args=[read,dict(op='literal',value='')])
        cases=[wait(empty),dict(op='encode',args=[empty]),
               dict(op='contains',args=[read,wait(dict(op='literal',value=''))]),
               dict(op='equal',args=[wait(read),read]),
               wait(dict(op='equal',args=[read,read])),
               wait(True,dict(op='int',args=[read])),
               dict(op='wait',args=[0,True,read])]
        with patch('unit.time.sleep',side_effect=AssertionError('static analysis')):
            for expr in cases:
                check['expr']=expr
                self.assertEqual(integration_gap(spec),'integration_missing:file:a.txt',expr)
            check['expr']=wait(wait(read,2))
            self.assertIsNone(integration_gap(spec))
            spec['nodes'][0]['files'].append('b.txt')
            check['expr']=dict(op='concat',args=[empty,wait(dict(op='read',key='file:b.txt'))])
            self.assertEqual(integration_gap(spec),'integration_missing:file:a.txt')

    def test_replaced_receipt_cannot_authorize_recovery(self):
        run=self.interrupted()
        receipt,=self.engine.store.glob('.delivery-*')
        saved=receipt.rename(self.engine.store/'saved')
        receipt.write_bytes(saved.read_bytes())
        self.reconnect()
        result=self.call('recover',run,confirm=True)
        self.assertEqual((result['phase'],result['error']),('interrupted','receipt'))
        self.assertFalse((self.project/'b.txt').exists())
        self.assertEqual(receipt.read_bytes(),saved.read_bytes())
        receipt.unlink()
        saved.rename(receipt)
        self.assertEqual(self.call('rollback',run,confirm=True)['phase'],'rolled_back')

    def test_delivery_without_ownership_evidence_is_readable_but_cannot_delete(self):
        delivered=self.deliver(self.engine.call('start',dict(plan=plan('a.txt','A'))))
        with self.engine.tx() as db:
            state=self.engine.get(db,delivered['id'])
            state['deliveries'][-1].pop('owned')
            self.engine.save(db,state)
        self.reconnect()
        self.assertEqual(self.call('status',delivered)['phase'],'delivered')
        with self.assertRaisesRegex(Refusal,'conflict'):
            self.call('rollback',delivered,confirm=True)
        self.assertEqual((self.project/'a.txt').read_text(),'A')

    def test_legacy_pending_without_receipt_can_finish_new_files(self):
        run=self.pair()
        with self.engine.tx() as db:
            state=self.engine.get(db,run['id'])
            state.update(phase='applying',pending=dict(before=state['base'],
                         after={'a.txt':'A','b.txt':'B'},rollback=False,v=run['v']))
            self.engine.save(db,state)
        self.reconnect()
        result=self.call('recover',run,confirm=True)
        self.assertEqual(result['phase'],'delivered',result.get('error'))
        self.assertEqual(self.call('rollback',result,confirm=True)['phase'],'rolled_back')
        self.assertFalse((self.project/'a.txt').exists())

    def test_legacy_applied_list_cannot_claim_user_file(self):
        run=self.pair()
        with self.engine.tx() as db:
            state=self.engine.get(db,run['id'])
            state.update(phase='interrupted',pending=dict(before=state['base'],
                         after={'a.txt':'A','b.txt':'B'},applied=['a.txt'],rollback=False,v=run['v']))
            self.engine.save(db,state)
        a=self.project/'a.txt'
        a.write_text('A')
        self.reconnect()
        result=self.call('recover',run,confirm=True)
        self.assertEqual((result['phase'],result['error']),('interrupted','conflict'))
        with self.assertRaisesRegex(Refusal,'conflict'):
            self.call('rollback',run,confirm=True)
        self.assertEqual(a.read_text(),'A')
        self.assertFalse((self.project/'b.txt').exists())

    def test_revision_preview_drops_holds_before_route_selection(self):
        import routing
        spec=plan()
        del spec['nodes'][0]['action']
        run=self.engine.call('start',dict(plan=spec))
        self.call('hold',run,node='a',confirm=True)
        with patch('core.routing.advice',wraps=routing.advice) as advice:
            self.call('context',run,plan=spec)
            self.assertEqual(advice.call_args.args[0]['held'],[])
        self.assertEqual(self.call('status',run)['held'],['a'])
        self.call('stop',run,confirm=True)

    def exit_after_replace(self,run):
        child='''
import os,sys
src,root,store,key,version,revision=sys.argv[1:]
sys.path.insert(0,src)
import core
engine=core.Engine(root,store,'dsh/test',host='dsh')
replace=os.replace
def crash(tmp,path):
    replace(tmp,path)
    if path.name=='a.txt':os._exit(71)
os.replace=crash
engine.call('merge',dict(id=key,v=int(version),revision=revision))
'''
        result=subprocess.run([sys.executable,'-B','-I','-c',child,str(SRC),str(self.project),
                               str(self.engine.store),run['id'],str(run['v']),run['revision']],timeout=15)
        self.assertEqual(result.returncode,71)

    def test_exit_then_in_place_resize_blocks_rollback_until_restored(self):
        a=self.project/'a.txt'
        a.write_bytes(b'old')
        value='Aé'
        run=self.ready(self.engine.call('start',dict(plan=plan('a.txt',value))))
        self.exit_after_replace(run)
        original=a.stat()
        with a.open('ab') as target:
            target.write(b'!')
        # Filesystems without birth time use mtime as part of the identity.
        if os.name=='posix':os.utime(a,ns=(original.st_atime_ns,original.st_mtime_ns))
        self.assertTrue(os.path.samestat(original,a.stat()))
        self.reconnect()
        result=self.call('rollback',run,confirm=True)
        self.assertEqual((result['phase'],result['error']),('interrupted','conflict'))
        self.assertEqual(a.read_bytes(),value.encode()+b'!')
        self.assertTrue(list(self.engine.store.glob('.delivery-*')))
        a.write_bytes(value.encode())
        if os.name=='posix':os.utime(a,ns=(original.st_atime_ns,original.st_mtime_ns))
        self.reconnect()
        self.assertEqual(self.call('recover',result,confirm=True)['phase'],'rolled_back')
        self.assertEqual(a.read_bytes(),b'old')
        self.assertFalse(list(self.engine.store.glob('.delivery-*')))

    def test_fresh_process_recovers_only_its_own_replacements(self):
        # Exit without running finally blocks. Both the first replacement and
        # the user's later file have exactly the approved contents.
        spec=plan('a.txt','A')
        spec['nodes'].append(dict(id='b',who='manager',files=['b.txt'],action='B',seconds=1))
        spec['tests'][0]['checks'].append(dict(expr=dict(op='read',key='file:b.txt'),expected='B'))
        run=self.ready(self.engine.call('start',dict(plan=spec)))
        self.exit_after_replace(run)
        self.assertEqual((self.project/'a.txt').read_text(),'A')
        (self.project/'b.txt').write_text('B')
        self.assertEqual(self.call('rollback',run,confirm=True)['phase'],'rolled_back')
        self.assertFalse((self.project/'a.txt').exists())
        self.assertEqual((self.project/'b.txt').read_text(),'B')
        self.assertFalse(list(self.engine.store.glob('.delivery-*')))

    def test_preview_rejects_reserved_report_paths_like_propose(self):
        for name in ('OUTPUT.md','output.md/example.txt'):
            for op in ('context','propose'):
                with self.subTest(name=name,op=op),self.assertRaisesRegex(Refusal,'report_path'):
                    self.engine.call(op,dict(plan=plan(name)))

    def test_partial_rollback_conflicts_on_edits_to_written_files(self):
        partial=self.interrupted()
        (self.project/'a.txt').write_text('manual')
        result=self.call('rollback',partial,confirm=True)
        self.assertEqual((result['phase'],result['error']),('interrupted','conflict'))
        self.assertEqual((self.project/'a.txt').read_text(),'manual')

    def test_hold_only_blocks_the_held_node(self):
        import queue
        waiting=queue.Queue()
        spec=plan('a.txt','A')
        spec['nodes'][0].update(who='worker',seconds=10)
        spec['nodes'].append(dict(id='b',who='worker',action='B',seconds=1))
        spec['tests'][0]['checks'].append(dict(expr=dict(op='read',key='b'),expected='B'))
        spec['limit']=1
        with patch.object(self.engine,'launch',side_effect=lambda *a:waiting.put(a)):
            run=self.engine.call('start',dict(plan=spec))
            first=waiting.get(timeout=4)
            self.assertEqual(first[1]['id'],'a')
            self.call('hold',run,node='a',confirm=True)
            self.engine.finish(*first,dict(value='A'))
            second=waiting.get(timeout=4)
            self.assertEqual(second[1]['id'],'b')
            self.engine.finish(*second,dict(value='B'))
            self.assertEqual(self.call('status',run)['phase'],'held')

    def test_budget_preview_and_admission_match_decimal_prices(self):
        from lifecycle import can_afford, totals
        from routing import outlook
        a,b=[dict(id=i,provider='agent',credits=c) for i,c in [('a',.1),('b',.2)]]
        state=dict(plan=dict(nodes=[a,b],budget=.3),active={},done={},usage=[],attempts=[])
        options={i['id']:dict(selected=i) for i in (a,b)}
        self.assertFalse(outlook(state,{},options)['overBudget'])
        state['active']['a']=dict(id='attempt',reserve=.1)
        self.assertTrue(can_afford(state,b))
        self.assertFalse(can_afford(state,dict(b,credits=.20000000000000004)))
        state['active'].clear()
        state['usage']=[dict(role='manager',key='m',credits=.1),dict(role='route',key='r',credits=.2)]
        self.assertEqual(totals(state)['reported']['credits'],.3)
        self.assertFalse(can_afford(state,b))

    def test_named_suite_runs_module_and_class_fixtures(self):
        import hashlib
        from gates import trusted_test
        suite=self.project/'joint.py'
        suite.write_text("""import unittest
def setUpModule():
    if INPUT.get('bad_module'): raise AssertionError()
    global initialized
    initialized=True
def tearDownModule():
    if INPUT.get('bad_cleanup'): raise AssertionError()
class Named(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if INPUT.get('bad_class'): raise AssertionError()
    @classmethod
    def tearDownClass(cls):
        if INPUT.get('bad_teardown'): raise AssertionError()
    def test_one(self): self.assertTrue(INPUT['valid'])
    def test_two(self): self.fail()
""")
        t=dict(id='g',suite='joint',case='Named.test_one',sha256=hashlib.sha256(suite.read_bytes()).hexdigest())
        with patch.dict(os.environ,TF_TEST_ROOT=str(self.project)):
            self.assertIsNone(trusted_test(t,dict(valid=True))[0])
            for key in ('bad_module','bad_cleanup','bad_class','bad_teardown'):
                self.assertEqual(trusted_test(t,{'valid':True,key:True})[0],'unexecutable',key)
            self.assertEqual(trusted_test(t,dict(valid=False))[0],'failed')

    def test_second_interruption_still_recovers_every_written_file(self):
        import core
        partial=self.interrupted()
        def crash_after_replace(path, text):
            core_write(path,text)
            if path.name=='b.txt':
                raise SystemExit('power failure')
        core_write=core.write
        with patch('core.write',side_effect=crash_after_replace):
            with self.assertRaises(SystemExit):
                self.call('recover',partial,confirm=True)
        self.assertEqual((self.project/'b.txt').read_text(),'B')
        self.engine=Engine(self.project,self.engine.store,'dsh/test',host='dsh')
        result=self.call('rollback',partial,confirm=True)
        self.assertEqual(result['phase'],'rolled_back')
        for name in ('a.txt','b.txt','output.md'):
            self.assertFalse((self.project/name).exists(),name)

    def test_repeated_hold_does_not_consume_manual_retries(self):
        spec=plan()
        del spec['nodes'][0]['action']
        run=self.engine.call('start',dict(plan=spec))
        for _ in range(5):
            self.call('hold',run,node='a',confirm=True)
            self.call('release',run,node='a',confirm=True)
            active=self.call('status',run)
            self.assertEqual(active['phase'],'running')
            self.assertIn('a',active['awaiting'])
        self.call('stop',run,confirm=True)

    def test_reconnected_manager_can_release_an_independent_worker(self):
        import queue
        spec=plan()
        del spec['nodes'][0]['action']
        spec['nodes'].append(dict(id='b',who='worker',action='B',seconds=20))
        spec['tests'][0]['checks'].append(dict(expr=dict(op='read',key='b'),expected='B'))
        peer=Engine(self.project,self.engine.store,'dsh/test',host='dsh')
        waiting=queue.Queue()
        with patch.object(self.engine,'launch',side_effect=lambda *a:waiting.put(a)):
            run=self.engine.call('start',dict(plan=spec))
            first=waiting.get(timeout=4)
            self.call('hold',run,node='b',confirm=True)
            # The releasing peer below is the next scheduler, without racing
            # the original host's delayed wakeup against fixture teardown.
            with patch.object(self.engine,'watch_release'):
                self.engine.finish(*first,dict(value='B'))
        self.engine=peer
        with patch.object(peer,'launch',side_effect=lambda *a:waiting.put(a)):
            self.call('release',run,node='b',confirm=True)
            next_job=waiting.get(timeout=4)
            self.assertEqual(next_job[1]['id'],'b')
            peer.finish(*next_job,dict(value='B'))
        self.assertIn('a',self.call('status',run)['awaiting'])
        self.call('stop',run,confirm=True)

    def test_takeover_keeps_single_file_text_for_self_assertions(self):
        spec=plan('a.txt','good')
        spec['nodes'][0].update(action=dict(op='literal',value='bad'),
            required=['self_test'],tests=[dict(id='self_test',checks=[
                dict(expr=dict(op='read',key='self'),expected='good')])])
        run=self.engine.call('start',dict(plan=spec))
        until=time.monotonic()+5
        while run['phase']=='running' and time.monotonic()<until:
            time.sleep(.02)
            run=self.call('status',run)
        self.assertEqual(run['phase'],'repair')
        rev=self.call('recover',run,action='takeover',ticket=run['attempts'][0]['id'],
                      node='a',reason='fix output',edits={'a.txt':'good'})
        self.assertEqual(rev['phase'],'approval')
        self.deliver(self.call('approve',rev))

    def test_reject_revokes_outstanding_leases(self):
        from lifecycle import route
        a=dict(id='a',manual=True)
        b=dict(id='b',manual=False,hostPid=1)
        s=dict(phase='repair',active=dict(a=a,b=b),attempts=[a.copy(),b.copy()])
        self.assertTrue(route(s,'reject',{},None))
        self.assertFalse(s['active'])
        self.assertEqual(list(s['draining']),['b'])
        self.assertEqual(s['phase'],'rejected')

    def test_upgrade_timeout_keeps_known_codex_price(self):
        from controls import recovery
        node=dict(id='w',provider='codex',model='worker',credits=.2)
        rec=dict(node='w',id='t',v=1,error='timeout',provider='codex',model='worker',notSent=True)
        s=dict(phase='repair',plan=dict(nodes=[node],budget=.3),v=1,attempts=[rec],active={},usage=[])
        with patch.object(self.engine,'propose') as propose:
            recovery(self.engine,s,dict(node='w',action='upgrade',ticket='t',reason='slow',timeoutSeconds=400))
        self.assertEqual(propose.call_args.args[1]['nodes'][0]['credits'],.2)

    def test_live_manager_role_takes_precedence_over_new_projection(self):
        from planner import available
        spec=dict(nodes=[dict(id=i,who='either',seconds=1) for i in ('a','b')])
        projection=dict(capacity=2,roles=dict(a='worker',b='manager'))
        self.assertFalse(available(spec,projection,set(),dict(a=dict(role='manager'))))
        self.assertEqual([x['id'] for x in available(spec,projection,set(),dict(a=4.0))],['b'])

    def test_budget_reservations_cannot_spend_the_same_surplus(self):
        from lifecycle import account, reserve_agent, totals, credits
        for n in (1,2,3,4):
            s=dict(active={k:dict(provider='agent',reserve=1) for k in range(n)},
                   plan=dict(budget=10),usage=[],attempts=[])
            limits=[reserve_agent(s,k) for k in range(n)]
            self.assertLessEqual(credits(limits),10)
            self.assertEqual(limits[0],reserve_agent(s,0))
            self.assertAlmostEqual(sum(limits),10)
            self.assertTrue(all(limit>=1 for limit in limits))
        s['attempts']=[dict(id='a',provider='agent')]
        row=dict(role='node',attempt='a',key='a',requests=1,final=False)
        account(s,row)
        self.assertEqual(totals(s)['missing'],['a'])
        account(s,dict(row,final=True,credits=.3))
        self.assertEqual(totals(s)['missing'],[])
        with self.assertRaisesRegex(Refusal,'usage_conflict'):
            account(s,row)

    def test_css_url_import_records_local_dependency(self):
        import survey
        for uri in ('theme.css','./theme.css','"theme.css"'):
            files={'main.css':'@import url('+uri+');','theme.css':'body {}'}
            self.assertEqual(survey.scan(files)['main.css']['uses'],['theme.css'])

    def test_reporting_usage_cannot_implicitly_resume_delivery(self):
        spec=plan('a.txt','replacement')
        (self.project/'a.txt').write_text('prior')
        spec['refs']={'old':{'path':'a.txt'}}
        spec['nodes'][0]['read']=['old']
        run=self.ready(self.engine.call('start',dict(plan=spec)))
        from core import write
        def crash_after_replace(path,text):
            write(path,text)
            raise SystemExit('power failure')
        with patch('core.write',side_effect=crash_after_replace):
            with self.assertRaises(SystemExit):
                self.call('merge',run,revision=run['revision'])
        observed=self.call('usage',run,row=dict(role='manager',key='test',input=1))
        self.assertEqual(observed['phase'],'applying')
        self.assertEqual(self.call('rollback',run,confirm=True)['phase'],'rolled_back')
        self.assertEqual((self.project/'a.txt').read_text(),'prior')
        self.assertFalse((self.project/'output.md').exists())

    def test_suite_and_expression_both_have_to_pass(self):
        import core
        spec=plan('a.txt','good')
        spec['tests'][0].update(suite='registered',case='Suite.test_content',sha256='a'*64)
        with patch('core.trusted_test',return_value=(None,dict(status='passed'))):
            failure,proof=core.assertions(spec,{'file:a.txt':'bad'})
        self.assertEqual(failure,'failed:result')
        self.assertFalse(proof[-1]['ok'])

    def test_preview_drops_manual_reservation_and_matches_visible_gate(self):
        spec=plan()
        spec['budget']=3
        del spec['nodes'][0]['action']
        spec['nodes'][0]['credits']=2
        run=self.engine.call('start',dict(plan=spec))
        preview=self.call('context',run,plan=spec)
        self.assertEqual(preview['outlook']['reserved'],0)
        self.assertFalse(preview['outlook']['overBudget'])
        self.call('stop',run,confirm=True)
        visible=dict(spec,visibleRequired=True)
        ctx=self.engine.call('context',dict(plan=visible))
        self.assertEqual(ctx['outlook']['block'],'visible_host_unavailable')
        self.assertEqual(self.engine.call('start',dict(plan=visible))['phase'],'blocked')

    def test_timeout_upgrade_keeps_actual_fallback_price(self):
        from controls import recovery
        for provider in ('agent','codex'):
            n=dict(id='n',provider=provider,model='A',credits=1,fallbacks=[dict(model='B',credits=5)])
            rec=dict(id='t',node='n',error='timeout',v=1,model='B',provider=provider,notSent=True)
            s=dict(phase='repair',plan=dict(nodes=[n],budget=20),v=1,attempts=[rec],active={},usage=[])
            with patch.object(self.engine,'propose') as propose:
                recovery(self.engine,s,dict(node='n',action='upgrade',reason='longer',ticket='t',timeoutSeconds=450))
            target=propose.call_args.args[1]['nodes'][0]
            self.assertEqual((target['model'],target['credits']),('B',5))

    def test_takeover_after_timeout_preserves_concat_type(self):
        from controls import recovery
        n=plan('a.txt')['nodes'][0]
        n['action']=dict(op='concat',args=['a','b'])
        rec=dict(id='t',node='a',error='timeout',v=1)
        s=dict(phase='repair',plan=dict(nodes=[n]),v=1,attempts=[rec],active={},usage=[])
        with patch.object(self.engine,'propose') as propose:
            recovery(self.engine,s,dict(node='a',action='takeover',reason='finish',ticket='t',edits={'a.txt':'ab'}))
        self.assertEqual(propose.call_args.args[1]['nodes'][0]['action']['value'],'ab')

    def test_takeover_after_nested_wait_timeout_preserves_text(self):
        from controls import recovery
        n=plan('a.txt')['nodes'][0]
        action='OK'
        for _ in range(4):
            action=dict(op='wait',args=[10,action])
        n['action']=action
        rec=dict(id='t',node='a',error='timeout',v=1)
        s=dict(phase='repair',plan=dict(nodes=[n]),v=1,attempts=[rec],active={},usage=[])
        with patch.object(self.engine,'propose') as propose:
            recovery(self.engine,s,dict(node='a',action='takeover',reason='finish',ticket='t',edits={'a.txt':'OK'}))
        self.assertEqual(propose.call_args.args[1]['nodes'][0]['action']['value'],'OK')

    def test_web_imports_ignore_remote_prefixes_not_local_suffixes(self):
        import survey
        files={'b.css':'body {}','main.css':'@import url(https://example.org/x.css); @import "b.css?v=12:30";',
               'index.html':'<link rel="alternate StyleSheet" href="b.css">'}
        actual=survey.scan(files)
        for k in ('main.css','index.html'):
            self.assertEqual(actual[k]['uses'],['b.css'])

    def test_implicit_report_drift_during_revision(self):
        for delivered in (False, True):
            with self.subTest(delivered=delivered):
                report = self.project/'output.md'
                report.write_text('prior')
                initial = self.engine.call('start', dict(plan=plan()))
                run = self.deliver(initial) if delivered else self.ready(initial)
                report.write_text('manual note')
                with self.assertRaisesRegex(Refusal, 'conflict'):
                    self.call('revise', run, plan=plan())
                updated = self.call('revise', run, plan=plan(), rebase=True)
                self.assertEqual(updated['phase'], 'approval')
                merged = self.deliver(self.call('approve', updated))
                self.call('rollback', merged, confirm=True)
                self.assertEqual(report.read_text(), 'manual note')

    def test_preview_excludes_changed_output_and_its_consumers(self):
        proposal = plan()
        proposal['nodes'].extend([
            dict(id='child', seconds=1, who='manager', needs=['a'], action=2),
            dict(id='independent', seconds=1, who='manager', action=3),
        ])
        for key, expected in [('child', 2), ('independent', 3)]:
            proposal['tests'][0]['checks'].append(dict(expr=dict(op='read', key=key),
                                                       expected=expected))
        start = self.engine.call('start', dict(plan=proposal))
        delivered = self.deliver(start)
        self.assertCountEqual(self.call('context', delivered, plan=proposal)['retained'],
                              ['a', 'child', 'independent'])
        (self.project/'run.sh').write_text('new content')
        ctx = self.call('context', delivered, plan=proposal)
        self.assertEqual(ctx['retained'], ['independent'])
        self.assertEqual(ctx['outputDrift'], ['run.sh'])
        revised = self.call('revise', delivered, plan=proposal, rebase=True)
        self.assertEqual(list(revised['done']), ctx['retained'])

    @unittest.skipUnless(os.name == 'posix', 'POSIX permission bits')
    def test_executable_and_private_report_modes(self):
        runner, report = self.project/'run.sh', self.project/'output.md'
        runner.write_text('previous')
        runner.chmod(0o750)
        report.write_text('private')
        report.chmod(0o600)
        delivered = self.deliver(self.engine.call('start', dict(plan=plan())))
        for action in ('merge', 'rollback'):
            if action == 'rollback':
                self.call('rollback', delivered, confirm=True)
                self.assertEqual(runner.read_text(), 'previous')
            self.assertEqual(runner.stat().st_mode & 0o777, 0o750)
            self.assertEqual(report.stat().st_mode & 0o777, 0o600)
