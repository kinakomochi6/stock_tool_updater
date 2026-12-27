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
    def test_edinet_and_master_contract(self):
        import ast
        from pathlib import Path
        tree = ast.parse(Path(__file__).with_name('firebase_master_test.py').read_text())
        constants = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                constants[node.targets[0].id] = node.value
        def strings(name):
            return {ast.literal_eval(constants[x.id] if isinstance(x, ast.Name) else x)
                    for x in constants[name].elts}
        expected = strings('DISPLAY_ORDER') | strings('BS_VALIDATION_FIELDS') | strings('RE_SEC_VALUE_FIELDS')
        for x in constants['BS_VALUE_FIELDS'].right.elts:
            expected.add(ast.literal_eval(constants[x.id] if isinstance(x,ast.Name) else x))
        for name in ('PAYOUT_CACHE_FIELD','ORDINARY_CACHE_FIELD','RE_SEC_DOC_ID_FIELD','RE_SEC_VERSION_FIELD','BS_ACCEPTED_AT_FIELD','BS_ACCEPTED_DOCUMENT_FIELD'):
            expected.add(ast.literal_eval(constants[name]))
        expected.update({'データ最終更新日','B/S_検証日時','不動産_取得書類',
                         '有価証券_含み益_候補_億','有価証券_検証状態','有価証券_検証理由'})
        self.assertEqual(set(FIELDS['edinet']),expected)
        self.assertEqual(set(FIELDS['master']),{'★企業名','★市場区分','★業種'})
