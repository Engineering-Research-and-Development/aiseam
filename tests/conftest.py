import os
import sys
import time

import httpx
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

ROOT = os.getenv("AISEAM_URL", "http://127.0.0.1:8000")
API = f"{ROOT}/api/v1"
SIM = os.getenv("AISEAM_SIM_CONTROL_URL", "http://127.0.0.1:8010")


@pytest.fixture(scope="session")
def c():
    return httpx.Client(timeout=60)


@pytest.fixture(scope="session", autouse=True)
def ready(c):
    for _ in range(180):
        try:
            if c.get(f"{API}/status").json()["ready"]:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    else:
        pytest.fail("AISEAM is not ready")
    c.post(f"{SIM}/state", json={"robot9": False})
