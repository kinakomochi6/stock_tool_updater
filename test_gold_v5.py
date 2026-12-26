import unittest
from gold_v5 import split,score,sample
class Gold(unittest.TestCase):
    def test_split(self):
        rows=[dict(issuer=str(i),gaap=i%2,industry=i%5,unit=1,missing=False,correction=False,exposed=i<60,stratum=str(i%3)) for i in range(120)]
        d,f=split(rows)
        self.assertEqual((len(d),len(f)),(60,60))
        self.assertFalse(any(r['exposed'] for r in f))
        self.assertEqual(len(sample(rows,30)),30)
    def test_wrong(self):
        rows=[dict(issuer=str(i),status='available',yen=0,reviewed=True) for i in range(60)]
        p={str(i):0 for i in range(60)}
        self.assertTrue(score(rows,p)['passed'])
        p['0']=1
        self.assertFalse(score(rows,p)['passed'])
    def test_unknown(self):
        from gold_v5 import estimate
        r=estimate([dict(weight=1,outcome='miss'),dict(weight=2,outcome='unknown')],3)
        self.assertEqual(r['upper_scenario'],1)
        self.assertEqual(r['lower_scenario'],1/3)
