# Job board

https://ac-lucas.github.io/job-board/

Collects jobs every day, removes duplicates, filters them, scores them, and shows them in one list that works on a phone.

A collector runs on the Mac, because job boards block cloud servers. It keeps everything in SQLite and sends the list to Firebase. The website reads the list from Firebase, and sends back what gets saved, applied to, hidden or noted.

**This repo is public.** Filters, target companies, keys and jobs stay out of it: `preferences.yaml`, `companies.yaml`, `.env` and `data/` are ignored by git.

## Setting up

1. Install [uv](https://docs.astral.sh/uv/) with `brew install uv`. The first `./jobs` command installs the rest inside this folder.
2. Connect to Firebase. It opens a page to sign in with Google, then prints the rules for the next step:

       ./jobs login

3. Paste those rules into the Realtime Database rules in the Firebase console, next to the other apps' sections. Don't replace the others.

       "jobs": {
         ".read": "auth.uid === 'YOUR_ID'",
         ".write": "auth.uid === 'YOUR_ID'"
       }

4. Put the job titles you want in `titles_include` in `preferences.yaml`. The other filters are optional and start blank. Recommended needs the `fit` section, and AI recommended the `profile` section.
5. Add companies to check every day, one at a time. Without any, only the job boards are used:

       ./jobs add https://company.com/careers

6. Collect everything that's open now, then turn on the daily run:

       ./jobs run --backfill
       ./jobs schedule

## Commands

- `./jobs run`: collect now. `--only linkedin indeed` runs just those, `--no-sync` leaves Firebase alone
- `./jobs refresh`: apply changes to `preferences.yaml` without collecting.
- `./jobs rate`: for AI recommended. Prints the jobs Claude hasn't rated, with instructions. `./jobs rate ratings.json` saves its ratings, and its corrections where a posting says something else than the job board: office days, years, location, pay. Corrections always win. In Claude Code, just ask it to rate the new jobs
- `./jobs add https://company.com/careers`: work out a company's hiring system and add it to `companies.yaml`
- `./jobs schedule --hour 7`: collect every day at that hour, or when the Mac next wakes. `--off` stops it
- `./jobs email`: get an email when a run finds new jobs, sent from your Gmail to yourself. Needs a Google [app password](https://myaccount.google.com/apppasswords). `--sample` sends one now, `--off` stops it
- `./jobs site --local`: the website at http://localhost:8791, showing this Mac's jobs without signing in
- `.venv/bin/python -m unittest`: the tests

## Good to know

- Each run looks back to the last one, so nothing is missed after a few days off.
- A job is marked as probably closed once its company takes it down, or when nothing has shown it for 14 days. With `max_age_days` set, older jobs stay only while the company's own page still lists them, because a job board can't confirm that. Past `too_old_days` they go either way.
- Companies in `flag_layoffs` are shown in spite of their layoffs, with a red flag saying when and how many. So are companies you track.
- Saved and applied jobs never get filtered out, even when you change the filters.
- "Senior Product Designer" and "Product Designer" at the same company stay two jobs. One opening posted in several cities, or on several boards, is one.
- LinkedIn slows down anonymous visitors, so it gets small searches with long pauses. Nothing here ever signs in to a job board.
- A source that fails is noted on the website, under "Collected today", and in `data/logs`. The daily run's own log is `~/Library/Logs/job-board.log`.

## Files

- `collector/sources/`: one file per source. `page.py` reads a plain list of links on any careers page. `boards.py` covers the big job boards, through [JobSpy](https://github.com/speedyapply/JobSpy)
- `collector/normalize.py`: pay, level, remote or hybrid, and the keys for matching duplicates
- `collector/layoffs.py`: looks up new companies on Layoffs.fyi, once a month each
- `collector/filters.py`: the hard filters
- `collector/score.py`: the formula behind Recommended. The same posting always gets the same rating
- `collector/facts.py`: corrections Claude made after reading a posting
- `collector/ai.py`: ratings from Claude, on request, for AI recommended
- `collector/match.py`: weighs fit with place and industry
- `collector/digest.py`: the email with new jobs
- `collector/db.py`: what's stored in `data/jobs.db`
- `collector/firebase.py`: what's sent to Firebase, under `jobs`
- `docs/`: the website. GitHub Pages serves this folder

Layoffs: [Layoffs.fyi](https://layoffs.fyi), free to use with attribution. City list: [GeoNames](https://www.geonames.org), CC BY 4.0. Font: Schibsted Grotesk, OFL.
