from datetime import date,datetime,timedelta
from dataclasses import dataclass
import vl4,registry,delta_plan
from edinet_delta import dates

def rebuild_index(old,batches,required,last,fetch,limit=40):
    def get(d):
        raw,error=fetch(d.isoformat())
        if error or raw is None: raise RuntimeError('origin fetch failed')
        return raw
    index,unknown,affected=vl4.rebuild(old,batches,required,last-timedelta(days=365),last,get,limit)
    if unknown: raise ValueError('unresolved references: '+str(len(unknown)))
    return index,affected

def evidence(row):
    if row is None:return None
    def iso(x):
        return date.fromisoformat(str(x)[:10]).isoformat() if x else ''
    t=row.get('submitDateTime')
    if not row.get('docID') or not row.get('fileDate'):raise ValueError('provenance')
    kind = str(row.get("docTypeCode") or "")
    correction = ("correction" if kind in {"040","130","150","170"} else
                  "original" if kind in {"030","120","140","160"} else "unknown")
    return dict(v=2,correction=correction,doc=row['docID'],fileDate=iso(row['fileDate']),seqNumber=int(row['seqNumber']),
                period_end=iso(row.get('periodEnd')),parentDocID=row.get('parentDocID') or '',
                docTypeCode=str(row.get('docTypeCode') or ''),
                submitDateTime=datetime.fromisoformat(str(t)).isoformat() if t else '')

@dataclass(frozen=True)
class Plan:
    bs:str
    note:str
    bs_id:object
    note_id:object
    reuse:bool

def prepare(searcher,codes,ledger,versions,now):
    days=searcher.v5_days
    if len(days)!=366 or set(days)!=set(dates(min(days),max(days))):raise ValueError('snapshot gap')
    index=vl4.event_index(days)
    selected,events,plans={},{},{}
    for c in codes:
        b=evidence(searcher.find_best_bs_row(c))
        n=evidence(searcher.find_best_re_row(c))
        selected[c]={'bs':b,'note':n}
        bid,nid=(b or {}).get('doc'),(n or {}).get('doc')
        events[c]={'bs':index(bid),'note':index(nid)}
        bs=registry.bs_signature(c,b,versions['bs'],events[c]['bs'])
        note=registry.note_signature(c,n,versions['note'],events[c]['note'])
        prev=ledger.get(c,{}).get('note',{})
        plans[c]=Plan(bs,note,bid,nid,bool(nid and prev.get('applied')==note and prev.get('state')=='verified'))
    queue,deferred=delta_plan.compute_delta_queue(codes,selected,ledger,versions,now,events_by_code=events)
    for c,item in queue.items():
        for p,t in item['tasks'].items():
            if t['signature']!=getattr(plans[c],p):raise ValueError('signature drift')
    if set(queue)&set(deferred):raise ValueError('partial defer: review separately')
    return plans,queue,deferred

def incremental_searcher(api,old,batches,required,last,code_map):
    """api = imported updater. Never mutates old. No publication."""
    import edinet_delta
    days,affected=rebuild_index(old,batches,required,last,api.fetch_edinet_day_json)
    searcher=api.EdinetSearcher(code_map)
    edinet_delta.load_searcher(searcher,days,min(days),max(days))
    searcher.v5_days=days
    return searcher,affected
