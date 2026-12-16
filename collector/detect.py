"""Works out which hiring system a careers page uses and adds it to companies.yaml."""
import re
from urllib.parse import unquote, urlparse

import requests

from .config import ROOT, SettingsError, load_companies
from .sources import Blocked, read, session

SLUG = r"([A-Za-z0-9][\w.%-]*)"
PATTERNS = [
    ("greenhouse", rf"greenhouse\.io/embed/job_(?:board|app)(?:/js)?\?(?:[^\"'\s]*&(?:amp;)?)?for={SLUG}"),
    ("greenhouse", rf"boards-api\.greenhouse\.io/v1/boards/{SLUG}"),
    ("greenhouse", rf"(?:job-)?boards\.greenhouse\.io/(?!embed\b|v1\b){SLUG}"),
    ("lever-eu", rf"jobs\.eu\.lever\.co/{SLUG}"),
    ("lever", rf"(?:jobs\.lever\.co|api\.lever\.co/v0/postings)/{SLUG}"),
    ("ashby", rf"(?:jobs\.ashbyhq\.com|api\.ashbyhq\.com/posting-api/job-board)/(?!_next\b){SLUG}"),
    ("smartrecruiters", rf"(?:careers|jobs)\.smartrecruiters\.com/(?!oneclick-ui\b|sr-jobs\b){SLUG}"),
    ("smartrecruiters", rf"api\.smartrecruiters\.com/v1/companies/{SLUG}"),
]
WORKDAY = re.compile(r"([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:wday/cxs/[\w-]+/)?(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)")


def candidates(text):
    """Every hiring system mentioned in an address or page, most likely first."""
    found = []
    for ats, pattern in PATTERNS:
        for token in re.findall(pattern, text):
            entry = {"ats": ats.removesuffix("-eu"), "token": unquote(token).rstrip(".")}
            found.append(entry | ({"region": "eu"} if ats == "lever-eu" else {}))
    found += [{"ats": "workday", "tenant": t, "host": f"{t}.{n}", "site": site} for t, n, site in WORKDAY.findall(text) if site not in ("wday", "favicon")]
    return [c for i, c in enumerate(found) if c not in found[:i]]


def count_jobs(s, c):
    """How many open jobs the entry gives. Raises if it isn't real."""
    t = c.get("token")
    if c["ats"] == "greenhouse":
        return len(read(s.get(f"https://boards-api.greenhouse.io/v1/boards/{t}/jobs", timeout=20))["jobs"])
    if c["ats"] == "lever":
        return len(read(s.get(f"https://api.{'eu.' if c.get('region') else ''}lever.co/v0/postings/{t}?mode=json", timeout=20)))
    if c["ats"] == "ashby":
        return len(read(s.get(f"https://api.ashbyhq.com/posting-api/job-board/{t}", timeout=20))["jobs"])
    if c["ats"] == "smartrecruiters":  # answers 0 for companies that don't exist
        return read(s.get(f"https://api.smartrecruiters.com/v1/companies/{t}/postings?limit=1", timeout=20))["totalFound"]
    url = f"https://{c['host']}.myworkdayjobs.com/wday/cxs/{c['tenant']}/{c['site']}/jobs"
    return read(s.post(url, json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}, timeout=20))["total"]


def add(url, name=None):
    url = url if "://" in url else f"https://{url}"
    s, text, why = session(), url, ""
    if not candidates(url):
        try:
            page = s.get(url, timeout=25)
            text = f"{page.url}\n{page.text}"
            why = "" if page.ok else f" The page answered with error {page.status_code}."
        except requests.RequestException as err:
            why = f" The page couldn't be opened ({type(err).__name__})."
    options, guessed = candidates(text), False
    host = urlparse(url).hostname or ""
    word = re.sub(r"^(?:www|careers|jobs)\.", "", host).split(".")[0]
    if not options:
        guessed, options = True, [{"ats": ats, "token": word} for ats in ("greenhouse", "ashby", "lever")]
    blocked = None
    for c in options:
        try:
            total = count_jobs(s, c)
        except Blocked:
            blocked = blocked or c
            continue
        except (ValueError, KeyError, TypeError, requests.RequestException):
            continue
        if total or not guessed and c["ats"] != "smartrecruiters":
            return _append(c, name or _name(s, c) or word.capitalize(), total, guessed)
    if blocked and not guessed:
        raise SettingsError(f"That company uses {blocked['ats'].capitalize()}, but its site blocked the request. Try again later, or leave it out: its jobs may still turn up through the job boards.")
    raise SettingsError(f"Couldn't find a supported hiring system there.{why} Open one of the company's job posts and try that address instead.")


def _name(s, c):
    if c["ats"] == "greenhouse":
        try:
            return read(s.get(f"https://boards-api.greenhouse.io/v1/boards/{c['token']}", timeout=20)).get("name")
        except (ValueError, Blocked, requests.RequestException):
            return None
    return (c.get("token") or c["tenant"]).replace("-", " ").title() if c.get("token", "x").islower() else c.get("token")


def _append(c, name, total, guessed):
    for known in load_companies():
        if all(known.get(k) == v for k, v in c.items()):
            print(f"{known['name']} is already in companies.yaml.")
            return
    quoted = lambda v: v if re.fullmatch(r"[A-Za-z][\w.-]*", v) and v.lower() not in ("yes", "no", "on", "off", "true", "false", "null") else '"' + v.replace('"', "") + '"'
    line = "- {" + ", ".join(f"{k}: {quoted(str(v))}" for k, v in {"name": name, **c}.items()) + "}"
    path = ROOT / "companies.yaml"
    path.write_text(path.read_text().rstrip("\n") + "\n" + line + "\n")
    print(f"Added {name} ({c['ats']}, {total} open jobs) to companies.yaml.")
    if guessed:
        print("The page didn't say which system it uses, so this is a match on the company's name. Check it's the right company.")
