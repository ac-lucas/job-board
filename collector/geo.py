"""Reads the places out of a job's location text. Works offline, from cities.json (GeoNames)."""
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

STATES = dict(zip(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split(),
    "Alabama,Alaska,Arizona,Arkansas,California,Colorado,Connecticut,Delaware,Florida,Georgia,Hawaii,Idaho,Illinois,Indiana,Iowa,Kansas,Kentucky,Louisiana,Maine,Maryland,Massachusetts,Michigan,Minnesota,Mississippi,Missouri,Montana,Nebraska,Nevada,New Hampshire,New Jersey,New Mexico,New York,North Carolina,North Dakota,Ohio,Oklahoma,Oregon,Pennsylvania,Rhode Island,South Carolina,South Dakota,Tennessee,Texas,Utah,Vermont,Virginia,Washington,West Virginia,Wisconsin,Wyoming,District of Columbia".split(",")))
STATE_NAMES = {name.lower(): code for code, name in STATES.items()}
COUNTRIES = {
    "US": "united states|united states of america|usa|us|u.s.|u.s.a.|america",
    "CA": "canada|can|ontario|british columbia|quebec|alberta|manitoba|nova scotia|saskatchewan|on|bc|qc|ab",
    "GB": "united kingdom|uk|u.k.|gbr|great britain|england|scotland|wales|northern ireland",
    "IE": "ireland|irl", "DE": "germany|deu|deutschland", "FR": "france|fra", "ES": "spain|esp", "PT": "portugal|prt",
    "NL": "netherlands|nld|the netherlands", "BE": "belgium|bel", "CH": "switzerland|che", "AT": "austria|aut", "IT": "italy|ita",
    "SE": "sweden|swe", "NO": "norway|nor", "DK": "denmark|dnk", "FI": "finland|fin", "IS": "iceland", "PL": "poland|pol",
    "CZ": "czechia|czech republic|cze", "SK": "slovakia", "HU": "hungary", "RO": "romania", "BG": "bulgaria", "GR": "greece",
    "HR": "croatia", "RS": "serbia", "SI": "slovenia", "UA": "ukraine", "EE": "estonia", "LV": "latvia", "LT": "lithuania",
    "LU": "luxembourg", "CY": "cyprus", "MT": "malta", "TR": "turkey|türkiye", "IL": "israel|isr", "AE": "united arab emirates|uae",
    "SA": "saudi arabia", "QA": "qatar", "EG": "egypt", "ZA": "south africa", "NG": "nigeria", "KE": "kenya", "MA": "morocco",
    "IN": "india|ind", "PK": "pakistan", "BD": "bangladesh", "LK": "sri lanka", "CN": "china|chn", "HK": "hong kong", "TW": "taiwan",
    "JP": "japan|jpn", "KR": "south korea|korea", "SG": "singapore|sgp", "MY": "malaysia", "TH": "thailand", "VN": "vietnam",
    "PH": "philippines|phl", "ID": "indonesia", "AU": "australia|aus|new south wales|nsw|victoria", "NZ": "new zealand|nzl",
    "MX": "mexico|mex", "BR": "brazil|bra|brasil", "AR": "argentina|arg", "CO": "colombia", "CL": "chile", "PE": "peru",
    "UY": "uruguay", "CR": "costa rica", "PR": "puerto rico",
    # Regions: "*" counts as anywhere, "-" as somewhere else.
    "*": "worldwide|global|anywhere|north america|americas|the americas|amer|namer|na",
    "-": "europe|european union|eu|emea|apac|asia|latam|latin america|south america|africa|middle east|mena|dach|nordics|benelux|uki|oceania|anz",
}
COUNTRY_NAMES = {name: code for code, names in COUNTRIES.items() for name in names.split("|")}
SHORT = {name for name in COUNTRY_NAMES if len(name) <= 3}  # only believed in capitals
NICKNAMES = {"new york": "new york city", "nyc": "new york city", "sf": "san francisco", "la": "los angeles", "dc": "washington, d.c.", "washington": "washington, d.c.",
             "washington dc": "washington, d.c.", "washington d.c": "washington, d.c.", "washington d.c.": "washington, d.c.", "bay area": "san francisco", "san francisco bay area": "san francisco",
             "sf bay area": "san francisco", "silicon valley": "san jose",
             **dict.fromkeys(("culver city", "west hollywood", "playa vista", "marina del rey"), "los angeles"), "long island city": "new york city",  # too small for cities.json
             "bangalore": "bengaluru", "greater seattle area": "seattle"}


@dataclass(frozen=True)
class Place:
    country: str = ""
    state: str = ""
    city: str = ""
    lon: float | None = None
    lat: float | None = None


@lru_cache
def _cities():
    found = defaultdict(list)
    for name, country, lon, lat, *state in json.loads((Path(__file__).parent / "cities.json").read_text()):
        found[name.lower()].append(Place(country, state[0] if state else "", name, lon, lat))  # biggest first
    return found


def _city(name):
    if name.lower() in NICKNAMES:
        return _cities()[NICKNAMES[name.lower()]]
    name = re.sub(r"^(?:greater|downtown|metro)\s+|\s+(?:metropolitan area|metro area|metro|area|office|hq|headquarters|hub)$", "", name.lower())
    return _cities().get(NICKNAMES.get(name, name), []) + (_cities().get(re.sub(r"^(?:saint|st) ", "st. ", name), []) if re.match(r"(?:saint|st) ", name) else [])


def _country(token):
    low = token.lower()
    return COUNTRY_NAMES.get(low) if low not in SHORT or token == token.upper() else None


def _known(token):
    return bool(_city(token) or _country(token) or token in STATES or token.lower() in STATE_NAMES)


