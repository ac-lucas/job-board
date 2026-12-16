"""The strict filters, driven by preferences.yaml. Every rejection keeps its reasons."""
import re
from datetime import date

from . import facts as read, normalize as n
from .geo import miles, places
from .score import found

NEAR = 25  # miles around each place in search_locations


def title_ok(title, prefs, company=""):
    extra = prefs.get("company_titles", {}).get(n.company_key(company), [])
    return any(re.search(p, title, re.I) for p in [*prefs["titles_include"], *extra])


def _has(word, text):
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.I)


def derive(job):
    """Adds what we work out ourselves to a stored job."""
    mode = n.work_mode(job["title"], job["location"], job["description"], job["mode_hint"])
    facts = {"work_mode": mode, "is_remote": int(mode == "remote"), "seniority": n.seniority(job["title"], job["description"])}
    if not job["salary_min"] and not job["salary_max"] and (found := n.salary_from_text(job["description"])):
        facts.update(zip(("salary_min", "salary_max", "salary_currency"), found))
    in_title = n.job_type(job["title"])
    if in_title and in_title != "fulltime":  # a title only ever says so when it's unusual
        facts["job_type"] = in_title
    elif n.is_contract(job["description"]):  # boards often call these full-time
        facts["job_type"] = "contract"
    known = read.of(job)
    facts |= {column: known[name] or "" for name, column in (("mode", "work_mode"), ("location", "location")) if name in known}
    facts |= {f"salary_{end}": known[name] for name, end in (("low", "min"), ("high", "max")) if name in known}
    return facts | {"is_remote": int(facts["work_mode"] == "remote")}


def _distance(job, prefs):
    """→ a reason when every place this job names is out of reach, else None."""
    wanted = [p for text in prefs["search_locations"] for p in places(text)]
    home = next(iter(places(prefs["home_location"])), None) if prefs["commute_radius_miles"] else None
    if not home and not any(p.state or p.city for p in wanted):
        return None
    named = [p for p in places(job["location"]) if p.state or p.city]
    if not named:
        return None  # just a country, or nothing: can't tell
    nearest = None
    for p in named:
        if not p.city:  # just a state
            if any(w.state == p.state for w in (*wanted, *([home] if home else []))):
                return None
            continue
        for w in wanted:
            if (w.city and miles(p, w) <= NEAR) or (not w.city and w.state and w.state == p.state):
                return None
        if home and home.city:
            away = miles(p, home)
            if away <= prefs["commute_radius_miles"]:
                return None
            nearest = min(away, nearest) if nearest is not None else away
    return f"Too far: {job['location']}" + (f" ({nearest:,.0f} miles)" if nearest is not None else "")


def on_list(company, names):
    """Is this company on the list? "Acme*" also covers "Acme Studios"."""
    key = n.company_key(company)
    return bool(key) and any(f"{key} ".startswith(n.company_key(c[:-1]) + " ") if c.endswith("*") else key == n.company_key(c) for c in names)


def red_flag(company, prefs, layoff, said):
    """What to warn about on a company that's shown in spite of its layoffs, or None."""
    limit = prefs["max_layoff_percent"]
    if on_list(company, prefs["flag_layoffs"]):
        return said or "Layoffs in recent years"
    return said if limit and layoff and layoff[0] * 100 >= limit else None


