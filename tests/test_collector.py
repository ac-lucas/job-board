"""Run with: .venv/bin/python -m unittest"""
import contextlib
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

from collector import ai, config, db as store, digest, facts, filters, firebase, layoffs, run, score
from collector.config import ROOT, SettingsError, check_prefs
from collector.detect import candidates
from collector.geo import areas, places
from collector.match import match
from collector.sources import page
from collector.normalize import Job, annual, company_key, consulting_sign, dedupe_key, drug_test, is_contract, must_be_in, office_days, salary_from_text, seniority, startup_sign, title_key, to_text, work_mode, years_asked, years_required

TODAY = date(2026, 12, 15)


def prefs(**changes):
    mine = {"titles_include": ["product designer", "ux designer"], "country": "US", "job_types": ["fulltime"], "max_age_days": 30}
    return check_prefs({**blank(), **mine, **changes})


def blank():
    return yaml.safe_load((ROOT / "preferences.example.yaml").read_text())


def job(**changes):
    base = dict(source="greenhouse", source_job_id="1", url="https://x.co/1", company="Acme", title="Product Designer", location="Chicago, IL", description="Design things. " * 60, date_posted="2026-12-14")
    return Job(**{**base, **changes})


def why(p, **changes):
    """The kinds of rejection a job gets."""
    db = store.connect(":memory:")
    store.save(db, job(**changes))
    row = dict(db.execute("SELECT * FROM jobs").fetchone())
    return [k for k, _ in filters.check(row | filters.derive(row), p, TODAY)]


class Places(unittest.TestCase):
    def test_places(self):
        for text, expected in {
            "San Francisco, CA • New York, NY • United States": ["US/CA/San Francisco", "US/NY/New York City", "US//"],
            "New York, New York, United States": ["US/NY/New York City"], "NYC": ["US/NY/New York City"],
            "Washington, D.C.": ["US/DC/Washington, D.C."], "Seattle, Washington": ["US/WA/Seattle"], "Remote - DC": ["US/DC/Washington, D.C."],
            "Toronto, ON, Canada": ["CA//Toronto"], "Ontario, CA": ["US/CA/Ontario"], "London": ["GB//London"], "Berlin, DE": ["DE//Berlin"],
            "Wilmington, DE": ["US/DE/Wilmington"], "Remote-Friendly (Travel-Required) | Canada": ["CA//"], "San Francisco Bay Area or Remote": ["US/CA/San Francisco"],
            "US-CA-San Francisco": ["US/CA/San Francisco"], "Austin TX": ["US/TX/Austin"], "Sydney Or Melbourne": ["AU//Sydney", "AU//Melbourne"],
            "Strava New York": ["US/NY/New York City"], "Portland, OR; Salt Lake City, UT": ["US/OR/Portland", "US/UT/Salt Lake City"],
            "Remote": [], "Hybrid": [], "2 Locations": [], "": [], "Georgia": ["US/GA/"], "Remote, EMEA": ["-//"], "St. Louis, MO": ["US/MO/St. Louis"], "Saint Louis, MO": ["US/MO/St. Louis"],
        }.items():
            self.assertEqual([f"{p.country}/{p.state}/{p.city}" for p in places(text)], expected, text)


    def test_areas(self):
        for (text, mode), expected in {("Brooklyn, NY", ""): ["New York"], ("Cupertino, California, United States; Austin, TX", "hybrid"): ["San Francisco Bay Area", "Austin"], ("Remote", "remote"): ["Remote"],
                                       ("United States", "remote"): ["Remote"], ("Toronto, Canada", "remote"): ["Remote in Canada", "Toronto"], ("Milwaukee, WI", ""): ["Milwaukee, WI"], ("London, UK", ""): ["London"],
                                       ("United States", ""): ["Elsewhere in the US"], ("", ""): [], ("Culver City, California, United States", ""): ["Los Angeles"], ("Stockholm, Sweden", ""): ["Stockholm, Sweden"], ("California", ""): ["California"]}.items():
            self.assertEqual(areas(text, mode), expected, text)


