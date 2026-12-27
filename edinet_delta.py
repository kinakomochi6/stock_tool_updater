"""EDINET差分化のための計画プリミティブ（Astra設計の参照実装を取り込み）。

ネットワークアクセスもFirestore書き込みも行わない。日付はJST基準。
"""
import datetime as dt
from zoneinfo import ZoneInfo
from collections import defaultdict
import json, hashlib

DAY=dt.timedelta(days=1)
def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),
                                     ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def checked(day,response):
    m=response['metadata']
    p=m['parameter']
    rows=response['results']
    if (str(m['status'])!='200' or p['date']!=day.isoformat() or str(p['type'])!='2'
        or not isinstance(rows,list) or type(m['resultset']['count'])!=int
        or m['resultset']['count']!=len(rows)):
        raise ValueError('invalid_day')
    seq=set()
    for r in rows:
        if not r.get('docID') or type(r.get('seqNumber'))!=int or r['seqNumber'] in seq:
            raise ValueError('invalid_row')
        seq.add(r['seqNumber'])
    return rows

def dates(first,last):
    return [first+i*DAY for i in range((last-first).days+1)]

def schedule(now,watermark,probe,back=365,replay=3):
    if now.tzinfo is None or back<1 or replay<1: raise ValueError('config')
    today=now.astimezone(ZoneInfo('Asia/Tokyo')).date()
    checked(today,probe) # type=2 available, even if empty. Never commit today's rows.
    last=today-DAY
    if watermark and watermark>last: raise ValueError('watermark_future')
    first=last-back*DAY
    if watermark is None or watermark<first-DAY: return dates(first,last)
    return dates(max(first,min(watermark+DAY,last-(replay-1)*DAY)),last)

def advance(old,through,committed):
    """Only durable day receipts count. No advances past a hole."""
    while old<through and old+DAY in committed: old+=DAY
    return old

def refresh(previous, batches, required, first, last):
    """Copy on write. prior is {date: rows}. All old event origins must be re-read.
    Returns (snapshot, out-of-window/unresolved references to investigate).
    """
    if not set(required)<=batches.keys(): raise ValueError('missing_day')
    if not set(batches)<=set(dates(first,last)): raise ValueError('window')
    candidate={d:r for d,r in previous.items() if first<=d<=last}
    for d,raw in batches.items():
        candidate[d]=checked(d,raw)
    if set(candidate)!=set(dates(first,last)):raise ValueError('history_gap')
    origins={}
    for days in (previous,candidate):
        for d,rows in days.items():
            for r in rows:
                if not r.get('opeDateTime') and r.get('withdrawalStatus')!='1':
                    origins.setdefault(r['docID'],set()).add(d)
    pending=set()
    unknown=set()
    for d in batches:
        for r in candidate[d]:
            targets=set()
            if r.get('opeDateTime') or str(r.get('disclosureStatus')) in ('1','2') or str(r.get('docInfoEditStatus'))=='2':
                targets.add(r['docID'])
            if r.get('parentDocID'):targets.add(r['parentDocID'])
            for key in targets:
                if key not in origins:unknown.add(key)
                for origin in origins.get(key,()):
                    if first<=origin<=last and origin not in batches:pending.add(origin)
    if pending:raise NeedDays(sorted(pending))
    return candidate,sorted(unknown)

class NeedDays(Exception): pass

def compatibility_rows(days,searcher):
    """Replay v5/v6 fetch_list row shape. Preserve file date even on operation rows."""
    for day in sorted(days,reverse=True):
        for r in days[day]:
            yield dict(date=day,fileDate=day, seqNumber=r['seqNumber'], parentDocID=r.get('parentDocID'), disclosureStatus=r.get('disclosureStatus'), docInfoEditStatus=r.get('docInfoEditStatus'), opeDateTime=r.get('opeDateTime'), secCode=str(r.get('secCode','')),edinetCode=str(r.get('edinetCode','')),
                       filerName=r.get('filerName',''),docID=r['docID'],
                       docDescription=r.get('docDescription',''),docTypeCode=str(r.get('docTypeCode','')),
                       xbrlFlag=str(r.get('xbrlFlag','')),periodStart=r.get('periodStart'),periodEnd=searcher._period_end_for_document(r),
                       submitDateTime=str(r.get('submitDateTime') or ''),
                       withdrawalStatus=str(r.get('withdrawalStatus') or ''))

def load_searcher(searcher,days,first,last):
    import pandas as pd
    if not days or set(days)!=set(dates(first,last)):raise ValueError('incomplete')
    searcher.df_docs=pd.DataFrame(compatibility_rows(days,searcher))
    searcher.successful_fetch_dates=[d.isoformat() for d in sorted(days)]
    searcher.fetch_failures=[]
    return searcher

def job(code,selected,ledger,versions,events,now,force=False):
    """selected contains bs and note. Each value is normalized document evidence or None.
    events: stable list of relevant issuer corrections/withdrawals, not scan timestamps.
    now and retry_at are aware datetime instances. Ledger is private.
    """
    tasks={}
    for part in ('bs','note'):
        s=selected[part]
        old=ledger.get(part,{})
        sig=fingerprint([code,part,s,versions[part],sorted(fingerprint(e) for e in events[part])])
        if force or old.get('applied')!=sig or old.get('state') not in ('verified','confirmed_absent'):
            if not force and old.get('attempted')==sig and old.get('retry_at') and old['retry_at']>now:
                tasks[part]=dict(action='defer',signature=sig)
            else:
                tasks[part]=dict(action='process' if s else 'review_absence',signature=sig)
    # A note unchanged on disk still needs re-gating after a BS update.
    return dict(code=code,tasks=tasks,regate=any(t['action']!='defer' for t in tasks.values()))

def shadow(reference, before, queued, proposed):
    codes=set(reference)
    if set(before)!=codes or set(proposed)!=codes or not set(queued)<=codes:
        raise ValueError('incomplete comparison')
    changed={k for k in codes if before[k]!=reference[k]}
    return dict(missed=sorted(changed-set(queued)),
                mismatch=sorted(k for k in codes if reference[k]!=proposed[k]),
                extra=sorted(set(queued)-changed))
