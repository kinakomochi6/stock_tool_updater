"""edinet_delta（差分化プリミティブ）のテスト。Astra付属テストを移植。"""
from edinet_delta import *
import unittest
D = dt.date(2026, 12, 26)
NOW = dt.datetime(2026, 12, 25, 15, 17, tzinfo=dt.timezone.utc)


def day(d, *rows):
    return dict(metadata=dict(status='200', parameter=dict(date=str(d), type='2'),
                              resultset=dict(count=len(rows))), results=list(rows))


def row(key='A', **extra):
    return dict(seqNumber=1, docID=key, **extra)


def plan(ledger, events=None):
    return job('X', {'bs': 'A', 'note': 'B'}, ledger, {'bs': 1, 'note': 1},
               events or {'bs': [], 'note': []}, NOW)


class Tests(unittest.TestCase):
    def test_day(self):
        self.assertEqual(schedule(NOW, D - DAY, day(D)), dates(D - 3 * DAY, D - DAY))
        self.assertEqual(len(schedule(NOW, None, day(D))), 366)

    def test_gap(self):
        self.assertEqual(advance(D, D + 3 * DAY, {D + DAY, D + 3 * DAY}), D + DAY)

    def test_bad(self):
        bad = day(D)
        bad['metadata']['resultset']['count'] = 1
        for v in [bad, day(D - DAY), day(D, row(), row())]:
            with self.assertRaises(ValueError):
                checked(D, v)

    def test_replay(self):
        with self.assertRaises(NeedDays):
            refresh({D - DAY: [row()]},
                    {D: day(D, row('W', parentDocID='A', withdrawalStatus='1'))},
                    [D], D - DAY, D)

    def test_same_id(self):
        with self.assertRaises(NeedDays):
            refresh({D - DAY: [row()]}, {D: day(D, row(opeDateTime='event'))},
                    [D], D - DAY, D)

    def test_replace(self):
        old = {D: [row()]}
        new, _ = refresh(old, {D: day(D)}, [D], D, D)
        self.assertEqual(new[D], [])
        self.assertTrue(old[D])

    def test_queue(self):
        ledger = {p: dict(state='verified', applied=t['signature'])
                  for p, t in plan({})['tasks'].items()}
        self.assertFalse(plan(ledger)['tasks'])
        self.assertEqual(list(plan(ledger, {'bs': ['edit'], 'note': []})['tasks']), ['bs'])
        ledger['note']['state'] = 'partial'
        self.assertTrue(plan(ledger)['regate'])

    def test_retry(self):
        t = plan({})['tasks']['bs']
        self.assertEqual(
            plan({'bs': dict(attempted=t['signature'], retry_at=NOW + DAY)})['tasks']['bs']['action'],
            'defer')

    def test_miss(self):
        self.assertEqual(shadow({'a': 2}, {'a': 1}, [], {'a': 1})['missed'], ['a'])

    def test_partial(self):
        with self.assertRaises(ValueError):
            shadow({'a': 2}, {}, [], {})


if __name__ == '__main__':
    unittest.main()