class Facts(unittest.TestCase):
    def test_work_mode(self):
        for expected, args in [
            ("hybrid", ("Product Designer", "Remote", "We ask for 3 days a week in our SF office.", "remote")),
            ("hybrid", ("Product Designer", "New York", "This is a hybrid role.", "")),
            ("onsite", ("Product Designer", "New York", "Remote or hybrid work arrangements are not available for this role.", "remote")),
            ("hybrid", ("Product Designer", "New York", "You will be in the office 2-3 days per week.", "")),
            ("remote", ("Product Designer", "Remote - US", "Build hybrid cloud tools.", "")),
            ("remote", ("Product Designer", "New York; United States", "Held from one of our hubs or remotely in the United States.", "")),
            ("remote", ("Product Designer", "Boston", "You will be fully remote. Future models could involve a hybrid presence.", "")),
            ("onsite", ("Product Designer", "Remote", "We work five days a week in the office.", "remote")),
            ("", ("Product Designer", "Chicago, IL", "Design things.", "")),
        ]:
            self.assertEqual(work_mode(*args), expected, args)

    def test_salary(self):
        self.assertEqual(salary_from_text("The range is $149,040.00 - $195,615.00 per year."), (149040, 195615, "USD"))
        self.assertEqual(salary_from_text("Pay: $120K–$150K"), (120000, 150000, "USD"))
        self.assertEqual(salary_from_text("$60 - $75 per hour"), (124800, 156000, "USD"))
        self.assertEqual(salary_from_text("NY: $150,000 - $180,000. Elsewhere: $130,000 - $160,000"), (130000, 180000, "USD"))
        for text in ("We raised $50M-$100M", "from $100 million to $200 million", "a $500 - $1,000 stipend", "£5 to £10 off", ""):
            self.assertIsNone(salary_from_text(text), text)
        self.assertEqual(annual(65, "hourly"), 135200)
        self.assertIsNone(annual(None, "year"))

    def test_seniority(self):
        self.assertEqual(seniority("Sr. Product Designer", ""), "senior")
        self.assertEqual(seniority("Product Designer II", ""), "mid")
        self.assertEqual(seniority("Product Designer", "You have 5+ years of product design experience"), "senior")
        self.assertEqual(seniority("Product Designer", "Founded 20 years ago"), "")

    def test_must_be_in(self):
        self.assertEqual([p.state for p in must_be_in("You must be located in California or New York.")], ["CA", "NY"])
        self.assertEqual(must_be_in("You must love design."), ())

    def test_text(self):
        self.assertEqual(to_text("&lt;h2&gt;About&lt;/h2&gt;&lt;ul&gt;&lt;li&gt;&lt;p&gt;One&lt;/p&gt;&lt;/li&gt;&lt;li&gt;Two&lt;/li&gt;&lt;/ul&gt;").split("\n\n")[0], "## About")
        self.assertIn("• One", to_text("<ul><li><p>One</p></li></ul>"))