@lru_cache(maxsize=20000)
def places(text):
    """"San Francisco, CA • New York, NY" → two Places. Words like Remote are ignored."""
    found = []
    text = re.sub(r"\bremote[- ]friendly\b|\btravel[- ]required\b", " ", text or "", flags=re.I)
    text = re.sub(r"\bwashington,?\s*d\.?\s?c\b\.?", "Washington DC", text, flags=re.I)
    text = re.sub(r"\b(?:fully |100% )?(?:remote|hybrid|on-?site|in[- ]office|work from home|wfh|flexible|distributed|various locations|multiple locations)\b(?:\s+(?:in|within|from|-))?", " ; ", text, flags=re.I)
    for part in re.split(r"[;|•/\n()\[\]]|\s+(?:or|Or|and|And|&)\s+|\s+OR\s+(?=\w)|\s[-–—]\s|:", text):
        if re.match(r"\s*USA?\s*-", part):
            part = part.replace("-", ",")
        tokens = [t.strip(" .-–—") if len(t.strip()) > 5 else t.strip(" -–—,") for t in part.split(",")]
        tokens = [t for t in (re.sub(r"\s+\d{5}(?:-\d{4})?$", "", t) for t in tokens) if t and not t.isdigit()]
        if not tokens:
            continue
        # "Austin TX" without a comma
        if len(tokens) == 1 and (m := re.fullmatch(r"(.+?)\s+([A-Z]{2})", tokens[0])) and m[2] in STATES and _city(m[1]):
            tokens = [m[1], m[2]]
        if len(tokens) == 1 and not _known(tokens[0]):  # "Strava New York", "Dallas Warehouse"
            words = tokens[0].split()
            shorter = [" ".join(words[i:]) for i in range(1, len(words))] + [" ".join(words[:i]) for i in range(len(words) - 1, 0, -1)]
            tokens = [next((t for t in shorter if len(words) <= 4 and _known(t)), tokens[0])]
        states, countries, names = set(), set(), []
        for i, t in enumerate(tokens):
            low = t.lower()
            if i == 0 and _city(t) and (low in NICKNAMES or low == "washington" or not (_country(t) or low in STATE_NAMES)
                                       or any(c.state and c.state in tokens[1:2] for c in _city(t))):
                names.append(t)
            elif t in STATES or low in STATE_NAMES:
                states.add(t if t in STATES else STATE_NAMES[low])
                if _country(t) or t in COUNTRIES:
                    countries.add(_country(t) or t)  # CA, DE, IN… could be either
            elif _country(t) or (i and t in COUNTRIES):
                countries.add(_country(t) or t)
            elif _city(t):
                names.append(t)
        sure = countries - states
        here = []
        for name in names:
            options = _city(name)
            pick = next((c for c in options if c.state and c.state in states and not sure - {"US"}), None) \
                or next((c for c in options if c.country in (sure or countries)), None) \
                or (None if states or countries else options[0])
            if pick:
                here.append(pick)
        if not here:
            if states and not sure - {"US"}:
                here = [Place("US", s) for s in states]
            else:
                here = [Place(c) for c in sure or countries]
        found += here
    return tuple(dict.fromkeys(found))


# Nearby cities count as one area in the website's location filter.
HUBS = {"New York City": "New York", "San Francisco": "San Francisco Bay Area", "San Jose": "San Francisco Bay Area", "Los Angeles": "Los Angeles", "Chicago": "Chicago", "Boston": "Boston",
        "Seattle": "Seattle", "Washington, D.C.": "Washington, DC", "Austin": "Austin", "Dallas": "Dallas", "Denver": "Denver", "Atlanta": "Atlanta", "Miami": "Miami",
        "Philadelphia": "Philadelphia", "San Diego": "San Diego", "Portland": "Portland, OR", "Houston": "Houston", "Phoenix": "Phoenix", "Minneapolis": "Minneapolis", "London": "London", "Paris": "Paris", "Berlin": "Berlin", "Toronto": "Toronto"}


@lru_cache
def _hubs():
    return [(next(c for c in _cities()[city.lower()] if c.state or c.country != "US"), name) for city, name in HUBS.items()]


def big_city(p):
    """In or near one of the big US cities above."""
    return bool(p.city) and p.country == "US" and any(hub.country == "US" and miles(p, hub) <= 40 for hub, _ in _hubs())


@lru_cache(maxsize=20000)
def areas(location, mode=""):
    """The choices a job comes under in the location filter: "New York", "Remote", "Elsewhere in Canada"…"""
    found = places(location)
    names = []
    country = lambda code: {"US": "the US", "GB": "the UK", "-": "another region", "*": ""}.get(code, COUNTRIES.get(code, code).split("|")[0].title())
    if mode == "remote":
        abroad = [p.country for p in found if p.country not in ("US", "*")]
        names += ["Remote"] if not abroad or len(abroad) < len(found) else [f"Remote in {country(c)}" for c in abroad]
    for p in found:
        if p.city:
            near = min(((miles(p, hub), name) for hub, name in _hubs() if hub.country == p.country), default=(999, ""))
            names.append(near[1] if near[0] <= 40 else f"{p.city}, {p.state or country(p.country).removeprefix('the ')}")
        elif mode != "remote" and p.country != "*":
            names.append(next((name for name, code in STATE_NAMES.items() if code == p.state), "").title() or f"Elsewhere in {country(p.country)}")
    return list(dict.fromkeys(names))


def miles(a, b):
    lon1, lat1, lon2, lat2 = map(math.radians, (a.lon, a.lat, b.lon, b.lat))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3959 * 2 * math.asin(math.sqrt(h))
