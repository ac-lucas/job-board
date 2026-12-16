"""Apple's own careers site. Its pages carry their data as JSON, so no browser is needed."""
import json
import re
import time

from ..filters import title_ok
from ..normalize import Job, clean, job_type, to_text
from . import Blocked, each_company
from .boards import titles

SITE = "https://jobs.apple.com/en-us"
TOO_BROAD = 200  # "design engineer" matches every chip and hardware team


def fetch(trip):
    return each_company(trip, "apple", lambda s, c: _company(s, c, trip.prefs), pause=2)


def _page(s, path, **params):
    time.sleep(1.5)
    r = s.get(SITE + path, params=params, timeout=40)
    found = re.search(r'__staticRouterHydrationData = JSON\.parse\((".*?")\);', r.text, re.S)
    if not found:
        raise Blocked(f"refused the request ({r.status_code})") if r.status_code in (401, 403, 429) else ValueError(f"the page has changed ({r.status_code})")
    return json.loads(json.loads(found[1]))["loaderData"]


def _company(s, company, prefs):
    found = {}
    for title in dict.fromkeys([*company.get("titles", []), *titles(prefs)]):
        page, total = 1, 1
        while (page - 1) * 20 < total <= TOO_BROAD:
            result = _page(s, "/search", search=f'"{title}"', page=page)["search"]
            total = result["totalRecords"]
            if total <= TOO_BROAD:
                found |= {j["positionId"]: j for j in result["searchResults"]}  # one entry per city
            page += 1
    jobs = []
    for number, j in found.items():
        if not title_ok(j["postingTitle"], prefs, company["name"]):
            continue
        path = f"/details/{number}/{j['transformedPostingTitle']}"
        info = _page(s, path)["jobDetails"]["jobsData"]
        text = "\n\n".join(f"{f'## {name}' if name else ''}\n\n{to_text(info[key].replace(chr(10), '<br>'))}" for name, key in (
            ("", "jobSummary"), ("Description", "description"), ("Responsibilities", "responsibilities"),
            ("Minimum qualifications", "minimumQualifications"), ("Preferred qualifications", "preferredQualifications")) if info.get(key))
        footers = {(x["name"], to_text(x["content"])): 1 for f in info.get("postingFooters") or [] for x in (f.get("localizations") or {}).get("en_US", [])}
        text += "".join(f"\n\n## {name}\n\n{content}" for name, content in footers if "pay" in name.lower())
        jobs.append(Job(
            source="apple", source_job_id=number, url=SITE + path, company=company["name"], title=clean(j["postingTitle"]),
            location="; ".join(dict.fromkeys(", ".join(dict.fromkeys(filter(None, (p.get("city"), p.get("stateProvince"), p.get("countryName"))))) for p in info["locations"])),
            description=text.strip(), mode_hint="remote" if info.get("homeOffice") else "",
            job_type=job_type(info.get("jobType")) or ("fulltime" if (info.get("standardWeeklyHours") or 0) >= 35 else ""),
            date_posted=(info.get("postingDateMeta") or info.get("postDateInGMT") or "")[:10],
        ))
    return jobs