class Filters(unittest.TestCase):
    def test_passes(self):
        self.assertEqual(why(prefs()), [])

    def test_too_old_even_if_open(self):
        for posted, limit, expected in [("2026-10-01", 120, []), ("2026-08-01", 120, ["age"]), ("2026-08-01", None, [])]:
            row = {"company": "Acme", "title": "Product Designer", "location": "Chicago, IL", "description": "", "mode_hint": "", "job_type": "", "salary_min": None, "salary_max": None,
                   "salary_currency": "", "date_posted": posted, "first_seen_at": "2026-12-15"}
            found = filters.check(row | filters.derive(row), prefs(too_old_days=limit), TODAY, still_open=True)
            self.assertEqual([k for k, _ in found], expected, posted)

    def test_each_filter(self):
        long = "We use Figma daily. " * 50
        for expected, p, changes in [
            (["title"], {}, {"title": "Software Engineer"}),
            (["title"], {"titles_exclude": ["staff"]}, {"title": "Staff Product Designer"}),
            (["company"], {"company_blocklist": ["ACME, Inc."]}, {}),
            (["place"], {}, {"location": "London, UK"}),
            ([], {}, {"location": "London, UK; Chicago, IL"}),
            (["mode"], {"remote_ok": False}, {"location": "Remote"}),
            (["mode"], {"hybrid_ok": False}, {"mode_hint": "hybrid"}),
            (["place"], {"search_locations": ["New York, NY"]}, {}),
            ([], {"search_locations": ["New York, NY", "Remote"]}, {"location": "Remote"}),
            ([], {"search_locations": ["New York, NY"]}, {"location": "Brooklyn, NY"}),
            ([], {"home_location": "Evanston, IL", "commute_radius_miles": 20}, {}),
            (["place"], {"home_location": "Evanston, IL", "commute_radius_miles": 20}, {"location": "Milwaukee, WI"}),
            (["place"], {"home_location": "Chicago, IL"}, {"location": "Remote", "description": "You must reside in California or Texas."}),
            (["salary"], {"salary_min_annual": 150000}, {"salary_min": 100000, "salary_max": 140000}),
            ([], {"salary_min_annual": 150000}, {"salary_min": 100000, "salary_max": 160000}),
            ([], {"salary_min_annual": 150000}, {}),
            (["level"], {"seniority_exclude": ["staff"]}, {"title": "Staff Product Designer"}),
            (["level"], {"seniority_include": ["senior"]}, {"title": "Junior Product Designer"}),
            (["type"], {}, {"title": "Product Designer (Contract)"}),
            ([], {}, {"title": "Product Designer, B2B"}),
            (["age"], {}, {"date_posted": "2026-11-01"}),
            (["words"], {"must_have_keywords": ["Sketch"]}, {"description": long}),
            ([], {"must_have_keywords": ["figma"]}, {"description": long}),
            (["words"], {"dealbreaker_keywords": ["figma"]}, {"description": long}),
        ]:
            self.assertEqual(why(prefs(**p), **changes), expected, (p, changes))

    def test_blank_settings_filter_nothing_but_titles(self):
        p = check_prefs({**blank(), "titles_include": ["product designer"]})
        for changes in ({"date_posted": "2020-01-01"}, {"location": "London, UK"}, {"title": "Product Designer (Contract)"}, {"title": "Product Designer Intern"}):
            self.assertEqual(why(p, **changes), [], changes)
        self.assertEqual(why(p, title="Nurse"), ["title"])

    def test_older_jobs_stay_only_while_the_company_lists_them(self):
        db = store.connect(":memory:")
        store.save(db, job(source="indeed", source_job_id="a", company="Board Co", date_posted="2026-01-01"))
        store.save(db, job(company="Site Co", date_posted="2026-01-01"))
        passing = lambda: [r[0] for r in db.execute("SELECT company FROM jobs WHERE hard_filter_pass = 1 AND probably_closed = 0")]
        store.refilter(db, prefs())
        self.assertEqual(passing(), ["Site Co"])
        later = "2099-01-01T00:00:00+00:00"
        store.mark_gone(db, {("greenhouse", "Other Co")}, later, prefs())
        store.mark_closed(db)
        store.refilter(db, prefs())
        self.assertEqual(passing(), ["Site Co"])
        store.mark_gone(db, {("greenhouse", "Site Co")}, later, prefs())  # its list was read, and the job wasn't there
        store.mark_closed(db)
        store.refilter(db, prefs())
        self.assertEqual(passing(), [])

    def test_contracts_in_the_small_print(self):
        for text, expected in {"This is a 6-month contract role.": True, "Employment Type: Contract": True, "Contract length: 12 months": True, "W2 only": True, "In this fixed-term role, you will design.": True, "This is a full-time, temporary position": True,
                               "You will own contract negotiation.": False, "Design our contract management tools.": False, "We contract with vendors.": False, "This is a full-time role.": False}.items():
            self.assertEqual(is_contract(text), expected, text)

    def test_titles_with_two_meanings_and_one_companys_titles(self):
        p = prefs(titles_include=["design engineer"], title_needs={"design engineer": ["figma", "react"]}) | {"company_titles": {"acme": ["designer"]}}
        self.assertEqual(why(p, title="Design Engineer", description="Build in React. " * 60), [])
        self.assertEqual(why(p, title="Antenna Design Engineer", description="Tune antennas. " * 60), ["title"])
        self.assertEqual(why(p, title="Designer"), [])
        self.assertEqual(why(p, title="Designer", company="Other"), ["title"])

    def test_a_run_needs_titles(self):
        with mock.patch.object(run.config, "load_prefs", lambda: check_prefs(blank())), mock.patch.object(run.config, "load_companies", lambda: []):
            with self.assertRaises(SettingsError):
                run.run(sync=False)

    def test_settings_mistakes_are_named(self):
        for bad in ({"job_types": ["full-time"]}, {"titles_include": ["("]}, {"salary_min_annual": "120k"}):
            with self.assertRaises(SettingsError):
                prefs(**bad)

    def test_names_yaml_reads_as_true_need_quotes(self):
        with mock.patch.object(config, "_yaml", lambda name: (yaml.safe_load("- {name: Yes, ats: greenhouse, token: acme}"), None)):
            with self.assertRaises(SettingsError):
                config.load_companies()


class Dealbreakers(unittest.TestCase):
    def test_years(self):
        for text, expected in {"10+ years of professional design experience": 10, "At least 10 years of experience": 10, "18 years of relevant experience without a degree": 18, "8–10+ years of product design experience": 8, "6 to 10+ years of experience": 6,
                               "For nearly 20 years, we've built experiences": 0, "10+ years of overall professional experience preferred": 0, "Our 15 years of experience": 0, "10+ years designing apps": 10, "10+ years in product design, including SaaS": 10, "a 10 year plan": 0, "3-5 years of experience. Vest over 10 years.": 3}.items():
            self.assertEqual(years_required(text), expected, text)
        self.assertEqual(why(prefs(too_many_years=10), description="10+ years of design experience. " * 30), ["years"])

    def test_drug_tests(self):
        for text, expected in {"conditioned upon the successful completion of a drug screen": True, "must pass a pre-employment drug test": True, "drug and alcohol testing": True, "We do not require a drug test.": False, "prescription drug coverage": False,
                               "a drug-free workplace": False, "drug discovery": False, "a background check and drug/alcohol screening": True}.items():
            self.assertEqual(bool(drug_test(text)), expected, text)


