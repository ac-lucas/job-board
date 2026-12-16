"""Emails you the new jobs after each run, from your own Gmail to yourself."""
import getpass
import os
import re
import smtplib
import ssl
from datetime import date
from email.message import EmailMessage
from email.utils import formataddr
from html import escape

import certifi

from . import facts
from .config import DATA, SettingsError, load_prefs, save_env
from .db import connect, now
from .match import match

SITE = "https://ac-lucas.github.io/job-board/"
STAMP = DATA / "last-digest"  # when the last one went out, so a failed one is made up for


class DigestError(Exception):
    pass


def new_jobs(db, wants, since):
    """Jobs that arrived since then and haven't been opened, in the same order as Recommended on the website."""
    rows = db.execute("SELECT * FROM jobs WHERE hard_filter_pass = 1 AND probably_closed = 0 AND status = 'new' AND first_seen_at >= ?", (since,))
    ranked = [(match(j, wants, j["score"])[0], j) for j in rows]
    ranked.sort(key=lambda r: r[1]["date_posted"] or r[1]["first_seen_at"], reverse=True)  # newest first when the match is equal
    return [j for _, j in sorted(ranked, key=lambda r: (-r[0], -(r[1]["score"] if r[1]["score"] is not None else -1)))]


def _place(job):
    """Like this: Remote, Austin, TX +2"""
    mode = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "Onsite"}.get(job["work_mode"], "")
    if days := facts.days(job):
        mode += f" ({days} {'day' if days == 1 else 'days'})"
    cities = [re.sub(r", (?:USA|US|United States)$", "", c) for c in re.split(r";\s*", job["location"]) if c and not re.match(r"remote\b", c, re.I)]
    cities = [c for c in dict.fromkeys(cities) if c not in ("USA", "US", "United States")]
    return ", ".join(filter(None, [mode, cities[0] + (f" +{len(cities) - 1}" if len(cities) > 1 else "") if cities else ""])) or job["location"] or "Location not listed"


def _pay(job):
    sign = {"USD": "$", "": "$", "GBP": "£", "EUR": "€"}.get(job["salary_currency"], f"{job['salary_currency']} ")
    return "–".join(dict.fromkeys(f"{sign}{v / 1000:,.0f}k" for v in (job["salary_min"], job["salary_max"]) if v)) or "Pay not listed"


def write(jobs, to):
    """→ the email, as plain text and as HTML. Mail apps ignore stylesheets, so every style sits on its own tag."""
    count, gray = f"{len(jobs)} new {'job' if len(jobs) == 1 else 'jobs'}", "color:#6b6b6b;font-size:14px"
    text, rows = [], []
    for job in jobs:
        link, place, pay, why = f"{SITE}#{job['id']}", _place(job), _pay(job), job["score_reason"] or ""
        text.append("\n".join(filter(None, [f"{job['title']}, {job['company']}{' ⚑' if job['flag'] else ''}", f"{place} | {pay}", why, link])))
        rows.append(f'''<tr><td style="padding:14px 16px 14px 0;border-top:1px solid #ddd;vertical-align:top">
<a href="{escape(link)}" style="color:#141414;text-decoration:none;font-size:16px;font-weight:bold">{escape(job["title"])}</a>{' <span title="Past layoffs" style="color:#c8102e">&#9873;</span>' if job["flag"] else ""}
<div>{escape(job["company"])}</div>{f'<div style="{gray};padding-top:2px">{escape(why)}</div>' if why else ""}</td>
<td style="padding:14px 0;border-top:1px solid #ddd;vertical-align:top;text-align:right;width:36%">
<div>{escape(pay)}</div><div style="{gray}">{escape(place)}</div></td></tr>''')
    mail = EmailMessage()
    mail["Subject"], mail["From"], mail["To"] = f"{count}, {date.today():%a %b} {date.today().day}", formataddr(("Job board", to)), to
    mail.set_content("\n\n".join(["Best match first", *text, f"Job board: {SITE}"]))
    mail.add_alternative(f'''<div style="max-width:640px;font:15px/1.4 -apple-system,Helvetica,Arial,sans-serif;color:#141414">
<p style="margin:0;padding:0 0 12px;{gray}">Best match first</p>
<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;font:inherit">{"".join(rows)}</table>
<p style="margin:0;padding:16px 0;border-top:1px solid #ddd"><a href="{SITE}" style="color:#141414;font-weight:bold">Open job board</a></p></div>''', subtype="html")
    return mail


def send(mail, address, password):
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60, context=ssl.create_default_context(cafile=certifi.where())) as gmail:
            gmail.login(address, password)
            gmail.send_message(mail)
    except smtplib.SMTPAuthenticationError:
        raise DigestError("Gmail didn't accept the app password. Run ./jobs email to set it again") from None
    except (OSError, smtplib.SMTPException) as err:
        raise DigestError(f"The email couldn't be sent ({type(err).__name__})") from None


def run(db, prefs, started):
    """Sends what's new since the last email. → what went wrong, or None. Does nothing until ./jobs email has been run."""
    address, password = os.environ.get("EMAIL_ADDRESS"), os.environ.get("EMAIL_APP_PASSWORD")
    if not address or not password:
        return None
    jobs = new_jobs(db, prefs["recommend"], STAMP.read_text() if STAMP.exists() else started)
    sent = now()
    if jobs:
        try:
            send(write(jobs, address), address, password)
        except DigestError as err:
            return str(err)
        print(f"Emailed you {len(jobs)} new.")
    STAMP.write_text(sent)
    return None


def set_up():
    print("This needs an app password from Google: https://myaccount.google.com/apppasswords\n")
    address = input("Your Gmail address: ").strip()
    password = "".join(getpass.getpass("App password (hidden as you paste): ").split())
    if "@" not in address or not password:
        raise SettingsError("Both are needed. Nothing was saved.")
    jobs = new_jobs(connect(), load_prefs()["recommend"], "")
    try:
        send(write(jobs[:5], address), address, password)
    except DigestError as err:
        raise SettingsError(f"{err}. Nothing was saved.") from None
    save_env("EMAIL_ADDRESS", address)
    save_env("EMAIL_APP_PASSWORD", password)
    STAMP.write_text(now())
    print("Sent you a sample with 5 jobs. From now on you'll get an email whenever a run finds new ones. To stop: ./jobs email --off")


def sample():
    """The 10 best unopened jobs, to see how the email looks."""
    address, password = os.environ.get("EMAIL_ADDRESS"), os.environ.get("EMAIL_APP_PASSWORD")
    if not address or not password:
        raise SettingsError("Run ./jobs email first to set it up.")
    try:
        send(write(new_jobs(connect(), load_prefs()["recommend"], "")[:10], address), address, password)
    except DigestError as err:
        raise SettingsError(str(err)) from None
    print("Sent you a sample.")


def turn_off():
    save_env("EMAIL_APP_PASSWORD", "")
    print("Emails are off.")
