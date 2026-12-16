from datetime import datetime, timezone

from ..normalize import Job, annual, clean, job_type, to_text
from . import each_company, read

MODES = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite"}


def fetch(trip):
    return each_company(trip, "lever", _company)


def _company(s, company):
    host = "api.eu.lever.co" if company.get("region") == "eu" else "api.lever.co"
    jobs = []
    for j in read(s.get(f"https://{host}/v0/postings/{company['token']}", params={"mode": "json"}, timeout=40)):
        about = j.get("categories") or {}
        pay = j.get("salaryRange") or {}
        per = (pay.get("interval") or "per-year-salary").removeprefix("per-").split("-")[0]
        body = [j.get("description") or ""] + [f"<h3>{x['text']}</h3><ul>{x['content']}</ul>" for x in j.get("lists") or []] + [j.get("additional") or ""]
        jobs.append(Job(
            source="lever", source_job_id=j["id"], url=j["hostedUrl"], company=company["name"], title=clean(j["text"]),
            location="; ".join(about.get("allLocations") or filter(None, [about.get("location")])), description=to_text("".join(body)),
            mode_hint=MODES.get((j.get("workplaceType") or "").lower(), ""), job_type=job_type(about.get("commitment")),
            salary_min=annual(pay.get("min"), per), salary_max=annual(pay.get("max"), per), salary_currency=pay.get("currency") or "", salary_interval=per if pay else "",
            date_posted=datetime.fromtimestamp(j["createdAt"] / 1000, timezone.utc).date().isoformat(),
        ))
    return jobs
