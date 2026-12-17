import copy
import json
import unittest
from collections import Counter
from unittest.mock import patch

import build
import engine
import regression
from check_intent import inspect_only
from edit_recovery import recovery_view
from turn_guard import validate, Interrupted, recover


class Review(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d=engine.build()
        cls.rows=cls.d['rows']

    def test_inventory(self):
        m=self.d['totals']
        self.assertEqual((m['repos'],m['tasks'],m['traces'],m['requests'],m['unknown']),(4,60,216,1313,28))
        self.assertEqual((m['resolved'],m['autonomous'],m['strict'],m['wrong']),(113,47,42,10))
        self.assertEqual((m['logical_calls'],m['logical_missing'],m['tokens']),(2103,43,8112419))

    def test_non_additive_shared_calls(self):
        subset=[r for r in self.rows if r['batch']=='transfer']
        m=engine.metrics(subset)
        self.assertEqual((m['logical_calls'],m['requests']),(160,80))
        self.assertEqual(m['logical_tokens'],2*m['tokens'])

    def test_conflict(self):
        a=self.rows[0]
        b=copy.deepcopy(a)
        b['steps'][0]['usage']=[0,0]
        with self.assertRaisesRegex(ValueError,'shared request'):
            engine.metrics([a,b])

    def test_cost_includes_failure(self):
        a,b=[next(r for r in self.rows if r['passed']==v) for v in (True,False)]
        self.assertEqual(engine.metrics([a,b])['per_resolved'],a['tokens']+b['tokens'])
        self.assertIsNone(engine.metrics([b])['per_resolved'])
        self.assertIsNone(engine.metrics([])['median_seconds'])

    def test_over_budget_is_still_solved(self):
        r=next(x for x in self.rows if x['task'].endswith('-10673') and x['arm']=='summary')
        self.assertTrue(r['auto'] and not r['strict'])
        self.assertEqual((r['output'],r['steps'][-1]['cap'],r['steps'][-1]['usage'][1]),(6115,430,545))

    def test_missing_does_not_cancel_autonomous(self):
        r=next(x for x in self.rows if x['task'].endswith('-6903') and x['arm']=='summary')
        self.assertTrue(r['auto'] and not r['strict'] and r['unknown'])

    def test_inconsistent_score(self):
        row=engine.load('traces.json')[0]
        with self.assertRaisesRegex(ValueError,'strict score'):
            engine.score(dict(row,strict=not row['strict']))

    def test_invalid_input(self):
        row=engine.load('traces.json')[0]
        row['steps'][0]['usage']=[-1,20]
        with self.assertRaisesRegex(ValueError,'usage'):
            engine.score(row)

    def test_unknown_tool_is_not_failure(self):
        self.assertEqual(engine.annotate([dict(step=1,ops=[dict(tool='edit',result='unknown')])]),[])
        self.assertTrue(all(not r['coverage']['tool_results'] for r in self.rows if r['external']))

    def test_unmatched_pool(self):
        rows=[x for x in self.rows if not (x['task'].endswith('-6903') and x['arm']=='summary')]
        with self.assertRaisesRegex(ValueError,'unpaired'):
            engine.compare(rows,'contract','empty','summary')

    def test_synthetic_release(self):
        gain=dict(resolved=1,new_wrong=False,autonomous=0)
        self.assertEqual(engine.gate([gain]*4),'hold')
        self.assertEqual(engine.gate([gain]*5),'pass')
        for risk in [dict(new_wrong=True),dict(resolved=-1),dict(autonomous=-1)]:
            self.assertEqual(engine.gate([gain]*5+[dict(gain,**risk)]),'reject')

    def test_historical_gate(self):
        self.assertEqual(Counter(c['outcome'] for c in self.d['comparisons']),dict(hold=10,reject=4,comparison=9))
        c=engine.compare(self.rows,'contract','empty','summary')
        self.assertEqual((c['gained'],c['new_wrong'],c['auto_delta']),(['sphinx-doc__sphinx-10673'],[],0))

    def test_version(self):
        with self.assertRaisesRegex(ValueError,'fixture version'):
            regression.check(dict(self.d,version='future'))

    def test_witnesses(self):
        results=regression.check(self.d)
        self.assertEqual(len(results),23)
        self.assertTrue(all(x['passed'] for x in results))

    def test_bad_witness_blocks_build(self):
        with patch.object(build,'check',return_value=[dict(passed=False)]):
            with self.assertRaisesRegex(ValueError,'regressions failed'):
                build.render()

    def test_html_matches_report(self):
        report,page=build.render()
        self.assertEqual(json.loads(report),json.loads(page.split('id="payload">')[1].split('</script>')[0]))
        self.assertNotIn('__PAYLOAD__',page)

    def test_dev_examples_separate(self):
        examples=self.d['examples']
        self.assertEqual([(r['calls'],r['accepted']) for r in examples['recovery']],[(7,False),(7,True)])
        self.assertEqual(sum(not r['passed'] for r in examples['counterfactual']),1)
        self.assertNotIn('drill',self.d['batches'])


class Runtime(unittest.TestCase):
    def test_inspection(self):
        source='import subprocess\nsubprocess.run(["grep","pattern","file"])'
        self.assertTrue(inspect_only(source))
        self.assertFalse(inspect_only(source+'\nassert result == 1'))
        self.assertFalse(inspect_only('print("ok")'))

    def test_non_destructive_recovery(self):
        messages=[]
        for i in range(2):
            call=dict(id=str(i),function=dict(name='edit',arguments=json.dumps(dict(old='x',new='x\n'))))
            messages.extend([dict(role='assistant',tool_calls=[call]),
                             dict(role='tool',tool_call_id=str(i),content='Invalid action: Only trailing line breaks changed.')])
        before=copy.deepcopy(messages)
        self.assertEqual(recovery_view(messages[:2])[1],0)
        view,n=recovery_view(messages)
        self.assertEqual((n,len(view),messages),(2,1,before))
        messages[-1]['content']='Edited file'
        self.assertEqual(recovery_view(messages)[1],0)

    def test_incomplete_turn(self):
        with self.assertRaises(Interrupted) as ctx:
            validate([b'data: [DONE]'],'sample',{'edit'},float('inf'))
        self.assertEqual(ctx.exception.reason,'incomplete')

    def test_retry_once(self):
        reasons=[]
        def fetch(history):
            if not history:
                raise Interrupted('incomplete')
            return len(history)
        self.assertEqual(recover(fetch,[],on_abort=lambda e:reasons.append(e.reason),can_retry=lambda:True),1)
        self.assertEqual(reasons,['incomplete'])


class SphinxExtension(unittest.TestCase):
    def test_nested_failures(self):
        from check_nested import nested_failure
        report='FAILED t.py::test_x - AssertionError\n1 failed, 4 passed'
        self.assertTrue(nested_failure('zero_exit',report))
        self.assertFalse(nested_failure('exception',report))
        self.assertFalse(nested_failure('zero_exit','1 failed'))
        self.assertFalse(nested_failure('zero_exit','FAILED t.py::test_x\n0 failed'))

    def test_stale_package(self):
        from location_precheck import normalize
        hint=dict(path='a/b.py',start=5,end=10)
        hints,rejected=normalize([hint]*5,{'a/b/__init__.py'})
        self.assertEqual(hints,[dict(path='a/b/__init__.py',start=1,end=-1)])
        self.assertEqual(len(rejected),4)
        self.assertEqual(hint['start'],5)

    def test_keep_valid(self):
        from location_precheck import normalize
        hint=dict(path='a/b.py',start=5,end=10)
        self.assertEqual(normalize([hint],{'a/b.py','a/b/__init__.py'}),([hint],[]))
        for name in ('/outside.py','../x.py','a/x.py'):
            self.assertEqual(normalize([dict(hint,path=name)],set())[0],[])

    def test_sphinx_cohort(self):
        d=engine.build()
        rows=[r for r in d['rows'] if r['batch']=='cross']
        m=engine.metrics(rows)
        self.assertEqual((m['tasks'],m['requests'],m['unknown'],m['tokens']),(6,185,0,1511119))
        self.assertEqual([sum(r['passed'] for r in rows if r['arm']==a) for a in ('evidence','plain','cosil')],[0,1,2])
        self.assertTrue(all(r['repo']=='sphinx' for r in rows))


class Preview(unittest.TestCase):
    def test_gate_and_version_invalidation(self):
        from ground_policy import preview
        hint=dict(path='pkg/file.py',start=1,end=2)
        src={'pkg/file.py':['value = 1','return value']}
        self.assertEqual(preview('title',[hint],src,{('pkg/file.py',2)}),('',[]))
        self.assertEqual(preview('title',[hint],src,[],edited=True),('',[]))
        note,spans=preview('title',[hint],src,[])
        self.assertIn('return value',note)
        self.assertEqual(spans,[('pkg/file.py',1,2)])

    def test_bounded_preview(self):
        from ground_policy import preview
        src={'m.py':['word '*15]*120+['keyword']+['end']*10}
        note,spans=preview('keyword',[dict(path='m.py',start=1,end=-1)]*5,src,[])
        self.assertIn('121 keyword',note)
        self.assertLess(len(note),4100)
        self.assertEqual(len(spans),1)
        self.assertEqual(preview('title',[dict(path='../outside.py',start=1,end=-1)],src,[]),('',[]))

    def test_heldout_not_duplicated(self):
        data=engine.build()['examples']['ground']
        self.assertEqual(len(data['fresh']['cases']),5)
        self.assertEqual(data['fresh']['split'],0)
        self.assertEqual(data['fresh']['decision'],'hold')
        self.assertEqual(data['fresh']['stats']['control']['attempts'],data['fresh']['physical']['requests'])
        self.assertEqual(data['dev']['split'],4)
        self.assertEqual(data['dev']['decision'],'development')

    def test_fail_closed_for_prefix_bill(self):
        import checkpoints
        rows=engine.load('ground.json')
        rows['fresh']['cases'][0]['prefix_bill']['tokens']+=1
        with self.assertRaisesRegex(ValueError,'branch ledger'):
            checkpoints.summarize(rows,engine.gate)
