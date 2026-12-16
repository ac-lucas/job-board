"""The big job boards, through JobSpy. Never signed in, one search at a time."""
import logging
import random
import re
import time

from ..geo import places
from ..normalize import Job, annual, clean, job_type, to_text

logging.getLogger("jobspy").addHandler(logging.NullHandler())  # its errors come back with the results
logging.getLogger("jobspy").propagate = False
BACKFILL = [24, 72, 168, 336, 720, None]  # hours, then any age. Each wider search reaches jobs the last one's cap cut off


# LinkedIn cuts visitors off early, and every description is another request.
CAREFUL = {"linkedin": {"results": 25, "pause": (30, 45)}}


def titles(prefs):
    """Search words: search_titles, or titles_include with any pattern symbols removed."""
    return prefs["search_titles"] or list(dict.fromkeys(clean(re.sub(r"[^\w\s/&-]", " ", re.sub(r"\([^)]*\)\?|\\\w", " ", t))) for t in prefs["titles_include"]))


def is_remote(where):
    return bool(re.fullmatch(r"\s*remote\b.*", where or "", re.I))


def fetch(trip, site):
    from jobspy import scrape_jobs
    prefs, jobs, failures = trip.prefs, {}, 0
    country = next((p.country for p in places(str(prefs["country"]))), "US")
    country_name = {"US": "USA", "GB": "UK"}.get(country, str(prefs["country"]))
    oldest = prefs["max_age_days"]  # older posts on a board can't be confirmed as open, so don't ask for them
    backfill = [h for h in BACKFILL if not oldest or (h and h <= oldest * 24)] or [oldest * 24]
    for title in titles(prefs):
        for where in prefs["search_locations"] or ["", *prefs["also_search"]]:
            for hours in backfill if trip.backfill else [trip.hours]:
                remote = is_remote(where)
                # Indeed takes only one of hours_old, job_type+is_remote and easy_apply, so
                # send hours_old alone and let our own filters do the rest. "remote" goes in the words.
                search = dict(site_name=site, search_term=f"{title} remote" if remote else title, location=country_name if remote or not where else where,
                              hours_old=hours, results_wanted=min(prefs["results_per_search"], CAREFUL.get(site, {}).get("results", 1000)), country_indeed=country_name, description_format="html",
                              fetch_description=True, verbose=0)
                if site == "google":
                    since = "" if not hours else "since yesterday" if hours <= 24 else "in the last 3 days" if hours <= 72 else "in the last week" if hours <= 168 else "in the last month"
                    search["google_search_term"] = f"{title} jobs {'remote' if remote else 'near ' + (where or country_name)} {since}".strip()
                label = f"“{title}”{' in ' + where if where else ''}"
                try:
                    table = scrape_jobs(**search)
                    error = table.attrs.get("errors", {}).get(site)
                except Exception as err:
                    table, error = None, f"{type(err).__name__}: {err}"
                for row in table.to_dict("records") if table is not None else []:
                    job = _job(site, row)
                    if job:
                        jobs[job.source_job_id] = job
                if error:
                    error = "asked us to slow down" if "429" in error else error
                    trip.problem(site, f"{label}: {clean(error)[:200]}")
                    failures += 1
                    if failures >= 2:  # it's blocking us, so stop asking
                        trip.problem(site, "stopped after two failures, will try again next run")
                        return list(jobs.values())
                else:
                    failures = 0
                time.sleep(random.uniform(*CAREFUL.get(site, {}).get("pause", (3, 7))))
    return list(jobs.values())


def _job(site, row):
    row = {k: None if v != v else v for k, v in row.items()}  # pandas marks empty cells with NaN
    if not row.get("title") or not row.get("job_url"):
        return None
    per = row.get("interval") or ""
    company = clean(row.get("company"))
    if len(company) > 50:  # "Underdog: Verified engineers. Interview-ready. …"
        company = re.split(r":\s|\s[|–—-]\s", company)[0]
    posted = row.get("date_posted")
    return Job(
        source=site, source_job_id=str(row.get("id") or row["job_url"]), url=row["job_url"], company=company, title=clean(row["title"]),
        location=clean(row.get("location")), description=to_text(row.get("description")), mode_hint="remote" if row.get("is_remote") in (True, 1) else "",
        job_type=job_type(row.get("job_type")), salary_min=annual(row.get("min_amount"), per), salary_max=annual(row.get("max_amount"), per),
        salary_currency=row.get("currency") or "", salary_interval=per, date_posted=str(posted)[:10] if posted else "",
    )
