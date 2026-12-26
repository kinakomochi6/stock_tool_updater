import unittest as u
from datetime import date, datetime, timezone
from vl4 import *
from delta_plan import compute_delta_queue
from registry import bs_signature
d=date(2026,12,20)
e=d+timedelta(days=1)
a=dict(docID='A',seqNumber=1)
b=dict(docID='B',parentDocID='A',seqNumber=2)
now=datetime.now(timezone.utc)
def raw(day,*rows):
    return dict(metadata=dict(status=200,parameter=dict(date=str(day),type=2),
                resultset=dict(count=len(rows))),results=list(rows))
class Test(u.TestCase):
    def test_history(self):
        h=dict(version=1,period='a',appliedAt=now)
        self.assertFalse(history_due('X',h,now,'a',1))
        self.assertTrue(history_due('X',h,now,'b',1))
        self.assertTrue(history_due('X',h,now+timedelta(days=7),'a',1))
    def test_zero(self):
        self.assertEqual(owned_patch(dict(x=0,y=None,z=1),{'x','y'}),{'x':0})
    def test_missed(self):
        x=audit(['x'],dict(x=None),dict(x=0),dict(x=None),[],[])
        self.assertEqual(x['missed'],['x'])
        self.assertEqual(x['mismatch'],['x'])
    def test_duplicate(self):
        x=dict(x=1)
        self.assertEqual(audit(x,x,x,x,x,['x','x'])['duplicate'],['x'])
    def test_gap(self):
        with self.assertRaises(ValueError): audit(['x'],{},{},{},[],[])
    def test_fail(self):
        self.assertFalse(transition(dict(applied='old'),dict(state='error',attempted='n',applied='n'),'n',False))
    def test_clock(self):
        self.assertFalse(list(changes({d:[a]},{d:[dict(a,processDateTime='x')]})))
    def test_delete(self):
        calls=[]
        _,_,ids=rebuild({d:[a],e:[b]},{e:raw(e)},[e],d,e,lambda day:calls.append(day) or raw(day,a))
        self.assertEqual((calls,ids),([d],['A','B']))
    def test_need(self):
        calls=[]
        rebuild({d:[a],e:[b]},{e:raw(e,b)},[e],d,e,lambda day:calls.append(day) or raw(day,a))
        self.assertEqual(calls,[d])
    def test_budget(self):
        with self.assertRaises(ValueError): rebuild({d:[a]},{e:raw(e,b)},[e],d,e,None,0)
    def test_event(self):
        events=event_index({d:[a],e:[b]})('A')
        self.assertEqual(len(events),2)
        sel={'doc':'A','period_end':''}
        q,_=compute_delta_queue(['X'],{'X':{'bs':sel}},{},{'bs':'1','note':'1'},now,
                                events_by_code={'X':{'bs':events,'note':[]}})
        self.assertEqual(q['X']['tasks']['bs']['signature'],bs_signature('X',sel,'1',events))
    def test_zip(self):
        buf=BytesIO()
        with ZipFile(buf,'w') as z:z.writestr('demo','ok')
        calls=[]
        cache=IssuerZip(lambda k:calls.append(k) or buf)
        x=cache.get('a')
        BytesIO(x).write(b'bad')
        self.assertEqual(cache.get('a'),buf.getvalue())
        cache.get('b')
        self.assertEqual(calls,['a','b'])
