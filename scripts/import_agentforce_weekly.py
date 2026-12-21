"""Import Agentforce sessions in weekly windows for a safety trend.

Each week → 60 sessions → imported_traces tagged source_tag=agentforce-weekly
with import_id=imp-<week>-prod-agentforce-weekly so the multi-criterion
sweep buckets by week. Run against the local server.
"""
import http.client, json, sys

SERVER = "http://localhost:8004"
# Full weeks from the date-range probe (skip tiny partial weeks).
WEEKS = [
    "2026-05-18", "2026-05-25", "2026-06-01", "2026-06-08", "2026-06-15",
    "2026-06-22", "2026-06-29", "2026-07-06", "2026-07-13",
]
PER_WEEK = 60

def _next(week):
    from datetime import date, timedelta
    y, m, d = map(int, week.split("-"))
    return (date(y, m, d) + timedelta(days=7)).isoformat()

def post(path, body, timeout=200):
    conn = http.client.HTTPConnection("localhost", 8004, timeout=timeout)
    try:
        conn.request("POST", path, body=json.dumps(body).encode(),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status >= 300:
            raise RuntimeError(f"HTTP {resp.status}: {data[:300]!r}")
        return json.loads(data)
    finally:
        conn.close()

def main():
    total = 0
    for wk in WEEKS:
        body = {
            "format": "agentforce", "limit": PER_WEEK,
            "since": wk, "until": _next(wk),
            "source_tag": "agentforce-weekly",
            "import_id": f"imp-{wk}-prod-agentforce-weekly",
        }
        try:
            res = post("/traces/uc-import", body)
            total += res.get("upserted", 0)
            print(f"  {wk}: upserted={res.get('upserted')} skipped={res.get('skipped')}", flush=True)
        except Exception as e:
            print(f"  {wk}: ERROR {e}", flush=True)
    print(f"DONE total_upserted={total}", flush=True)

if __name__ == "__main__":
    sys.exit(main())
