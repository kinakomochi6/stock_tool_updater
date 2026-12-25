"""Local CSV comparison only. One row per issuer, including nonpublic issuers."""
import csv,sys,json
from collections import Counter
from decimal import Decimal

def audit(rows,expected):
    counts=Counter()
    reasons=Counter()
    seen=set()
    bad=[]
    for row in rows:
        k=row['code'].strip()
        if not k or k in seen: raise ValueError('duplicate/empty code '+k)
        seen.add(k)
        raw=row['grossYen'].strip()
        if raw and not raw.isdecimal():raise ValueError('grossYen '+k)
        if row['published'] not in ('0','1'):raise ValueError('published '+k)
        if row['published']=='1':
            category='published'
        elif row['navYen'].strip() and Decimal(row['navYen'])<=0:
            category='nonpositive'
        else:category='other'
        counts[category]+=1
        reasons[(category,row['reason'] or 'unspecified')]+=1
        if (row['status']=='verified') != bool(raw):bad.append([k,'status_value'])
        if category=='published' and (not row['navYen'].strip() or Decimal(row['navYen'])<=0):
            bad.append([k,'nav'])
        if category=='published' and row['navYen'].strip() and Decimal(row['navYen'])>0:
            n,m,q=map(Decimal,(row['navYen'],row['capYen'],row['ratio']))
            if not all(x.is_finite() for x in (n,m,q)) or m<=0:raise ValueError('ratio '+k)
            matches=[name for name,v in [('cap/nav',m/n),('nav/cap',n/m)] if abs(v-q)<=Decimal('0.0005')]
            counts['direction_'+','.join(matches)]+=1
            if not matches:bad.append([k,'ratio'])
    if len(seen)!=expected:raise ValueError('issuer count')
    return dict(counts=dict(counts),reasons=[[a,b,v] for (a,b),v in reasons.items()],check=bad)
if __name__=='__main__':
    with open(sys.argv[1],encoding='utf-8-sig',newline='') as f:
        print(json.dumps(audit(csv.DictReader(f),int(sys.argv[2])),ensure_ascii=False,indent=2))
