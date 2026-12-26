"""Offline sampling and scoring. Keep issuer-level labels outside Git."""
from collections import Counter,defaultdict
from hashlib import sha256

def key(code, seed):
    return sha256((seed+'|'+str(code)).encode()).digest()

def validate(rows):
    if len({r['issuer'] for r in rows})!=len(rows) or any(not r['issuer'] for r in rows):
        raise ValueError("one observation per issuer")

def split(rows, seed="VL-20261226"):
    validate(rows)
    dims='gaap industry unit missing correction'.split()
    pool=[r for r in rows if not r['exposed']]
    if len(pool)<60 or len(rows)<120:
        raise ValueError('insufficient independent issuers')
    def choose(src):
        counts=Counter()
        out=[]
        remaining=sorted(src,key=lambda r:key(r['issuer'],seed))
        for _ in range(60):
            r=min(remaining,key=lambda x:sum(counts[d,x[d]] for d in dims))
            remaining.remove(r)
            out.append(r)
            counts.update((d,r[d]) for d in dims)
        return out
    frozen=choose(pool)
    return choose([r for r in rows if r not in frozen]),frozen

def sample(rows,n=345,seed='NF-20261226'):
    validate(rows)
    groups=defaultdict(list)
    for r in rows:
        groups[r['stratum']].append(r)
    if not len(groups)<=n<=len(rows): raise ValueError('size')
    sizes={k:1 for k in groups}
    for _ in range(n-len(groups)):
        k=max((k for k in groups if sizes[k]<len(groups[k])),
              key=lambda k:(n*len(groups[k])/len(rows)-sizes[k],k))
        sizes[k]+=1
    return [dict(r,weight=len(g)/sizes[k]) for k,g in sorted(groups.items())
            for r in sorted(g,key=lambda r:key(r['issuer'],seed))[:sizes[k]]]

def score(labels, predictions):
    # One metric per call. predictions maps issuer -> accepted integer yen or None.
    validate(labels)
    if set(predictions)!={x['issuer'] for x in labels}: raise ValueError('coverage')
    eligible=wrong=correct=0
    for r in labels:
        if r['status'] not in ('available','absent','not_applicable','insufficient') or not r['reviewed']:
            raise ValueError('unreviewed')
        y=predictions[r['issuer']]
        ok=r['status']=='available'
        if ok and type(r['yen']) is not int: raise ValueError('label')
        hit=ok and type(y) is int and y==r['yen']
        eligible+=ok
        correct+=hit
        wrong+=y is not None and not hit
    return dict(eligible=eligible,correct=correct,wrong=wrong,
                passed=len(labels)==60 and eligible>0 and not wrong and correct*100>=95*eligible)

def estimate(sampled,population=3301):
    if abs(sum(r['weight'] for r in sampled)-population)>1e-6:raise ValueError('frame')
    buckets=Counter()
    for r in sampled:
        if r['outcome'] not in {'miss','absent','omitted','insufficient','unknown'}:raise ValueError('outcome')
        buckets[r['outcome']]+=r['weight']
    return {'estimated_counts':dict(buckets),'lower_scenario':buckets['miss']/population,
            'upper_scenario':(buckets['miss']+buckets['unknown'])/population}
