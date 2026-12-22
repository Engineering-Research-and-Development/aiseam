"""CSV files, from a folder on the file system or from an S3-compatible object storage.

Two layouts:
- wide: one file (or a set of files) per signal, a timestamp column and one column per field, e.g.
  robot-1/vibration/2026-12-21.csv with "timestamp,acc_x,acc_y,acc_z". The file template is rendered with
  the leaf variables and may end in a wildcard ({asset}/{signal}/*.csv): every matching file is read.
- long: files with one row per value, e.g. "timestamp,tag,field,value"; the key template ({asset}.{signal})
  picks the rows of a leaf, the optional field column splits a signal into fields.

Timestamps: Unix ms, Unix s or ISO 8601 (detected); naive times are read in the configured time zone.
Files named by date (YYYY-MM-DD) are skipped when outside the requested time range. Parsed files are
cached; a file that only grew (a log being appended) is read from where the last read stopped.

S3: path-style or virtual-hosted requests signed with AWS Signature V4 (works with AWS S3, MinIO, Ceph,
Wasabi, OVH, Scaleway ...), anonymous when no key is given. Only ListObjectsV2 and GetObject (with Range)
are used: read-only access to the bucket is enough.
"""
from __future__ import annotations

import bisect
import csv
import fnmatch
import hashlib
import hmac
import io
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Iterator
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from aiseam.adapters.base import SIM_HOST, ConfigField, ContextNode, MissingVariable, TimeSeriesSource, render, timed, track_http

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
CSV_DIR = os.getenv("AISEAM_CSV_DIR", os.path.join(ROOT, "data", "csv"))
DATE_IN_NAME = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
UNIT_IN_HEADER = re.compile(r"^(.*?)\s*[\[(]\s*([^\])]+?)\s*[\])]\s*$")     # "temp [°C]" or "temp (°C)"
DAY = 86_400_000
MAX_CACHED_FILES = 96


class NoMatchingFile(FileNotFoundError):
    """No file matches the pattern of a bound leaf."""


# --------------------------------------------------------------------------- AWS Signature V4
def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def _enc(s: str, safe: str = "-_.~") -> str:
    return quote(s, safe=safe)


def sigv4_headers(method: str, host: str, path: str, query: dict, headers: dict, access_key: str, secret_key: str,
                  region: str, amz_date: str | None = None, payload_hash: str = "UNSIGNED-PAYLOAD") -> dict:
    """Headers that sign an S3 request with AWS Signature V4. `path` is the URI-encoded path as sent."""
    amz_date = amz_date or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    h = {k.lower(): str(v).strip() for k, v in headers.items()}
    h.update({"host": host, "x-amz-date": amz_date, "x-amz-content-sha256": payload_hash})
    signed = sorted(k for k in h if k in ("host", "range", "content-md5", "content-type") or k.startswith("x-amz-"))
    canonical_query = "&".join(f"{_enc(k)}={_enc(str(v))}" for k, v in sorted(query.items()))
    canonical = "\n".join([method, path, canonical_query, "".join(f"{k}:{h[k]}\n" for k in signed),
                           ";".join(signed), payload_hash])
    scope = f"{day}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _hmac(_hmac(_hmac(_hmac(("AWS4" + secret_key).encode(), day), region), "s3"), "aws4_request")
    sig = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out = {k: v for k, v in h.items() if k != "host"}
    out["authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={';'.join(signed)}, "
                            f"Signature={sig}")
    return out


# --------------------------------------------------------------------------- storages
class _FolderStore:
    kind = "folder"

    def __init__(self, root: str):
        self.root = os.path.abspath(root)

    def where(self, key: str = "") -> str:
        return os.path.join(self.root, key) if key else self.root

    def list(self, prefix: str = "") -> list[dict]:
        base = os.path.join(self.root, os.path.dirname(prefix)) if prefix else self.root
        if not os.path.isdir(self.root):
            raise FileNotFoundError(f"folder {self.root} does not exist")
        out = []
        for d, _, files in os.walk(base if os.path.isdir(base) else self.root):
            for f in files:
                p = os.path.join(d, f)
                key = os.path.relpath(p, self.root).replace(os.sep, "/")
                if key.startswith(prefix):
                    st = os.stat(p)
                    out.append({"key": key, "size": st.st_size, "version": f"{st.st_mtime_ns}"})
        return out

    def get(self, key: str, start: int = 0) -> bytes:
        with open(os.path.join(self.root, key), "rb") as f:
            f.seek(start)
            return f.read()