class Recommended(unittest.TestCase):
    def test_match(self):
        wants = prefs(recommend={"places": ["Remote", "Ohio"], "big_cities": True, "industries": {"Music": ["Acme"]}, "industry_words": {"Film": ["film*"]}, "never": ["Mine"]})["recommend"]
        rate = lambda **c: match({"company": "Other", "location": "", "work_mode": "", "title": "", "description": "", "score": 8} | c, wants, c.get("score", 8))
        self.assertEqual(rate(work_mode="remote", location="Boise, ID"), (70, ""))
        self.assertEqual(rate(location="Dayton, OH, USA"), (70, ""))
        self.assertEqual(rate(location="Brooklyn, NY"), (61, ""))
        self.assertEqual(rate(location="Boise, ID"), (46, ""))
        self.assertEqual(rate(company="Acme Inc", location="Brooklyn, NY"), (81, "Music"))
        self.assertEqual(rate(title="Designer, Filmmaking", location="Brooklyn, NY", score=None), (61, "Film"))
        self.assertEqual(rate(company="Mine"), (0, ""))


class Startups(unittest.TestCase):
    def test_signs(self):
        for text, expected in {"We’ve raised over $14M in funding.": True, "We closed a Series A led by Acme": True, "We're 30 people in New York": True, "about 80 employees": True, "As our founding designer, you": True, "You'll be our second product designer": True,
                               "We're a seed-stage company": True, "We've raised $230 million": False, "a $5.8B valuation": False, "Backed by Acme Ventures": False, "Equity in a rapidly growing startup": False, "Experience at an early-stage startup": False,
                               "Experience at a Series A to C company": False, "a team of more than 22,000 employees": False, "more than 800 people": False, "You've raised the design bar": False}.items():
            self.assertEqual(bool(startup_sign("Product Designer", text)), expected, text)
        self.assertTrue(startup_sign("Founding Brand Designer", ""))
        p = prefs(no_startups=True, not_startups=["Acme Inc"])
        self.assertEqual(why(p, company="Bolt", description="We are a seed-stage company. " * 40), ["startup"])
        self.assertEqual(why(p, description="We are a seed-stage company. " * 40), [])


class Layoffs(unittest.TestCase):
    def test_blocklist_and_layoffs(self):
        db = store.connect(":memory:")
        for i, name in enumerate(["Acme Web Services, Inc.", "Bolt", "Cuts Co", "Small Cuts", "Old Cuts", "Followed", "Giant Labs", "Quiet Giant"]):
            store.save(db, job(source_job_id=str(i), company=name, title=f"Product Designer, Team {i}", description=f"{name} {i} " * 80))
        for name, when, share, people in [("Cuts Co", "2023-02-08", .19, 50), ("Small Cuts", "2023-02-08", .03, 5), ("Old Cuts", "2020-05-01", .3, 90), ("Followed", "2023-02-08", .19, None),
                                          ("Giant Labs", "2023-01-20", None, 12000), ("Giant Labs", "2026-11-23", None, 30)]:
            db.execute("INSERT INTO layoffs VALUES (?, '', ?, ?, ?)", (company_key(name), when, share, people))
        p = prefs(max_age_days=None, company_blocklist={"Layoffs": ["Acme*"], "Private equity": ["Bolt"]}, max_layoff_percent=5, layoffs_since="2021-12-01", flag_layoffs=["Giant*", "Quiet Giant"]) | {"tracked": {"followed"}}
        store.refilter(db, p)
        self.assertEqual({r["company"]: r["reject_reason"] for r in db.execute("SELECT * FROM jobs")}, {
            "Acme Web Services, Inc.": "Layoffs", "Bolt": "Private equity", "Cuts Co": "Laid off 19% in February 2023, says Layoffs.fyi", "Small Cuts": None, "Old Cuts": None, "Followed": None, "Giant Labs": None, "Quiet Giant": None})
        self.assertEqual({r["company"]: r["flag"] for r in db.execute("SELECT * FROM jobs WHERE hard_filter_pass = 1 AND flag IS NOT NULL")}, {
            "Followed": "Laid off 19% in February 2023", "Giant Labs": "Laid off 12,000 people in January 2023, most recently November 2026", "Quiet Giant": "Layoffs in recent years"})

    def test_unreachable_tracker_costs_nothing(self):
        db = store.connect(":memory:")
        with mock.patch.object(layoffs, "look_up", side_effect=ValueError):
            self.assertIn("couldn't be reached", layoffs.update(db, ["Acme"]))
        with mock.patch.object(layoffs, "look_up", return_value=[("2023-02-08", .19, 50)]) as look, mock.patch.object(layoffs.time, "sleep"):
            self.assertEqual((layoffs.update(db, ["Acme"]), layoffs.update(db, ["Acme, Inc."])), (1, 0))
        self.assertEqual((look.call_count, layoffs.worst(db, "2021-12-01")), (1, {"acme": (.19, "2023-02-08")}))


