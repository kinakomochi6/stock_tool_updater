"""Read-only shadow parser. No API, logging of raw HTML, or DB writes."""
import datetime as dt, re, unicodedata, json, sys, hashlib, pathlib, zipfile
from lxml import html, etree

def require(ok,reason):
    if not ok: raise ValueError(reason)

def clean(s):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',s))

def num(s):
    require(re.fullmatch(r'[△▲−-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)',s),'number')
    return int(re.sub('[△▲−]','-',s).replace(',',''))

def grid(table):
    require(not table.xpath('.//table'),'nested')
    cells={}
    rows=table.xpath('./tr|./tbody/tr|./thead/tr|./tfoot/tr')
    for y,row in enumerate(rows):
        x=0
        for c in row.xpath('./th|./td'):
            while (y,x) in cells: x+=1
            h,w=int(c.get('rowspan',1)),int(c.get('colspan',1))
            require(1<=h<=len(rows)-y and 1<=w<=128 and x+w<=128,'span')
            val=clean(c.text_content())
            for j in range(y,y+h):
                for i in range(x,x+w):
                    require((j,i) not in cells,'overlap')
                    cells[j,i]=val
            x+=w
    width=max((x+1 for y,x in cells),default=0)
    return [[cells.get((y,x),'') for x in range(width)] for y in range(len(rows))]

def parse(rows,end,scope='group',unit_hint=''):
    """Input: expanded cell matrix from grid or BeautifulSoup adapter."""
    date=dt.date.fromisoformat(end)
    require(scope in ('group','single'),'scope')
    current='当連結会計年度' if scope=='group' else '当事業年度'
    label='連結貸借対照表計上額' if scope=='group' else '貸借対照表計上額'
    stamp=rf'{current}\(0*{date.year}年0*{date.month}月0*{date.day}日\)'
    marks=[i for i,r in enumerate(rows) if any(re.search(r'(前|当)(連結会計|事業)年度',c) for c in r)]
    ids=[i for i in marks if any(re.search(stamp,c) for c in rows[i])]
    require(len(ids)==1,'period')
    start=ids[0]
    stop=next((i for i in marks if i>start and rows[i]!=rows[start] and
               not any(re.search(stamp,c) for c in rows[i])),len(rows))
    cols=[j for j,c in enumerate(rows[start]) if re.search(stamp,c)]
    require(len(cols)>=3,'period_span')
    found=[]
    for i in range(start,min(stop,start+5)):
        fields={}
        for j in cols:
            cell=rows[i][j]
            for k in (label,'取得原価','差額'):
                if re.fullmatch(k+r'(?:\((?:百万円|億円|千円|円)\))?',cell):
                    require(k not in fields,'duplicate_column')
                    fields[k]=j
        if len(fields)==3: found.append((i,fields))
    require(len(found)==1,'columns')
    i,fields=found[0]
    units=set(re.findall(r'百万円|億円|千円|円',unit_hint+''.join(rows[i][j] for j in fields.values())))
    require(len(units)==1,'unit_unknown_or_conflict')
    mult={'円':1,'千円':1000,'百万円':10**6,'億円':10**8}[units.pop()]
    totals={}
    section=None
    for r in rows[i+1:stop]:
        title="".join(dict.fromkeys(c for c in r[:min(fields.values())] if re.search("[一-龯]",c)))
        if '取得原価を超えないもの' in title: section='loss'
        elif '取得原価を超えるもの' in title: section='gross'
        if title.endswith('小計'): key=section
        elif title.endswith('合計'): key='net'
        else: continue
        require(key and key not in totals,'ambiguous_subtotal')
        b,c,d=[num(r[fields[k]]) for k in (label,'取得原価','差額')]
        require(min(b,c)>=0 and abs(b-c-d)<=1,'arithmetic')
        totals[key]=(b,c,d)
    require(set(totals)=={'gross','loss','net'},'missing_total')
    a,b,t=[totals[k] for k in ('gross','loss','net')]
    require(a[2]>=0>=b[2] and all(abs(x+y-z)<=1 for x,y,z in zip(a,b,t)),'reconcile')
    return dict(gross=a[2]*mult,loss=b[2]*mult,net=t[2]*mult,carrying=t[0]*mult,
                cost=t[1]*mult,unit=mult,columns=fields,header_row=i)

def choose(candidates,bs_ceiling,assets):
    # caller supplies only same issuer/scope/period/section, all gates resolved
    keys={tuple(x[k] for k in ('gross','loss','net','carrying','cost')) for x in candidates}
    if len(keys)!=1: return ('conflict' if keys else 'missing',None)
    x=candidates[0]
    if any(type(v)!=int or v<=0 for v in (bs_ceiling,assets)): return 'bs_missing',None
    if x['carrying']>min(bs_ceiling,assets) or x['gross']>x['carrying']: return 'bs_review',None
    return 'candidate',x

def roll(opening,change,closing,prior,unit):
    if any(type(x)!=int for x in (opening,change,closing,prior,unit)) or unit<=0: return 'missing'
    if opening!=prior or abs(opening+change-closing)>unit: return 'review'
    return 'pass'

def scan(path,end,scope):
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            name=info.filename
            if not name.lower().endswith(('.htm','.html','.xbrl')): continue
            if info.file_size>100_000_000:
                yield dict(file=name,status='oversize')
                continue
            data=z.read(info)
            base=dict(file=name,sha=hashlib.sha256(data).hexdigest())
            try:
                if name.lower().endswith('.xbrl'):
                    doc=etree.fromstring(data,etree.XMLParser(resolve_entities=False,no_network=True))
                    blocks=[x for x in doc if isinstance(x.tag,str) and 'NotesSecurities' in etree.QName(x).localname]
                    yield dict(**base,blocks=len(blocks))
                    fragments=[(etree.QName(x).localname,x.get('contextRef'),x.text or '') for x in blocks]
                else:
                    fragments=[('html',None,data.decode('utf-8-sig'))]
                for tag,ctx,frag in fragments:
                    tree=html.fragment_fromstring(frag,create_parent='div')
                    tables=tree.xpath('.//table')
                    text=clean(tree.text_content())
                    yield dict(**base,tag=tag,context=ctx,tables=len(tables),images=len(tree.xpath('.//img')),
                               hits=[s for s in ('その他有価証券','取得原価','超えるもの','差額','包括利益') if s in text])
                    for n,t in enumerate(tables):
                        event=dict(**base,tag=tag,context=ctx,table=n)
                        try:
                            rows=grid(t)
                            event.update(shape=[len(rows),len(rows[0]) if rows else 0],
                                hits=[k for k in ('取得原価','超える','小計','合計','当連結','差額','時価') if k in clean(t.text_content())])
                            event.update(parse(rows,end,scope))
                            event['status']='shadow_only'
                        except (ValueError,IndexError) as e:
                            event['status']=str(e)[:64] if re.fullmatch('[a-z_]+',str(e)) else 'malformed'
                        yield event
            except (ValueError,etree.Error,UnicodeError) as exc:
                yield dict(**base,status=type(exc).__name__)

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('zip')
    p.add_argument('end',type=dt.date.fromisoformat)
    p.add_argument('scope',choices=['group','single'])
    a=p.parse_args()
    for row in scan(a.zip,a.end.isoformat(),a.scope):
        print(json.dumps(row,ensure_ascii=False))
