"""Read-only checks for the frozen run, plus alternate histories without MLX."""
import json
import unittest
from unittest.mock import patch

import selfstudy as study


def sequence():
    history = []
    for _ in range(len(study.TESTS) + 1):
        doc = study.next_study(history)
        if doc is None:
            return history
        history.append(json.loads(json.dumps(doc, allow_nan=False)))
    raise AssertionError('self-study did not stop')


class FrozenTests(unittest.TestCase):
    def test_replay_independent_exports(self):
        rows = study._read()
        for name, values in [
            ('raw', [r.plain for r in rows]),
            ('suggested', [r.order[0] for r in rows]),
            ('predictions', [r.final for r in rows]),
        ]:
            file = study.BASE / 'first' / (name + '.json')
            self.assertEqual(values, json.loads(file.read_text(encoding='utf-8')))

    def test_contract_resume_and_stop(self):
        history = sequence()
        self.assertTrue(3 <= len(history) <= 5)
        self.assertEqual(len(set(s['key'] for s in history)), len(history))
        for i, s in enumerate(history):
            self.assertIs(type(s['meaningful']), bool)
            self.assertIsInstance(s['data'], dict)
            for field in ('key', 'title', 'design', 'result', 'limit', 'next'):
                self.assertTrue(s[field].strip())
            self.assertIn('已知题', s['limit'])
            if i:
                self.assertEqual(history[i-1]['next'], s['title'])
            old = json.dumps(history)
            self.assertEqual(study.next_study(history[:i]), s)
            self.assertEqual(json.dumps(history), old)
        self.assertIsNone(study.next_study(history))

    def test_accounting(self):
        steps = {s['key']: s['data'] for s in sequence()}
        first = steps['stages']
        rows = study._read()
        failures = sorted(first['wrong'] + first['gate'] + first['rejected'] + first['extra'])
        self.assertEqual(failures, [r.event for r in rows if r.gold != r.final])
        review = steps['review']
        added = sorted(review['wrong'] + review['extra'] + review['recovered'])
        self.assertEqual(added, [r.event for r in rows if r.admit and r.final < 0])
        self.assertEqual(review['recovered'], first['rejected'])
        self.assertEqual(steps['second']['saved'], [r.event for r in rows if r.gold == r.order[1]])

    def test_same_budget_per_item_and_label_independence(self):
        rows = study._read()
        d = study._dissent(rows)[-1]
        flipped = study._dissent([r._replace(gold=-1) for r in rows])[-1]
        self.assertEqual(d['pairs'], flipped['pairs'])
        self.assertEqual(d['budget'], sum(len(p['ranked']) for p in d['pairs']))
        self.assertEqual(len(d['pairs']), len(rows))
        for r, pair in zip(rows, d['pairs']):
            self.assertEqual(pair['event'], r.event)
            self.assertEqual(len(pair['different']), len(pair['ranked']))
            self.assertEqual(pair['ranked'], r.order[:len(pair['different'])])
        self.assertEqual(d['different_hits'] - d['ranked_hits'], len(d['won']) - len(d['lost']))
        self.assertTrue(set(d['won']).isdisjoint(d['lost']))


class AlternateTests(unittest.TestCase):
    def run_for(self, rows):
        with patch.object(study, '_read', return_value=rows):
            return sequence()

    def test_no_errors_no_follow_up(self):
        history = self.run_for([study.Row(0, 0, [0,1], 0, [0,0,0], True, 0)])
        self.assertEqual([s['key'] for s in history], ['stages'])
        self.assertFalse(history[0]['meaningful'])

    def test_review_first_and_stop_when_ablation_resolves_ranking(self):
        history = self.run_for([
            study.Row(0, 0, [0,1], 0, [0,0,0], True, -1),
            study.Row(1, 0, [0,1], 0, [0,0,0], True, -1),
            study.Row(2, 1, [0,1], 1, [1,1,0], True, -1),
        ])
        self.assertEqual([s['key'] for s in history], ['stages', 'review', 'ablate'])
        self.assertEqual(history[-1]['data']['recovered'], [2])
        self.assertFalse(history[-1]['meaningful'])

    def test_second_place_sufficient_no_more_expansion(self):
        history = self.run_for([study.Row(0, 1, [0,1], 0, [0,0,0], False, -1)])
        self.assertEqual([s['key'] for s in history], ['stages', 'ablate', 'second'])
        self.assertEqual(history[-1]['data']['saved'], [0])


if __name__ == '__main__':
    unittest.main()
