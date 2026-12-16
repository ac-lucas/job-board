// Sign-in, jobs, and what you've marked. Everything lives under /jobs in the
// shared Firebase project, so the other apps in it are left alone.
//   list, details, rejected, run: written by the collector, only read here
//   triage, visit: written here
import {
  initializeApp, getAuth, GoogleAuthProvider, onAuthStateChanged, signInWithPopup, signOut as leave,
  getDatabase, ref, child, get, set, update, onValue,
} from './vendor/firebase.js';
import config from './firebase-config.js';

const app = initializeApp(config);
const auth = getAuth(app);
const root = ref(getDatabase(app), 'jobs');
let online = false;

// Calls back with { status: 'out' | 'denied' | 'error' | 'ready', email, jobs, triage, run, lastVisit }.
export function watch(tell) {
  let stops = [];
  let turn = 0;
  onValue(ref(getDatabase(app), '.info/connected'), (s) => { online = s.val() === true; });
  onAuthStateChanged(auth, async (user) => {
    const mine = ++turn;
    stops.forEach((stop) => stop());
    stops = [];
    cache.clear();
    if (!user) return tell({ status: 'out' });
    const email = user.email ?? '';
    const refuse = (err) => { if (mine === turn) tell({ status: /permission.denied/i.test(`${err?.code} ${err?.message}`) ? 'denied' : 'error', email }); };
    // The database rules decide who gets in: anyone else is refused here.
    let lastVisit;
    try { lastVisit = await visit(); } catch (err) { return refuse(err); }
    if (mine !== turn) return;
    const now = {};
    for (const part of ['list', 'triage', 'run']) {
      stops.push(onValue(child(root, part), (snap) => {
        now[part] = snap.val() ?? {};
        if (part === 'list') cache.clear(); // a new collecting run
        if (now.list && now.triage && now.run) tell({ status: 'ready', email, jobs: now.list, triage: now.triage, run: now.run, lastVisit });
      }, refuse));
    }
  });
}

// When you last looked, on any device. Coming back within the hour counts as the same visit.
async function visit() {
  const at = Date.now();
  const last = (await get(child(root, 'visit'))).val();
  const before = !last ? 0 : at - last.now > 3600e3 ? last.now : last.before ?? 0;
  set(child(root, 'visit'), { now: at, before }).catch(() => {});
  return before;
}

export async function signIn() {
  const google = new GoogleAuthProvider();
  google.setCustomParameters({ prompt: 'select_account' });
  try { await signInWithPopup(auth, google); } catch (err) {
    if (err.code === 'auth/popup-closed-by-user' || err.code === 'auth/cancelled-popup-request') return;
    if (err.code === 'auth/popup-blocked') throw new Error('Your browser blocked the sign-in window. Allow pop-ups for this site, then try again.');
    if (err.code === 'auth/unauthorized-domain') throw new Error("This web address isn't on Firebase's list of authorized domains yet.");
    throw new Error("Couldn't sign in. Check your connection and try again.");
  }
}
export const signOut = () => leave(auth);

const cache = new Map();
function once(path) {
  if (!cache.has(path)) {
    const loading = get(child(root, path)).then((s) => s.val() ?? {});
    loading.catch(() => cache.delete(path)); // try again next time
    cache.set(path, loading);
  }
  return cache.get(path);
}
export const details = (id) => once(`details/${id}`);
export const rejected = () => once('rejected');

export async function mark(id, changes) {
  if (!online) throw new Error("You're offline, so that wasn't saved.");
  try { await update(child(root, `triage/${id}`), { ...changes, at: Date.now() }); } catch {
    throw new Error("Couldn't save that. Check your connection and try again.");
  }
}
