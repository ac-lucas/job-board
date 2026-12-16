"""What Claude found when it read a posting. It wins over our own rules, which only look for patterns."""
import json

from . import normalize as n
from .config import SettingsError

KINDS = {"mode": str, "days": int, "years": int, "location": str, "low": int, "high": int, "lives": str, "skip": str}


def of(job):
    return json.loads(dict(job).get("ai_facts") or "{}")


def check(facts):
    """→ the facts as stored, or SettingsError. None means the posting doesn't say."""
    for name, value in facts.items():
        if name not in KINDS or not (value is None or type(value) is KINDS[name]):
            raise SettingsError(f"Facts are {', '.join(KINDS)}. This one can't be used: {name}: {value}")
    if facts.get("mode") not in (None, "", "remote", "hybrid", "onsite"):
        raise SettingsError(f"mode is remote, hybrid, onsite, or blank when the posting doesn't say: {facts['mode']}")
    return json.dumps(facts) if facts else None


def years(job):
    known = of(job)
    return known["years"] if "years" in known else n.years_asked(job["description"])


def days(job):
    known = of(job)
    if job["work_mode"] != "hybrid":
        return None
    return known["days"] if "days" in known else n.office_days(job["description"])


def unproven(job):
    """Called remote by a job board, while the posting itself never mentions it."""
    return job["work_mode"] == "remote" and "mode" not in of(job) and bool(job["description"]) and "remote" not in f"{job['title']} {job['description']}".lower()
