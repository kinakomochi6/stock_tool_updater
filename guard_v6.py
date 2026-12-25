"""Shadow rules. No I/O. Pass one normalized period group per Candidate."""
from dataclasses import dataclass
from datetime import date
import re, unicodedata
from decimal import Decimal

def compact(text):
    return re.sub(r'\s+', '', unicodedata.normalize("NFKC",text))

def header_end(text):
    # Only pass one period's heading. Accept a full date or an explicit 至 end.
    s=compact(text)
    if '至' in s:
        if s.count('至')!=1: return None
        s=s.split('至')[1]
    dates=re.findall(r'(?<!\d)(\d{4})(?:年|[./-])(\d{1,2})(?:月|[./-])(\d{1,2})日?(?!\d)',s)
    if len(dates)!=1: return None
    try: return date(*map(int,dates[0])).isoformat()
    except ValueError: return None

def units(*scoped_labels):
    # Explicit column labels or an unambiguous local declaration only.
    hits=set()
    for text in scoped_labels:
        for m in re.finditer(r'単位[:・]?(百万円|億円|千円|円)|\((百万円|億円|千円|円)\)',compact(text)):
            hits.add(m[1] or m[2])
    return {'円':1,'千円':1000,'百万円':10**6,'億円':10**8}[hits.pop()] if len(hits)==1 else None

@dataclass(frozen=True)
class Doc:
    doc_id:str
    end:str
    scope:str   # consolidated / standalone; never guess
    standard:str='JGAAP'
    kind:str='annual'
    source:str='unknown' # periodEnd / context_checked
    issuer:str=''

@dataclass(frozen=True)
class Candidate:
    ref:str
    end:str|None
    scope:str
    multiplier:int|None
    # positive section subtotal in DISPLAY units
    book:int|None
    cost:int|None
    gross:int|None
    evidence:str='unknown'  # dated_group / unique_local_date
    section:str='unknown'   # afs_positive / excluded / unknown
    checked:bool=False   # full structural and context checks passed
    issuer:str=''
    doc_id:str=''

def decide(doc,items,*,bs=None,complete=False,omitted=False):
    """bs = (issuer, end, scope, verified, inclusive_securities_yen, assets_yen).
    Use only parent AFS on the same document. No public write."""
    def result(status,why,value=None,refs=()):
        return dict(status=status,reason=why,grossYen=value,refs=list(refs))
    if doc.standard=='IFRS': return result('not_applicable','ifrs')
    if doc.standard!='JGAAP' or doc.kind!='annual':return result('review','unsupported')
    if (not doc.issuer or not doc.doc_id or doc.scope not in ('consolidated','standalone')
        or doc.source not in ('periodEnd','context_checked') or not doc.end
        or header_end(doc.end)!=doc.end):return result('review','document')
    if not complete:return result('error','incomplete_scan')
    valid={}
    issues=[]
    for c in items:
        if c.section=='excluded':continue
        if c.doc_id!=doc.doc_id or c.issuer!=doc.issuer:
            issues.append('identity')
            continue
        if c.scope in ('standalone','consolidated') and c.scope!=doc.scope:continue
        if c.evidence not in ('dated_group','unique_local_date') or not c.end or header_end(c.end)!=c.end:
            issues.append('period')
            continue
        if c.end!=doc.end:continue
        if c.scope!=doc.scope or c.section!='afs_positive' or c.checked is not True or not c.ref:
            issues.append('scope_or_structure')
            continue
        u=c.multiplier
        if type(u)!=int or u not in (1,1000,10**6,10**8):
            issues.append('unit')
            continue
        a,b,g=c.book,c.cost,c.gross
        if (any(type(x)!=int or x<0 for x in (a,b,g)) or abs(a-b-g)>1
            or g>a or b>a or (g==0 and a!=b)):
            issues.append('subtotal')
            continue
        valid.setdefault((a*u,b*u,g*u),[]).append(c.ref)
    if issues:return result('review',','.join(sorted(set(issues))))
    if not valid:return result('not_disclosed' if omitted else 'not_found','no_current_group')
    if omitted or len(valid)>1:return result('review','conflict')
    (a,b,g),refs=next(iter(valid.items()))
    if max(a,b,g)>2**53-1:return result('review','js_precision')
    if not bs or bs[:4]!=(doc.issuer,doc.end,doc.scope,True) or bs[3] is not True:
        return result('candidate','bs_missing',None,refs)
    cap,total=bs[4:]
    if any(type(x)!=int or x<=0 for x in (cap,total)):
        return result('candidate','bs_incomplete',None,refs)
    if not g<=a<=cap<=total:return result('review','bs_limit',None,refs)
    return result('verified','structure_period_unit_bs',g,refs)

def roll(opening,change,closing,previous,unit):
    # integer JPY after normalization. Missing previous cannot prove continuity.
    if any(type(v)!=int for v in (opening,change,closing,unit)) or unit not in (1,1000,10**6,10**8):
        return 'missing'
    if min(opening,closing)<0 or abs(opening+change-closing)>unit:return 'review'
    if type(previous)!=int:return 'partial'
    return 'pass' if previous==opening else 'review'

def sensitivity(nav,market_cap,exposure,delta='0.05'):
    """All amounts in yen, one mutually exclusive bucket. Never updates production."""
    if any(type(v)!=int for v in (nav,market_cap,exposure)) or market_cap<=0 or exposure<0:
        raise ValueError('input')
    new=Decimal(nav)+Decimal(exposure)*Decimal(delta)
    return dict(nav=new,market_over_nav=Decimal(market_cap)/new if new>0 else None,
                nav_over_market=new/market_cap,positive=new>0)
