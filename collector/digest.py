"""Emails you the new jobs after each run, from your own Gmail to yourself."""
import getpass
import os
import smtplib
import ssl
from email.message import EmailMessage
from html import escape

import certifi

from .config import DATA, SettingsError, load_prefs, save_env
from .db import connect, now
from .match import match

SITE = "https://ac-lucas.github.io/job-board/"
MOST = 20  # jobs in one email
STAMP = DATA / "last-digest"  # when the last one went out, so a failed one is made up for


class DigestError(Exception):
    pass


def new_jobs(db, wants, since):
    """Jobs that arrived since then and haven't been opened, best match first."""
    rows = db.execute("SELECT * FROM jobs WHERE hard_filter_pass = 1 AND probably_closed = 0 AND status = 'new' AND first_seen_at >= ?", (since,))
    ranked = [(match(j, wants)[0], j) for j in rows]
    return [j for _, j in sorted(ranked, key=lambda r: (-r[0], r[1]["company"], r[1]["title"]))]


def _facts(job):
    place = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "Onsite"}.get(job["work_mode"], "")
    low, high = job["salary_min"], job["salary_max"]
    sign = {"USD": "$", "": "$", "GBP": "£", "EUR": "€"}.get(job["salary_currency"], f"{job['salary_currency']} ")
    pay = " to ".join(dict.fromkeys(f"{sign}{v / 1000:,.0f}k" for v in (low, high) if v))
    where = "; ".join(w for w in job["location"].replace(", USA", "").split("; ") if w.lower() not in ("remote", "remote, us"))
    return ", ".join(filter(None, [place, where])) or job["location"], pay


def write(jobs, to):
    """→ the email, as plain text and as HTML."""
    count = f"{len(jobs)} new {'job' if len(jobs) == 1 else 'jobs'}"
    text, rows = [], []
    for job in jobs[:MOST]:
        link, (place, pay) = f"{SITE}#{job['id']}", _facts(job)
        about = " | ".join(filter(None, [place, pay]))
        why = job["score_reason"] if job["score"] is not None else ""
        text.append("\n".join(filter(None, [f"{job['title']}, {job['company']}", about, job["flag"] and f"Red flag: {job['flag']}", why, link])))
        rows.append(f'<p style="margin:0 0 20px"><a href="{escape(link)}" style="font-size:17px;font-weight:bold">{escape(job["title"])}</a><br>{escape(job["company"])}'
                    + (f'<br><span style="color:#666">{escape(about)}</span>' if about else "")
                    + (f'<br><span style="color:#c8102e;font-weight:bold">&#9873; {escape(job["flag"])}</span>' if job["flag"] else "")
                    + (f"<br>{escape(why)}" if why else "") + "</p>")
    rest = len(jobs) - MOST
    more = f"{rest} more on your job board" if rest > 0 else "Open your job board"
    mail = EmailMessage()
    mail["Subject"], mail["From"], mail["To"] = f"{count} on your board", to, to
    mail.set_content("\n\n".join([*text, f"{more}: {SITE}"]))
    mail.add_alternative(f'<div style="font:16px/1.45 system-ui,sans-serif;max-width:600px">{"".join(rows)}<p><a href="{SITE}">{more}</a></p></div>', subtype="html")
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


def turn_off():
    save_env("EMAIL_APP_PASSWORD", "")
    print("Emails are off.")
