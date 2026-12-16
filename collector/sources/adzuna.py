"""Adzuna's official API. Its descriptions are only the first few lines."""
import math
import os
import time

import requests

from ..geo import places
from ..normalize import Job, annual, clean, job_type, to_text
from . import read, session


def ready():
    return bool(os.environ.get("ADZUNA_APP_ID") and os.environ.get("ADZUNA_APP_KEY"))


def fetch(trip):
    from .boards import is_remote, titles
    s, jobs = session(), {}
    country = next((p.country for p in places(str(trip.prefs["country"]))), "US").lower()
    for title in titles(trip.prefs):
        for where in trip.prefs["search_locations"] or ["", *trip.prefs["also_search"]]:
            remote = is_remote(where)
            for page in range(1, 5 if trip.backfill else 3):
                params = {"app_id": os.environ["ADZUNA_APP_ID"], "app_key": os.environ["ADZUNA_APP_KEY"], "results_per_page": 50, "sort_by": "date",
                          "what_phrase": title}
                if oldest := trip.prefs["max_age_days"] if trip.backfill else math.ceil(trip.hours / 24):
                    params["max_days_old"] = oldest
                if remote:
                    params["what_and"] = "remote"
                elif where:
                    params["where"] = where
                try:
                    found = read(s.get(f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}", params=params, timeout=40))["results"]
                except requests.RequestException as err:  # its message can hold the key, so only name it
                    trip.problem("adzuna", f"{title}: couldn't connect ({type(err).__name__})")
                    break
                except Exception as err:
                    trip.problem("adzuna", f"{title}: {err}")
                    break
                for j in found:
                    guess = str(j.get("salary_is_predicted")) == "1"  # Adzuna's own estimate, not the employer's
                    jobs[j["id"]] = Job(
                        source="adzuna", source_job_id=str(j["id"]), url=j["redirect_url"], company=clean((j.get("company") or {}).get("display_name")),
                        title=clean(to_text(j["title"])), location=", ".join(reversed((j.get("location") or {}).get("area") or [])), description=to_text(j.get("description")),
                        job_type=job_type(f"{j.get('contract_type') or ''} {j.get('contract_time') or ''}"),
                        salary_min=None if guess else annual(j.get("salary_min"), "year"), salary_max=None if guess else annual(j.get("salary_max"), "year"),
                        salary_currency="" if guess else {"us": "USD", "gb": "GBP", "ca": "CAD"}.get(country, ""), date_posted=(j.get("created") or "")[:10],
                    )
                time.sleep(1)
                if len(found) < 50:
                    break
    return list(jobs.values())
