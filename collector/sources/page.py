"""Small companies that list openings as plain links on one page, with no dates or descriptions.

Its entry in companies.yaml says where: url, links (a CSS selector for the job links), and
proof (words that are always on the page, so no links means nothing is open)."""
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..normalize import Job, clean
from . import Blocked, each_company


def fetch(trip):
    return each_company(trip, "page", _company)


def _company(s, company):
    r = s.get(company["url"], timeout=40)
    if not r.ok:
        raise Blocked(f"refused the request ({r.status_code})")
    return openings(r.text, company)


def openings(markup, company):
    page = BeautifulSoup(markup, "html.parser")
    links = [a for a in page.select(company["links"]) if a.get("href")]
    if not links and company["proof"] not in clean(page.get_text(" ")):
        raise ValueError("the careers page has changed")
    jobs = []
    for a in links:
        title, *where = [t for t in (clean(x.get_text()) for x in a.find_all("span")) if t] or [clean(a.get_text())]
        url = urljoin(company["url"], a["href"])
        jobs.append(Job(source="page", source_job_id=url, url=url, company=company["name"], title=title, location=", ".join(where)))
    return jobs
