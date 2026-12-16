"""Looks up companies' past layoffs on Layoffs.fyi (free to use with attribution).

Each company is looked up once a month. Matching is by name, so a company can be
mistaken for another one: the website's "Filtered out" list shows what was found."""
import re
import time
from datetime import datetime, timedelta

import requests

from . import normalize as n
from .db import now

API = "https://layoffs-fyi.onrender.com/api/company/"
DROP = r"\([^)]*\)|\.com\b|,? \b(?:inc|llc|ltd|corp|corporation|company|technologies|technology|financial|holdings|network|usa)\b\.?"


def slugs(name):
    make = lambda text: re.sub(r"[^a-z0-9]+", "-", text.lower().replace("'", "")).strip("-")
    return list(dict.fromkeys(filter(None, (make(name), make(re.sub(DROP, " ", name, flags=re.I))))))


def look_up(session, name):
    """→ [(date, share of staff or None)], or None when the tracker can't be reached."""
    for slug in slugs(name):
        r = session.get(API + slug, timeout=60)
        if r.ok:
            return [(e["date"], e.get("percent")) for e in r.json().get("events") or [] if e.get("date")]
        if r.status_code != 404:
            return None
        time.sleep(0.5)
    return []


def update(db, names):
    """Checks companies that haven't been looked up lately. → how many, or a note about what went wrong."""
    fresh = (datetime.fromisoformat(now()) - timedelta(days=30)).isoformat()
    known = {r["company_key"] for r in db.execute("SELECT company_key FROM layoffs WHERE checked_at > ?", (fresh,))}
    todo = {n.company_key(name): name for name in names}
    session, checked = requests.Session(), 0
    for key, name in todo.items():
        if not key or key in known:
            continue
        try:
            events = look_up(session, name)
        except (requests.RequestException, ValueError, KeyError, AttributeError):
            events = None
        if events is None:
            return f"Layoffs.fyi couldn't be reached, so {len(todo.keys() - known) - checked} companies are unchecked"
        db.execute("DELETE FROM layoffs WHERE company_key = ?", (key,))
        db.execute("INSERT INTO layoffs (company_key, checked_at) VALUES (?, ?)", (key, now()))
        db.executemany("INSERT INTO layoffs VALUES (?, ?, ?, ?)", [(key, now(), date, share) for date, share in events])
        checked += 1
        time.sleep(0.5)
    db.commit()
    return checked


def worst(db, since):
    """→ {company_key: (share, date)}, each company's biggest layoff since that date."""
    found = {}
    for r in db.execute("SELECT company_key, share, date FROM layoffs WHERE share IS NOT NULL AND date >= ? ORDER BY share", (str(since or ""),)):
        found[r["company_key"]] = (r["share"], r["date"])
    return found
