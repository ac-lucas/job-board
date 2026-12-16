import time

from ..filters import title_ok
from ..normalize import Job, clean, job_type, to_text
from . import each_company, read
from .boards import titles


def fetch(trip):
    return each_company(trip, "smartrecruiters", lambda s, c: _company(s, c, trip.prefs))


def _company(s, company, prefs):
    base = f"https://api.smartrecruiters.com/v1/companies/{company['token']}/postings"
    found = {}
    for title in [*titles(prefs), *(["designer", "design"] if company["titles"] else [])]:  # its own titles are patterns, so search wide
        offset, total = 0, 1
        while offset < min(total, 1000):
            page = read(s.get(base, params={"q": title, "limit": 100, "offset": offset}, timeout=40))
            found |= {j["id"]: j for j in page["content"]}
            total = page["totalFound"]
            offset += 100
            time.sleep(0.5)
    jobs = []
    for j in found.values():
        where = j.get("location") or {}
        job = Job(
            source="smartrecruiters", source_job_id=j["id"], url=f"https://jobs.smartrecruiters.com/{company['token']}/{j['id']}", company=company["name"],
            title=clean(j["name"]), location=", ".join(filter(None, (p.strip().title() if p.isupper() and len(p.strip()) > 3 else p.strip() for p in (where.get("fullLocation") or where.get("city") or "").split(",")))),
            mode_hint="hybrid" if where.get("hybrid") else "remote" if where.get("remote") else "",
            job_type=job_type((j.get("typeOfEmployment") or {}).get("label")), date_posted=(j.get("releasedDate") or "")[:10],
        )
        if title_ok(job.title, prefs, company["name"]):  # the description takes another request
            time.sleep(0.3)
            sections = ((read(s.get(f"{base}/{j['id']}", timeout=40)).get("jobAd") or {}).get("sections") or {}).values()
            job.description = to_text("".join(f"<h3>{x.get('title') or ''}</h3>{x['text']}" for x in sections if x.get("text")))
        jobs.append(job)
    return jobs
