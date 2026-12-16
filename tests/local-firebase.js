// Stands in for Firebase in ./jobs site --local. Shows the jobs on this Mac,
// and forgets changes when the page closes.
const data = { jobs: await (await fetch('/local.json')).json() };
const watchers = new Set();
const at = (path) => path.split('/').filter(Boolean).reduce((v, k) => v?.[k], data);
const snap = (path) => ({ val: () => structuredClone(at(path) ?? null), exists: () => at(path) != null });

export const initializeApp = () => ({});
export const getAuth = () => ({});
export class GoogleAuthProvider { setCustomParameters() {} }
export const onAuthStateChanged = (_, tell) => { setTimeout(() => tell({ email: 'this Mac' })); };
export const signInWithPopup = async () => {};
export const signOut = async () => {};
export const getDatabase = () => ({});
export const ref = (_, path) => ({ path });
export const child = (parent, path) => ({ path: `${parent.path}/${path}` });
export const get = async ({ path }) => snap(path);
export async function set({ path }, value) {
  const keys = path.split('/');
  const last = keys.pop();
  keys.reduce((v, k) => (v[k] ??= {}), data)[last] = value;
  for (const w of watchers) if (path.startsWith(w.path)) w.tell(snap(w.path));
}
export const update = ({ path }, changes) => set({ path }, { ...at(path), ...changes });
export function onValue({ path }, tell) {
  if (path === '.info/connected') { tell({ val: () => true }); return () => {}; }
  const w = { path, tell };
  watchers.add(w);
  tell(snap(path));
  return () => watchers.delete(w);
}
