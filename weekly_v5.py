from datetime import timedelta
from zoneinfo import ZoneInfo
from edinet_delta import dates,checked,fingerprint
from vl4 import changes,audit,transition

def weekly(now,incremental,fetch,select,before,full,staged,queued,receipts,old,new,signatures,unresolved):
    if now.tzinfo is None:raise ValueError('naive')
    last=now.astimezone(ZoneInfo('Asia/Tokyo')).date()-timedelta(days=1)
    days=dates(last-timedelta(days=365),last)
    if set(incremental)!=set(days):raise ValueError('coverage')
    fresh={}
    for d in days:
        raw,error=fetch(d.isoformat())
        if error or raw is None:raise RuntimeError('index')
        fresh[d]=checked(d,raw)
    a,b=select(fresh),select(incremental)
    if not a or set(a)!=set(before) or set(a)!=set(b):raise ValueError('selection coverage')
    reference=full(fresh)
    proposed={**before,**staged} # complete normalized part snapshots, never partial merge
    receipts=list(receipts)
    queued=list(queued)
    if len(set(queued))!=len(queued):
        raise ValueError("duplicate queue key")
    report=audit(a,before,reference,proposed,queued,receipts)
    report.update(days_changed=len({k[0] for k,_,_ in changes(incremental,fresh)}),
                  selection=sum(fingerprint(a[k])!=fingerprint(b[k]) for k in a),
                  stage_gap=len(set(queued)^set(staged)),unresolved=len(unresolved),
                  ledger_gap=len(set(queued)^set(new)) + len(set(queued)^set(signatures)),
                  invalid=sum(not signatures[k] or not transition(old.get(k,{}),new[k],signatures[k],k in receipts)
                              or new[k]['state'] not in ('verified','confirmed_absent')
                              for k in set(new)&set(signatures)))
    report['ready']=not any(v for k,v in report.items() if k!='extra')
    report['through']=str(last)
    return report
