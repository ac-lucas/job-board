"""Ranks jobs for the Recommended section: how well the work fits, where it is, and the industry."""
from . import normalize as n
from .geo import big_city, places

FIT, PLACE, INDUSTRY = 50, 30, 20  # out of 100


def place_share(job, wanted, big_cities):
    """→ 0 to 1. Remote and the places you named count fully, bigger cities most of the way."""
    named = [p for text in wanted for p in places(text)]
    here = places(job["location"])
    if job["work_mode"] == "remote" and any(w.strip().lower() == "remote" for w in wanted):
        return 1
    if any(p.country == w.country and p.state == w.state and w.city in ("", p.city) for p in here for w in named if w.state or w.city):
        return 1
    if big_cities and any(big_city(p) for p in here):
        return 0.7
    return 0.4 if not here else 0.2


def industry(job, industries):
    """The preferred industry Claude saw, or the one whose list names this company."""
    if job["score_industry"] in industries:
        return job["score_industry"]
    key = n.company_key(job["company"])
    return next((name for name, companies in industries.items() if key in {n.company_key(c) for c in companies or []}), "")


def match(job, wants):
    """→ (0 to 100, preferred industry or ""). Without a rating from Claude the fit counts as average."""
    if n.company_key(job["company"]) in {n.company_key(c) for c in wants["never"]}:
        return 0, ""
    found = industry(job, wants["industries"])
    fit = job["score"] if job["score"] is not None else 5
    return round(FIT * fit / 10 + PLACE * place_share(job, wants["places"], wants["big_cities"]) + (INDUSTRY if found else 0)), found
