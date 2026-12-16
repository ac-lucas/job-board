"""Rates how well each job's work fits, from the fit section of preferences.yaml.

Plain arithmetic on the posting's own words, so the same posting always gets the same rating.
Every job starts at 4 out of 10 and moves up or down for the years it asks for, its level, and
the likes and dislikes found in it. Where the job is and its industry are weighed in match.py.
"""
import json
import math
import re
from functools import lru_cache

from . import normalize as n
from .db import now

START = 4
MOST = 3           # likes can add this much in total, so a long posting can't win on word count
IN_TITLE = 1.5     # a like in the title is what the job is about, so it counts this many times over
PER_YEAR = 0.5     # taken off for each year past the ones you have
STARTER = re.compile(r"\b0\s*(?:-|–|to)\s*([1-5])\+?\s*years?\b", re.I)
LEVELS = {"junior": 1, "mid": 0.5, "lead": -1, "staff": -1.5, "principal": -1.5}


@lru_cache(maxsize=None)
def pattern(words):
    """Whole words, in any case. A * at the end takes any ending: "prototyp*"."""
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w[:-1]) + r"\w*" if w.endswith("*") else re.escape(w) for w in words) + r")(?!\w)", re.I)


def found(topic, title, text):
    """In the title, or often enough in the posting that it isn't a passing mention."""
    words = pattern(tuple(topic["words"]))
    return bool(words.search(title)) or (not topic["title_only"] and len(words.findall(text)) >= topic["mentions"])


def _list(words):
    return " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))


def rate(job, fit):
    """→ (0 to 10, why, things to know), or None when there's no description to go by."""
    title, text = job["title"], job["description"] or ""
    if not text:
        return None
    points, years, level = START, n.years_required(text), n.title_level(title)
    starter = None if years else STARTER.search(text)
    if starter or 0 < years <= fit["years"] / 2:
        points += 2
    elif years:
        points += 1 if years <= fit["years"] else max(-3, 1 - PER_YEAR * (years - fit["years"]))
    points += LEVELS.get(level, 0)
    likes = [(name, t["points"] * (IN_TITLE if found(t, title, "") else 1)) for name, t in fit["likes"].items() if found(t, title, text)]
    likes.sort(key=lambda like: -like[1])
    points += min(MOST, sum(worth for _, worth in likes))
    dislikes = [(name, t) for name, t in fit["dislikes"].items() if found(t, title, text)]
    points -= sum(t["points"] for _, t in dislikes)

    facts = [_list([name if i == 0 or name[:2].isupper() else name[0].lower() + name[1:] for i, (name, _) in enumerate(likes[:3])])] if likes else []
    if starter:
        facts.append(f"Asks for 0 to {starter[1]} years")
    elif years:
        facts.append(f"Asks for {years}+ {'year' if years == 1 else 'years'}")
    return min(10, max(0, math.floor(points + 0.5))), "".join(f"{f}. " for f in facts).strip(), [name for name, _ in dislikes]


def run(db, prefs):
    """Rates every job that passed the filters. → {"scored": how many, "note": why not, if so}"""
    db.execute("UPDATE jobs SET score = NULL, score_reason = NULL, score_flags = NULL, scored_at = NULL")
    scored = 0
    if prefs["fit"]["likes"] or prefs["fit"]["dislikes"]:
        for job in db.execute("SELECT * FROM jobs WHERE hard_filter_pass = 1").fetchall():
            if result := rate(job, prefs["fit"]):
                db.execute("UPDATE jobs SET score = ?, score_reason = ?, score_flags = ?, scored_at = ? WHERE id = ?", (result[0], result[1], json.dumps(result[2]), now(), job["id"]))
                scored += 1
    db.commit()
    return {"scored": scored} if scored else {"scored": 0, "note": "Fill in the fit section of preferences.yaml to turn on ratings"}
