from pathlib import Path
import json
import tempfile
import time
import unittest
from unittest.mock import patch

import demo
from repo_tools import BASE, FIXED, PATH, Session, create
from runtime_core import dispatch, render, restore, save
from turn_guard import Interrupted


def call(name, **args):
    return dict(id='id-' + name, type='function',
                function=dict(name=name, arguments=json.dumps(args)))


class ToolPath(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        create(self.root)
        self.s = Session(self.root)

    def dispatch(self, *calls):
        return dispatch(self.s, list(calls), time.monotonic() + 3)

    def test_real_loop(self):
        with patch('socket.socket', side_effect=AssertionError('unexpected network use')):
            result = demo.run()
        self.assertEqual(result['stop'], 'finish')
        self.assertTrue(result['accepted'] and result['restored'])
        self.assertEqual(result['stale'], 3)
        self.assertIn('+    return 0 if subtotal >= 5000', result['patch'])
        events = result['events']
        self.assertEqual([e['tools'][0] for e in events],
                         ['search','read','test','edit','edit','edit','test','finish'])
        self.assertTrue(events[2]['results'][0].startswith('test exit=1'))
        self.assertEqual(events[5]['omitted'], 2)
        self.assertTrue(events[6]['results'][0].startswith('test exit=0'))

    def test_submit_and_accept_are_distinct(self):
        result = demo.run(limit=6)
        self.assertEqual(result['stop'], 'limit')
        self.assertTrue(result['accepted'])
        self.assertFalse(demo.accept(BASE, self.root / 'baseline'))

    def test_missing_git(self):
        with patch('demo.shutil.which', return_value=None):
            self.assertTrue(demo.run()['accepted'])

    def test_validation_before_dispatch(self):
        def interrupted(step, messages):
            yield next(demo.scripted_model(6, [dict(content='2 edits rejected')]))
        with self.assertRaises(Interrupted):
            demo.advance(self.s, dict(events=[]), interrupted, time.monotonic()+3)
        self.assertEqual(self.s.history, [])
        self.assertFalse(self.s.patch())

    def test_reject_write_batch(self):
        edit = call('edit', path=PATH, old='> 5000', new='>= 5000')
        results = self.dispatch(call('read', path=PATH, start=1, end=2), edit)
        self.assertTrue(all(r.startswith('Invalid action') for r in results))
        self.assertFalse(self.s.patch())
        self.assertIn('no source changes', self.dispatch(call('finish'))[0])

    def test_reject_paths_and_untrusted_code(self):
        for action in [call('read', path='../hidden.py', start=1, end=2),
                       call('read', path=PATH, start=True, end=2),
                       call('edit', path=PATH, old='> 5000', new='arbitrary'),
                       call('test', code='untrusted')]:
            self.assertTrue(self.dispatch(action)[0].startswith('Invalid action'))
        self.assertFalse(self.s.patch())

    def test_history_is_preserved(self):
        self.dispatch(call('read', path=PATH, start=1, end=2))
        self.dispatch(call('edit', path=PATH, old='> 5000', new='>= 5000'))
        self.assertIn('Stale', render(self.s, True)[0]['content'])
        self.assertIn('> 5000', self.s.history[0]['content'])
        self.assertEqual(self.s.source(PATH).read_text(), FIXED)

    def test_checkpoint_identity_and_integrity(self):
        path = self.root / 'state.json'
        save(self.s, dict(identity='expected'), path)
        with self.assertRaisesRegex(ValueError, 'changed'):
            restore(self.s, path, 'other')
        data = json.loads(path.read_text())
        data['checksum'] = 'tampered'
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'damaged'):
            restore(self.s, path, 'expected')

    def test_historical_gate(self):
        from engine import build
        data = build()
        pair = next(c for c in data['comparisons'] if c['batch']=='prospective' and c['right']=='diff')
        self.assertEqual(pair['outcome'], 'reject')
        self.assertEqual(pair['new_wrong'], ['sympy__sympy-22456'])
        self.assertEqual(pair['auto_delta'], -1)
        self.assertEqual([pair[s]['resolved'] for s in ('left_stats','right_stats')],[6,6])
        self.assertEqual([(r['calls'],r['accepted']) for r in data['examples']['recovery']],
                         [(7,False),(7,True)])
