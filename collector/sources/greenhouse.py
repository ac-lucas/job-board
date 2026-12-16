from ..geo import places
from ..normalize import Job, clean, to_text
from . import each_company, read


def fetch(trip):
    return each_company(trip, "greenhouse", _company)


def _company(s, company):
    data = read(s.get(f"https://boards-api.greenhouse.io/v1/boards/{company['token']}/jobs", params={"content": "true"}, timeout=40))
    return [Job(
        source="greenhouse", source_job_id=str(j["id"]), url=j["absolute_url"], company=company["name"], title=clean(j["title"]),
        location=_location(j), description=to_text(j.get("content")),
        date_posted=(j.get("first_published") or j.get("updated_at") or "")[:10],
    ) for j in data["jobs"]]


def _location(j):
    """Some companies put "Hybrid" where the city goes, and the city in a field of their own."""
    said = clean((j.get("location") or {}).get("name"))
    if not places(said):
        for field in j.get("metadata") or []:
            if "location" in (field.get("name") or "").lower() and field.get("value"):
                value = field["value"]
                cities = "; ".join(map(str, value)) if isinstance(value, list) else str(value)
                if places(cities):
                    return f"{cities} ({said})" if said else cities
    return said
