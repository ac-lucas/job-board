"""data/jobs.db: every job ever seen, where it was found, and what each run did."""
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from rapidfuzz import fuzz

from . import normalize as n
from .config import DATA

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  dedupe_key TEXT NOT NULL, company_key TEXT NOT NULL, title_key TEXT NOT NULL, location_key TEXT NOT NULL, title_level TEXT NOT NULL,
  source TEXT NOT NULL, source_job_id TEXT NOT NULL, url TEXT NOT NULL,
  company TEXT NOT NULL, title TEXT NOT NULL, location TEXT NOT NULL,
  mode_hint TEXT NOT NULL DEFAULT '', is_remote INTEGER, work_mode TEXT NOT NULL DEFAULT '',
  job_type TEXT NOT NULL DEFAULT '',
  salary_min REAL, salary_max REAL, salary_currency TEXT NOT NULL DEFAULT '', salary_interval TEXT NOT NULL DEFAULT '',
  seniority TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
  date_posted TEXT, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
  probably_closed INTEGER NOT NULL DEFAULT 0,
  hard_filter_pass INTEGER, reject_kind TEXT, reject_reason TEXT,
  score INTEGER, score_reason TEXT, score_flags TEXT, score_industry TEXT, scored_at TEXT, flag TEXT,
  ai_score INTEGER, ai_reason TEXT, ai_rated_at TEXT, ai_facts TEXT,
  status TEXT NOT NULL DEFAULT 'new', notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS jobs_key ON jobs (dedupe_key);
