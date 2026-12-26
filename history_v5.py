from pathlib import Path
import json,math
from datetime import timedelta
from vl4 import owned_patch,history_due
from edinet_delta import fingerprint
FIELDS=json.loads(Path(__file__).with_name('owners_v5.json').read_text())
ALL={k for fields in FIELDS.values() for k in fields}
if len(ALL)!=sum(map(len,FIELDS.values())):raise ValueError('owner conflict')

def partition(data):
    if data.keys()-ALL:raise ValueError(sorted(data.keys()-ALL))
    return {owner:owned_patch(data,fields) for owner,fields in FIELDS.items()}

def work(rows,now,fetch,commit,limit=700):
    # commit(code, values, state) must atomically validate generation and persist both.
    pending=[]
    for c,(period,h) in rows.items():
        if not history_due(c,h,now,period,'h1'):continue
        sig=fingerprint([c,period,'h1'])
        same=h.get('attempted')==sig
        if same and h.get('retry_at') and h['retry_at']>now:continue
        at=h.get('appliedAt')
        rank=0 if at and period and period!=h.get('period') else 1 if not at else 2
        pending.append((rank,at or now,c,sig,h.get('attempts',0) if same else 0))
    if not 0<=limit<=700: raise ValueError('limit')
    for _,_,c,sig,attempt in sorted(pending)[:limit]:
        meta={}
        try:
            values=partition(fetch(c,evidence=meta))['history']
            if (not meta.get('ok') or not meta.get('period') or
                (rows[c][0] and rows[c][0]!=meta['period']) or
                len(values)!=len(FIELDS['history']) or not all(math.isfinite(x) for x in values.values())):
                raise ValueError('incomplete')
        except Exception as err:
            delay=(0,1,3,7)[min(attempt,3)]
            commit(c,{},dict(attempted=sig,attempts=attempt+1,lastError=type(err).__name__,
                             retry_at=now+timedelta(days=delay) if delay else None))
        else:
            commit(c,values,dict(attempted=sig,applied=sig,period=meta['period'],version='h1',
                                 source=meta['source'],appliedAt=now,attempts=0,retry_at=None,lastError=None))


class OwnershipProbe:
    """Log only cumulative counts from explicitly selected dry runs."""
    def __init__(self):
        from collections import Counter
        self.reasons = Counter()
        self.unknown = Counter()
        self.rows = self.checked = self.passed = 0

    def observe(self, data, meta):
        self.rows += 1
        self.unknown.update(set(data) - ALL)
        # Unknown keys must not abort the diagnostic or mutate the original.
        patches = partition({k: v for k, v in data.items() if k in ALL})
        if meta is not None:
            self.checked += 1
            if meta.get("ok"):
                self.passed += 1
            else:
                self.reasons.update(meta.get("reasons") or ["no_history"])
        report = dict(rows=self.rows, unknown=dict(self.unknown),
                      counts={k: len(v) for k, v in patches.items()},
                      checked=self.checked, passed=self.passed,
                      rate=self.passed/self.checked if self.checked else None,
                      reasons=dict(self.reasons))
        print("[V5-OWNERS]", json.dumps(report, ensure_ascii=False))
        return report
