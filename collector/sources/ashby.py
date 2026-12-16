from ..normalize import Job, annual, clean, job_type, to_text
from . import each_company, read

TYPES = {"FullTime": "fulltime", "PartTime": "parttime", "Intern": "internship", "Contract": "contract", "Temporary": "temporary"}


def fetch(trip):
    return each_company(trip, "ashby", _company)


def _company(s, company):
    data = read(s.get(f"https://api.ashbyhq.com/posting-api/job-board/{company['token']}", params={"includeCompensation": "true"}, timeout=40))
    jobs = []
    for j in data["jobs"]:
        if j.get("isListed") is False:
            continue
        pay = next((c for c in (j.get("compensation") or {}).get("summaryComponents") or [] if c.get("compensationType") == "Salary"), {})
        per = (pay.get("interval") or "1 YEAR").split()[-1].lower()
        mode = (j.get("workplaceType") or "").lower().replace("-", "")
        jobs.append(Job(
            source="ashby", source_job_id=j["id"], url=j["jobUrl"], company=company["name"], title=clean(j["title"]),
            location="; ".join(filter(None, [j.get("location"), *(x.get("location") for x in j.get("secondaryLocations") or [])])),
            description=to_text(j.get("descriptionHtml")), mode_hint=mode if mode in ("remote", "hybrid", "onsite") else "remote" if j.get("isRemote") else "",
            job_type=TYPES.get(j.get("employmentType")) or job_type(j.get("employmentType")),
            salary_min=annual(pay.get("minValue"), per), salary_max=annual(pay.get("maxValue"), per),
            salary_currency=pay.get("currencyCode") or "", salary_interval=per if pay else "", date_posted=(j.get("publishedAt") or "")[:10],
        ))
    return jobs