def check(job, prefs, today=None, still_open=False, layoff=None):
    """→ a list of (kind, reason). Empty means the job passes.
    still_open: the company's own page listed it when it was last checked.
    layoff: the company's biggest one, as (share of staff, date)."""
    today = today or date.today()
    title, text = job["title"], job["description"] or ""
    if not title_ok(title, prefs, job["company"]):
        return [("title", "Title isn't one of yours")]
    no = []
    if hit := next((p for p in prefs["titles_exclude"] if re.search(p, title, re.I)), None):
        no.append(("title", f"Title has “{hit}”"))
    for pattern, words in prefs["title_needs"].items():
        if len(text) > 600 and re.search(pattern, title, re.I) and not any(_has(w, text) for w in words):
            no.append(("title", f"“{pattern}” job that doesn't mention {', '.join(words[:4])}…"))
            break
    company = n.company_key(job["company"])
    for why, names in prefs["company_blocklist"].items():
        if on_list(job["company"], names):
            no.append(("company", why))
    limit = prefs["max_layoff_percent"]
    if limit and layoff and layoff[0] * 100 >= limit and company not in prefs.get("tracked", ()) and not on_list(job["company"], prefs["flag_layoffs"]):
        no.append(("layoffs", f"Laid off {layoff[0]:.0%} in {date.fromisoformat(layoff[1]):%B %Y}, says Layoffs.fyi"))

    if prefs["no_startups"] and company not in prefs.get("tracked", ()) and company not in prefs["not_startups"] and (sign := n.startup_sign(title, text)):
        no.append(("startup", f"Startup, going by “{sign}”"))

    for name, topic in prefs["fit"]["dislikes"].items():
        if topic["hide"] and found(topic, title, text):
            no.append(("dislike", name))

    if prefs["no_consulting"] and company not in prefs.get("tracked", ()) and (sign := n.consulting_sign(title, text)):
        no.append(("consulting", f"Consulting, going by “{sign}”"))

    if why := read.of(job).get("skip"):
        no.append(("read", why))

    # Where it is
    home_country = next((p.country for p in places(str(prefs["country"]))), "US")
    named = {p.country for p in places(job["location"]) if p.country}
    mode = job["work_mode"]
    if prefs["country"] and named and not named & {home_country, "*"}:
        no.append(("place", f"Outside your country: {job['location']}"))
    elif mode == "remote":
        if not prefs["remote_ok"]:
            no.append(("mode", "Remote"))
        needed = n.must_be_in(text)
        home = next(iter(places(prefs["home_location"])), None)
        if needed and home and home.state and all(p.state or p.country != home_country for p in needed) and home.state not in {p.state for p in needed}:
            no.append(("place", "Remote, but you have to live in " + ", ".join(dict.fromkeys(p.city or p.state or p.country for p in needed))))
    else:
        if mode and not prefs[f"{mode}_ok"]:
            no.append(("mode", mode.capitalize()))
        elif not mode and not prefs["hybrid_ok"] and not prefs["onsite_ok"] and any(p.city for p in places(job["location"])):
            no.append(("mode", "Not listed as remote"))
        if far := _distance(job, prefs):
            no.append(("place", far))

    # What it is
    floor = prefs["salary_min_annual"]
    top = job["salary_max"] or job["salary_min"]
    if floor and top and (job["salary_currency"] or "USD") == "USD" and top < floor:
        no.append(("salary", f"Pays up to ${top:,.0f}"))
    level = job["seniority"]
    if level and prefs["seniority_include"] and level not in prefs["seniority_include"]:
        no.append(("level", f"Level is {level}"))
    elif level and level in prefs["seniority_exclude"]:
        no.append(("level", f"Level is {level}"))
    if prefs["too_many_years"] and (years := read.years(job) or 0) >= prefs["too_many_years"]:
        no.append(("years", f"Wants {years} years of experience"))
    if prefs["no_drug_tests"] and (words := n.drug_test(text)):
        no.append(("drugs", f"Requires a {words.lower()}" if words.lower().endswith(("test", "screen")) else f"Mentions {words.lower()}"))
    if job["job_type"] and prefs["job_types"] and job["job_type"] not in prefs["job_types"]:
        no.append(("type", {"fulltime": "Full-time", "parttime": "Part-time"}.get(job["job_type"], job["job_type"].capitalize())))
    age = (today - date.fromisoformat(job["date_posted"] or job["first_seen_at"][:10])).days
    if prefs["too_old_days"] and age > prefs["too_old_days"]:
        no.append(("age", f"Posted {age} days ago, too long to still be hiring"))
    elif prefs["max_age_days"] and not (still_open and prefs["keep_older_if_open"]):
        if age > prefs["max_age_days"]:
            no.append(("age", f"Posted {age} days ago" + (", and nothing confirms it's still open" if prefs["keep_older_if_open"] else "")))
    if len(text) > 600:  # shorter ones are only a preview
        missing = [w for w in prefs["must_have_keywords"] if not _has(w, f"{title} {text}")]
        if missing:
            no.append(("words", "Doesn't mention " + ", ".join(missing)))
    if hits := [w for w in prefs["dealbreaker_keywords"] if _has(w, f"{title} {text}")]:
        no.append(("words", "Mentions " + ", ".join(hits)))
    return no