class _S3Store:
    kind = "s3"

    def __init__(self, cfg: dict):
        self.endpoint = cfg["s3_endpoint"].rstrip("/")
        self.bucket = cfg["s3_bucket"]
        self.region = cfg.get("s3_region") or "us-east-1"
        self.access, self.secret = cfg.get("s3_access_key") or "", cfg.get("s3_secret_key") or ""
        self.path_style = cfg.get("s3_path_style", True) not in (False, "false", 0)
        u = httpx.URL(self.endpoint)
        self.scheme, self.netloc = u.scheme, u.netloc.decode()
        self.host = self.netloc if self.path_style else f"{self.bucket}.{self.netloc}"
        self.http = httpx.Client(timeout=60)
        track_http(self.http)

    def where(self, key: str = "") -> str:
        return f"s3://{self.bucket}/{key}"

    def _req(self, method: str, key: str | None, query: dict | None = None, headers: dict | None = None) -> httpx.Response:
        if key:
            path = ("/" + self.bucket if self.path_style else "") + "/" + _enc(key, "-_.~/")
        else:                                            # the bucket itself (ListObjectsV2)
            path = "/" + self.bucket if self.path_style else "/"
        query = query or {}
        h = dict(headers or {})
        if self.access:
            h = sigv4_headers(method, self.host, path, query, h, self.access, self.secret, self.region)
        qs = "&".join(f"{_enc(k)}={_enc(str(v))}" for k, v in sorted(query.items()))
        url = f"{self.scheme}://{self.host}{path}" + (f"?{qs}" if qs else "")
        r = self.http.request(method, url, headers=h)
        if r.is_error:                                   # S3 errors are XML: keep their code and message
            code = re.search(rb"<Code>(.*?)</Code>", r.content)
            msg = re.search(rb"<Message>(.*?)</Message>", r.content)
            what = f"{code[1].decode() if code else ''}: {msg[1].decode() if msg else ''}".strip(": ")
            raise httpx.HTTPStatusError(f"{method} {self.where(key or '')} → {what or r.reason_phrase}",
                                        request=r.request, response=r)
        return r

    def list(self, prefix: str = "") -> list[dict]:
        out, token = [], None
        while True:
            q = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
            if token:
                q["continuation-token"] = token
            root = ET.fromstring(self._req("GET", None, q).content)
            for el in root.iter():
                el.tag = el.tag.split("}")[-1]       # drop the S3 namespace
            for c in root.findall("Contents"):
                out.append({"key": c.findtext("Key"), "size": int(c.findtext("Size") or 0),
                            "version": (c.findtext("ETag") or "").strip('"') + "|" + (c.findtext("LastModified") or "")})
            if root.findtext("IsTruncated") == "true":
                token = root.findtext("NextContinuationToken")
            else:
                return out

    def get(self, key: str, start: int = 0) -> bytes:
        return self._req("GET", key, headers={"range": f"bytes={start}-"} if start else None).content

    def close(self):
        self.http.close()


# --------------------------------------------------------------------------- parsed files
class _Table:
    """One parsed file: per key (None in the wide layout), sorted timestamps and one value list per field."""

    def __init__(self):
        self.version = None
        self.size = 0
        self.offset = 0            # bytes consumed, up to the last full line
        self.header: list[str] | None = None      # column names, without units
        self.raw_header: str = ""
        self.units: dict[str, str] = {}
        self.groups: dict[str | None, tuple[list[int], dict[str, list]]] = {}
        self.unsorted = False

    def group(self, key):
        g = self.groups.get(key)
        if g is None:
            g = self.groups[key] = ([], {})
        return g


