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
    def test_provenance_both_paths(self):
        from edinet_delta import compatibility_rows
        from plan_v5 import evidence
        from pathlib import Path
        import ast
        from types import SimpleNamespace
        day=dt.date(2026,6,25)
        item=dict(docID='AB',seqNumber=7,submitDateTime='2026-06-25 15:30',
                  docTypeCode='130',parentDocID='AA',periodEnd='2026-03-31')
        searcher=SimpleNamespace(_period_end_for_document=lambda row:row['periodEnd'])
        snapshot=next(compatibility_rows({day:[item]},searcher))
        tree=ast.parse(Path(__file__).with_name('firebase_master_test.py').read_text())
        append=next(n for n in ast.walk(tree) if isinstance(n,ast.Call)
            and isinstance(n.func,ast.Attribute) and n.func.attr=='append'
            and getattr(n.func.value,'id','')=='all_docs')
        live=eval(compile(ast.Expression(append.args[0]),'row','eval'),
                  dict(item=item,target_date=day,doc_type='130',xbrl_flag='',self=searcher))
        self.assertEqual(evidence(live),evidence(snapshot))
        self.assertEqual(evidence(live)['submitDateTime'],'2026-06-25T15:30:00')
        self.assertEqual(evidence(live)['correction'],'correction')
        self.assertEqual(evidence(dict(live,docTypeCode='120'))['correction'],'original')
    def test_shadow_drift_is_fatal(self):
        import ast
        from pathlib import Path
        from types import SimpleNamespace
        import registry
        tree = ast.parse(Path(__file__).with_name('firebase_master_test.py').read_text())
        fn = next(n for n in tree.body if getattr(n,'name','')=='_record_company_registry')
        ns = dict(datetime=dt, registry_mod=registry, ANALYSIS_BS_VERSION='test')
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'test','exec'),ns)
        plan = SimpleNamespace(bs_id='planned', note_id='note')
        args = SimpleNamespace(v5_shadow=True, dry_run=True, v5_plans={'X':plan})
        def record():
            ns['_record_company_registry'](None,'run',1,args=args,code='X',searcher=None,
                bs_doc_id='changed',bs_quality={},conclusive=False,document_status=None,
                re_doc_id='note',combined_data={},write_done=False)
        with self.assertRaisesRegex(ValueError, 'selection drift'):
            record()
        args.v5_plans.clear()
        with self.assertRaisesRegex(ValueError, 'missing v5 plan'):
            record()
