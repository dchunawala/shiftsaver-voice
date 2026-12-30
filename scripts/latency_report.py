"""p50 / p95 latency of the mid-call functions.

  python scripts/latency_report.py            read data/state/call_events.jsonl (real calls)
  python scripts/latency_report.py --bench    time an in-process run on throwaway data

Prints a markdown table you can paste into the README.
"""
import argparse
import json
import sys
import tempfile
from datetime import timedelta
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def pct(samples, q):
    s = sorted(samples)
    return s[min(len(s) - 1, max(0, round(q * len(s)) - 1))]


def table(by_name: dict) -> str:
    rows = ["| Function | Calls | p50 (ms) | p95 (ms) | Max (ms) |", "|---|---|---|---|---|"]
    for name, xs in sorted(by_name.items()):
        rows.append(f"| `{name}` | {len(xs)} | {pct(xs, .5):.1f} | {pct(xs, .95):.1f} | {max(xs):.1f} |")
    return "\n".join(rows)


def from_log(path: Path) -> dict:
    by = defaultdict(list)
    for line in path.read_text().splitlines():
        e = json.loads(line)
        if e.get("kind") == "function":
            by[e["function"]].append(e["duration_ms"])
    return by


def bench(n: int = 40) -> dict:
    import os
    os.environ["STATE_DIR"] = tempfile.mkdtemp()
    from fastapi.testclient import TestClient

    from app import main
    from app.config import settings
    from app.service import ShiftService
    from app.store import Store

    state = Path(tempfile.mkdtemp())
    store = Store(settings.data_dir, state, settings.timezone)
    svc = ShiftService(store, settings.ranking, settings.policy, lambda *a, **kw: {"call_id": "x"})
    main.app.dependency_overrides[main.get_service] = lambda: svc
    client = TestClient(main.app)
    tomorrow = (store.anchor + timedelta(days=1)).isoformat()
    for i in range(n):
        call = {"call_id": f"bench_{i}", "from_number": "+15550100001"}
        for name, args in (("verify_caller", {"employee_id": "1001", "date_of_birth": "1981-02-11", "pin": "2357"}),
                           ("get_shift", {"shift_date": tomorrow, "start_time": "07:00"}),
                           ("log_call_off", {"reason": "sick"})):
            client.post(f"/functions/{name}", json={"name": name, "args": args, "call": call})
    return from_log(store.events_file)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", action="store_true")
    ap.add_argument("--log", default=str(ROOT / "data/state/call_events.jsonl"))
    a = ap.parse_args()
    data = bench() if a.bench else from_log(Path(a.log))
    print(table(data) if data else "No function timings found.")
