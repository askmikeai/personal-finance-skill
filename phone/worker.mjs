// The part of the page that runs the Python program, away from the screen so the page stays smooth.
//
// phone/app.js starts this from a tiny blob that imports it. Started that way, a worker lives under the page's own
// rules (the Content-Security-Policy in index.html). Loaded directly it would have no rules at all, because a
// worker takes its rules from its own response headers, and the host this page is on cannot send any.
import config from "./config.mjs";
import { rulesAreOn, startEngine } from "./engine.mjs";

const say = (text) => postMessage({ event: "progress", text });

function today() {
  const d = new Date();
  const two = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}

let engine = null;
let protectedHere = null;
let busy = false;
const waiting = [];

async function answer({ id, cmd, args = {}, files = null }) {
  let out;
  try {
    if (files) args.files = engine.putFiles(files);
    if (cmd === "start") Object.assign(args, { protected: protectedHere, can_save: engine.canSave, today: today() });
    out = engine.call(cmd, args);
    if (out.save) {
      out.saved = await engine.save();
      // The phone was asked to keep a change and did not. Whatever that screen says about saving is not true, so
      // the program is asked for the screen that says so, and that one is shown.
      if (!out.saved && engine.canSave) out = { links: out.links, ...engine.call("not_saved", { during: cmd }), saved: false };
    }
  } catch {
    // Said without a word on what was or was not changed: by here the page cannot know.
    out = { ok: false, error: "Something went wrong on this page. Reload the page and try again." };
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
    rulesOn: protectedHere });
  postMessage({ event: "ready" });
  pump();
} catch (error) {
  // "download": a file did not arrive, so trying again can help. Anything else: this browser cannot run it.
  postMessage({ event: "failed", reason: error && error.reason === "download" ? "download" : "browser" });
}