CREATE INDEX IF NOT EXISTS jobs_title ON jobs (title_key);
CREATE INDEX IF NOT EXISTS jobs_company ON jobs (company_key);
CREATE TABLE IF NOT EXISTS job_sources (
  job_id TEXT NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
  source TEXT NOT NULL, source_job_id TEXT NOT NULL, url TEXT NOT NULL, location TEXT NOT NULL,
  first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
  company_key TEXT NOT NULL DEFAULT '', gone INTEGER NOT NULL DEFAULT 0,  -- taken down from the company's page
  PRIMARY KEY (source, source_job_id)
);
CREATE INDEX IF NOT EXISTS sources_job ON job_sources (job_id);
CREATE TABLE IF NOT EXISTS layoffs (company_key TEXT NOT NULL, checked_at TEXT NOT NULL, date TEXT, share REAL, people INTEGER);
CREATE TABLE IF NOT EXISTS runs (started_at TEXT PRIMARY KEY, finished_at TEXT, mode TEXT, summary TEXT);
"""
# Company pages are the original, so their details win over a job board's copy.
OFFICIAL = {"greenhouse", "lever", "ashby", "smartrecruiters", "workday", "apple", "page"}
SIMILAR = 92
CLOSED_AFTER = 14  # days


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    DATA.mkdir(exist_ok=True)
    db = sqlite3.connect(path or DATA / "jobs.db")
    db.row_factory = sqlite3.Row
    db.executescript("PRAGMA foreign_keys = ON;" + SCHEMA)
    if "score_industry" not in {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}:  # made before it was added
        db.execute("ALTER TABLE jobs ADD COLUMN score_industry TEXT")
    if "flag" not in {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}:
        db.execute("ALTER TABLE jobs ADD COLUMN flag TEXT")
        db.execute("ALTER TABLE layoffs ADD COLUMN people INTEGER")
        db.execute("DELETE FROM layoffs")  # looked up again, now with how many people
        db.commit()
    if "ai_score" not in {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}:  # until then, every rating was Claude's
        for column in ("ai_score INTEGER", "ai_reason TEXT", "ai_rated_at TEXT"):
            db.execute(f"ALTER TABLE jobs ADD COLUMN {column}")
        db.execute("UPDATE jobs SET ai_score = score, ai_reason = score_reason, ai_rated_at = scored_at")
        db.commit()
    if "ai_facts" not in {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}:
        db.execute("ALTER TABLE jobs ADD COLUMN ai_facts TEXT")
        db.commit()
    return db


def _same_place(a, b):
    a, b = set(filter(None, a.split("+"))), set(filter(None, b.split("+")))
    if not a or not b or a & b:
        return True
    return any(x.startswith(y + "/") or y.startswith(x + "/") for x in a for y in b)  # "us" and "us/ny/new york city"


def find_match(db, job, keys):
    """The stored job this one is a copy of, or None."""
    for row in db.execute("SELECT * FROM jobs WHERE company_key = ? ORDER BY dedupe_key = ? DESC, last_seen_at DESC", (keys["company_key"], keys["dedupe_key"])):
        # A "Senior" and a plain "Product Designer" opening at one company are two
        # jobs. Only a board that left the level out of its copy gets the benefit of the doubt.
        if row["title_level"] != keys["title_level"]:
            if row["title_level"] and keys["title_level"]:
                continue
            if db.execute("SELECT 1 FROM job_sources WHERE job_id = ? AND source = ?", (row["id"], job.source)).fetchone():
                continue
        if row["dedupe_key"] == keys["dedupe_key"]:
            return row
        if fuzz.token_sort_ratio(row["title_key"], keys["title_key"]) >= SIMILAR and _same_place(row["location_key"], keys["location_key"]):
            return row
        if _other_city(db, row, job):
            return row
    # The same post under another company name: "Amazon" and "Amazon.com Services LLC"
    if len(job.description) > 800:
        for row in db.execute("SELECT * FROM jobs WHERE title_key = ? AND title_level = ? AND company_key != ?", (keys["title_key"], keys["title_level"], keys["company_key"])):
            if _same_place(row["location_key"], keys["location_key"]) and _same_text(row["description"], job.description):
                return row
    return None


def _same_text(a, b, enough=95):
    a, b = (re.sub(r"\W+", " ", t)[:5000] for t in (a, b))  # boards keep different bullets and line breaks
    return min(len(a), len(b)) > 400 and fuzz.ratio(a, b) >= enough


def _other_city(db, row, job):
    """One opening posted once per city: same board, title and text, only the place differs."""
    return (row["title"].lower() == job.title.lower()
            and db.execute("SELECT 1 FROM job_sources WHERE job_id = ? AND source = ?", (row["id"], job.source)).fetchone()
            and n.work_mode(row["title"], "", row["description"], row["mode_hint"]) == n.work_mode(job.title, "", job.description, job.mode_hint)
            and _same_text(row["description"], job.description))


def _gather_places(db, job_id):
    """A job's location is every city its main source posted it in, and cities only another board has."""
    job = db.execute("SELECT source, location, company_key, title_key FROM jobs WHERE id = ?", (job_id,)).fetchone()
    posted = db.execute("SELECT location FROM job_sources WHERE job_id = ? AND source = ? ORDER BY first_seen_at, rowid", (job_id, job["source"]))
    cities = list(dict.fromkeys(part.strip() for r in posted for part in r["location"].split(";") if part.strip()))
    for r in db.execute("SELECT location FROM job_sources WHERE job_id = ? AND source != ? ORDER BY first_seen_at, rowid", (job_id, job["source"])):
        for part in map(str.strip, r["location"].split(";")):
            key = n.location_key(part)
            if any(p.city for p in n.places(part)) and "remote" not in key and cities and not any(_same_place(key, n.location_key(c)) for c in cities):
                cities.append(part)
    location = "; ".join(cities)
    if location and location != job["location"]:
        key = n.location_key(location)
        db.execute("UPDATE jobs SET location = ?, location_key = ?, dedupe_key = ? WHERE id = ?", (location, key, f"{job['company_key']}|{job['title_key']}|{key}", job_id))


