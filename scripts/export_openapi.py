"""Export the OpenAPI document of AISEAM's static REST API, for the API reference on the website.

    python scripts/export_openapi.py      # writes site/public/openapi/aiseam-api.json

The app is imported but not started (no adapters, no ingestion) and uses a throwaway database, so the
document holds the static routes only. The routes generated at runtime, one per series and one per
aggregation, depend on the plant and are described in the documentation instead.
Run it whenever the static API changes, and commit the result.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "public" / "openapi" / "aiseam-api.json"


def main() -> int:
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    os.environ["AISEAM_DB"] = os.path.join(tmp.name, "openapi.duckdb")
    sys.path.insert(0, str(ROOT))
    sys.dont_write_bytecode = True
    from aiseam.main import app  # noqa: E402  (needs AISEAM_DB set first)

    spec = app.openapi()
    spec["servers"] = [{"url": "http://localhost:8000", "description": "Local instance started by run_all.py"}]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    ops = sum(len(p) for p in spec["paths"].values())
    print(f"Wrote {OUT.relative_to(ROOT).as_posix()}: {len(spec['paths'])} paths, {ops} operations.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
