"""Simulated CSV file drop: the plant's CSV exports in a folder, the same folder served as an S3 bucket.

Writer: one file per asset, signal and UTC day, e.g. robot-1/vibration/2026-12-21.csv, with
"timestamp,acc_x [m/s²],acc_y [m/s²],acc_z [m/s²]" (ISO 8601 UTC) and one row per sample; the last SIM_CSV_DAYS days are
written at start, then today's files grow every sampling period (appended, as a logger would do).

S3: the folder is bucket `plant-data` of an S3-compatible API on port 9000 (path-style), with the
calls a reader needs and one to upload: ListObjectsV2, GetObject (Range, If-None-Match), HeadObject,
PutObject. Requests are checked with AWS Signature V4 (access key `aiseam`, secret `aiseam-secret`;
no check when SIM_S3_ACCESS_KEY is empty).

    uvicorn sims.csv_storage:app --port 9000
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import os
import threading
import time
from datetime import datetime, timezone
from email.utils import formatdate
from urllib.parse import parse_qsl, quote
from xml.sax.saxutils import escape

from fastapi import FastAPI, Request, Response

from sims import plant

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DIR = os.path.abspath(os.getenv("SIM_CSV_DIR", os.path.join(ROOT, "data", "csv")))
BUCKET = os.getenv("SIM_S3_BUCKET", "plant-data")
ACCESS = os.getenv("SIM_S3_ACCESS_KEY", "aiseam")
SECRET = os.getenv("SIM_S3_SECRET_KEY", "aiseam-secret")
DAYS = int(os.getenv("SIM_CSV_DAYS", "2"))
DAY = plant.DAY_MS
NS = "http://s3.amazonaws.com/doc/2006-03-01/"


# --------------------------------------------------------------------------- writer
def _iso(t: int) -> str:
    return datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{t % 1000:03d}Z"


def _file(asset: str, signal: str, day: int) -> str:
    d = datetime.fromtimestamp(day / 1000, timezone.utc).strftime("%Y-%m-%d")
    return os.path.join(DIR, asset, signal, f"{d}.csv")


def _header(sig) -> str:
    """timestamp plus one column per field, with the unit in brackets as exports often do: temp [°C]."""
    return "timestamp," + ",".join(f + (f" [{sig.unit}]" if sig.unit else "") for f, _ in sig.fields) + "\n"


def _lines(rows: list[dict], cols: list[str]) -> str:
    return "".join(_iso(r["timestamp"]) + "," + ",".join("" if r.get(c) is None else str(r[c]) for c in cols) + "\n"
                   for r in rows)


class Writer:
    def __init__(self):
        self.last: dict[tuple[str, str], int] = {}
        self.stop = threading.Event()

    def initial(self):
        now = plant.now_ms()
        first_day = now // DAY * DAY - (DAYS - 1) * DAY
        for a in plant.ASSETS:
            for s in a.signals:
                cols = [f for f, _ in s.fields]
                for day in range(first_day, now + 1, DAY):
                    rows = plant.series_samples(a.name, s.key, day, min(day + DAY - 1, now))
                    path = _file(a.name, s.key, day)
                    if not rows:
                        with contextlib.suppress(FileNotFoundError):
                            os.remove(path)
                        continue
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    tmp = path + ".tmp"
                    with open(tmp, "w", newline="", encoding="utf-8") as f:
                        f.write(_header(s) + _lines(rows, cols))
                    os.replace(tmp, path)
                self.last[(a.name, s.key)] = now
        self.cleanup(now)

    def tick(self):
        now = plant.now_ms()
        for a in plant.ASSETS:
            for s in a.signals:
                k = (a.name, s.key)
                rows = plant.series_samples(a.name, s.key, self.last.get(k, now) + 1, now)
                self.last[k] = now
                cols = [f for f, _ in s.fields]
                by_day: dict[int, list[dict]] = {}
                for r in rows:
                    by_day.setdefault(r["timestamp"] // DAY * DAY, []).append(r)
                for day, rs in by_day.items():
                    path = _file(a.name, s.key, day)
                    new = not os.path.exists(path)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "a", newline="", encoding="utf-8") as f:
                        f.write((_header(s) if new else "") + _lines(rs, cols))
        if now % DAY < plant.PERIOD_MS:
            self.cleanup(now)

    def cleanup(self, now: int):
        oldest = now // DAY * DAY - DAYS * DAY
        for d, _, files in os.walk(DIR):
            for f in files:
                try:
                    if f.endswith(".csv") and datetime.strptime(f[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000 < oldest:
                        os.remove(os.path.join(d, f))
                except ValueError:
                    pass

    def loop(self):
        while not self.stop.wait(plant.PERIOD_MS / 2000):
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                print("csv writer:", type(e).__name__, e, flush=True)


writer = Writer()


@contextlib.asynccontextmanager
async def lifespan(_app):
    os.makedirs(DIR, exist_ok=True)
    t0 = time.time()
    writer.initial()          # before the port opens: run_sims waits for it
    print(f"CSV files written in {DIR} ({time.time() - t0:.1f} s)", flush=True)
    threading.Thread(target=writer.loop, daemon=True).start()
    yield
    writer.stop.set()


app = FastAPI(title="CSV files + S3-compatible storage (simulated)", version="2006-03-01-sim", lifespan=lifespan)


# --------------------------------------------------------------------------- S3 API
def _xml(body: str, status: int = 200, headers: dict | None = None) -> Response:
    return Response('<?xml version="1.0" encoding="UTF-8"?>\n' + body, status_code=status,
                    media_type="application/xml", headers=headers)


def _err(code: str, msg: str, status: int, **extra) -> Response:
    more = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in extra.items())
    return _xml(f"<Error><Code>{code}</Code><Message>{escape(msg)}</Message>{more}</Error>", status)


def _signing_ok(request: Request) -> Response | None:
    """Recompute the AWS Signature V4 of the request; None when it matches."""
    if not ACCESS:
        return None
    auth = request.headers.get("authorization", "")
    if not auth.startswith("AWS4-HMAC-SHA256 "):
        return _err("AccessDenied", "Access Denied: requests must be signed (AWS Signature V4)", 403)
    parts = dict(p.strip().split("=", 1) for p in auth[len("AWS4-HMAC-SHA256 "):].split(","))
    akid, day, region, service, _ = parts["Credential"].split("/")
    if akid != ACCESS:
        return _err("InvalidAccessKeyId", "The access key you provided does not exist in our records.", 403)
    signed = parts["SignedHeaders"].split(";")
    enc = lambda s: quote(s, safe="-_.~")  # noqa: E731
    query = sorted((enc(k), enc(v)) for k, v in parse_qsl(request.scope["query_string"].decode(), keep_blank_values=True))
    canonical = "\n".join([
        request.method, request.scope["raw_path"].decode(), "&".join(f"{k}={v}" for k, v in query),
        "".join(f"{h}:{request.headers.get(h, '').strip()}\n" for h in signed), ";".join(signed),
        request.headers.get("x-amz-content-sha256", "UNSIGNED-PAYLOAD")])
    scope = f"{day}/{region}/{service}/aws4_request"
    sts = "\n".join(["AWS4-HMAC-SHA256", request.headers.get("x-amz-date", ""), scope,
                     hashlib.sha256(canonical.encode()).hexdigest()])
    k = ("AWS4" + SECRET).encode()
    for m in (day, region, service, "aws4_request"):
        k = hmac.new(k, m.encode(), hashlib.sha256).digest()
    if hmac.new(k, sts.encode(), hashlib.sha256).hexdigest() != parts["Signature"]:
        return _err("SignatureDoesNotMatch", "The request signature we calculated does not match the signature you provided.", 403)
    return None


def _meta(path: str) -> tuple[int, str, str]:
    st = os.stat(path)
    return st.st_size, f'"{st.st_mtime_ns:x}-{st.st_size:x}"', formatdate(st.st_mtime, usegmt=True)


def _key_path(key: str) -> str | None:
    p = os.path.abspath(os.path.join(DIR, key))
    return p if p.startswith(DIR + os.sep) else None


@app.get("/{bucket}")
def list_objects(bucket: str, request: Request):
    if (bad := _signing_ok(request)) is not None:
        return bad
    if bucket != BUCKET:
        return _err("NoSuchBucket", "The specified bucket does not exist", 404, BucketName=bucket)
    q = request.query_params
    prefix, maxk = q.get("prefix", ""), min(int(q.get("max-keys", "1000")), 1000)
    after = base64.urlsafe_b64decode(q["continuation-token"]).decode() if q.get("continuation-token") else q.get("start-after", "")
    keys = []
    for d, _, files in os.walk(DIR):
        for f in files:
            if f.endswith(".tmp"):
                continue
            k = os.path.relpath(os.path.join(d, f), DIR).replace(os.sep, "/")
            if k.startswith(prefix) and k > after:
                keys.append(k)
    keys.sort()
    page, more = keys[:maxk], len(keys) > maxk
    items = []
    for k in page:
        size, etag, _ = _meta(os.path.join(DIR, k))
        lm = datetime.fromtimestamp(os.stat(os.path.join(DIR, k)).st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        items.append(f"<Contents><Key>{escape(k)}</Key><LastModified>{lm}</LastModified><ETag>{escape(etag)}</ETag>"
                     f"<Size>{size}</Size><StorageClass>STANDARD</StorageClass></Contents>")
    token = f"<NextContinuationToken>{base64.urlsafe_b64encode(page[-1].encode()).decode()}</NextContinuationToken>" if more else ""
    return _xml(f'<ListBucketResult xmlns="{NS}"><Name>{BUCKET}</Name><Prefix>{escape(prefix)}</Prefix>'
                f"<KeyCount>{len(page)}</KeyCount><MaxKeys>{maxk}</MaxKeys><IsTruncated>{'true' if more else 'false'}</IsTruncated>"
                f"{''.join(items)}{token}</ListBucketResult>")


@app.api_route("/{bucket}/{key:path}", methods=["GET", "HEAD"])
def get_object(bucket: str, key: str, request: Request):
    if (bad := _signing_ok(request)) is not None:
        return bad
    if bucket != BUCKET:
        return _err("NoSuchBucket", "The specified bucket does not exist", 404, BucketName=bucket)
    if not key and request.method == "GET":     # "/bucket/" is the bucket too
        return list_objects(bucket, request)
    path = _key_path(key)
    if not path or not os.path.isfile(path):
        return _err("NoSuchKey", "The specified key does not exist.", 404, Key=key)
    size, etag, lm = _meta(path)
    base = {"ETag": etag, "Last-Modified": lm, "Accept-Ranges": "bytes", "Content-Type": "text/csv"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=base)
    if request.method == "HEAD":
        return Response(status_code=200, headers={**base, "Content-Length": str(size)})
    rng = request.headers.get("range")
    with open(path, "rb") as f:
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a)
            end = min(int(b), size - 1) if b else size - 1
            if start >= size:
                return _err("InvalidRange", "The requested range is not satisfiable", 416)
            f.seek(start)
            data = f.read(end - start + 1)
            return Response(data, status_code=206, headers={**base, "Content-Range": f"bytes {start}-{end}/{size}"})
        return Response(f.read(), status_code=200, headers=base)


@app.put("/{bucket}/{key:path}")
async def put_object(bucket: str, key: str, request: Request):
    """Upload: e.g. `aws --endpoint-url http://localhost:9000 s3 cp export.csv s3://plant-data/manual/export.csv`."""
    if (bad := _signing_ok(request)) is not None:
        return bad
    if bucket != BUCKET:
        return _err("NoSuchBucket", "The specified bucket does not exist", 404, BucketName=bucket)
    path = _key_path(key)
    if not path:
        return _err("InvalidArgument", "Invalid key", 400)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(await request.body())
    return Response(status_code=200, headers={"ETag": _meta(path)[1]})


@app.get("/")
def list_buckets(request: Request):
    if (bad := _signing_ok(request)) is not None:
        return bad
    return _xml(f'<ListAllMyBucketsResult xmlns="{NS}"><Buckets><Bucket><Name>{BUCKET}</Name>'
                f"<CreationDate>2026-01-01T00:00:00.000Z</CreationDate></Bucket></Buckets></ListAllMyBucketsResult>")
