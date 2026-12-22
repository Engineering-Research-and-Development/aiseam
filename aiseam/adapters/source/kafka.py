"""Kafka (telemetry topics read as a log).

Binding: topic template (default telemetry.{signal}) and record-key template (default {asset});
the topic must exist and a recent record must carry that key (one tail scan per topic). Values are JSON
objects with the signal fields (optionally timestamp, unit, kind). History is read by seeking to
the offset for t_from (ListOffsets by timestamp) and consuming until t_to. Batch reads scan each
topic once for all its keys (read_many), which is what a log needs.
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from typing import Iterator

from aiseam.adapters.base import SIM_HOST, ConfigField, ContextNode, MissingVariable, TimeSeriesSource, render, timed

META_KEYS = {"timestamp", "asset", "signal", "unit", "kind", "ts"}


class Kafka(TimeSeriesSource):
    type_id = "kafka"
    label = "Apache Kafka"
    description = "Telemetry consumed from Kafka topics (JSON values, key = asset), history via offsets-by-timestamp."
    standard = "Kafka protocol"
    ok_code = "OK"
    config_fields = [
        ConfigField("bootstrap_servers", "Bootstrap servers", default=f"{SIM_HOST}:9092", required=True),
        ConfigField("topic_template", "Topic template", default="telemetry.{signal}"),
        ConfigField("key_template", "Record key template", default="{asset}"),
        ConfigField("timestamp_field", "Timestamp field in value", default="timestamp",
                    description="Empty = use the Kafka record timestamp"),
        ConfigField("security_protocol", "Security protocol", "select", "PLAINTEXT",
                    options=["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"]),
        ConfigField("sasl_mechanism", "SASL mechanism", "select", "PLAIN", options=["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"]),
        ConfigField("sasl_username", "SASL username", default=""),
        ConfigField("sasl_password", "SASL password", "password", ""),
        ConfigField("describe_scan", "Records scanned to describe a key", "integer", 5000),
        ConfigField("bind_lookback_h", "Hours scanned when a key is not in the recent tail (e.g. an operator off shift)", "integer", 24),
    ]

    def __init__(self, instance_id, config):
        super().__init__(instance_id, config)
        self._consumer = None
        self._probe_consumer = None          # separate consumer: probes never wait behind an ingestion scan
        self._plock = threading.RLock()
        self._scan_meta: dict[tuple, tuple[float, str]] = {}
        self._topics: set[str] | None = None
        self._tails: dict[tuple[str, bool], tuple[float, dict]] = {}
        self._lock = threading.RLock()

    def _new_consumer(self):
        from kafka import KafkaConsumer
        kw = {}
        if self.config["security_protocol"].startswith("SASL"):
            kw.update(sasl_mechanism=self.config["sasl_mechanism"], sasl_plain_username=self.config["sasl_username"],
                      sasl_plain_password=self.config["sasl_password"])
        return KafkaConsumer(bootstrap_servers=self.config["bootstrap_servers"].split(","), group_id=None,
                             enable_auto_commit=False, security_protocol=self.config["security_protocol"],
                             request_timeout_ms=30000, fetch_max_bytes=8 << 20,
                             max_partition_fetch_bytes=8 << 20, **kw)

    def _c(self):
        with self._lock:
            if self._consumer is None:
                self._consumer = self._new_consumer()
            return self._consumer

    def _pc(self):
        with self._plock:
            if self._probe_consumer is None:
                self._probe_consumer = self._new_consumer()
            return self._probe_consumer

    def close(self):
        with self._lock:
            if self._consumer is not None:
                self._consumer.close()
                self._consumer = None
        with self._plock:
            if self._probe_consumer is not None:
                self._probe_consumer.close()
                self._probe_consumer = None

    def test(self) -> dict:
        return timed(lambda: f"{len(self._topic_set())} topics")

    def _topic_set(self) -> set[str]:
        with self._lock:
            if self._topics is None:
                self._topics = set(self._c().topics())
            return self._topics

    def point(self, address: dict, desc: dict | None = None) -> dict:
        return {"label": f"topic {address['topic']} · key {address['key']}",
                "parts": [["topic", address["topic"]], ["record key", address["key"]]]}

    ADDRESS = [("topic", "Topic"), ("key", "Message key")]

    def rule(self) -> list[dict]:
        return [{"label": "Topic", "template": self.config["topic_template"], "note": ""},
                {"label": "Record key", "template": self.config["key_template"], "note": ""}]

    def bind(self, leaf: ContextNode, variables: dict) -> dict | None:
        try:
            topic, key = render(self.config["topic_template"], variables), render(self.config["key_template"], variables)
        except MissingVariable:
            return None
        if topic not in self._topic_set() or (key not in self._tail(topic) and key not in self._tail(topic, deep=True)):
            return None
        return {"topic": topic, "key": key}

    def _partitions(self, topic: str, c=None):
        from kafka import TopicPartition
        parts = (c or self._c()).partitions_for_topic(topic) or {0}
        return [TopicPartition(topic, p) for p in sorted(parts)]

    def _ts(self, rec, val) -> int:
        f = self.config.get("timestamp_field")
        if f and isinstance(val, dict) and f in val:
            return int(val[f])
        return int(rec.timestamp)

    def _scan(self, topic: str, t_from: int | None, t_to: int, offsets_back: int | None = None, c=None):
        """Yield (key, timestamp, value) records of a topic between t_from and t_to."""
        c = c or self._c()
        tps = self._partitions(topic, c)
        c.assign(tps)
        end = c.end_offsets(tps)
        if offsets_back is not None:
            for tp in tps:
                c.seek(tp, max(0, end[tp] - offsets_back))
        else:
            found = c.offsets_for_times({tp: t_from for tp in tps})
            for tp in tps:
                c.seek(tp, found[tp].offset if found.get(tp) else end[tp])
        done = {tp: c.position(tp) >= end[tp] for tp in tps}
        idle = 0
        while not all(done.values()):
            batch = c.poll(timeout_ms=500, max_records=20000)
            if not batch:
                idle += 1
                if idle > 2:
                    break
                continue
            idle = 0
            for tp, recs in batch.items():
                for r in recs:
                    if r.offset >= end[tp] - 1:
                        done[tp] = True
                    try:
                        val = json.loads(r.value)
                    except (ValueError, TypeError):
                        continue
                    t = self._ts(r, val)
                    if t > t_to and offsets_back is None:
                        done[tp] = True
                        continue
                    yield (r.key.decode() if r.key else None), t, val
                if c.position(tp) >= end[tp]:
                    done[tp] = True

    def _tail(self, topic: str, deep: bool = False) -> dict[str, dict]:
        """Latest value per record key in the tail of a topic (one scan per topic, cached 60 s).

        The tail is the last `describe_scan` records. Keys that publish rarely or pause (an operator off
        shift) may be missing from it: with deep=True the scan covers the last `bind_lookback_h` hours."""
        cache_key = (topic, deep)
        with self._lock:
            hit = self._tails.get(cache_key)
            if hit and time.time() - hit[0] < 60:
                return hit[1]
            last: dict[str, dict] = {}
            if deep:
                now = int(time.time() * 1000)
                records = self._scan(topic, now - int(self.config.get("bind_lookback_h", 24)) * 3_600_000, 2**62)
            else:
                records = self._scan(topic, None, 2**62, offsets_back=int(self.config["describe_scan"]))
            for key, _, val in records:
                if key and isinstance(val, dict):
                    last[key] = val
            self._tails[cache_key] = (time.time(), last)
            return last

    def describe(self, address: dict) -> dict | None:
        last = self._tail(address["topic"]).get(address["key"]) or self._tail(address["topic"], deep=True).get(address["key"])
        if not last:
            return None
        fields = {k: "STRING" if isinstance(v, str) else "NUMBER" for k, v in last.items() if k not in META_KEYS}
        return {"fields": fields, "unit": last.get("unit"), "semantics": last.get("kind")}

    def read(self, address: dict, fields: list[str], t_from: int, t_to: int) -> Iterator[list[dict]]:
        for _, page in self.read_many([("k", address, fields, t_from)], t_to):
            yield page

    def read_many(self, requests, t_to: int):
        by_topic: dict[str, list] = defaultdict(list)
        for key, address, fields, t_from in requests:
            by_topic[address["topic"]].append((key, address, fields, t_from))
        for topic, reqs in by_topic.items():
            wanted = {a["key"]: (k, f, tf) for k, a, f, tf in reqs}
            buf: dict[str, list] = defaultdict(list)
            with self._lock:
                for rkey, t, val in self._scan(topic, min(r[3] for r in reqs), t_to):
                    w = wanted.get(rkey)
                    if not w or t < w[2] or not isinstance(val, dict):
                        continue
                    buf[w[0]].append({"timestamp": t, **{f: val.get(f) for f in w[1]}})
                    if len(buf[w[0]]) >= 20000:
                        yield w[0], buf.pop(w[0])
            for k, rows in buf.items():
                if rows:
                    yield k, rows

    def _latest(self, topic: str, deep: bool) -> dict[str, tuple[int, dict]]:
        """Newest (timestamp, value) per record key: one scan per topic shared by every leaf on it.

        Shallow = the last `describe_scan` records (cached 5 s, so one probe round reads each topic once);
        deep = the last `bind_lookback_h` hours (cached 60 s), for keys that publish rarely or pause."""
        cache_key = ("latest", topic, deep)
        with self._plock:
            hit = self._tails.get(cache_key)
            if hit and time.time() - hit[0] < (60 if deep else 5):
                return hit[1]
            now = int(time.time() * 1000)
            pc = self._pc()
            records = (self._scan(topic, now - int(self.config.get("bind_lookback_h", 24)) * 3_600_000, 2**62, c=pc) if deep
                       else self._scan(topic, None, 2**62, offsets_back=int(self.config["describe_scan"]), c=pc))
            out: dict[str, tuple[int, dict]] = {}
            t0 = time.perf_counter()
            for key, t, val in records:
                if key and isinstance(val, dict) and t >= out.get(key, (0,))[0]:
                    out[key] = (t, val)
            what = (f"Fetch {topic}, last {self.config.get('bind_lookback_h', 24)} h" if deep
                    else f"Fetch {topic}, last {self.config['describe_scan']} records")
            self._scan_meta[cache_key] = (round((time.perf_counter() - t0) * 1000, 1), what)
            self._tails[cache_key] = (time.time(), out)
            return out

    def probe(self, address: dict, fields: list[str]) -> dict:
        """One topic scan answers every leaf on that topic: report that scan's request and duration."""
        r = super().probe(address, fields)
        topic = address["topic"]
        shallow = self._tails.get(("latest", topic, False))
        deep = not (shallow and address["key"] in shallow[1])
        meta = self._scan_meta.get(("latest", topic, deep))
        if meta:
            r["ms"], r["request"] = meta
        return r

    def last(self, address: dict, fields: list[str], n: int = 1) -> list[dict]:
        if n == 1:
            hit = self._latest(address["topic"], False).get(address["key"]) or self._latest(address["topic"], True).get(address["key"])
            return [{"timestamp": hit[0], **{f: hit[1].get(f) for f in fields}}] if hit else []
        now = int(time.time() * 1000)
        rows: list[dict] = []
        for page in self.read(address, fields, now - 3_600_000, now):
            rows.extend(page)
        return rows[-n:]
