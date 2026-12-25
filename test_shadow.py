from shadow import *
import unittest,tempfile
END='2026-03-31'
K=[(313505,82571,230933),(5909,6363,-454),(319414,88935,230479)]
J=[(268951,88679,180272),(24307,27567,-3259),(293259,116246,177012)]
def sample(values=K,rev=False):
    def order(a,b,c): return [b,a,c] if rev else [a,b,c]
    s='<table><tr><th rowspan="2">種類</th><th colspan="3">前連結会計年度(2025年3月31日)</th><th colspan="3">当連結会計年度(2026年3月31日)</th></tr><tr>'
    s+=''.join(f'<th>{k}(百万円)</th>' for k in order('連結貸借対照表計上額','取得原価','差額')*2)+'</tr>'
    for title,nums in zip(['取得原価を超えるもの小計','取得原価を超えないもの小計','合計'],values):
        s+='<tr><td>'+title+'</td>'+''.join(f'<td>{n:,}</td>' for n in [1,2,3]+order(*nums))+'</tr>'
    return s+'</table>'
def rows(s):return grid(html.fromstring(s))
class Tests(unittest.TestCase):
    def test_horizontal(self):
        for values,reverse in [(J,True),(K,False)]:
            x=parse(rows(sample(values,reverse)),END)
            self.assertEqual(x['gross'],values[0][2]*10**6)
            self.assertEqual(x['net'],values[2][2]*10**6)
    def test_vertical(self):
        r=rows(sample())
        self.assertEqual(parse([['種類']+r[0][1:4]]+[[v[0]]+v[1:4] for v in r[1:]]+
              [[v[0]]+v[4:] for v in r],END)['gross'],230933000000)
    def test_reject(self):
        for a,b in [('百万円',''),('取得原価','時価'),('2026','2025'),('230,933','230,999'),('-454','454')]:
            with self.subTest(a=a), self.assertRaises(ValueError):parse(rows(sample().replace(a,b)),END)
    def test_conflict(self):
        x=parse(rows(sample()),END)
        y=parse(rows(sample(J,True)),END)
        for items,cap,status in [([x,y],10**12,'conflict'),([x,x],10**12,'candidate'),([x],None,'bs_missing'),([x],1,'bs_review')]:
            self.assertEqual(choose(items,cap,10**13)[0],status)
    def test_property(self):
        self.assertEqual(roll(100,1,101,100,1),'pass')
        self.assertEqual(roll(100,1,101,99,1),'review')
        self.assertEqual(roll(100,None,101,100,1),'missing')
    def test_trace(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'file.zip'
            with zipfile.ZipFile(p,'w') as z:
                z.writestr('a.htm',sample())
                z.writestr('b.xbrl','<xbrl><NotesSecuritiesConsolidatedFinancialStatementsTextBlock><![CDATA['+sample()+']]></NotesSecuritiesConsolidatedFinancialStatementsTextBlock></xbrl>')
            self.assertEqual(sum(r.get('status')=='shadow_only' for r in scan(p,END,'group')),2)
