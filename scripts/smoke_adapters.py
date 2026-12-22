"""Smoke test: every context provider snapshot, every source bound against every context."""
import sys, time, traceback
sys.path.insert(0, ".")
from aiseam.adapters import registry
from aiseam.catalog import Catalog

print("registry errors:", registry.errors)
ctx_types = [t["type"] for t in registry.list() if t["kind"] == "context"]
src_types = [t["type"] for t in registry.list() if t["kind"] == "source"]
print("contexts", ctx_types); print("sources", src_types)

class FakeInstances:
    def __init__(self, c, s):
        self.items = [{"id": "c", "name": c, "kind": "context", "type": c, "enabled": True, "config": {}},
                      {"id": "s", "name": s, "kind": "source", "type": s, "enabled": True, "config": {}}]
        self.version = 1
        self._live = {}
    def live(self, iid):
        if iid not in self._live:
            i = next(x for x in self.items if x["id"] == iid)
            self._live[iid] = registry.get(i["kind"], i["type"])(iid, i["config"])
        return self._live[iid]
    def enabled(self, kind):
        return [self.live(i["id"]) for i in self.items if i["kind"] == kind]
    def list(self, kind=None):
        return [i for i in self.items if not kind or i["kind"] == kind]
    def close(self):
        for a in self._live.values(): a.close()

only_c = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] != "*" else ctx_types
only_s = sys.argv[2].split(",") if len(sys.argv) > 2 and sys.argv[2] != "*" else src_types
for c in only_c:
    for s in only_s:
        inst = FakeInstances(c, s)
        t0 = time.time()
        try:
            cat = Catalog()
            cat.refresh(inst, force=True)
            snap = cat.snap; print("errors", cat.errors) if cat.errors else None
            rep = snap.binding if hasattr(snap, "binding") else None
            n = len(snap.series)
            line = f"{c:10s} × {s:17s} series={n:3d} {rep} "
            # read 10 min of the first numeric & a state series
            src = inst.live("s")
            now = int(time.time()*1000)
            for x in [next((x for x in snap.series if x.kind == 'measurement' and 'robot' in x.path and 'vibration' in x.path), None),
                      next((x for x in snap.series if x.kind == 'state' and 'robot' in x.path), None)]:
                if not x: continue
                rows = [r for p in src.read(x.address, [x.field], now-600_000, now) for r in p]
                line += f"| {x.path.split('/',3)[-1]}:{x.field} {len(rows)} rows {rows[-1] if rows else ''}"
            print(line, f"{time.time()-t0:.1f}s")
        except Exception as e:
            print(f"{c} × {s} FAILED {type(e).__name__}: {e}")
            traceback.print_exc(limit=4)
        finally:
            inst.close()