def merge_copies(db):
    """Joins openings that turned out to be one: posted once per city, or on several boards that each tell only part. → how many."""
    merged, groups = 0, {}
    for row in db.execute("SELECT * FROM jobs WHERE hard_filter_pass = 1 AND probably_closed = 0"):
        groups.setdefault((row["company_key"], row["title_key"]), []).append(row)
    plain = lambda title: re.sub(r"\W+", " ", title.lower()).strip()
    picked = lambda j: j["status"] not in ("new", "seen")
    for group in groups.values():
        # What you marked stays, then the company's own post, then the fullest one
        group.sort(key=lambda j: (not picked(j), j["source"] not in OFFICIAL, not j["description"], j["ai_rated_at"] is None, j["first_seen_at"], j["id"]))
        while group:
            keep, rest = group[0], []
            for other in group[1:]:
                level, both = keep["title_level"] == other["title_level"], keep["description"] and other["description"]
                same = _same_text(keep["description"], other["description"], 90 if level else 97) if both else plain(keep["title"]) == plain(other["title"])
                if not same or (picked(keep) and picked(other)) or (keep["work_mode"] and other["work_mode"] and keep["work_mode"] != other["work_mode"]):
                    rest.append(other)
                    continue
                if not keep["description"]:
                    db.execute("UPDATE jobs SET description = ? WHERE id = ?", (other["description"], keep["id"]))
                if keep["ai_rated_at"] is None and other["ai_rated_at"]:
                    db.execute("UPDATE jobs SET ai_score = ?, ai_reason = ?, ai_rated_at = ?, ai_facts = ? WHERE id = ?", (*(other[k] for k in ("ai_score", "ai_reason", "ai_rated_at", "ai_facts")), keep["id"]))
                if keep["status"] == "new" and other["status"] == "seen":
                    db.execute("UPDATE jobs SET status = 'seen' WHERE id = ?", (keep["id"],))
                db.execute("UPDATE jobs SET first_seen_at = MIN(first_seen_at, ?) WHERE id = ?", (other["first_seen_at"], keep["id"]))
                db.execute("UPDATE job_sources SET job_id = ? WHERE job_id = ?", (keep["id"], other["id"]))
                db.execute("DELETE FROM jobs WHERE id = ?", (other["id"],))
                _gather_places(db, keep["id"])
                merged += 1
            group = rest
    db.commit()
    return merged


def save(db, job, at=None):
    """Stores a fetched job. → "new", "copy" (a known job found somewhere else) or "seen"."""
    at = at or now()
    ck, tk, lk = n.company_key(job.company), n.title_key(job.title), n.location_key(job.location)
    keys = {"dedupe_key": f"{ck}|{tk}|{lk}", "company_key": ck, "title_key": tk, "location_key": lk, "title_level": n.title_level(job.title)}
    known = db.execute("SELECT job_id FROM job_sources WHERE source = ? AND source_job_id = ?", (job.source, job.source_job_id)).fetchone()
    row = db.execute("SELECT * FROM jobs WHERE id = ?", (known["job_id"],)).fetchone() if known else find_match(db, job, keys)
    fields = {
        "source": job.source, "source_job_id": job.source_job_id, "url": job.url, "company": job.company, "title": job.title, "location": job.location,
        "mode_hint": job.mode_hint, "job_type": job.job_type, "salary_min": job.salary_min, "salary_max": job.salary_max,
        "salary_currency": job.salary_currency, "salary_interval": job.salary_interval, "description": job.description, "date_posted": job.date_posted or None,
    }
    if row:
        job_id, result = row["id"], "seen" if known else "copy"
        same = job.source == row["source"] and job.source_job_id == row["source_job_id"]
        if same or (job.source in OFFICIAL and row["source"] not in OFFICIAL):
            changes = {**{k: v for k, v in fields.items() if v not in (None, "")}, **keys}
            changes.pop("date_posted", None)
        else:
            changes = {k: v for k, v in fields.items() if v not in (None, "") and row[k] in (None, "")}
            if changes.get("salary_min") is None or changes.get("salary_max") is None:  # never mix two sources' ranges
                for k in ("salary_min", "salary_max", "salary_currency", "salary_interval"):
                    changes.pop(k, None)
            if row["source"] not in OFFICIAL and len(job.description) > len(row["description"]):
                changes["description"] = job.description
        dates = [d for d in (job.date_posted, row["date_posted"]) if d]
        changes |= {"last_seen_at": at, "probably_closed": 0, "date_posted": min(dates) if dates else None}
        db.execute(f"UPDATE jobs SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?", (*changes.values(), job_id))
    else:
        result, turn = "new", 0
        while True:  # the same id comes back if the database is ever rebuilt, so saved notes still fit
            job_id = hashlib.sha1(f"{keys['dedupe_key']}|{keys['title_level']}|{turn}".encode()).hexdigest()[:12]
            if not db.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
                break
            turn += 1
        record = {"id": job_id, **keys, **fields, "first_seen_at": at, "last_seen_at": at}
        db.execute(f"INSERT INTO jobs ({', '.join(record)}) VALUES ({', '.join('?' * len(record))})", tuple(record.values()))
    db.execute("""INSERT INTO job_sources VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                  ON CONFLICT (source, source_job_id) DO UPDATE SET url = excluded.url, location = excluded.location, last_seen_at = excluded.last_seen_at, gone = 0""",
               (job_id, job.source, job.source_job_id, job.url, job.location, at, at, ck))
    _gather_places(db, job_id)
    return result