class Duplicates(unittest.TestCase):
    def setUp(self):
        self.db = store.connect(":memory:")

    def count(self):
        return self.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

    def test_same_job_on_three_boards(self):
        self.assertEqual(store.save(self.db, job(source="linkedin", source_job_id="a", company="Acme Inc.", location="Chicago, Illinois, USA", description="short")), "new")
        self.assertEqual(store.save(self.db, job(source="indeed", source_job_id="b", title="Product Designer (Remote)")), "copy")
        self.assertEqual(store.save(self.db, job()), "copy")
        self.assertEqual(store.save(self.db, job()), "seen")
        self.assertEqual(self.count(), 1)
        row = self.db.execute("SELECT * FROM jobs").fetchone()
        self.assertEqual((row["source"], row["company"]), ("greenhouse", "Acme"))  # the company's own page wins
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM job_sources").fetchone()[0], 3)

    def test_levels_stay_separate(self):
        store.save(self.db, job())
        store.save(self.db, job(source_job_id="2", title="Senior Product Designer"))
        store.save(self.db, job(source_job_id="3", title="Staff Product Designer"))
        self.assertEqual(self.count(), 3)

    def test_teams_stay_separate(self):
        store.save(self.db, job(title="Product Designer, Growth"))
        store.save(self.db, job(source_job_id="2", title="Product Designer, Payments"))
        self.assertEqual(self.count(), 2)

    def test_one_opening_in_many_cities(self):
        for _ in range(2):
            for i, city in enumerate(["Chicago, IL", "Austin, TX", "Denver, CO"]):
                store.save(self.db, job(source_job_id=str(i), location=city))
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.db.execute("SELECT location FROM jobs").fetchone()[0], "Chicago, IL; Austin, TX; Denver, CO")

    def test_same_post_under_another_company_name(self):
        text = " ".join(f"Sentence {i} about this one opening." for i in range(60))
        store.save(self.db, job(source="indeed", source_job_id="a", company="Amazon.com", description=text))
        store.save(self.db, job(source="glassdoor", source_job_id="b", company="Amazon.com Services LLC", description=text.replace(". ", ".\n• ")))
        store.save(self.db, job(source="linkedin", source_job_id="c", company="Amazon", description=""))
        self.assertEqual(self.count(), 1)

    def test_keys(self):
        self.assertEqual(dedupe_key("Acme, Inc.", "Sr. Product Designer", "New York, NY, USA"), dedupe_key("ACME", "Product Designer II", "New York City, New York"))
        self.assertEqual(title_key("Senior Product Designer - Growth (Remote)"), "product designer growth")

    def test_saved_jobs_survive_filters(self):
        store.save(self.db, job(date_posted="2020-01-01"))
        self.db.execute("UPDATE jobs SET status = 'saved'")
        store.refilter(self.db, prefs())
        self.assertEqual(self.db.execute("SELECT hard_filter_pass FROM jobs").fetchone()[0], 1)

    def test_closed_after_two_weeks(self):
        store.save(self.db, job(), "2026-12-01T00:00:00+00:00")
        store.save(self.db, job(source_job_id="2", title="UX Designer"), "2026-12-16T00:00:00+00:00")
        store.mark_closed(self.db)
        self.assertEqual([r[0] for r in self.db.execute("SELECT probably_closed FROM jobs ORDER BY first_seen_at")], [1, 0])


