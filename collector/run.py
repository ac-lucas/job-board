"""One collecting run, start to finish."""
import json
import os
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from . import config, db as store, digest, layoffs, score
from .firebase import Firebase, FirebaseError, payload
from .sources import Trip, all_sources


def run(backfill=False, only=None, sync=True):
    prefs, companies = config.load_prefs(), config.load_companies()
    if not prefs["titles_include"]:
        raise config.SettingsError("Add the job titles you want to titles_include in preferences.yaml first.")
    started, db = store.now(), store.connect()
    trip = Trip(prefs, companies, backfill, hours_since_last_run(db, started))
    summary = {"at": started, "sources": {}, "new": 0}

    cloud = None
    if sync:  # first, so anything saved on the phone is safe from the filters
        try:
            cloud = Firebase()
            cloud.pull(db)
        except FirebaseError as err:
            cloud = None
            summary["sync"] = str(err)
            print(f"  {err}")

    sources = all_sources(trip)
    if only:
        if missing := set(only) - set(sources):
            raise config.SettingsError(f"Unknown or unused source: {', '.join(missing)}. Choose from {', '.join(sources)}")
        sources = {k: v for k, v in sources.items() if k in only}
    print(f"Collecting from {', '.join(sources)}. This takes a few minutes.")
    fetched = {}
    with ThreadPoolExecutor(len(sources) or 1) as pool:
        waiting = {name: pool.submit(fetch, trip) for name, fetch in sources.items()}
        for name, result in waiting.items():
            try:
                fetched[name] = result.result()
            except Exception as err:  # a bug in one source still isn't worth losing the run
                fetched[name] = []
                trip.problem(name, f"stopped: {type(err).__name__}: {err}")
    # Company pages first, so a job board's copy joins the original and not the other way round.
    for name in sorted(fetched, key=lambda n: n not in store.OFFICIAL):
        counts = {"found": len(fetched[name]), "new": 0}
        for job in fetched[name]:
            counts["new"] += store.save(db, job, started) == "new"
        db.commit()
        if trip.problems.get(name):
            counts["problems"] = trip.problems[name]
        summary["sources"][name] = counts
        summary["new"] += counts["new"]
        print(f"  {name}: {counts['found']} found, {counts['new']} new" + "".join(f"\n    {p}" for p in counts.get("problems", [])))

    store.mark_gone(db, trip.complete, started, prefs)
    if any(s["found"] for s in summary["sources"].values()):
        store.mark_closed(db)
    finish(db, prefs, summary)
    print(f"\n{summary['new']} new, {summary['new_passing']} of them passed your filters. {summary['passing']} in the list.")
    if summary["rejected"]:
        print("Filtered out: " + ", ".join(f"{k} {v}" for k, v in sorted(summary["rejected"].items(), key=lambda x: -x[1])))
    if cloud and not only and (problem := digest.run(db, prefs, started)):  # before the push, so the website can say it failed
        summary["email"] = problem
        print(problem)
    if cloud:
        try:
            cloud.push(payload(db, summary, prefs["recommend"]))
            print("Sent to Firebase.")
        except FirebaseError as err:
            summary["sync"] = str(err)
            print(err)
    store.log_run(db, started, "partial" if only else "backfill" if backfill else "daily", summary)
    logs = config.DATA / "logs"
    logs.mkdir(exist_ok=True)
    (logs / f"{started[:16].replace(':', '')}.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    notify(db, prefs, started)
    return summary


def hours_since_last_run(db, started):
    """A day, or longer to catch up when the Mac has been off. At most 30 days."""
    last = db.execute("SELECT MAX(started_at) FROM runs WHERE mode != 'partial'").fetchone()[0]
    gap = (datetime.fromisoformat(started) - datetime.fromisoformat(last)).total_seconds() / 3600 if last else 0
    return min(max(24, round(gap) + 2), 720)


def wait_for_internet(minutes=10):
    """A Mac that has just woken up takes a moment to get online."""
    for _ in range(minutes * 4):
        try:
            return socket.create_connection(("securetoken.googleapis.com", 443), timeout=10).close()
        except OSError:
            time.sleep(15)


def finish(db, prefs, summary):
    """Filters, then scores. Also what ./jobs refresh does on its own."""
    summary["rejected"] = store.refilter(db, prefs)
    db.commit()
    if prefs["max_layoff_percent"]:  # only for companies whose jobs got this far
        found = layoffs.update(db, [r[0] for r in db.execute("SELECT DISTINCT company FROM jobs WHERE hard_filter_pass = 1")])
        if isinstance(found, str):
            print(f"  {found}")
        summary["rejected"] = store.refilter(db, prefs)
        db.commit()
    summary["scoring"] = score.run(db, prefs)
    if note := summary["scoring"].get("note"):
        print(f"  Scores: {note}")
    count = lambda where, *v: db.execute(f"SELECT COUNT(*) FROM jobs WHERE hard_filter_pass = 1 AND {where}", v).fetchone()[0]
    summary["passing"] = count("probably_closed = 0")
    summary["new_passing"] = count("first_seen_at >= ?", summary["at"])


def refresh(again=False, sync=True):
    """Re-applies preferences.yaml to the stored jobs and sends the result, without collecting."""
    prefs, db = config.load_prefs(), store.connect()
    last = db.execute("SELECT summary FROM runs ORDER BY started_at DESC LIMIT 1").fetchone()
    summary = json.loads(last[0]) if last else {"at": store.now(), "sources": {}, "new": 0}
    cloud = Firebase() if sync and os.environ.get("FIREBASE_REFRESH_TOKEN") else None
    if cloud:
        cloud.pull(db)
    if again:
        db.execute("UPDATE jobs SET scored_at = NULL")
    finish(db, prefs, summary)
    print(f"{summary['passing']} in the list, {summary['scoring']['scored']} scored.")
    if cloud:
        cloud.push(payload(db, summary, prefs["recommend"]))
        print("Sent to Firebase.")


def notify(db, prefs, started):
    if prefs["notify_score"] is None:
        return
    good = db.execute("SELECT title, company FROM jobs WHERE hard_filter_pass = 1 AND first_seen_at >= ? AND score >= ? ORDER BY score DESC", (started, prefs["notify_score"])).fetchall()
    if good:
        head = f"{len(good)} new {'job' if len(good) == 1 else 'jobs'} worth a look"
        body = ", ".join(f"{g['title']} at {g['company']}" for g in good[:3])
        script = "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"
        subprocess.run(["osascript", "-e", script, head, body], check=False, capture_output=True)
