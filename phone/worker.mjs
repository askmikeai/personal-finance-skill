// The part of the page that runs the Python program, away from the screen so the page stays smooth.
//
// phone/app.js starts this from a tiny blob that imports it. Started that way, a worker lives under the page's own
// rules (the Content-Security-Policy in index.html). Loaded directly it would have no rules at all, because a
// worker takes its rules from its own response headers, and the host this page is on cannot send any.
import config from "./config.mjs";
import { startEngine } from "./engine.mjs";

const say = (text) => postMessage({ event: "progress", text });

// The rules let this worker ask its own site for files, and nothing else. A request to anywhere else has to be
// refused, even the first one here, which never leaves the phone.
//   false  it went through: the rules are not being applied in this browser.
//   true   it was refused, and a request the rules allow went through: this worker can make requests, and that one was stopped.
//   null   nothing went through at all, so the refusal proves nothing.
// Only true lets the program send anything to a bank (finlib/browser_http.py).
async function rulesAreOn() {
  const arrives = async (address, options) => {
    try {
      return (await fetch(address, options)).ok;
    } catch {
      return false;
    }
  };
  if (await arrives("data:text/plain,rules-check")) return false;
  // One of the page's own files, which the browser has just fetched and kept, so this is rarely a second trip to the site.
  return (await arrives(new URL("config.mjs", import.meta.url), { cache: "force-cache" })) ? true : null;
}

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
    if (out.save) out.saved = await engine.save();
  } catch {
    out = { ok: false, error: "Something went wrong on this page. Nothing was changed. Reload the page and try again." };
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
  protectedHere = await rulesAreOn();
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
