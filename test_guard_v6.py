import unittest
from dataclasses import replace
from guard_v6 import *
d=Doc('doc','2026-03-31','consolidated',source='periodEnd',issuer='issuer')
c=Candidate('t1',d.end,d.scope,10**6,313505,82571,230933,'dated_group','afs_positive',True,d.issuer,d.doc_id)
bs=(d.issuer,d.end,d.scope,True,400000000000,500000000000)
def run(*cs,doc=d,b=bs):return decide(doc,cs,bs=b,complete=True)
class Test(unittest.TestCase):
    def test_prior_larger(self):
        self.assertEqual(run(replace(c,end='2025-03-31',book=500000,gross=417429),c)['grossYen'],230933000000)
    def test_scope(self):
        self.assertEqual(run(replace(c,scope='standalone'))['status'],'not_found')
    def test_dates(self):
        self.assertEqual(header_end('当連結会計年度（２０２５年３月３１日）'),'2025-03-31')
        self.assertEqual(header_end('自2025年4月1日至2025年12月31日'),'2025-12-31')
        self.assertIsNone(header_end('2025-03-31 2026-03-31'))
        self.assertIsNone(header_end('2026-02-29'))
    def test_units(self):
        self.assertIsNone(units('円換算'))
        self.assertIsNone(units('（千円）','単位：百万円'))
        self.assertEqual(units('単位：千円'),1000)
    def test_duplicate(self):
        self.assertEqual(run(c,c)['status'],'verified')
        self.assertEqual(run(c,replace(c,gross=230934))['status'],'review')
    def test_unknown(self):
        for kw in [dict(multiplier=None),dict(gross=None),dict(end=None),dict(scope='unknown'),dict(checked=False),dict(gross=-1),dict(issuer='other')]:
            self.assertEqual(run(c,replace(c,**kw))['status'],'review')
    def test_bs(self):
        self.assertEqual(run(c,b=None)['status'],'candidate')
        self.assertEqual(run(c,b=bs[:4]+(250000000000,bs[-1]))['reason'],'bs_limit')
    def test_zero(self):
        self.assertIsNone(run()['grossYen'])
        self.assertEqual(run(replace(c,book=0,cost=0,gross=0))['grossYen'],0)
    def test_ifrs(self):self.assertEqual(run(c,doc=replace(d,standard='IFRS'))['status'],'not_applicable')
    def test_failed_scan(self):self.assertEqual(decide(d,[c],bs=bs)['status'],'error')
    def test_period_source(self):self.assertEqual(run(c,doc=replace(d,source='description'))['status'],'review')
    def test_roll(self):
        self.assertEqual(roll(1000,-200,800,1000,1),'pass')
        self.assertEqual(roll(1000,-200,800,900,1),'review')
        self.assertEqual(roll(1000,-200,800,None,1),'partial')
    def test_inverse(self):
        self.assertEqual(sensitivity(200,100,0)['market_over_nav'],Decimal('.5'))
        self.assertIsNone(sensitivity(-50,100,100)['market_over_nav'])