class Runs(unittest.TestCase):
    def test_one_broken_source_costs_nothing(self):
        def broken(trip):
            raise RuntimeError("changed format")
        sources = {"linkedin": lambda trip: [job(source="linkedin", source_job_id="a", company="Acme Inc")], "indeed": broken, "greenhouse": lambda trip: [job(date_posted=date.today().isoformat())]}
        db = store.connect(":memory:")
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(
                run, all_sources=lambda trip: sources, notify=mock.DEFAULT), mock.patch.object(run.config, "DATA", Path(folder)), mock.patch.object(
                run.config, "load_prefs", lambda: prefs(profile="")), mock.patch.object(run.config, "load_companies", lambda: []), mock.patch.object(
                run.store, "connect", lambda: db), contextlib.redirect_stdout(io.StringIO()):
            summary = run.run(sync=False)
        self.assertEqual((summary["new"], summary["passing"]), (1, 1))
        self.assertIn("changed format", summary["sources"]["indeed"]["problems"][0])
        self.assertEqual(db.execute("SELECT source FROM jobs").fetchone()[0], "greenhouse")


class Sync(unittest.TestCase):
    def test_phone_changes_come_back_and_private_parts_stay_put(self):
        db = store.connect(":memory:")
        store.save(db, job(date_posted="2020-01-01"))
        job_id = db.execute("SELECT id FROM jobs").fetchone()[0]
        cloud = object.__new__(firebase.Firebase)
        cloud._call = mock.Mock(return_value={job_id: {"status": "saved", "notes": "Ask Sam"}, "gone": {"status": "hidden"}})
        cloud.pull(db)
        store.refilter(db, prefs())
        sent = firebase.payload(db, {"at": "now"})
        self.assertEqual(tuple(db.execute("SELECT status, notes FROM jobs").fetchone()), ("saved", "Ask Sam"))
        self.assertEqual(set(sent), {"list", "details", "rejected", "run"})  # never triage or visit
        self.assertEqual(sent["list"][job_id]["sources"], {"greenhouse": True})


class Scores(unittest.TestCase):
    fit = {"years": 4, "likes": {"Maps": {"points": 2, "words": ["maps", "cartograph*"], "mentions": 2}, "AI": {"points": 2, "words": ["chatbot"]}},
           "dislikes": {"Print design": {"points": 3, "words": ["print"], "title_only": True}}}

    def rate(self, description, title="Product Designer"):
        return score.rate({"title": title, "description": description}, prefs(fit=self.fit)["fit"])

    def test_formula(self):
        for expected, description, title in [
            ((4, "", []), "A job. We like print.", "Product Designer"),
            ((5, "Asks for 4+ years.", []), "4+ years of design experience.", "Product Designer"),
            ((3, "Asks for 8+ years.", []), "8+ years of design experience.", "Product Designer"),
            ((7, "Asks for 0 to 2 years.", []), "0-2 years of design experience.", "Junior Product Designer"),
            ((4, "", []), "One mention of maps.", "Product Designer"),
            ((6, "Maps.", []), "Maps and cartography.", "Product Designer"),
            ((8, "Maps and AI. Asks for 5+ years.", []), "Maps, cartography, a chatbot. 5+ years of design experience.", "Product Designer"),
            ((7, "Maps.", []), "A job.", "Product Designer, Maps"),
            ((1, "", ["Print design"]), "A job.", "Print Product Designer")]:
            self.assertEqual(self.rate(description, title), expected, description)
        self.assertIsNone(self.rate(""))

    def test_ai_ratings_stay_apart(self):
        db = store.connect(":memory:")
        store.save(db, job())
        mine = prefs(max_age_days=None, fit=self.fit)
        store.refilter(db, mine)
        score.run(db, mine)
        job_id, rated = db.execute("SELECT id, score FROM jobs").fetchone()
        self.assertEqual(len(ai.waiting(db)), 1)
        with tempfile.NamedTemporaryFile("w", suffix=".json") as file:
            for bad in ('{"%s": [11, "Too high."]}' % job_id, '{"nope": [5, "No such job."]}', "{"):
                file.seek(0), file.truncate(), file.write(bad), file.flush()
                with self.assertRaises(SettingsError):
                    ai.save(db, file.name)
            file.seek(0), file.truncate(), file.write('{"%s": [9, "Fits."]}' % job_id), file.flush()
            self.assertEqual(ai.save(db, file.name), 1)
        score.run(db, mine)  # the daily run leaves them alone
        self.assertEqual(tuple(db.execute("SELECT score, ai_score, ai_reason FROM jobs").fetchone()), (rated, 9, "Fits."))
        self.assertEqual(ai.waiting(db), [])
        sent = firebase.payload(db, None, mine["recommend"])["list"][job_id]
        self.assertEqual((sent["score"], sent["ai"]["score"]), (rated, 9))
        self.assertEqual(firebase._slim({"score": 0, "closed": False, "why": ""}), {"score": 0})

    def test_off_until_filled_in(self):
        self.assertIn("fit", score.run(store.connect(":memory:"), prefs())["note"])
        with self.assertRaises(SettingsError):
            prefs(fit={"likes": {"Maps": ["maps"]}})


