"""Alarms on MQTT: the third way, next to REST and MCP, for external systems to follow active alarms.

Topics (prefix configurable, default `aiseam/alarms`):
- `{prefix}/active/{rule}/{subject}`  retained, one per alarm, JSON state; an empty retained message
  removes it when the alarm is over. Subscribing to `{prefix}/active/#` gives every alarm in force at once.
- `{prefix}/events`                    every transition (raised, returned, acknowledged, normal), not retained.
- `{prefix}/summary`                   retained counts by severity, updated on every change.
- `{prefix}/status`                    retained `online`; the broker publishes `offline` (last will) if AISEAM dies.

The broker is the plant's: AISEAM is only a client (paho-mqtt), reconnecting by itself.
"""
from __future__ import annotations

import json
import os
import threading
import uuid

from aiseam.events import events, now_ms

DEFAULTS = {"enabled": True, "host": os.getenv("AISEAM_MQTT_HOST", "127.0.0.1"), "port": int(os.getenv("AISEAM_MQTT_PORT", "1883")), "username": "", "password": "",
            "prefix": "aiseam/alarms", "qos": 1, "tls": False, "client_id": ""}


def _clean(seg: str) -> str:
    # MQTT wildcards and NUL are not allowed in topic names
    return seg.replace("+", "_").replace("#", "_").replace("\x00", "")


class MqttAlarms:
    def __init__(self, db):
        self.db = db
        self.cfg = {**DEFAULTS, **(db.get_setting("alarms_mqtt") or {})}
        self.client = None
        self.connected = False
        self.last_error: str | None = None
        self.published = 0
        self.last_published: list[dict] = []
        self._lock = threading.Lock()
        self._backlog: dict[str, str] = {}     # retained topics to clear once connected again
        self.on_connect_cb = None
        self.summary_fn = None

    # ------------------------------------------------------------------ config
    def public_config(self) -> dict:
        c = {k: v for k, v in self.cfg.items() if k != "password"}
        c["password_set"] = bool(self.cfg.get("password"))
        return c

    def status(self) -> dict:
        p = self.cfg["prefix"]
        return {"config": self.public_config(), "connected": self.connected, "last_error": self.last_error,
                "published": self.published, "last_published": self.last_published[:10],
                "topics": {"active": f"{p}/active/{{rule}}/{{subject}}", "subscribe_all": f"{p}/active/#",
                           "events": f"{p}/events", "summary": f"{p}/summary", "status": f"{p}/status"}}

    def configure(self, cfg: dict) -> dict:
        new = {**self.cfg}
        for k in DEFAULTS:
            if k in cfg and not (k == "password" and cfg[k] in (None, "")):
                new[k] = cfg[k]
        new["port"] = int(new["port"])
        new["qos"] = int(new["qos"])
        if new["qos"] not in (0, 1, 2):
            raise ValueError("qos must be 0, 1 or 2")
        new["prefix"] = _clean(str(new["prefix"]).strip().strip("/")) or DEFAULTS["prefix"]
        self.cfg = new
        self.db.set_setting("alarms_mqtt", new)
        events.add("alarm", f"MQTT alarms output {'set to ' + new['host'] + ':' + str(new['port']) if new['enabled'] else 'turned off'}")
        self.restart()
        return self.status()

    # ------------------------------------------------------------------ connection
    def start(self):
        if not self.cfg["enabled"]:
            return
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            self.last_error = "paho-mqtt is not installed"
            return
        cid = self.cfg["client_id"] or f"aiseam-alarms-{uuid.uuid4().hex[:6]}"
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid, clean_session=True)
        if self.cfg["username"]:
            c.username_pw_set(self.cfg["username"], self.cfg["password"] or None)
        if self.cfg["tls"]:
            c.tls_set()
        c.will_set(f"{self.cfg['prefix']}/status", "offline", qos=1, retain=True)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.reconnect_delay_set(1, 30)
        self.client = c
        try:
            c.connect_async(self.cfg["host"], self.cfg["port"], keepalive=30)
            c.loop_start()
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{type(e).__name__}: {e}"

    def stop(self):
        c, self.client = self.client, None
        if c:
            try:
                c.publish(f"{self.cfg['prefix']}/status", "offline", qos=1, retain=True)
                c.disconnect()
                c.loop_stop()
            except Exception:  # noqa: BLE001
                pass
        self.connected = False

    def restart(self):
        self.stop()
        self.start()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if getattr(reason_code, "is_failure", False):
            self.connected = False
            self.last_error = f"broker refused the connection: {reason_code}"
            return
        self.connected, self.last_error = True, None
        client.publish(f"{self.cfg['prefix']}/status", "online", qos=1, retain=True)
        with self._lock:
            backlog, self._backlog = self._backlog, {}
        for topic in backlog:
            client.publish(topic, b"", qos=self.cfg["qos"], retain=True)
        if self.on_connect_cb:
            self.on_connect_cb()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = False
        if reason_code and getattr(reason_code, "value", 0):
            self.last_error = f"disconnected: {reason_code}"

    # ------------------------------------------------------------------ publishing
    def topic(self, a: dict) -> str:
        subject = "/".join(_clean(x) for x in str(a["subject"]).split("/") if x) or "all"
        return f"{self.cfg['prefix']}/active/{a['rule']}/{subject}"

    def _pub(self, topic: str, payload, retain: bool):
        c = self.client
        if not c or not self.connected:
            return False
        body = payload if isinstance(payload, (bytes, str)) else json.dumps(payload, default=str)
        c.publish(topic, body, qos=self.cfg["qos"], retain=retain)
        self.published += 1
        self.last_published.insert(0, {"at": now_ms(), "topic": topic, "retained": retain,
                                       "bytes": len(body) if body else 0})
        del self.last_published[20:]
        return True

    def alarm(self, a: dict):
        self._pub(self.topic(a), {**a, "published_at": now_ms()}, retain=True)
        self._summary()

    def cleared(self, a: dict):
        t = self.topic(a)
        if not self._pub(t, b"", retain=True):
            with self._lock:
                self._backlog[t] = "clear"
        self._summary()

    def event(self, e: dict):
        self._pub(f"{self.cfg['prefix']}/events", e, retain=False)

    def _summary(self):
        if self.summary_fn:
            s = self.summary_fn()
            self._pub(f"{self.cfg['prefix']}/summary", {k: s[k] for k in ("total", "active", "unacked", "by_severity")},
                      retain=True)
