import unittest,io,zipfile
from vl4 import IssuerZip
class Zip(unittest.TestCase):
    def test_cap(self):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:z.writestr('a',b'x')
        for cap,n in [(1,3),(1000,2)]:
            calls=[]
            pool=IssuerZip(lambda x:calls.append(x) or buf,cap)
            for k in 'AAB':self.assertEqual(pool.get(k),buf.getvalue())
            self.assertEqual(len(calls),n)
    def test_error(self):
        with self.assertRaises(zipfile.BadZipFile):IssuerZip(lambda _:b'bad').get('A')
        with self.assertRaises(TimeoutError):IssuerZip(lambda _:(_ for _ in ()).throw(TimeoutError())).get('A')
