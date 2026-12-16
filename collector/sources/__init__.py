"""Every source is a function that takes a Trip and returns a list of Job.

A source reports trouble with trip.problem() and carries on, so one blocked
site never costs the rest of the run.
"""
import time
from dataclasses import dataclass, field

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry


@dataclass
class Trip:
    prefs: dict
    companies: list
    backfill: bool = False
    hours: int = 24  # how far back to look: longer after days without a run
    problems: dict = field(default_factory=dict)  # source → [what went wrong]
    complete: set = field(default_factory=set)  # (source, company) whose whole list was read

    def problem(self, source, message):
        self.problems.setdefault(source, []).append(message)


class Blocked(Exception):
    pass


def session():
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) job-board/1.0"
    s.mount("https://", HTTPAdapter(max_retries=Retry(total=2, backoff_factor=1, status_forcelist=[500, 502, 503, 504], allowed_methods=None, raise_on_status=False)))
    return s


def read(response):
    """The JSON in a response, or an error that says plainly what happened."""
    kind = response.headers.get("content-type", "")
    if response.status_code == 404:
        raise ValueError("not found. Check its entry in companies.yaml")
    if response.status_code in (401, 403, 429) or (response.ok and "html" in kind):
        raise Blocked("blocked by a security check" if "html" in kind else f"refused the request ({response.status_code})")
    if not response.ok:
        raise ValueError(f"server error {response.status_code}")
    return response.json()


def each_company(trip, source, fetch, pause=0.5):
    """Runs fetch(session, company) for every company on this system."""
    jobs, s = [], session()
    for company in (c for c in trip.companies if c["ats"] == source):
        try:
            jobs += fetch(s, company)
            trip.complete.add((source, company["name"]))
        except requests.RequestException as err:
            trip.problem(source, f"{company['name']}: couldn't connect ({type(err).__name__})")
        except Exception as err:  # a changed format included
            trip.problem(source, f"{company['name']}: {err}" if isinstance(err, (ValueError, Blocked)) else f"{company['name']}: unexpected data ({type(err).__name__}: {err})")
        time.sleep(pause)
    return jobs


def all_sources(trip):
    """→ {name: function}. Job boards get one each, so they fail separately."""
    from functools import partial

    from . import adzuna, apple, ashby, boards, greenhouse, lever, page, smartrecruiters, workday
    systems = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "smartrecruiters": smartrecruiters, "workday": workday, "apple": apple, "page": page}
    used = {c["ats"] for c in trip.companies}
    found = {name: module.fetch for name, module in systems.items() if name in used}
    found |= {site: partial(boards.fetch, site=site) for site in trip.prefs["job_boards"]}
    if adzuna.ready():
        found["adzuna"] = adzuna.fetch
    return found