def mark_gone(db, complete, started, prefs):
    """Notes what a company took down: its whole list was just read, and the job wasn't there."""
    from .filters import title_ok
    for source, company in complete:
        for row in db.execute("""SELECT s.rowid, j.title, j.company FROM job_sources s JOIN jobs j ON j.id = s.job_id
                                 WHERE s.source = ? AND s.company_key = ? AND s.last_seen_at < ? AND s.gone = 0""", (source, n.company_key(company), started)).fetchall():
            if title_ok(row["title"], prefs, row["company"]):  # some sites are only searched for these
                db.execute("UPDATE job_sources SET gone = 1 WHERE rowid = ?", (row["rowid"],))


def still_open(db):
    """Jobs their company's own page listed when it was last read, if that was in the last few days."""
    marks = ", ".join("?" * len(OFFICIAL))
    return {r["job_id"] for r in db.execute(f"""SELECT job_id FROM job_sources WHERE source IN ({marks}) AND gone = 0
        AND julianday(last_seen_at) > (SELECT julianday(MAX(last_seen_at)) FROM jobs) - 4""", tuple(OFFICIAL))}


def mark_closed(db):
    """Closed: taken down from the company's page, or not seen anywhere for two weeks. Counts
    back from the newest sighting, so a break from running doesn't close everything."""
    newest = db.execute("SELECT MAX(last_seen_at) FROM jobs").fetchone()[0]
    if newest:
        cutoff = (datetime.fromisoformat(newest) - timedelta(days=CLOSED_AFTER)).isoformat(timespec="seconds")
        marks = ", ".join("?" * len(OFFICIAL))
        db.execute(f"""UPDATE jobs SET probably_closed = last_seen_at < ? OR (id IN (SELECT job_id FROM job_sources WHERE gone = 1)
                       AND id NOT IN (SELECT job_id FROM job_sources WHERE gone = 0 AND source IN ({marks})))""", (cutoff, *OFFICIAL))


def refilter(db, prefs):
    """Re-applies the filters to every stored job. → rejections by kind, for the log."""
    from . import filters, layoffs
    counts, confirmed, cuts, said = {}, still_open(db), layoffs.worst(db, prefs["layoffs_since"]), layoffs.history(db, prefs["layoffs_since"])
    for row in db.execute("SELECT * FROM jobs").fetchall():
        job = dict(row)
        facts = filters.derive(job) if filters.title_ok(job["title"], prefs, job["company"]) else {}
        reasons = filters.check(job | facts, prefs, still_open=row["id"] in confirmed, layoff=cuts.get(row["company_key"]))
        if row["status"] in ("saved", "applied"):  # picked by hand: never drops off the list
            reasons = []
        facts |= {"hard_filter_pass": int(not reasons), "reject_kind": reasons[0][0] if reasons else None,
                  "reject_reason": ". ".join(r for _, r in reasons) or None,
                  "flag": filters.red_flag(job["company"], prefs, cuts.get(row["company_key"]), said.get(row["company_key"]))}
        if any(row[k] != v for k, v in facts.items()):
            db.execute(f"UPDATE jobs SET {', '.join(f'{k} = ?' for k in facts)} WHERE id = ?", (*facts.values(), row["id"]))
        for kind in {k for k, _ in reasons}:
            counts[kind] = counts.get(kind, 0) + 1
    return counts


def log_run(db, started, mode, summary):
    db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?)", (started, now(), mode, json.dumps(summary)))
    db.commit()
