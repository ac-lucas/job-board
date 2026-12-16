"""Sends the list to Firebase and brings back what was marked on the phone.

Signs in as your own Google account, saved by ./jobs login, so the database
rules apply to this exactly as they do to the website. It only touches /jobs.
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone

import requests

from .config import ROOT
from .db import still_open
from .geo import areas
from . import facts
from .match import match

DESIGNISH = re.compile(r"design|\bux\b|\bui\b|user experience", re.I)
STATUSES = {"new", "seen", "saved", "applied", "hidden"}


class FirebaseError(Exception):
    pass


def site_config():
    text = (ROOT / "docs/firebase-config.js").read_text()
    return dict(re.findall(r"(\w+):\s*'([^']+)'", text))


class Firebase:
    def __init__(self):
        token = os.environ.get("FIREBASE_REFRESH_TOKEN")
        if not token:
            raise FirebaseError("Not connected to Firebase yet. Run ./jobs login")
        self.config = site_config()
        try:
            r = requests.post("https://securetoken.googleapis.com/v1/token", params={"key": self.config["apiKey"]},
                              data={"grant_type": "refresh_token", "refresh_token": token}, timeout=30)
        except requests.RequestException as err:
            raise FirebaseError(f"Couldn't reach Firebase ({type(err).__name__})") from None
        if not r.ok:
            raise FirebaseError("Firebase sign-in has ended. Run ./jobs login again" if r.status_code == 400 else f"Firebase sign-in failed ({r.status_code})")
        self.token = r.json()["id_token"]

    def _call(self, method, path, **more):
        try:
            r = requests.request(method, f"{self.config['databaseURL']}/jobs{path}.json", params={"auth": self.token, "print": "silent"} if method != "GET" else {"auth": self.token}, timeout=120, **more)
        except requests.RequestException as err:  # its message can hold the token, so only name it
            raise FirebaseError(f"Couldn't reach Firebase ({type(err).__name__})") from None
        if r.status_code in (401, 403):
            raise FirebaseError("Firebase refused: add the jobs section to your database rules (see README.md)")
        if not r.ok:
            raise FirebaseError(f"Firebase returned an error ({r.status_code})")
        return r.json() if method == "GET" else None

    def pull(self, db):
        """Statuses and notes marked on the website → the local database."""
        marks = self._call("GET", "/triage") or {}
        for job_id, mark in marks.items():
            if mark.get("status", "new") in STATUSES:
                db.execute("UPDATE jobs SET status = ?, notes = ? WHERE id = ?", (mark.get("status", "new"), mark.get("notes", ""), job_id))
        db.commit()
        return len(marks)

    def push(self, payload):
        """Replaces the list. Never touches /jobs/triage or /jobs/visit, which belong to the website."""
        self._call("PATCH", "", data=json.dumps(payload))


def _slim(record):
    return {k: v for k, v in record.items() if v is not False and v not in (None, "", [], {})}  # a rating of 0 stays


def payload(db, run=None, wants=None):
    """Everything the website shows, as it is stored in Firebase."""
    links = {}
    for s in db.execute("SELECT * FROM job_sources ORDER BY first_seen_at"):
        if not s["gone"]:
            links.setdefault(s["job_id"], []).append({"source": s["source"], "url": s["url"]})
    jobs, details, rejected, confirmed = {}, {}, {}, still_open(db)
    recent = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    for j in db.execute("SELECT * FROM jobs WHERE hard_filter_pass = 1"):
        rank, industry = match(j, wants, j["score"]) if wants else (None, "")
        ai = {"match": match(j, wants, j["ai_score"])[0], "score": j["ai_score"], "why": j["ai_reason"]} if wants and j["ai_score"] is not None else None
        kept = j["status"] in ("saved", "applied")
        if not kept and (j["probably_closed"] or (j["status"] == "hidden" and j["last_seen_at"] < recent)):
            continue
        jobs[j["id"]] = _slim({
            "title": j["title"], "company": j["company"], "location": j["location"], "mode": j["work_mode"], "type": j["job_type"], "level": j["seniority"], "years": facts.years(j), "days": facts.days(j), "lives": facts.of(j).get("lives"), "unproven": facts.unproven(j),
            "low": j["salary_min"], "high": j["salary_max"], "currency": j["salary_currency"], "posted": j["date_posted"], "found": j["first_seen_at"],
            "score": j["score"], "match": rank, "industry": industry, "why": j["score_reason"], "ai": ai, "flag": j["flag"], "closed": bool(j["probably_closed"]), "open": j["id"] in confirmed, "areas": areas(j["location"], j["work_mode"]), "sources": {s["source"]: True for s in links.get(j["id"], [])},
        })
        details[j["id"]] = _slim({"description": j["description"], "flags": json.loads(j["score_flags"] or "[]"), "links": links.get(j["id"], [])})
    for j in db.execute("SELECT * FROM jobs WHERE hard_filter_pass = 0 AND probably_closed = 0 ORDER BY first_seen_at DESC, date_posted DESC"):
        if j["reject_kind"] == "title" and not DESIGNISH.search(j["title"]):
            continue  # a company page's engineers and accountants say nothing about the filters
        rejected[j["id"]] = _slim({"title": j["title"], "company": j["company"], "location": j["location"], "kind": j["reject_kind"], "why": j["reject_reason"],
                                   "posted": j["date_posted"], "found": j["first_seen_at"], "url": j["url"]})
        if len(rejected) == 600:
            break
    return {"list": jobs, "details": details, "rejected": rejected} | ({"run": run} if run else {})
