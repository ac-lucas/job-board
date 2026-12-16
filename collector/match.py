"""Weighs how well the work fits, where it is, and the industry into one number out of 100."""
from . import facts as read, normalize as n
from .geo import big_city, places
from .score import pattern

FIT, PLACE, INDUSTRY = 50, 30, 20  # out of 100
MENTIONS = 5  # of an industry's words, before a company nobody listed counts as being in it


def place_share(job, wanted, big_cities):
    """→ 0 to 1. Remote and the places you named count fully, bigger cities most of the way."""
    named = [p for text in wanted for p in places(text)]
    here = places(job["location"])
    if job["work_mode"] == "remote" and not read.of(job).get("lives") and any(w.strip().lower() == "remote" for w in wanted):
        return 1
    if any(p.country == w.country and p.state == w.state and w.city in ("", p.city) for p in here for w in named if w.state or w.city):
        return 1
    if big_cities and any(big_city(p) for p in here):
        return 0.7
    return 0.4 if not here else 0.2


def industry(job, wants):
    """The preferred industry whose list names this company, or whose words fill the posting, or ""."""
    key = n.company_key(job["company"])
    for name, companies in wants["industries"].items():
        if key in {n.company_key(c) for c in companies or []}:
            return name
    for name, words in wants["industry_words"].items():
        words = pattern(tuple(words))
        if words.search(f"{job['title']} {job['company']}") or len(words.findall(job["description"] or "")) >= MENTIONS:
            return name
    return ""


def match(job, wants, fit):
    """→ (0 to 100, preferred industry or ""). A job that isn't rated yet counts as average."""
    if n.company_key(job["company"]) in {n.company_key(c) for c in wants["never"]}:
        return 0, ""
    found = industry(job, wants)
    return round(FIT * (4 if fit is None else fit) / 10 + PLACE * place_share(job, wants["places"], wants["big_cities"]) + (INDUSTRY if found else 0)), found
