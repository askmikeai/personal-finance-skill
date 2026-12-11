// The part of the page that runs the Python program, away from the screen so the page stays smooth.
//
// phone/app.js starts this from a tiny blob that imports it. Started that way, a worker lives under the page's own
// rules (the Content-Security-Policy in index.html). Loaded directly it would have no rules at all, because a
// worker takes its rules from its own response headers, and the host this page is on cannot send any.
import config from "./config.mjs";
import { rulesAreOn, startEngine } from "./engine.mjs";

const say = (text) => postMessage({ event: "progress", text });

// phone/app.js puts "?keep=off" on this file's address when it could not make sure this is the only open tab of the
// page. Then the phone's storage is never opened on this visit (engine.mjs), and the program is told why.
const KEEP = new URL(import.meta.url).searchParams.get("keep") !== "off";
const BROKEN = { ok: false, error: "Something went wrong on this page. Reload the page and try again." };

function today() {
  const d = new Date();
  const two = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}

let engine = null;
let protectedHere = null;
let busy = false;
const waiting = [];

// Something failed outside the program's own answer: a file that would not go in, a save, the engine itself. Before
// anything tells the person to reload, the phone is asked to save what the program has, where it saves at all, so a
// key the phone was to hold is on the phone first. Then the program says what to show (finlib/phone.py,
// _page_failed): while a key SimpleFIN just gave may be only in this page's memory, the screen that hands it over,
// and otherwise the plain words. If even that fails, the plain words.
async function failed() {
  try {
    const saved = engine.canSave ? await engine.save() : false;
    const out = engine.call("page_failed", { saved });
    return out && (out.ok === true || typeof out.error === "string") ? out : BROKEN;
  } catch {
    return BROKEN;
  }
}

async function answer({ id, cmd, args = {}, files = null }) {
  let out;
  // The page asks this itself when the worker reported an error outside any answer (phone/app.js).
  if (cmd === "page_failed") {
    postMessage({ id, ...(await failed()) });
    return;
  }
  try {
    if (files) args.files = engine.putFiles(files);
    if (cmd === "start") Object.assign(args, { protected: protectedHere, can_save: engine.canSave, alone: KEEP, today: today() });
    // Before the command runs, the program counts the requests to SimpleFIN it may send, and the phone saves that
    // count. So a request is in the day's count before it leaves, also when the page is closed while it is on its
    // way. The screen is told as well: while an answer may be coming it does not offer to stop, because stopping
    // then could throw away a key that a setup token was spent on (phone/app.js).
    const ahead = engine.call("count_ahead", { cmd, args });
    if (ahead.asks > 0) postMessage({ event: "asking", id });
    if (ahead.save && !(await engine.save()) && engine.canSave) engine.call("not_saved", { during: "count_ahead" });
    out = engine.call(cmd, args);
    if (out.save) {
      out.saved = await engine.save();
      // The phone was asked to keep a change and did not. Whatever that screen says about saving is not true, so
      // the program is asked for the screen that says so, and that one is shown. The program takes the next thing
      // it is asked, other than this, to mean that the save went through (finlib/phone.py, _settle): nothing may
      // come between a refused save and this call.
      if (!out.saved && engine.canSave) out = { links: out.links, ...engine.call("not_saved", { during: cmd }), saved: false };
    }
  } catch {
    out = await failed();
  }
  postMessage({ id, ...out });
}

async function pump() {
  if (busy || !engine) return;
  busy = true;
  while (waiting.length) await answer(waiting.shift());
  busy = false;
}

self.onmessage = (event) => {
  waiting.push(event.data);
  pump();
};

try {
  protectedHere = await rulesAreOn(new URL("config.mjs", import.meta.url));   // one of the page's own files
  say("Starting Python…");
  const build = { repo: config.repo, commit: config.commit, version: config.version, test: config.test };
  engine = await startEngine({ base: new URL("./", import.meta.url), say, build, pythonBytes: config.python_bytes,
    rulesOn: protectedHere, keep: KEEP });
  postMessage({ event: "ready" });
  pump();
} catch (error) {
  // "download": a file did not arrive, so trying again can help. Anything else: this browser cannot run it.
  postMessage({ event: "failed", reason: error && error.reason === "download" ? "download" : "browser" });
}
