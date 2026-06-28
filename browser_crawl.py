"""Async T2 browser crawl engine with a WAF circuit breaker.

Worker-pool over an id queue (NOT a one-shot gather). The site's fingerprint WAF
trips after a burst and then 403s *everything* for a sticky cooldown window — so a
naive crawl blasts through tens of thousands of worthless 403s and yields nothing
(observed 2026-06-28: blocked from id 257 onward, 0 valid in the whole run).

The breaker fixes that with a feedback loop:
  - consecutive 403s reset to 0 on any 200.
  - when consecutive 403s reach TRIP_THRESHOLD, ONE worker is elected tripper:
    it pauses all workers, requeues the tripping id, cools down (escalating per
    trip), recycles the browser context (fresh fingerprint), then resumes.
  - after MAX_TRIPS escalations the engine STOPS dispatching new ids and lets the
    run end early. Whatever stayed 'blocked' is NON-terminal → retried on the next
    resumable run. We make forward progress every run and NEVER false-complete.

Same terminal-state semantics as the T1 crawler. Mongo is the checkpoint.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys

sys.path.insert(0, "/mnt/projects/dev/cigar-aficionado-db")
from parsers.parser import is_error_page, parse_rating  # noqa: E402
from schema import classify  # noqa: E402
from store.mongo import upsert_rating  # noqa: E402
from transports.browser import BrowserPool  # noqa: E402

# circuit-breaker tuning — env-overridable so the cron wrapper can adapt to a hot WAF
# without a code change (observed 2026-06-28: short cooldowns re-trip; ~240s clears it).
TRIP_THRESHOLD = int(os.environ.get("CA_TRIP", "5"))      # consec 403s = "WAF blocking us"
COOLDOWN_BASE = float(os.environ.get("CA_COOLDOWN", "120"))  # s; escalates BASE * 2**trip
MAX_TRIPS = int(os.environ.get("CA_MAX_TRIPS", "5"))      # give up dispatching after this many


def _persist(coll, rating_id, url, status, html):
    sha = hashlib.sha256(html.encode("utf-8", "replace")).hexdigest() if html else None
    if status == 404 or (status == 200 and is_error_page(html)):
        upsert_rating(coll, {"_id": rating_id, "url": url}, "confirmed_404", "browser", sha)
        return "confirmed_404"
    if status != 200:  # 403 block / nav error → NON-terminal, retried next run
        upsert_rating(coll, {"_id": rating_id, "url": url, "_block_reason": f"status={status}"},
                      "blocked", "browser", sha)
        return "blocked"
    parsed = parse_rating(html, rating_id, url)
    st, reason = classify(parsed)
    if reason:
        parsed["_quarantine_reason"] = reason
    upsert_rating(coll, parsed, st, "browser", sha)
    return st


async def _crawl(coll, ids, pool_size, log, progress_every):
    counts = {"valid": 0, "quarantined": 0, "confirmed_404": 0, "blocked": 0}
    done = 0
    total = len(ids)

    queue: asyncio.Queue = asyncio.Queue()
    for i in ids:
        queue.put_nowait(i)

    resume = asyncio.Event()
    resume.set()                 # workers run while set; cleared during cooldown
    breaker_lock = asyncio.Lock()
    state = {"consec": 0, "trips": 0, "give_up": False}

    async with BrowserPool(size=pool_size) as pool:

        async def maybe_trip(rid, status):
            """Update the consecutive-403 counter; engage the breaker on a burst.

            Returns True if `rid` was requeued (worker must NOT persist it)."""
            async with breaker_lock:
                if status == 200:
                    state["consec"] = 0
                    return False
                if status != 403:
                    return False           # nav error etc. — let it persist as blocked
                state["consec"] += 1
                if state["consec"] < TRIP_THRESHOLD or not resume.is_set():
                    return False            # not tripping, or another worker already is
                # elect THIS worker as the tripper
                resume.clear()              # pause all workers
                if state["trips"] >= MAX_TRIPS:
                    state["give_up"] = True
                    resume.set()            # release workers so they drain & exit
                    log(f"  [breaker] {MAX_TRIPS} trips exhausted — stopping dispatch; "
                        f"remaining ids stay 'blocked' for next run")
                    return False
                queue.put_nowait(rid)       # retry the tripping id after cooldown
                trip_no = state["trips"]
                state["trips"] += 1
            # cooldown happens OUTSIDE the lock so we don't hold up the elected path
            cooldown = COOLDOWN_BASE * (2 ** trip_no)
            log(f"  [breaker] WAF trip #{trip_no + 1}: {TRIP_THRESHOLD} consecutive 403s "
                f"-> cooldown {cooldown:.0f}s + context recycle")
            await asyncio.sleep(cooldown)
            await pool.recycle()
            async with breaker_lock:
                state["consec"] = 0
            resume.set()                    # resume all workers
            log("  [breaker] resumed")
            return True

        async def worker():
            nonlocal done
            while True:
                await resume.wait()
                if state["give_up"]:
                    return
                try:
                    rid = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                url, status, html = await pool.fetch(rid)
                requeued = await maybe_trip(rid, status)
                if requeued:
                    queue.task_done()
                    continue
                st = await asyncio.to_thread(_persist, coll, rid, url, status, html)
                counts[st] += 1
                done += 1
                queue.task_done()
                if done % progress_every == 0 or (done == total and not state["give_up"]):
                    log(f"  crawled {done}/{total}  valid={counts['valid']} "
                        f"404={counts['confirmed_404']} quar={counts['quarantined']} "
                        f"blocked={counts['blocked']}")

        await asyncio.gather(*(worker() for _ in range(pool_size)))

    counts["gave_up"] = state["give_up"]
    counts["trips"] = state["trips"]
    return counts


def browser_crawl(coll, ids, *, pool_size=4, log=print, progress_every=250):
    if not ids:
        return {}
    return asyncio.run(_crawl(coll, ids, pool_size, log, progress_every))
