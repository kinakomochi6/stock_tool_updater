import unittest,datetime as dt
from history_v5 import partition,work,ALL,FIELDS
class History(unittest.TestCase):
    def test_owner(self):
        self.assertEqual(len(ALL),sum(map(len,FIELDS.values())))
        self.assertEqual(partition({'株価':10,'4年赤字率_pct':0})['price'],{'株価':10})
        with self.assertRaises(ValueError):partition({'new':0})
    def test_worker(self):
        now=dt.datetime.now(dt.timezone.utc)
        calls=[]
        def fetch(c,evidence):
            evidence.update(ok=c=='A',period='P',source='test')
            return dict.fromkeys(FIELDS['history'],0)
        work({'B':('P',{}),'A':('P',{'period':'O','appliedAt':now})},now,fetch,lambda *x:calls.append(x))
        self.assertEqual(calls[0][0],'A')
        self.assertIn('appliedAt',calls[0][2])
        self.assertNotIn('appliedAt',calls[1][2])
    def test_current_contract(self):
        import ast
        from pathlib import Path
        tree=ast.parse(Path(__file__).with_name('firebase_master_test.py').read_text())
        for n in tree.body:
            if isinstance(n,ast.Assign):
                name=getattr(n.targets[0],'id','')
                if name=='CURRENT_FINANCIAL_DATA_FIELDS':self.assertEqual(set(FIELDS['price']),ast.literal_eval(n.value))
                if name=='DISPLAY_ORDER':self.assertFalse(set(ast.literal_eval(n.value))-set(FIELDS['edinet']))
            if getattr(n,'name','')=='empty_financial_data':
                self.assertEqual({x.value for x in n.body[0].value.keys},set(FIELDS['price']+FIELDS['history']))
    def test_probe_only(self):
        from history_v5 import OwnershipProbe
        probe = OwnershipProbe()
        data = {"new": 0, "株価": 1}
        probe.observe(data, {"ok": False, "reasons": ["per"]})
        report = probe.observe(data, {"ok": True})
        self.assertEqual(report["unknown"], {"new": 2})
        self.assertEqual(report["rate"], .5)
        self.assertEqual(report["reasons"], {"per": 1})
        self.assertEqual(data, {"new": 0, "株価": 1})
