import re
import time
from datetime import date, timedelta

from ..filters import title_ok
from ..normalize import Job, clean, job_type, to_text
from . import each_company, read
from .boards import titles


def fetch(trip):
    return each_company(trip, "workday", lambda s, c: _company(s, c, trip.prefs), pause=2)


def _company(s, company, prefs):
    site = f"https://{company['host']}.myworkdayjobs.com"
    base = f"{site}/wday/cxs/{company['tenant']}/{company['site']}"
    found = {}
    for title in titles(prefs):
        offset, total = 0, 1
        while offset < min(total, 200):  # best matches come first
            page = read(s.post(f"{base}/jobs", json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": title}, timeout=40))
            total = page.get("total") or total  # only the first page gives the total
            if not page.get("jobPostings"):
                break
            found |= {j.get("externalPath"): j for j in page["jobPostings"]}
            offset += 20
            time.sleep(1)
    jobs = []
    for j in found.values():
        if not j.get("title") or not j.get("externalPath"):
            continue
        job = Job(
            source="workday", source_job_id=f"{company['tenant']}:{(j.get('bulletFields') or [j['externalPath']])[0]}", url=f"{site}/{company['site']}{j['externalPath']}",
            company=company["name"], title=clean(j["title"]), location=clean(j.get("locationsText")), date_posted=_posted(j.get("postedOn")),
        )
        if title_ok(job.title, prefs, company["name"]):  # the description takes another request
            time.sleep(1)
            info = read(s.get(base + j["externalPath"], timeout=40))["jobPostingInfo"]
            job.description = to_text(info.get("jobDescription"))
            job.location = "; ".join(filter(None, [info.get("location"), *(info.get("additionalLocations") or [])])) or job.location
            job.job_type = job_type(info.get("timeType"))
            remote = (info.get("remoteType") or "").lower()
            job.mode_hint = "hybrid" if "hybrid" in remote or "flex" in remote else "remote" if "remote" in remote else "onsite" if "site" in remote or "office" in remote else ""
            job.date_posted = (info.get("startDate") or job.date_posted)[:10]
        jobs.append(job)
    return jobs


def _posted(text):
    """"Posted 3 Days Ago" → a date. "30+ Days Ago" counts as 31."""
    text = (text or "").lower()
    days = 0 if "today" in text else 1 if "yesterday" in text else int(m[1]) + ("+" in text) if (m := re.search(r"(\d+)", text)) else None
    return "" if days is None else (date.today() - timedelta(days=days)).isoformat()
