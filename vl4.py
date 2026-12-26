"""Shadow helpers only. Requires the repository's edinet_delta.py."""
from datetime import timedelta
from zoneinfo import ZoneInfo
from io import BytesIO
from zipfile import ZipFile
from collections import defaultdict
from edinet_delta import refresh, NeedDays, fingerprint, checked, dates

def history_due(code, history, now, period, version):
    if now.tzinfo is None:
        raise ValueError("timezone")
    at = history.get("appliedAt")
    if not at or history.get("version") != version or (period and history.get("period") != period):
        return True
    if at.tzinfo is None or at > now:
        raise ValueError("bad timestamp")
    jst = ZoneInfo("Asia/Tokyo")
    today = now.astimezone(jst).date()
    slot = int(fingerprint(str(code))[:8], 16) % 7
    last_slot = today - timedelta(days=(today.weekday()-slot)%7)
    return at.astimezone(jst).date() < last_slot

def owned_patch(data, allowed):
    return {k:v for k,v in data.items() if k in allowed and v is not None}

def audit(expected, before, reference, proposed, queued, receipts):
    # keyed by (issuer,part); inputs must already be projected and normalized
    keys = set(expected)
    if not keys or any(set(x)!=keys for x in (before, reference, proposed)) or not set(queued)<=keys:
        raise ValueError("coverage")
    changed = {k for k in keys if fingerprint(before[k])!=fingerprint(reference[k])}
    seen, duplicate = set(), set()
    for key in receipts:  # committed only; one logical commit per part
        if key in seen:
            duplicate.add(key)
        seen.add(key)
    return dict(missed=sorted(changed-set(queued)), extra=sorted(set(queued)-changed),
                mismatch=sorted(k for k in keys if fingerprint(reference[k])!=fingerprint(proposed[k])),
                duplicate=sorted(duplicate), missing_commit=sorted(set(queued)-seen),
                unexpected_commit=sorted(seen-set(queued)))

def transition(old, new, sig, committed):
    terminal = new["state"] in ("verified","confirmed_absent")
    if new["attempted"] != sig:
        return False
    if terminal:
        return (committed and new.get("applied")==sig and bool(new.get("appliedAt"))
                and new.get("attempts")==0 and new.get("retry_at") is None)
    return all(old.get(k)==new.get(k) for k in ("applied","appliedAt"))

def rows_by_key(days):
    out = {}
    for d, rows in days.items():
        for row in rows:
            key = (d.isoformat(), row["seqNumber"])
            if key in out:
                raise ValueError("duplicate row")
            out[key] = {k:v for k,v in row.items() if k!="processDateTime"}
    return out

def changes(old, new):
    a,b = rows_by_key(old), rows_by_key(new)
    for k in sorted(a.keys()|b.keys()):
        if a.get(k)!=b.get(k):
            yield k,a.get(k),b.get(k)

def linked(days):
    graph, origins = defaultdict(set), defaultdict(set)
    for d, rows in days.items():
        for r in rows:
            doc = r["docID"]
            origins[doc].add(d)
            parent = r.get("parentDocID")
            if parent:
                graph[doc].add(parent)
                graph[parent].add(doc)
    return graph,origins

def closure(graph, seeds):
    todo,seen = list(seeds),set()
    while todo:
        k=todo.pop()
        if k and k not in seen:
            seen.add(k)
            todo.extend(graph.get(k,()))
    return seen

def rebuild(previous, batches, required, first, last, fetch, limit=40):
    """Return snapshot and review IDs. Never publish here. fetch(date) -> raw."""
    raw = dict(batches)
    window = set(dates(first,last))
    if not set(required)<=raw.keys() or not raw.keys()<=window:
        raise ValueError("invalid coverage")
    old_graph,old_days = linked(previous)
    budget = limit
    while True:
        candidate = {d:r for d,r in previous.items() if d in window}
        candidate.update({d:checked(d,j) for d,j in raw.items()})
        if candidate.keys()!=window:
            raise ValueError("gap")
        graph,_ = linked(candidate)
        for k,v in old_graph.items():
            graph[k].update(v)
        touched = {r["docID"] for _,a,b in changes(previous,candidate) for r in (a,b) if r}
        impacted = closure(graph,touched)
        need = {d for doc in impacted for d in old_days.get(doc,()) if d in window} - raw.keys()
        try:
            result,unknown = refresh(previous,raw,required,first,last)
        except NeedDays as exc:
            need.update(exc.args[0])
            if not need or need & raw.keys():
                raise ValueError("no progress")
        if not need:
            return result,unknown,sorted(impacted)
        if len(need)>budget or not need<=window:
            raise ValueError("refetch budget")
        budget-=len(need)
        for d in sorted(need):
            raw[d]=fetch(d)

def event_index(days):
    graph,_ = linked(days)
    by_doc=defaultdict(list)
    for (day,seq),row in rows_by_key(days).items():
        by_doc[row["docID"]].append([day,seq,fingerprint(row)])
    def events(doc):
        return sorted(e for k in closure(graph,[doc]) for e in by_doc[k])
    return events

class IssuerZip:
    """Instantiate inside the issuer loop. One retained immutable payload."""
    def __init__(self, download, cap=32*1024**2):
        self.download,self.cap=download,cap
        self.entry=None

    def get(self, doc):
        if not doc:
            raise ValueError("missing doc")
        if self.entry and self.entry[0]==doc:
            return self.entry[1]
        self.entry=None
        src=self.download(doc)
        data=src.getvalue() if isinstance(src,BytesIO) else bytes(src)
        with ZipFile(BytesIO(data)) as z:
            if not z.infolist() or sum(i.file_size for i in z.infolist())>512*1024**2:
                raise ValueError("review archive")
        if len(data)<=self.cap:
            self.entry=(doc,data)
        return data
