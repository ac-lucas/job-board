"""The daily run, through macOS's launchd. If the Mac is asleep at that hour it runs on waking."""
import os
import plistlib
import subprocess
import time
from pathlib import Path

from .config import DATA, ROOT

LABEL = "job-board.daily"
PLIST = Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
LOG = Path.home() / "Library/Logs/job-board.log"  # not in this folder: macOS may stop launchd itself from writing here
STAMP = DATA / "schedule-check"


def _launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def turn_off():
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    PLIST.unlink(missing_ok=True)


def turn_on(hour):
    """Sets the schedule, then starts it once in test mode to prove macOS lets it read this folder."""
    DATA.mkdir(exist_ok=True)
    turn_off()
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    python = str(ROOT / ".venv/bin/python")
    plist = {
        "Label": LABEL, "ProgramArguments": [python, "-m", "collector", "run", "--scheduled"],
        "EnvironmentVariables": {"PYTHONPATH": str(ROOT)}, "StartCalendarInterval": {"Hour": hour, "Minute": 0},
        "StandardOutPath": str(LOG), "StandardErrorPath": str(LOG),
    }
    PLIST.write_bytes(plistlib.dumps(plist))
    STAMP.write_text("waiting")
    started = _launchctl("bootstrap", f"gui/{os.getuid()}", str(PLIST))
    if started.returncode:
        raise RuntimeError(f"macOS didn't accept the schedule: {started.stderr.strip()}")
    print("Testing it. If macOS asks whether Python can use your Documents folder, choose Allow.")
    _launchctl("kickstart", f"gui/{os.getuid()}/{LABEL}")
    for _ in range(60):
        time.sleep(1)
        if STAMP.read_text() == "ok":
            STAMP.unlink()
            print(f"Done. Jobs will be collected every day at {hour}:00.")
            return
    print("The schedule is set, but the test run couldn't read this folder. In System Settings, open Privacy & Security, then Files & Folders, "
          "and turn on Documents for Python. Then run ./jobs schedule again.")


def answered_check():
    """True when this launch is the test above rather than a real daily run."""
    if STAMP.exists():
        STAMP.write_text("ok")
        return True
    return False
