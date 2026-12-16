import argparse
import os
import subprocess
import sys

from . import config


def main():
    parser = argparse.ArgumentParser(prog="./jobs", description="Collects jobs into one list.")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("run", help="collect, filter, score and send the list to Firebase")
    p.add_argument("--backfill", action="store_true", help="include older posts, for the first run")
    p.add_argument("--only", nargs="+", metavar="SOURCE", help="just these sources, e.g. greenhouse linkedin")
    p.add_argument("--no-sync", action="store_true", help="leave Firebase alone")
    p.add_argument("--scheduled", action="store_true", help=argparse.SUPPRESS)
    commands.add_parser("refresh", help="re-apply preferences.yaml to the jobs already collected")
    p = commands.add_parser("rate", help="for AI recommended: print the jobs to rate, or save ratings from a file")
    p.add_argument("file", nargs="?", help="ratings to save, as JSON")
    p.add_argument("--all", action="store_true", help="print jobs that already have an AI rating too")
    p = commands.add_parser("add", help="add a company from its careers page address")
    p.add_argument("url")
    p.add_argument("--name")
    commands.add_parser("login", help="connect this Mac to the job board on Firebase")
    p = commands.add_parser("site", help="open the site on this Mac")
    p.add_argument("--local", action="store_true", help="show this Mac's jobs without signing in")
    p.add_argument("--port", type=int, default=8791)
    p = commands.add_parser("email", help="get an email when a run finds new jobs")
    p.add_argument("--sample", action="store_true", help="send one now, with the best jobs you haven't opened")
    p.add_argument("--off", action="store_true")
    p = commands.add_parser("schedule", help="collect every day")
    p.add_argument("--hour", type=int, default=7, choices=range(24), metavar="0-23")
    p.add_argument("--off", action="store_true")
    args = parser.parse_args()

    config.load_env()
    try:
        if args.command == "run":
            from . import run, schedule
            if args.scheduled and schedule.answered_check():
                return
            if args.scheduled:
                subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])  # no dozing off halfway through
                run.wait_for_internet()
            run.run(args.backfill, args.only, not args.no_sync)
        elif args.command == "refresh":
            from . import run
            run.refresh()
        elif args.command == "rate":
            from . import ai, db, run
            if args.file:
                print(f"Saved {ai.save(db.connect(), args.file)} AI ratings.")
                run.refresh()
            else:
                ai.show(db.connect(), config.load_prefs()["profile"], args.all)
        elif args.command == "add":
            from . import detect
            detect.add(args.url, args.name)
        elif args.command == "login":
            from . import web
            web.login()
        elif args.command == "email":
            from . import digest
            digest.turn_off() if args.off else digest.sample() if args.sample else digest.set_up()
        elif args.command == "site":
            from . import web
            web.site(args.local, args.port)
        elif args.command == "schedule":
            from . import schedule
            schedule.turn_off() if args.off else schedule.turn_on(args.hour)
            if args.off:
                print("The daily run is off.")
    except (config.SettingsError, RuntimeError) as err:
        sys.exit(str(err))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as err:
        from .firebase import FirebaseError
        if isinstance(err, FirebaseError):
            sys.exit(str(err))
        raise


main()