class Reading(unittest.TestCase):
    def test_office_days(self):
        for text, expected in {"This role is an on-site role. This role is in-office at least 4-5 days per week. If you're looking for a fully remote role, this may not be the right fit.": ("hybrid", 4),
                               "Bank location three (3) or more days per week": ("hybrid", 3), "We follow a four-day in-office work model.": ("hybrid", 4), "3 days per week in our Bay Area hub.": ("hybrid", 3),
                               "Work Location: In person": ("onsite", None), "#LI-HYBRID": ("hybrid", None), "Design, engineering, or a related hybrid role": ("", None), "This role is fully remote.": ("remote", None)}.items():
            self.assertEqual((work_mode("", "", text), office_days(text)), expected, text)

    def test_corrections_win(self):
        db = store.connect(":memory:")
        store.save(db, job(description="Eight or more years of design experience. " * 20, mode_hint="remote"))
        mine = prefs(max_age_days=None, too_many_years=10, fit=Scores.fit)
        read = lambda: (store.refilter(db, mine), dict(db.execute("SELECT * FROM jobs").fetchone()))[1]
        first = read()
        self.assertEqual((first["work_mode"], facts.years(first), facts.unproven(first)), ("remote", 8, True))
        def correct(**found):
            with tempfile.NamedTemporaryFile("w", suffix=".json") as file:
                file.write(json.dumps({first["id"]: found})), file.flush()
                ai.save(db, file.name)
            return read()
        fixed = correct(mode="hybrid", days=4, location="Austin, TX, USA")
        self.assertEqual((fixed["work_mode"], facts.days(fixed), fixed["location"], fixed["hard_filter_pass"]), ("hybrid", 4, "Austin, TX, USA", 1))
        self.assertEqual(correct(years=12)["reject_kind"], "years")
        self.assertEqual(correct(skip="A test posting")["reject_reason"], "A test posting")
        with self.assertRaises(SettingsError):
            correct(mode="sometimes")


class Copies(unittest.TestCase):
    def listed(self, *jobs, marks=()):
        db = store.connect(":memory:")
        for i, changes in enumerate(jobs):
            store.save(db, job(source_job_id=str(i), **changes))
        for status, place in marks:
            db.execute("UPDATE jobs SET status = ? WHERE location = ?", (status, place))
        run.finish(db, prefs(max_age_days=None, fit=Scores.fit), {"at": ""})
        return [(r["location"], r["status"]) for r in db.execute("SELECT * FROM jobs WHERE hard_filter_pass = 1 ORDER BY location")]

    def test_merging(self):
        text, other = "You will design maps for hikers. " * 40, "Quite another job, about trains and their timetables. " * 30
        chicago, austin = {"source": "indeed", "location": "Chicago, IL"}, {"source": "glassdoor", "location": "Austin, TX"}
        self.assertEqual(self.listed(chicago | {"description": text}, austin | {"description": text + "Apply now."}), [("Chicago, IL; Austin, TX", "new")])
        self.assertEqual(self.listed(chicago | {"description": text}, austin | {"description": ""}), [("Chicago, IL; Austin, TX", "new")])
        self.assertEqual(len(self.listed(chicago | {"description": text}, austin | {"description": other})), 2)
        self.assertEqual(len(self.listed(chicago | {"description": text}, austin | {"description": "", "title": "Senior Product Designer"})), 2)
        self.assertEqual(len(self.listed(chicago | {"description": text, "title": "Product Designer III"}, austin | {"description": "", "title": "Senior Product Designer"})), 2)
        self.assertEqual(self.listed(chicago | {"description": text}, austin | {"description": text + "Apply now."}, marks=[("saved", "Austin, TX")]), [("Austin, TX; Chicago, IL", "saved")])

    def test_hidden_dislikes(self):
        ads = lambda hide: prefs(fit={"dislikes": {"Works on ads": {"points": 6, "words": ["ads"], "mentions": 2, "hide": hide}}})
        self.assertEqual(why(ads(True), description="Design ads. More ads."), ["dislike"])
        self.assertEqual(why(ads(False), description="Design ads. More ads."), [])


class Consulting(unittest.TestCase):
    def test_consulting(self):
        for text, expected in {"Acme is a consulting company specializing in federal clients.": True, "One of the largest IT and business consulting services firms.": True, "We're not your typical consultants.": True,
                               "Our software integrates with data and consulting partners.": False, "You have previous experience at a consulting firm.": False, "Work with consultants and vendors as needed.": False}.items():
            self.assertEqual(bool(consulting_sign("UX Designer", text)), expected, text)
        self.assertEqual(why(prefs(no_consulting=True), title="Product Designer, Consulting"), ["consulting"])
        self.assertEqual(why(prefs(), title="Product Designer, Consulting"), [])


