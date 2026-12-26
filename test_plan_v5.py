import unittest,datetime as dt
from plan_v5 import prepare,rebuild_index
class Planning(unittest.TestCase):
    def test_same(self):
        d=dt.date(2026,1,1)
        row=dict(fileDate=d,seqNumber=1,docID='a')
        class Search:
            v5_days={d-dt.timedelta(days=i):[] for i in range(366)}
            def find_best_bs_row(self,c):return row
            def find_best_re_row(self,c):return row
        s=Search()
        s.v5_days[d]=[dict(seqNumber=1,docID='a')]
        def run(ledger):return prepare(s,['X'],ledger,dict(bs=1,note=1),dt.datetime.now(dt.timezone.utc))
        p,q,_=run({})
        self.assertEqual(p['X'].note,q['X']['tasks']['note']['signature'])
        ledger={'X':{k:dict(applied=getattr(p['X'],k),state='verified') for k in ('bs','note')}}
        self.assertFalse(run(ledger)[1])
        s.v5_days[d][0]['docInfoEditStatus']='2'
        self.assertFalse(run(ledger)[0]['X'].reuse)
    def test_gap(self):
        with self.assertRaises(ValueError):rebuild_index({}, {}, [],dt.date.today(),None)
    def test_failed_origin(self):
        d=dt.date(2026,1,1)
        old={d-dt.timedelta(days=i):[] for i in range(366)}
        old[d-dt.timedelta(days=6)]=[dict(docID='A',seqNumber=1)]
        raw=dict(metadata=dict(status=200,parameter=dict(date=str(d),type=2),resultset=dict(count=1)),
                 results=[dict(docID='B',parentDocID='A',seqNumber=1)])
        with self.assertRaises(RuntimeError):rebuild_index(old,{d:raw},[d],d,lambda _:(None,'failed'))
        self.assertEqual(old[d],[])
