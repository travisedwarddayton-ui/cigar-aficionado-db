"""Detached status evaluator for the Cigar Aficionado crawl.

Runs as a nohup/setsid daemon (survives SSH disconnect). Every CA_MON_INTERVAL
seconds it evaluates real state from Mongo + the cron log and writes:
  - scratch/status.txt          : latest human-readable snapshot (overwritten)
  - scratch/status_history.log  : one appended line per tick (trend/rate)
Never dies on a transient error; exits cleanly once the catalog is 100% complete.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, "/mnt/projects/dev/cigar-aficionado-db")
from crawler import reconcile  # noqa: E402
from store.mongo import get_collection  # noqa: E402

PROJ = "/mnt/projects/dev/cigar-aficionado-db"
STATUS = f"{PROJ}/scratch/status.txt"
HISTORY = f"{PROJ}/scratch/status_history.log"
CRON_LOG = f"{PROJ}/scratch/cron_crawl.log"
INTERVAL = int(os.environ.get("CA_MON_INTERVAL", "120"))
LO, HI = 1, 27000


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def crawl_running() -> bool:
    r = subprocess.run(["pgrep", "-fc", r"[.]venv/bin/python graph.py"],
                       capture_output=True, text=True)
    try:
        return int(r.stdout.strip()) > 0
    except ValueError:
        return False


def cron_log_tail(n: int = 4000) -> str:
    try:
        with open(CRON_LOG, encoding="utf-8", errors="replace") as f:
            return f.read()[-n:]
    except FileNotFoundError:
        return ""


def evaluate(coll, prev):
    counts = {d["_id"]: d["n"] for d in coll.aggregate(
        [{"$group": {"_id": "$_status", "n": {"$sum": 1}}}])}
    recon = reconcile(coll, LO, HI)
    tail = cron_log_tail()
    trips = tail.count("[breaker] WAF trip")
    last_crawled = None
    for m in re.finditer(r"crawled \d+/\d+.*", tail):
        last_crawled = m.group(0).strip()
    running = crawl_running()

    # throughput vs previous tick (terminal ids/min)
    rate = None
    eta_h = None
    t = time.time()
    terminal = recon["terminal"]
    if prev:
        dt = (t - prev["t"]) / 60.0
        if dt > 0:
            rate = (terminal - prev["terminal"]) / dt
            if rate and rate > 0:
                eta_h = recon["missing_count"] / rate / 60.0

    snap = {
        "t": t, "terminal": terminal, "counts": counts, "recon": recon,
        "running": running, "trips": trips, "last_crawled": last_crawled,
        "rate": rate, "eta_h": eta_h,
    }
    return snap


def render(s) -> str:
    r = s["recon"]
    c = s["counts"]
    pct = 100.0 * r["terminal"] / r["expected"]
    rate = f"{s['rate']:.1f} ids/min" if s["rate"] is not None else "—"
    eta = f"~{s['eta_h']:.1f}h" if s["eta_h"] else "—"
    return (
        f"=== cigar_aficionado crawl status @ {now()} ===\n"
        f"progress      : {r['terminal']}/{r['expected']} terminal ({pct:.1f}%)  "
        f"missing={r['missing_count']}\n"
        f"COMPLETE      : {r['complete']}\n"
        f"by _status    : valid={c.get('valid',0)} confirmed_404={c.get('confirmed_404',0)} "
        f"blocked={c.get('blocked',0)} quarantined={c.get('quarantined',0)}\n"
        f"crawl process : {'RUNNING' if s['running'] else 'idle (cron will (re)start within 30m)'}\n"
        f"recent rate   : {rate}   eta(remaining): {eta}\n"
        f"WAF trips(log): {s['trips']}\n"
        f"last progress : {s['last_crawled'] or '—'}\n"
    )


def main():
    coll = get_collection()
    prev = None
    while True:
        try:
            s = evaluate(coll, prev)
            text = render(s)
            with open(STATUS, "w") as f:
                f.write(text)
            r = s["recon"]
            with open(HISTORY, "a") as f:
                f.write(f"{now()} terminal={r['terminal']}/{r['expected']} "
                        f"valid={s['counts'].get('valid',0)} "
                        f"blocked={s['counts'].get('blocked',0)} "
                        f"running={s['running']} trips={s['trips']} "
                        f"rate={s['rate']}\n")
            prev = s
            if r["complete"]:
                with open(STATUS, "a") as f:
                    f.write("\n*** CATALOG COMPLETE — monitor exiting ***\n")
                return
        except Exception as e:  # never die on a transient Mongo/IO hiccup
            try:
                with open(HISTORY, "a") as f:
                    f.write(f"{now()} [monitor-error] {type(e).__name__}: {e}\n")
            except Exception:
                pass
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
