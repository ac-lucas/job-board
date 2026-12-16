"""One job shape for every source, and the facts we work out ourselves from its text."""
import html
import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup

from .geo import places


@dataclass
class Job:
    source: str
    source_job_id: str
    url: str
    company: str
    title: str
    location: str = ""
    description: str = ""      # plain text; "## " starts a heading and "• " a bullet
    mode_hint: str = ""        # what the source says: remote, hybrid or onsite
    job_type: str = ""
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str = ""
    salary_interval: str = ""  # year, month, week, day or hour, before it is made annual
    date_posted: str = ""      # YYYY-MM-DD
    extra: dict = field(default_factory=dict)


def clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def to_text(markup):
    """Turns a description's HTML into plain text that keeps headings and bullets."""
    markup = markup or ""
    if "&lt;" in markup and "<" not in markup:
        markup = html.unescape(markup)  # Greenhouse sends it escaped
    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    for br in soup("br"):
        br.replace_with("\n")
    for tag in soup(["h1", "h2", "h3", "h4", "h5", "h6"]):
        tag.insert_before("\n\n## ")
        tag.insert_after("\n\n")
    for tag in soup("li"):
        tag.insert_before("\n• ")
        tag.insert_after("\n")
    for tag in soup(["p", "div", "ul", "ol", "tr"]):
        if tag.find_parent("li"):
            continue
        tag.insert_before("\n\n")
        tag.insert_after("\n\n")
    for tag in soup("p"):  # a paragraph that is all bold is a heading in practice
        words = clean(tag.get_text())
        bold = clean(" ".join(b.get_text() for b in tag(["strong", "b"])))
        if words and words == bold and len(words) < 80 and not tag.find_parent("li"):
            tag.insert_before("## ")
    lines = [re.sub(r"[ \t\xa0​]+", " ", line).strip() for line in soup.get_text().split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"(?m)^(?:## ?)+(?=\S)", "## ", text)
    text = re.sub(r"(?m)^(?:## ?|• ?)$", "", text)
    text = re.sub(r"(?m)^•\s*\n+", "• ", text)
    text = re.sub(r"\n{2,}(?=• )(?<=• )", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ---- matching keys ----

LEVEL_WORDS = [
    ("intern", r"interns?|internship|co-?op|apprentice(?:ship)?"),
    ("executive", r"vp|vice president|head of|chief|svp|evp|cdo"),
    ("director", r"director"),
    ("manager", r"manager|mgr"),
    ("principal", r"principal|distinguished|fellow"),
    ("staff", r"staff"),
    ("lead", r"lead"),
    ("senior", r"senior|sr|snr|iii|iv|3|4"),
    ("junior", r"junior|jr|entry[- ]level|associate|new grad(?:uate)?|graduate|early[- ]career|i|1"),
    ("mid", r"mid|mid[- ]level|intermediate|ii|2"),
]
ANY_LEVEL = re.compile(r"\b(?:" + "|".join(p for _, p in LEVEL_WORDS[4:]) + r")\b\.?", re.I)


def company_key(name):
    name = re.sub(r"\([^)]*\)|\.com\b", " ", name or "", flags=re.I) if not (name or "").startswith("(") else name
    name = re.sub(r"[^\w\s&]", " ", (name or "").lower().replace("&", " and "))
    name = re.sub(r"\b(?:inc|incorporated|llc|ltd|limited|corp|corporation|co|company|plc|gmbh|pbc|lp|llp|sa|ag|bv|holdings|the)\b", " ", name)
    return clean(name)


def title_key(title):
    title = re.sub(r"\((?:[^)]*\b(?:remote|hybrid|onsite|on-site|contract|full[- ]?time|m/f|f/m|all genders|usa?|w2)\b[^)]*)\)", " ", title or "", flags=re.I)
    title = re.sub(r"\b(?:remote|hybrid|on-?site)\b", " ", title, flags=re.I)
    return clean(re.sub(r"[^\w\s]", " ", ANY_LEVEL.sub(" ", title)).lower()).replace("_", " ")


def location_key(location):
    """"New York, NY, USA" and "New York City, New York" give the same key."""
    found = {"/".join(filter(None, (p.country, p.state, p.city))).lower() for p in places(location)}
    if re.search(r"\bremote\b", location or "", re.I):
        found.add("remote")
    return "+".join(sorted(found)) or clean(location).lower()


def dedupe_key(company, title, location):
    return f"{company_key(company)}|{title_key(title)}|{location_key(location)}"


def title_level(title):
    for level, words in LEVEL_WORDS:
        if re.search(rf"\b(?:{words})\b", title or "", re.I):
            return level
    return ""


# ---- facts ----

def seniority(title, description):
    if level := title_level(title):
        return level
    years = [int(n) for n in re.findall(r"(\d{1,2})\s*(?:\+|-\s*\d+|–\s*\d+|to \d+)?\s*(?:\+ )?years?(?:['’])?\s+(?:of\s+)?(?:\w+\s+){0,4}experience", description or "", re.I)]
    years = [n for n in years if n <= 15]
    if not years:
        return ""
    return "senior" if max(years) >= 5 else "mid" if max(years) >= 2 else "junior"


TYPE_WORDS = [("internship", r"intern(?:ship)?|co-?op"), ("contract", r"contract(?:or)?|freelance|fixed[- ]term|1099|c2c"),
              ("temporary", r"temp(?:orary)?|seasonal"), ("parttime", r"part[- _]?time"), ("fulltime", r"full[- _]?time|permanent|regular|employee")]


def job_type(text):
    for kind, words in TYPE_WORDS:
        if re.search(rf"\b(?:{words})\b", str(text or ""), re.I):
            return kind
    return ""


CONTRACT = re.compile(r"\b(?:this|the) (?:is|role is|position is|job is)(?: an?)? (?:[\w-]+[, -]+){0,4}(?:contract|temporary|freelance|fixed[- ]term)\b(?! (?:negotiation|management))"
                      r"|\b\d+[- ]?(?:\+ )?months? (?:\w+ ){0,2}(?:contract|assignment|engagement)\b|\b(?:contract|assignment) (?:length|duration|term)\b"
                      r"|\b(?:job|employment|position|contract) type\W{1,4}(?:contract|temporary|freelance|w-?2 contract|1099)|\bcontract[- ]to[- ]hire\b|\|\s*contract\s*\||\bfixed[- ]term (?:role|position|contract|job|opportunity|employment)\b|\b(?:w-?2|1099|c2c) (?:contract|only)\b", re.I)


DRUG_TEST = re.compile(r"\b(?:drug|substance)(?:[ -](?:and|&|/)[ -]?alcohol|/alcohol)?[ -](?:abuse )?(?:test|screen)(?:s|ing)?\b", re.I)
NO_DRUG_TEST = re.compile(r"\b(?:no|not|without|don't|doesn't|never)\b[^.\n]{0,40}$", re.I)
YEARS = re.compile(r"(?<![\d$.,])(\d{1,2})\s*(?:\+|(?:-|–|—|to)\s?\d{1,2}\s?\+?)?\s*(?:\(\w+\)\s*)?(?:or more |plus )?years?\b['’]?(?=[^.\n]{0,90}\b(?:experience|designing|design|ux|creating)\b)(?![^.\n]{0,80}\bpreferred\b)", re.I)
HISTORY = re.compile(r"\b(?:nearly|almost|past|last|we have|we've|our|founded|combined)\b[^.\n]{0,25}$", re.I)


def drug_test(description):
    """The words that say a drug test is part of getting hired, or ""."""
    text = description or ""
    m = next((m for m in DRUG_TEST.finditer(text) if not NO_DRUG_TEST.search(text[max(0, m.start() - 60):m.start()])), None)
    return clean(m[0]) if m else ""


WORDS = "one two three four five six seven eight nine ten eleven twelve".split()
SPELLED = re.compile(rf"\b({'|'.join(WORDS)})\b(?:\s*\(\d+\))?(?=\+?\s*(?:or more |plus )?(?:years?|yrs?|days?)\b)", re.I)


NO_DEGREE = re.compile(r"\b(?:high school|GED|without a degree)\b[^.\n]{0,60}$", re.I)


def digits(text):
    """"Eight or more years" → "8 or more years", and the same for days."""
    return re.sub(r"\byrs?\b", "years", SPELLED.sub(lambda m: str(WORDS.index(m[1].lower()) + 1), text or ""), flags=re.I)


def years_required(description):
    """The most years of experience the posting asks for. A range counts from its low end."""
    text = digits(description)
    return max((int(m[1]) for m in YEARS.finditer(text) if not HISTORY.search(text[max(0, m.start() - 40):m.start()]) and not NO_DEGREE.search(text[max(0, m.start() - 90):m.start()])), default=0)


STARTER = re.compile(r"\b0\s*(?:-|–|to)\s*([1-5])\+?\s*years?\b", re.I)


def years_asked(description):
    """Years of experience for the website's filter: 0 for an entry-level "0-2 years", None when it doesn't say."""
    return years_required(description) or (0 if STARTER.search(description or "") else None)


# Small and early, not just venture-funded: big companies talk about their investors too.
STARTUP = re.compile("|".join([
    r"\bas (?:the|our|a) founding\b", r"\b(?:our|the|as) (?:first|second|only) (?:[\w-]+ ){0,2}designer\b", r"\b(?:pre-?seed|seed[- ](?:stage|funded|round))\b",
    r"\b(?:our|raised an?|closed an?|an?) series [ab]\b(?! (?:to|through|or|and|-|–))[^.\n]{0,30}(?:led by|\$|round|company)", r"\braised (?:over |more than |about )?\$[1-4]?\d(?:\.\d+)?\s?(?:m\b|million)",
    r"\b(?:we're|we are|about|around|only|just|~)\s?(?:a team of )?(?:\d{1,2}|1\d\d) (?:people|employees)\b", r"\b(?:join|we're|we are|as) an? early[- ]stage\b",
]), re.I)


def startup_sign(title, description):
    """What gives a startup away in its own post, or ""."""
    if m := re.search(r"\bfounding\b", title or "", re.I):
        return m[0]
    m = STARTUP.search((description or "").replace("’", "'"))
    return clean(m[0])[:90] if m else ""


# Firms that do projects for clients or the government. Companies that only mention consultants don't count.
CONSULTING = re.compile("|".join([
    r"\b(?:is|we are|we're|as) an? (?:[\w-]+,? ){0,5}consult(?:ing|ancy)(?: (?:firm|company|group|partner|agency))?\b", r"\bconsulting (?:firm|company|services)\b", r"\bconsulting role\b", r"\bnot your typical consultants\b", r"\bconsultant level\b",
    r"\b(?:our|for|with|to|guiding) (?:federal|government) clients\b", r"\b(?:federal|government) contract(?:ing industry|or (?:that|serving|supporting|specializing))\b",
]), re.I)
NOT_CONSULTING = re.compile(r"\b(?:former|previous|prior|experience|background|worked|working)\b[^.\n]{0,60}$", re.I)


def consulting_sign(title, description):
    """What gives a consulting job away in its own post, or ""."""
    if m := re.search(r"\bconsult(?:ant|ing)\b", title or "", re.I):
        return m[0]
    text = (description or "").replace("’", "'")
    m = next((m for m in CONSULTING.finditer(text) if not NOT_CONSULTING.search(text[max(0, m.start() - 70):m.start()])), None)
    return clean(m[0]) if m else ""


def is_contract(description):
    return bool(CONTRACT.search(description or ""))


HOURS = {"year": 1, "month": 12, "week": 52, "day": 260, "hour": 2080}
INTERVALS = {"yearly": "year", "annual": "year", "annually": "year", "monthly": "month", "weekly": "week", "daily": "day", "hourly": "hour"}


def annual(amount, interval):
    """A yearly figure. Pay that can't be a yearly salary as labelled gives None."""
    if not amount:
        return None
    interval = INTERVALS.get((interval or "year").lower(), (interval or "year").lower())
    if interval == "year" and amount < 500:  # labelled yearly, but clearly hourly
        interval = "hour"
    value = round(amount * HOURS.get(interval, 1))
    return value if 10_000 <= value <= 3_000_000 else None


MONEY = r"(?:US|USD|CA|CAD|AU)?\s?([$£€])\s?(\d{1,3}(?:,\d{3})+|\d{2,6})(?:\.\d{1,2})?\s?([kK])?(?![\d,]*\s?(?:[MB]\b|million|billion))"
RANGE = re.compile(MONEY + r"(?:\s*(?:USD|CAD|GBP|EUR))?(?:\s*(?:per|/|a|an)\s*(?:year|yr|hour|hr|annum))?\s*(?:-|–|—|to|and|through)\s*(?:US|USD|CA|CAD)?\s?[$£€]?\s?(\d{1,3}(?:,\d{3})+|\d{2,6})(?:\.\d{1,2})?\s?([kK])?(?!\s?(?:[MB]\b|million|billion))(?=(.{0,40}))", re.S)


def salary_from_text(text):
    """Looks for a pay range in the description. → (min, max, currency) in yearly pay, or None."""
    lows, highs, currency = [], [], ""
    for m in RANGE.finditer(text or ""):
        sign, low, low_k, high, high_k, after = m.groups()
        low, high = (float(v.replace(",", "")) for v in (low, high))
        if high_k or low_k:
            low, high = low * 1000 if low < 1000 else low, high * 1000 if high < 1000 else high
        hourly = high < 500 and re.search(r"hour|hr\b|hourly", m[0] + after, re.I)
        if high < low or (not hourly and not 30_000 <= low <= high <= 1_500_000):
            continue
        low, high = annual(low, "hour" if hourly else "year"), annual(high, "hour" if hourly else "year")
        if low and high:
            lows.append(low)
            highs.append(high)
            currency = currency or {"$": "USD", "£": "GBP", "€": "EUR"}[sign]
    return (min(lows), max(highs), currency) if lows else None


N = r"(?:\d|one|two|three|four|five)"
FIVE_DAYS = re.compile(r"\b(?:5|five)\s*days?\s*(?:a|per|each|/)?\s*(?:week\s*)?,?\s*(?:in|at|from|on)\b[\s-]*(?:the\s|our\s)?(?:\w+\s){0,2}(?:office|site|person|studio)", re.I)
HYBRID = re.compile("|".join([
    r"(?m:^\W*hybrid\W*$)", r"#LI-?hybrid\b", r"\boperates? as a hybrid\b", r"\bseeking a hybrid\b", r"\btelecommuting permitted\b",
    r"(?<!related )\bhybrid[\s-]+(?:\w+[\s-]+)?(?:work|role|position|schedule|model|environment|set-?up|arrangement|policy|basis|opportunity|job|office|team|approach)\b",
    r"\b(?:work(?:ing)?|role|position|job) (?:is |will be |would be )?(?:a )?hybrid\b",
    r"\b(?:location|workplace|work) ?(?:type|model|arrangement|style)?\s*[:–-]\s*(?:\w+, )?hybrid\b",
    r"\(hybrid\)", r"\bwork (?:solution|options?|arrangement|mode|setting)\s*:\s*hybrid\b",
    rf"\b{N}\s*(?:(?:-|–|to|or)\s*{N})?\s*\+?\s*days?\s*(?:a|per|each|/|every)\s*week,?\s*(?:in|at|from|on|working)\b[\s-]*(?:from )?(?:the |our |an |a )?(?:[\w-]+ ){{0,3}}(?:office|site|person|studio|hub|hq)",
    rf"\b{N}\s*(?:(?:-|–|to|or)\s*{N})?\s*\+?\s*days?\s*(?:in|on)[\s-]?(?:the[\s-]|our[\s-])?(?:office|site|person)",
    rf"\b(?:in[\s-](?:the[\s-]|our[\s-])?(?:\w+ )?office|on-?site|in[\s-]person)\b[^.\n]{{0,40}}\b{N}\s*(?:(?:-|–|to|or)\s*{N})?\s*\+?\s*(?:x|times|days?)\s*(?:a|per|each|/)\s*week",
]), re.I)
REMOTE = re.compile(r"\b(?:fully|100%|completely|entirely) remote\b|\bremote[\s-]first\b|\bremote (?:or|and|/) ?hybrid\b|\bhybrid (?:or|and|/) ?(?:\w+ )?remote\b|\bwork (?:from|remotely from) anywhere\b|\bremotely (?:in|from|within|across)\b|\b(?:this|the) (?:role|position|job) (?:is|can be) (?:\w+ )?(?:open to )?remote\b|\bremote (?:within|in|from|across) the (?:us|u\.s\.|united states)\b|\bremote[\s-]friendly\b", re.I)
ONSITE = re.compile(r"(?m:^\W*on-?site\W*$)|\bwork (?:location|arrangement|setting|mode)\s*:\s*(?:in[\s-]person|on-?site)\b|\bfull[- ]time\W+on-?site\b|\bin[\s-]office (?:role|position)\b|\bwork from the office full[- ]time\b|\b(?:this|the) (?:role|position|job) is (?:\w+ )?(?:based )?(?:on-?site|in[\s-]office|in[\s-]person)\b|\bon-?site (?:role|position|only)\b|\bnot (?:a )?remote\b|\bno remote\b|\bin[\s-]person (?:role|position|team|culture|company)\b", re.I)


NOT_REMOTE = re.compile(r"\bremote\b[^.\n]{0,40}\b(?:is|are) not (?:available|offered|an option|possible|permitted|allowed)\b|\bno remote\b|\b100% (?:on-?site|in[\s-]office|in[\s-]person)\b", re.I)


NOT_FOR_REMOTE = re.compile(r"[^.\n]*\bremote\b[^.\n]*\b(?:may not|might not|isn't|is not|not) (?:be )?(?:the |a )?(?:right|good|best)\b[^.\n]*", re.I)
OFFICE = r"(?:office|hub|on-?site|in[\s-]person|campus|headquarters|hq|location)"
DAYS = re.compile(rf"\b{OFFICE}\b[^.\n]{{0,60}}?\b([1-5])(?:\s*(?:-|–|to)\s*[1-5])?\+?\s*(?:or more\s*)?days?\s*(?:(?:a|per|each|every|/)\s*)?week"
                  rf"|\b([1-5])(?:\s*(?:-|–|to)\s*[1-5])?\+?\s*(?:or more\s*)?days?\s*(?:(?:a|per|each|every|/)\s*)?week\b[^.\n]{{0,40}}?\b{OFFICE}\b"
                  rf"|\b([1-5])[\s-]days?[\s-]in[\s-](?:the |our )?(?:[\w-]+ )?{OFFICE}\b", re.I)


def office_days(description):
    """Days a week in the office, going by the low end of a range, or None when it doesn't say."""
    text = re.sub(r"\(\d\)\s*", "", digits(re.sub(r"\b(" + "|".join(WORDS[:5]) + r")(?=-day\b)", lambda m: str(WORDS.index(m[1].lower()) + 1), description or "", flags=re.I)))
    m = DAYS.search(text)
    return int(m[1] or m[2] or m[3]) if m else None


def work_mode(title, location, description, hint=""):
    """Our own call: remote, hybrid, onsite or "" when nothing says. A board's
    "remote" label loses to a description that asks for days in an office."""
    description = NOT_FOR_REMOTE.sub(" ", (description or "").replace("’", "'"))
    if NOT_REMOTE.search(description):
        return "onsite"
    said_remote = bool(REMOTE.search(description))
    if FIVE_DAYS.search(description) and not said_remote:
        return "onsite"
    if re.search(r"\bremote(?: or |/| & | and |, ?)hybrid\b|\bhybrid(?: or |/| & | and |, ?)remote\b", f"{title} {location}", re.I):
        return "remote"
    if hint == "hybrid" or re.search(r"\bhybrid\b", f"{title} {location}", re.I):
        return "hybrid"
    if not said_remote and (HYBRID.search(description) or (office_days(description) or 5) < 5):
        return "hybrid"
    if ONSITE.search(description) and not said_remote:
        return "onsite"
    if hint == "remote" or re.search(r"\bremote\b|work from home|\banywhere\b", f"{title} {location}", re.I):
        return "remote"
    return hint or ("remote" if said_remote else "")


MUST_BE_IN = re.compile(r"\b(?:must|need to|required to|have to)\s+(?:currently\s+)?(?:be\s+)?(?:physically\s+)?(?:located|based|reside|live|residing)\s+(?:in|within|near):?\s+([^.\n]{3,160})"
                        r"|\bcandidates (?:who|that) (?:currently )?(?:reside|live|are (?:located|based)) in:?\s+([^.\n]{3,160})", re.I)


def must_be_in(description):
    """Places the description says you have to live in, or ()."""
    m = MUST_BE_IN.search(description or "")
    return places(re.sub(r"\b(?:the following(?: states| locations)?|one of|either|the)\b", " ", m[1] or m[2])) if m else ()
