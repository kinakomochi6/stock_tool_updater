import unittest,datetime as dt
from weekly_v5 import weekly,dates
class Weekly(unittest.TestCase):
    def test_cutoff(self):
        now=dt.datetime(2026,12,26,15,17,tzinfo=dt.timezone.utc)
        days={d:[] for d in dates(dt.date(2025,12,26),dt.date(2026,12,26))}
        def fetch(d):return dict(metadata=dict(parameter=dict(date=d,type=2),status=200,resultset=dict(count=0)),results=[]),''
        def run(y):
            return weekly(now,days,fetch,lambda d:{'x':1},{'x':0},lambda d:{'x':y},{},[],[],{},{},{},[])
        self.assertTrue(run(0)['ready'])
        self.assertFalse(run(1)['ready'])
        days.popitem()
        with self.assertRaises(ValueError):run(0)
    def test_registry_stop(self):
        import ast
        from pathlib import Path
        from types import SimpleNamespace
        tree=ast.parse(Path(__file__).with_name('firebase_master_test.py').read_text())
        fn=next(n for n in tree.body if getattr(n,'name','')=='_apply_delta_queue')
        ns={'datetime':dt}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'test','exec'),ns)
        class DB:
            def collection(self,k):raise TimeoutError()
        ns['registry_mod']=SimpleNamespace(REGISTRY_COLLECTION='private_registry')
        with self.assertRaisesRegex(RuntimeError,'registry read failed'):
            ns['_apply_delta_queue'](SimpleNamespace(dry_run=True),None,[],DB())
    def _delta_queue_namespace(self):
        import ast
        from pathlib import Path
        from types import SimpleNamespace as NS
        import delta_plan
        tree = ast.parse(Path(__file__).with_name('firebase_master_test.py').read_text())
        fn = next(n for n in tree.body if getattr(n,'name','')=='_apply_delta_queue')
        ns = dict(datetime=dt, delta_plan=delta_plan,
                  registry_mod=NS(REGISTRY_COLLECTION='private_registry'),
                  initialize_firebase=lambda: None)
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'test','exec'),ns)
        return ns

    def test_missing_and_empty_registry(self):
        from types import SimpleNamespace as NS
        ns = self._delta_queue_namespace()
        run = ns['_apply_delta_queue']
        args = NS(bs_only=True,dry_run=False,codes="X")
        searcher = NS(find_best_bs_doc=lambda _: (None,'',''))
        with self.assertRaisesRegex(RuntimeError,'unavailable'):
            run(args,searcher,['X'],None)
        db = NS(collection=lambda _:NS(stream=lambda:iter([])))
        with self.assertRaisesRegex(RuntimeError,'empty registry'):
            run(args,searcher,['X'],db)
        args.dry_run=True
        args.codes=''
        with self.assertRaisesRegex(RuntimeError,'empty registry'):
            run(args,searcher,['X'],db)
        # The only empty-ledger exemption is a selected dry run.
        import json
        ns.update(json=json, ANALYSIS_BS_VERSION='test', RE_SEC_CACHE_VERSION='test',
                  initialize_firebase=lambda: db)
        args.codes='1234'
        self.assertEqual(run(args,searcher,['1234'],None),['1234'])

    def test_incremental_selected_dry_run_allows_empty_registry(self):
        import json
        from types import SimpleNamespace as NS
        from unittest.mock import Mock

        db = Mock()
        db.collection.return_value.stream.return_value = iter([])
        ns = self._delta_queue_namespace()
        ns.update(json=json, ANALYSIS_BS_VERSION='test', RE_SEC_CACHE_VERSION='test',
                  initialize_firebase=lambda: db)
        args = NS(incremental=True, dry_run=True, codes='1234,5678', bs_only=False)
        searcher = NS(find_best_bs_doc=lambda _: (None, '', ''),
                      find_best_re_doc=lambda _: None)
        queued = ns['_apply_delta_queue'](args, searcher, args.codes.split(','), None)
        db.collection.return_value.stream.assert_called_once_with()
        self.assertEqual(queued, ['1234', '5678'])

    def test_partial_registry_stream_stops_before_writes(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock

        def stream():
            yield NS(id="1234", to_dict=lambda: {})
            raise TimeoutError("interrupted")

        db = Mock()
        db.collection.return_value.stream.return_value = stream()
        run = self._delta_queue_namespace()['_apply_delta_queue']
        with self.assertRaisesRegex(RuntimeError, "registry read failed; incremental stopped"):
            run(NS(bs_only=True, dry_run=False, codes=""),
                NS(find_best_bs_doc=lambda _: (None, '', '')), ['1234', '5678'], db)
        db.batch.assert_not_called()