class Years(unittest.TestCase):
    def test_years_asked(self):
        for text, expected in {"5+ years of design experience.": 5, "0-2 years of design experience.": 0, "You love design.": None, "Eight or more years of experience": 8, "Seven (7) or more years of professional experience": 7, "8+ yrs of experience": 8, "Degree and 6 years of design experience or High School Diploma or GED and 10 years of design experience": 6, "": None}.items():
            self.assertEqual(years_asked(text), expected, text)


class Digest(unittest.TestCase):
    def test_email(self):
        db = store.connect(":memory:")
        for i, (title, place) in enumerate([("Product Designer <Tools>", "Omaha, NE"), ("UX Designer", "Remote")]):
            store.save(db, job(source_job_id=str(i), company=f"Firm {i}", title=title, location=place, description=f"{title} {i} " * 80))
        wants = prefs(recommend={"places": ["Remote"]}, max_age_days=None)
        store.refilter(db, wants)
        db.execute("UPDATE jobs SET flag = 'Laid off 9%' WHERE title = 'UX Designer'")
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(digest, "STAMP", Path(folder) / "stamp"), mock.patch.object(digest, "send") as send:
            with mock.patch.dict("os.environ", {"EMAIL_ADDRESS": "", "EMAIL_APP_PASSWORD": ""}):
                digest.run(db, wants, "")
            send.assert_not_called()  # off until it's set up
            with mock.patch.dict("os.environ", {"EMAIL_ADDRESS": "me@example.com", "EMAIL_APP_PASSWORD": "x"}):
                send.side_effect = digest.DigestError("No luck")
                self.assertEqual(digest.run(db, wants, ""), "No luck")
                send.side_effect = None
                self.assertIsNone(digest.run(db, wants, ""))  # so the next run tries again
                mail = send.call_args[0][0]
                calls = send.call_count
                db.execute("UPDATE jobs SET first_seen_at = '2020-01-01'")
                digest.run(db, wants, "")
                self.assertEqual(send.call_count, calls)  # nothing new, no email
        self.assertEqual((mail["Subject"], mail["To"], mail["From"]), (f"2 new jobs, {date.today():%a %b} {date.today().day}", "me@example.com", "Job board <me@example.com>"))
        page = mail.get_body(("html",)).get_content()
        self.assertIn("Product Designer &lt;Tools&gt;", page)
        self.assertLess(page.index("UX Designer"), page.index("Product Designer"))  # remote first
        self.assertNotIn("Laid off", mail.as_string())
        self.assertEqual(page.count("&#9873;"), 1)  # only next to the one with a flag


class Page(unittest.TestCase):
    def test_links_on_a_page(self):
        company = {"name": "Acme", "url": "https://acme.com/careers", "links": "#jobs a", "proof": "Work at Acme"}
        found = page.openings('<h1>Work at Acme</h1><ul id="jobs"><li><a href="/d"><span>Designer</span> <span>New York</span></a></ul>', company)
        self.assertEqual([(j.title, j.location, j.url) for j in found], [("Designer", "New York", "https://acme.com/d")])
        self.assertEqual(page.openings("<h1>Work at Acme</h1>", company), [])
        with self.assertRaises(ValueError):
            page.openings("<h1>Moved</h1>", company)


class Detect(unittest.TestCase):
    def test_addresses(self):
        for text, expected in {
            "https://job-boards.greenhouse.io/figma/jobs/123": {"ats": "greenhouse", "token": "figma"},
            '<script src="https://boards.greenhouse.io/embed/job_board/js?for=airbnb">': {"ats": "greenhouse", "token": "airbnb"},
            "https://jobs.lever.co/palantir/abc": {"ats": "lever", "token": "palantir"},
            "https://jobs.eu.lever.co/acme": {"ats": "lever", "token": "acme", "region": "eu"},
            "https://jobs.ashbyhq.com/linear": {"ats": "ashby", "token": "linear"},
            "https://jobs.smartrecruiters.com/Canva/1": {"ats": "smartrecruiters", "token": "Canva"},
            "https://salesforce.wd12.myworkdayjobs.com/en-US/External_Career_Site/job/x": {"ats": "workday", "tenant": "salesforce", "host": "salesforce.wd12", "site": "External_Career_Site"},
        }.items():
            self.assertEqual(candidates(text)[0], expected, text)


if __name__ == "__main__":
    unittest.main()