class CsvFiles(TimeSeriesSource):
    type_id = "csv"
    label = "CSV files (folder or S3)"
    description = "CSV files from a folder or an S3-compatible bucket: one file (or a set of daily files) per signal, or long files with a tag column."
    standard = "CSV · file system or S3 API (SigV4)"
    ok_code = "OK"
    config_fields = [
        ConfigField("storage", "Where the files are", "select", "folder", options=["folder", "s3"], required=True),
        ConfigField("folder", "Folder", default=CSV_DIR, description="Read-only access is enough", show_if={"storage": "folder"}),
        ConfigField("s3_endpoint", "S3 endpoint", default=f"http://{SIM_HOST}:9000", description="e.g. https://s3.eu-south-1.amazonaws.com or a MinIO URL", show_if={"storage": "s3"}),
        ConfigField("s3_bucket", "Bucket", default="plant-data", show_if={"storage": "s3"}),
        ConfigField("s3_prefix", "Key prefix", default="", description="Folder inside the bucket, e.g. exports/", show_if={"storage": "s3"}),
        ConfigField("s3_region", "Region", default="us-east-1", show_if={"storage": "s3"}),
        ConfigField("s3_access_key", "Access key", default="aiseam", description="Empty for a public bucket", show_if={"storage": "s3"}),
        ConfigField("s3_secret_key", "Secret key", "password", "aiseam-secret", show_if={"storage": "s3"}),
        ConfigField("s3_path_style", "Path-style requests", "boolean", True, description="On for MinIO and most S3-compatible stores", show_if={"storage": "s3"}),
        ConfigField("layout", "Layout", "select", "wide", options=["wide", "long"],
                    description="wide: a column per field; long: a row per value with a tag column"),
        ConfigField("file_template", "File template", default="{asset}/{signal}/*.csv",
                    description="Relative to the folder or prefix; wildcards allowed, e.g. {asset}/{signal}/*.csv or export-*.csv"),
        ConfigField("timestamp_column", "Timestamp column", default="timestamp"),
        ConfigField("timestamp_format", "Timestamp format", "select", "auto", options=["auto", "unix_ms", "unix_s", "iso8601"]),
        ConfigField("timezone", "Time zone of naive timestamps", default="UTC"),
        ConfigField("delimiter", "Delimiter", "select", ",", options=[",", ";", "tab", "|"]),
        ConfigField("key_column", "Key column", default="tag", show_if={"layout": "long"}),
        ConfigField("key_template", "Key template", default="{asset}.{signal}", show_if={"layout": "long"}),
        ConfigField("field_column", "Field column (optional)", default="field", show_if={"layout": "long"}),
        ConfigField("value_column", "Value column", default="value", show_if={"layout": "long"}),
    ]

    def __init__(self, instance_id, config):
        super().__init__(instance_id, config)
        c = self.config
        self.prefix = (c.get("s3_prefix") or "").lstrip("/") if c["storage"] == "s3" else ""
        if self.prefix and not self.prefix.endswith("/"):
            self.prefix += "/"
        self.store = _S3Store(c) if c["storage"] == "s3" else _FolderStore(c.get("folder") or CSV_DIR)
        self.long = c.get("layout") == "long"
        self.ADDRESS = [("file", "File or pattern")] + ([("key", "Key value")] if self.long else [])
        self.delim = "\t" if c.get("delimiter") == "tab" else (c.get("delimiter") or ",")
        self.tz = ZoneInfo(c.get("timezone") or "UTC")
        self._lock = threading.RLock()
        self._list_cache: tuple[float, list[dict]] = (0.0, [])
        self._tables: OrderedDict[str, _Table] = OrderedDict()
        self._file_locks: dict[str, threading.Lock] = {}   # one reader at a time updates a file's table

    def close(self):
        if hasattr(self.store, "close"):
            self.store.close()

    # ------------------------------------------------------------------ listing
    def _listing(self, max_age: float) -> list[dict]:
        with self._lock:
            at, items = self._list_cache
            if time.time() - at <= max_age:
                return items
        items = self.store.list(self.prefix)
        with self._lock:
            self._list_cache = (time.time(), items)
        return items

    def _matches(self, pattern: str, max_age: float = 5.0) -> list[dict]:
        full = self.prefix + pattern
        if not any(ch in pattern for ch in "*?["):
            return [x for x in self._listing(max_age) if x["key"] == full]
        return sorted((x for x in self._listing(max_age) if fnmatch.fnmatchcase(x["key"], full)), key=lambda x: x["key"])

    # ------------------------------------------------------------------ parsing
    def _ts(self, v: str) -> int:
        v = v.strip()
        fmt = self.config.get("timestamp_format") or "auto"
        if fmt == "auto":
            fmt = "iso8601" if ("-" in v[1:] or ":" in v or "T" in v) else ("unix_ms" if float(v) > 1e11 else "unix_s")
        if fmt == "unix_ms":
            return int(float(v))
        if fmt == "unix_s":
            return int(float(v) * 1000)
        d = datetime.fromisoformat(v.replace("Z", "+00:00").replace(" ", "T", 1))
        if d.tzinfo is None:
            d = d.replace(tzinfo=self.tz)
        return int(d.timestamp() * 1000)

    def _parse(self, t: _Table, text: str):
        lines = csv.reader(io.StringIO(text), delimiter=self.delim)
        if t.header is None:
            raw = next(lines, [])
            t.raw_header = self.delim.join(raw)
            t.header = []
            for h in raw:
                m = UNIT_IN_HEADER.match(h.strip())
                name = m[1].strip() if m else h.strip()
                if m:
                    t.units[name] = m[2]
                t.header.append(name)
        hdr = t.header
        try:
            ti = hdr.index(self.config["timestamp_column"])
        except ValueError as e:
            raise ValueError(f"no '{self.config['timestamp_column']}' column in {hdr}") from e
        if self.long:
            ki, vi = hdr.index(self.config["key_column"]), hdr.index(self.config["value_column"])
            fc = self.config.get("field_column")
            fi = hdr.index(fc) if fc and fc in hdr else None
            vname = self.config["value_column"]
        cols = [(i, h) for i, h in enumerate(hdr) if i != ti]
        for row in lines:
            if not row or len(row) <= ti or not row[ti].strip():
                continue
            ts = self._ts(row[ti])
            if self.long:
                ts_list, vals = t.group(row[ki])
                fname = row[fi] if fi is not None else vname
                v = row[vi] if vi < len(row) else None
                if ts_list and ts == ts_list[-1]:        # several fields of the same instant: one record
                    vals.setdefault(fname, [None] * len(ts_list))
                    vals[fname][-1] = v
                    continue
                if ts_list and ts < ts_list[-1]:
                    t.unsorted = True
                ts_list.append(ts)
                for k in vals:
                    vals[k].append(None)
                vals.setdefault(fname, [None] * len(ts_list))[-1] = v
            else:
                ts_list, vals = t.group(None)
                if ts_list and ts < ts_list[-1]:
                    t.unsorted = True
                ts_list.append(ts)
                for i, h in cols:
                    vals.setdefault(h, []).append(row[i] if i < len(row) and row[i] != "" else None)
        if t.unsorted:
            for k, (ts_list, vals) in t.groups.items():
                order = sorted(range(len(ts_list)), key=ts_list.__getitem__)
                t.groups[k] = ([ts_list[i] for i in order], {f: [v[i] for i in order] for f, v in vals.items()})
            t.unsorted = False

    def _table(self, item: dict) -> _Table:
        """The parsed content of one file, read again only if it changed (from the old end if it only grew)."""
        key = item["key"]
        with self._lock:
            flock = self._file_locks.setdefault(key, threading.Lock())
        with flock:     # concurrent readers of a growing file would otherwise advance its offset twice
            return self._table_locked(item, key)

    def _table_locked(self, item: dict, key: str) -> _Table:
        with self._lock:
            t = self._tables.get(key)
            if t is not None and t.version == item["version"] and t.size == item["size"]:
                self._tables.move_to_end(key)
                return t
        base, data = None, b""
        if t is not None and item["size"] > t.size and t.offset and t.header:
            data = self.store.get(key, t.offset)        # it grew: read only the new part
            head = t.raw_header.encode()
            if not data.lstrip(b"\xef\xbb\xbf").startswith(head):    # not rewritten from the start
                base = t
        if base is None:
            data = self.store.get(key)
            base = _Table()
        cut = len(data) if data.endswith(b"\n") else data.rfind(b"\n") + 1
        if base.offset == 0 and cut == 0:
            cut = len(data)                              # a one-line file without a final newline
        if cut:
            self._parse(base, data[:cut].decode("utf-8-sig", errors="replace"))
        base.offset += cut
        # a half-written last line is read again next time: remember the size up to the last full line
        base.version, base.size = item["version"], (base.offset if cut < len(data) else item["size"])
        with self._lock:
            self._tables[key] = base
            self._tables.move_to_end(key)
            while len(self._tables) > MAX_CACHED_FILES:
                self._tables.popitem(last=False)
        return base

    @staticmethod
    def _day_of(key: str) -> int | None:
        m = DATE_IN_NAME.search(key.rsplit("/", 1)[-1])
        if not m:
            return None
        try:
            return int(datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            return None

    def _files(self, address: dict, t_from: int | None = None, t_to: int | None = None) -> list[dict]:
        items = self._matches(address["file"])
        if not items:
            raise NoMatchingFile(f"no file matches {self.store.where(self.prefix + address['file'])}")
        if t_from is not None:
            keep = []
            for x in items:
                d = self._day_of(x["key"])
                if d is None or (d + 2 * DAY > t_from and d - DAY <= t_to):   # a day file, with a margin for time zones
                    keep.append(x)
            items = keep
        return items

    # ------------------------------------------------------------------ port
    def test(self) -> dict:
        def go():
            n = len(self._listing(0))
            return f"{n} files in {self.store.where(self.prefix)}"
        return timed(go)

    def probe(self, address: dict, fields: list[str]) -> dict:
        with self._lock:                                 # ask the storage again, not the cached listing
            self._list_cache = (0.0, self._list_cache[1])
        return super().probe(address, fields)

    def point(self, address: dict, desc: dict | None = None) -> dict:
        where = self.store.where(self.prefix + address["file"])
        parts = [["storage", self.store.kind], ["file", where]]
        if self.long:
            parts.append([self.config["key_column"], address.get("key", "")])
            return {"label": f"{where} · {self.config['key_column']} {address.get('key', '')}", "parts": parts}
        return {"label": where, "parts": parts}

    def rule(self) -> list[dict]:
        out = [{"label": "File", "template": self.config["file_template"],
                "note": f"in {self.store.where(self.prefix)}"}]
        if self.long:
            out.append({"label": f"Rows where {self.config['key_column']} =", "template": self.config["key_template"], "note": ""})
        return out

    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        try:
            pattern = render(self.config["file_template"], variables)
            key = render(self.config["key_template"], variables) if self.long else None
        except MissingVariable:
            return None
        items = self._matches(pattern, max_age=60)
        if not items:
            return None
        if self.long and not any(key in self._table(x).groups for x in items[-3:]):
            return None
        return {"file": pattern, **({"key": key} if self.long else {})}

    def describe(self, address: dict) -> dict | None:
        items = self._files(address)
        t = self._table(items[-1])
        g = t.groups.get(address.get("key") if self.long else None)
        if g is None:
            return None
        fields = {}
        units = {f: u for f, u in t.units.items() if f in g[1]}
        for f, vals in g[1].items():
            sample = next((v for v in reversed(vals) if v not in (None, "")), None)
            try:
                float(sample) if sample is not None else 0.0
                fields[f] = "NUMBER"
            except ValueError:
                fields[f] = "STRING"
        return {"fields": fields, **({"unit": units} if units else {})}

    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        out: list[dict] = []
        for item in self._files(address, t_from, t_to):
            g = self._table(item).groups.get(address.get("key") if self.long else None)
            if not g:
                continue
            ts, vals = g
            a, b = bisect.bisect_left(ts, t_from), bisect.bisect_right(ts, t_to)
            cols = [(f, vals.get(f)) for f in fields]
            for i in range(a, b):
                out.append({"timestamp": ts[i], **{f: (c[i] if c is not None else None) for f, c in cols}})
        out.sort(key=lambda r: r["timestamp"])
        for i in range(0, len(out), 20_000):
            yield out[i:i + 20_000]

    def last(self, address: dict, fields: list[str], n: int = 1) -> list[dict]:
        out: list[dict] = []
        for item in reversed(self._files(address)):
            g = self._table(item).groups.get(address.get("key") if self.long else None)
            if g and g[0]:
                ts, vals = g
                k = min(n - len(out), len(ts))
                out = [{"timestamp": ts[i], **{f: (vals[f][i] if f in vals else None) for f in fields}}
                       for i in range(len(ts) - k, len(ts))] + out
            if len(out) >= n:
                break
        return out[-n:]
