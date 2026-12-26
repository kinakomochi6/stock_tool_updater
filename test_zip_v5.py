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
    def test_diagnostic_recovery(self):
        from zip_probe import ZipProbe
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr('a', b'ok')
        def download(k,on_attempt):
            on_attempt()
            if k=='timeout':
                raise TimeoutError()
            return b'invalid' if k=='bad' else buf
        pool=ZipProbe(download)
        self.assertIsNone(pool.get('bad','bs'))
        self.assertIsNone(pool.get('timeout','note'))
        self.assertEqual(pool.get('a','bs'), pool.get('a','note'))
        self.assertEqual((pool.downloads,pool.http,pool.hits),(3,3,1))
    def test_expansion_limit(self):
        from zip_probe import ZipProbe
        from unittest.mock import patch
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr('a',b'ok')
        info=zipfile.ZipInfo('x')
        info.file_size=513*1024**2
        with patch.object(zipfile.ZipFile,'infolist',return_value=[info]):
            self.assertIsNone(ZipProbe(lambda *a,**kw:buf).get('huge','note'))
