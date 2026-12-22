"""The plant's MQTT broker for the PoC (amqtt, port 1883).

AISEAM publishes its alarms here; in production it would be the broker the plant already runs.

    python -m sims.mqtt_broker
"""
from __future__ import annotations

import asyncio
import logging
import os
import warnings

from amqtt.broker import Broker

BIND = os.getenv("SIM_MQTT_BIND", os.getenv("SIM_BIND", "127.0.0.1"))
PORT = int(os.getenv("SIM_MQTT_PORT", "1883"))

CONFIG = {
    "listeners": {"default": {"type": "tcp", "bind": f"{BIND}:{PORT}", "max_connections": 200}},
    "sys_interval": 0,
    "auth": {"allow-anonymous": True, "plugins": ["auth_anonymous"]},
    "topic-check": {"enabled": False},
}


async def main():
    broker = Broker(CONFIG)
    await broker.start()
    print(f"MQTT broker on {BIND}:{PORT}", flush=True)
    while True:
        await asyncio.sleep(3600)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    for noisy in ("amqtt", "transitions"):
        logging.getLogger(noisy).setLevel(logging.ERROR)
    asyncio.run(main())
