"""Settings: preferences.yaml, companies.yaml, .env, and where files live."""
import os
import re
import shutil
from pathlib import Path

import yaml

from .normalize import company_key

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ENV = ROOT / ".env"

LEVELS = ["intern", "junior", "mid", "senior", "staff", "principal", "lead", "manager", "director", "executive"]
TYPES = ["fulltime", "parttime", "contract", "temporary", "internship"]
BOARDS = ["indeed", "linkedin", "google", "zip_recruiter", "glassdoor"]


class SettingsError(Exception):
    """Something in a settings file needs fixing. The message says what."""


def load_env():
    if not ENV.exists():
        return
    for line in ENV.read_text().splitlines():
        name, eq, value = line.strip().partition("=")
        value = value.strip().strip("\"'")
        if eq and value and not name.startswith("#"):
            os.environ.setdefault(name.strip(), value)


def save_env(name, value):
    """Writes one setting into .env, keeping the rest of the file."""
    if not ENV.exists():
        shutil.copy(ROOT / ".env.example", ENV)
    ENV.chmod(0o600)
    lines = ENV.read_text().splitlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{name}="):
            lines[i] = f"{name}={value}"
            break
    else:
        lines.append(f"{name}={value}")
    ENV.write_text("\n".join(lines) + "\n")
    os.environ[name] = value


def _yaml(name):
    path, example = ROOT / f"{name}.yaml", ROOT / f"{name}.example.yaml"
    if not path.exists():
        shutil.copy(example, path)
        print(f"Made {path.name} from the example. Edit it to change what you get.")
    try:
        return yaml.safe_load(path.read_text()), yaml.safe_load(example.read_text())
    except yaml.YAMLError as err:
        raise SettingsError(f"{path.name} can't be read: {err}") from None


def load_prefs():
    """preferences.yaml, plus any titles companies.yaml adds for one company."""
    mine, defaults = _yaml("preferences")
    mine = mine or {}
    unknown = set(mine) - set(defaults)
    if unknown:
        raise SettingsError(f"preferences.yaml has settings that don't exist: {', '.join(sorted(unknown))}")
    prefs = check_prefs({**defaults, **mine})
    companies = load_companies()
    prefs["company_titles"] = {company_key(c["name"]): c["titles"] for c in companies if c["titles"]}
    prefs["tracked"] = {company_key(c["name"]) for c in companies}
    return prefs


def check_prefs(prefs):
    for name in ("titles_include", "titles_exclude", "search_titles", "search_locations", "also_search", "seniority_include", "seniority_exclude",
                 "job_types", "must_have_keywords", "dealbreaker_keywords", "not_startups", "flag_layoffs", "job_boards"):
        value = prefs[name] = prefs[name] or []
        if isinstance(value, str):
            prefs[name] = [value]
        elif not isinstance(value, list):
            raise SettingsError(f"{name} in preferences.yaml has to be a list, like [\"one\", \"two\"]")
        prefs[name] = [str(v) for v in prefs[name]]
    for name in ("titles_include", "titles_exclude"):
        for pattern in prefs[name]:
            try:
                re.compile(pattern)
            except re.error as err:
                raise SettingsError(f"{name} in preferences.yaml: \"{pattern}\" isn't a valid pattern ({err})") from None
    for name, allowed in (("seniority_include", LEVELS), ("seniority_exclude", LEVELS), ("job_types", TYPES), ("job_boards", BOARDS)):
        wrong = [v for v in prefs[name] if v not in allowed]
        if wrong:
            raise SettingsError(f"{name} in preferences.yaml: {', '.join(wrong)} isn't one of {', '.join(allowed)}")
    for name in ("salary_min_annual", "commute_radius_miles", "max_age_days", "too_old_days", "too_many_years", "max_layoff_percent", "notify_score", "results_per_search"):
        if prefs[name] is not None and not isinstance(prefs[name], (int, float)):
            raise SettingsError(f"{name} in preferences.yaml has to be a plain number, like 120000")
    blocked = prefs["company_blocklist"] or {}
    if not isinstance(blocked, dict):
        blocked = {"Company is on your blocklist": blocked}
    if not all(isinstance(names, list) for names in blocked.values()):
        raise SettingsError('company_blocklist in preferences.yaml has to be a list, or lists by reason, like {"Layoffs": ["Acme"]}')
    prefs["company_blocklist"] = {str(why): [str(c) for c in names] for why, names in blocked.items()}
    prefs["not_startups"] = {company_key(c) for c in prefs["not_startups"]}
    wants = prefs["recommend"] = {"places": [], "big_cities": False, "industries": {}, "industry_words": {}, "never": [], **(prefs["recommend"] or {})}
    if not isinstance(wants["industries"], dict) or not isinstance(wants["industry_words"], dict) or not isinstance(wants["places"], list) or not isinstance(wants["never"], list):
        raise SettingsError("recommend in preferences.yaml has to look like the one in preferences.example.yaml")
    needs = prefs["title_needs"] = prefs["title_needs"] or {}
    if not isinstance(needs, dict) or not all(isinstance(v, list) and v for v in needs.values()):
        raise SettingsError('title_needs in preferences.yaml has to look like {"design engineer": ["figma", "react"]}')
    prefs["profile"] = (prefs["profile"] or "").strip()
    fit = prefs["fit"] = {"years": 4, "likes": {}, "dislikes": {}, **(prefs["fit"] or {})}
    for side in ("likes", "dislikes"):
        for name, topic in (fit[side] or {}).items():
            if not isinstance(topic, dict) or not isinstance(topic.get("words"), list) or not topic["words"] or not isinstance(topic.get("points"), (int, float)):
                raise SettingsError(f'fit in preferences.yaml: "{name}" needs points and a list of words, like {{points: 1, words: ["prototyp*"]}}')
        fit[side] = {str(name): {"mentions": 1, "title_only": False, "hide": False, **topic, "words": [str(w) for w in topic["words"]]} for name, topic in (fit[side] or {}).items()}
    return prefs


def load_companies():
    mine, _ = _yaml("companies")
    needs = {"greenhouse": ["token"], "lever": ["token"], "ashby": ["token"], "smartrecruiters": ["token"],
             "workday": ["tenant", "host", "site"], "apple": [], "page": ["url", "links", "proof"]}
    for c in mine or []:
        if not isinstance(c.get("name"), str):  # YAML reads a bare On or Yes as true
            raise SettingsError(f"companies.yaml: put quotes around the name in {c}")
        missing = [k for k in ["name", "ats", *needs.get(c.get("ats"), [])] if not c.get(k)]
        if missing or c["ats"] not in needs:
            raise SettingsError(f"companies.yaml: {c.get('name', c)} needs {', '.join(missing) or 'a known ats'}")
        c["titles"] = [str(t) for t in ([c["titles"]] if isinstance(c.get("titles"), str) else c.get("titles") or [])]
    return mine or []
