"""Small local web pages: the sign-in for ./jobs login, and a preview of the site."""
import json
import secrets
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlparse

from . import db as store
from .config import ROOT, load_prefs, save_env
from .firebase import payload

PORT = 8791
LOGIN = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Connect the collector</title>
<style>body{font:18px/1.5 system-ui;max-width:34rem;margin:15vh auto;padding:0 24px}button{font:inherit;font-weight:600;padding:12px 20px}</style>
<h1>Connect the collector</h1><p id="say">Sign in with the Google account you use on the job board. This lets the collector on this Mac save jobs to it.</p>
<button id="go">Sign in with Google</button>
<script type="module">
import { initializeApp, getAuth, GoogleAuthProvider, signInWithPopup, signOut } from '/vendor/firebase.js';
import config from '/firebase-config.js';
const auth = getAuth(initializeApp(config, 'collector'));
const say = (t) => { document.getElementById('say').textContent = t; };
document.getElementById('go').onclick = async () => {
  try {
    const google = new GoogleAuthProvider();
    google.setCustomParameters({ prompt: 'select_account' });
    const { user } = await signInWithPopup(auth, google);
    const sent = await fetch('/connect', { method: 'POST', headers: { 'x-page': 'KEY', 'content-type': 'application/json' }, body: JSON.stringify({ token: user.refreshToken, uid: user.uid }) });
    if (!sent.ok) throw new Error('The collector did not answer.');
    await signOut(auth);
    document.getElementById('go').remove();
    say('Connected. You can close this page and go back to the terminal.');
  } catch (err) { say(`That didn't work: ${err.message}`); }
};
</script>"""


class Handler(SimpleHTTPRequestHandler):
    local = False     # show the database on this Mac instead of signing in to Firebase
    key = None        # set while ./jobs login is waiting
    connected = None

    def __init__(self, *args):
        super().__init__(*args, directory=str(ROOT / "docs"))

    def do_GET(self):
        path = urlparse(self.path).path
        if self.key and path == "/login":
            return self._send(LOGIN.replace("KEY", self.key), "text/html; charset=utf-8")
        if self.local and path == "/vendor/firebase.js":
            return self._send((ROOT / "tests/local-firebase.js").read_text(), "text/javascript; charset=utf-8")
        if self.local and path == "/local.json":
            db = store.connect()
            last = db.execute("SELECT summary FROM runs ORDER BY started_at DESC LIMIT 1").fetchone()
            marks = {r["id"]: {"status": r["status"], "notes": r["notes"]} for r in db.execute("SELECT id, status, notes FROM jobs WHERE status != 'new' OR notes != ''")}
            return self._send(json.dumps(payload(db, json.loads(last[0]) if last else None, load_prefs()["recommend"]) | {"triage": marks}), "application/json")
        return super().do_GET()

    def do_POST(self):
        ours = self.key and self.path == "/connect" and secrets.compare_digest(self.headers.get("x-page", ""), self.key)
        if not ours or self.headers.get("host") not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}"):
            return self.send_error(403)
        type(self).connected = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self._send("{}", "application/json")
        Thread(target=self.server.shutdown).start()

    def _send(self, body, kind):
        body = body.encode()
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_header("cache-control", "no-store")
        super().end_headers()

    def log_message(self, *_):
        pass


def site(local=False, port=PORT):
    Handler.local = local
    print(f"Job board: http://localhost:{port}" + ("  (jobs on this Mac. Changes here aren't saved)" if local else ""), flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def login():
    Handler.key = secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    address = f"http://localhost:{PORT}/login"
    print(f"Sign in at {address}")
    webbrowser.open(address)
    server.serve_forever()
    server.server_close()
    save_env("FIREBASE_REFRESH_TOKEN", Handler.connected["token"])
    print("Connected. If you haven't added the jobs section to your database rules yet, paste this next to the others:\n")
    uid = Handler.connected["uid"]
    print(f'''    "jobs": {{\n      ".read": "auth.uid === '{uid}'",\n      ".write": "auth.uid === '{uid}'"\n    }}\n''')
