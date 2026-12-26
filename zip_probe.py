"""Bounded ZIP diagnostics. No fallback may bypass archive limits."""
import json
from io import BytesIO
from zipfile import ZipFile
from vl4 import IssuerZip


class ZipProbe:
    def __init__(self, download, cap=32*1024**2):
        self.download = download
        self.downloads = self.http = self.hits = 0
        self.pool = IssuerZip(self._load, cap)

    def _attempt(self):
        self.http += 1

    def _load(self, doc):
        self.downloads += 1
        return self.download(doc, on_attempt=self._attempt)

    def get(self, doc, part):
        before = self.downloads
        error = None
        try:
            data = self.pool.get(doc)
            if before == self.downloads:
                self.hits += 1
            else:
                with ZipFile(BytesIO(data)) as z:
                    if z.testzip() is not None:
                        raise ValueError("crc")
            return data
        except Exception as exc:
            self.pool.entry = None
            error = type(exc).__name__
            return None
        finally:
            print("[V5-ZIP]", json.dumps(dict(
                doc=doc, part=part, error=error, downloads=self.downloads,
                http_attempts=self.http, hits=self.hits)))
