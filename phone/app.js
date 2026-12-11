// The screen side of the page. It shows what the worker sends back and tells the worker what was tapped.
// Every screen's words come from Python (finlib/phone_page.py). This file only moves them around.
import config from "./config.mjs";
import { screenFrom } from "./screen.mjs";

const screen = document.getElementById("screen");
const busyBox = document.getElementById("busy");
const busyText = document.getElementById("busy-text");
const busyStop = document.getElementById("busy-stop");
const MAX_FILE = 20_000_000;   // the same limits as finlib/phone.py
const MAX_TOTAL = 40_000_000;
const MAX_FILES = 40;
const BOOT_WAIT = 90_000;      // ms before saying the start is slow
const SLOW_WORK = 15_000;      // ms of working before the page offers to stop
const LOCK = "money-check-phone-page";   // the browser gives this to one open page of this site at a time
const LOCK_TRIES = 4;          // a reload may find the page it replaces still letting go
const LOCK_PAUSE = 250;        // ms between tries
const LOCK_WAIT = 5_000;       // ms the browser has to answer about the lock before the page goes on without it
const FAIL_WAIT = 10_000;      // ms the worker has to say what to show after an error of its own
const BROKEN = "Something went wrong on this page. Reload the page and try again.";

// A screen made here, for when Python cannot start and so cannot make one.
function plain(title, paragraphs, { link = "", again = false } = {}) {
  const header = document.createElement("header");
  const h1 = document.createElement("h1");
  h1.textContent = title;
  header.append(h1);
  const card = document.createElement("section");
  card.className = "card";
  for (const text of paragraphs) {
    const p = document.createElement("p");
    p.textContent = text;
    card.append(p);
  }
  if (link) {
    const p = document.createElement("p");
    p.className = "address";
    const a = document.createElement("a");
    a.href = link;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = link.replace(/^https?:\/\//, "");
    p.append(a);
    card.append(p);
  }
  if (again) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = "Try again";
    button.addEventListener("click", () => location.reload());
    card.append(button);
  }
  screen.replaceChildren(header, card);
}

function cannotRun() {
  plain("This phone's browser can't run this page",
    ["It may be too old, or something stopped the page from starting. Update the browser and try again, or continue on your computer:"],
    { link: config.repo, again: true });
}

function didNotLoad() {
  plain("The page did not finish loading", ["Part of it did not arrive. Check your connection, then try again."], { again: true });
}

// The page is open in another tab of this browser. This one runs nothing, and takes no key, token or file.
function alreadyOpen() {
  plain("This page is already open in another tab",
    ["It works in one tab at a time on this phone, so that two tabs cannot undo each other's changes.",
      "Use the other tab. Or close it, then tap Try again here."],
    { again: true });
}

// A screen arrived holding something no screen of this page uses (screen.mjs). None of it was shown.
function stopped() {
  plain("The page stopped itself",
    ["It was about to show a screen holding something this page never uses, so it showed nothing instead. Your files were not sent anywhere.",
      "Try again. If it happens again with the same files, please report it here:"],
    { link: config.repo, again: true });
}

// ---------------------------------------------------------------- the worker

let worker = null;
let ready = false;
let working = false;
let asking = false;    // true while an answer from SimpleFIN may be on its way. The worker says so (worker.mjs).
let gaveUp = false;
let letGo = null;      // ends this page's turn: called with the worker stopped, it lets another tab run the page
let nextId = 1;
let bootTimer = 0;
let failing = false;   // true while the worker is asked what to show after an error of its own
const pending = new Map();

// How long things took on this visit, in ms, for the About screen. Kept in this page's memory only.
const LOOKS = new Set(["demo", "look", "look_again"]);
const COMMAND = /^[a-z_]{1,40}$/;
let readyMs = null;    // from opening the page to the first screen being shown
let lookMs = null;     // the last look, from the tap to its screen being shown

// Starting failed. "download": a file did not arrive. Anything else: this browser cannot run the page.
function giveUp(reason) {
  if (gaveUp) return;
  gaveUp = true;
  clearTimeout(bootTimer);
  if (worker) worker.terminate();
  if (letGo) letGo();    // nothing runs here any more, so another tab may
  if (reason === "download") didNotLoad();
  else cannotRun();
}

// After an error in the worker outside any answer, the worker is asked what to show. It saves first, and while a key
// SimpleFIN just gave may be only in this page's memory, the program answers with the screen that hands it over
// (worker.mjs, failed). If no answer comes, the plain words.
function afterFailure() {
  return new Promise((resolve) => {
    const id = nextId++;
    const timer = setTimeout(() => {
      pending.delete(id);
      resolve({ ok: false, error: BROKEN });
    }, FAIL_WAIT);
    pending.set(id, (out) => {
      clearTimeout(timer);
      resolve(out);
    });
    try {
      worker.postMessage({ id, cmd: "page_failed", args: {} });
    } catch {
      clearTimeout(timer);
      pending.delete(id);
      resolve({ ok: false, error: BROKEN });
    }
  });
}

// keep: false when the page could not make sure it is the only open tab (begin). The worker then keeps nothing on
// this phone on this visit (worker.mjs).
function startWorker(keep) {
  // Started from a blob so the worker lives under this page's rules. See phone/worker.mjs.
  const address = new URL(keep ? "worker.mjs" : "worker.mjs?keep=off", import.meta.url).href;
  const blob = URL.createObjectURL(new Blob([`await import(${JSON.stringify(address)});\n`], { type: "text/javascript" }));
  try {
    worker = new Worker(blob, { type: "module" });
  } catch {
    giveUp("browser");
    return;
  }
  worker.onmessage = (event) => {
    URL.revokeObjectURL(blob);
    onMessage(event.data);
  };
  worker.onerror = (event) => {
    event.preventDefault();
    if (!ready) {
      giveUp("browser");
      return;
    }
    const waiting = [...pending.values()];
    pending.clear();
    if (!waiting.length) return;
    if (failing) {
      for (const done of waiting) done({ ok: false, error: BROKEN });
      return;
    }
    failing = true;
    afterFailure().then((out) => {
      failing = false;
      for (const done of waiting) done(out);
    });
  };
  bootTimer = setTimeout(() => {
    const boot = document.getElementById("boot");
    if (!ready && boot) boot.textContent = "This is taking a long time. A slow connection can do that on a first visit. If it never finishes, reload the page.";
  }, BOOT_WAIT);
}

function onMessage(message) {
  if (message.event === "progress") {
    const boot = document.getElementById("boot");
    if (boot) boot.textContent = message.text;
  } else if (message.event === "ready") {
    ready = true;
    clearTimeout(bootTimer);
    run("start");
  } else if (message.event === "failed") {
    giveUp(message.reason);
  } else if (message.event === "asking") {
    // The command being worked on may send a request to SimpleFIN. Until its answer is here, the page does not
    // offer to stop.
    if (pending.has(message.id)) {
      asking = true;
      if (!busyStop.hidden) slow();
    }
  } else if (pending.has(message.id)) {
    const done = pending.get(message.id);
    pending.delete(message.id);
    done(message);
  }
}

function send(cmd, args, files) {
  return new Promise((resolve) => {
    const id = nextId++;
    pending.set(id, resolve);
    worker.postMessage({ id, cmd, args, files }, files ? files.map((file) => file.data) : []);
  });
}

// ---------------------------------------------------------------- showing a screen

let slowTimer = 0;

// Python runs away from the screen, so the screen can still offer a way out of work that never finishes. Not while
// an answer from SimpleFIN may be on its way. Stopping then throws the answer away, and the answer to a setup
// token is a key that cannot be had a second time. That wait ends by itself: with the answer, or when the request
// gives up (finlib/browser_http.py sets how long).
function slow() {
  if (asking) {
    busyText.textContent = "Still waiting for SimpleFIN. Keep this page open: if you close or reload it now, the answer is lost.";
    busyStop.hidden = true;
    return;
  }
  busyText.textContent = "Still working. Large files take longer. If it never finishes, stop and start over.";
  busyStop.hidden = false;
}

function setBusy(on, words = "") {
  busyBox.hidden = !on;
  busyText.textContent = words || "Working…";
  clearTimeout(slowTimer);
  busyStop.hidden = true;
  if (on) slowTimer = setTimeout(slow, SLOW_WORK);
  screen.setAttribute("aria-busy", on ? "true" : "false");
  for (const control of screen.querySelectorAll("button, input, select")) control.disabled = on;
}

function trouble(text) {
  const old = document.getElementById("trouble");
  if (old) old.remove();
  const p = document.createElement("p");
  p.id = "trouble";
  p.className = "notice";
  p.setAttribute("role", "alert");
  p.textContent = text;
  screen.prepend(p);
  window.scrollTo(0, 0);
}

let links = new Set();   // the outside addresses a screen may link to, as the program listed them when it started
let deep = false;      // true while a screen other than the first is showing: one step of the phone's Back is in use
let skipPop = false;   // true while a step back that this page made itself is on its way

// Puts a screen up. False when the screen was refused, and a plain notice went up in its place.
function show(out) {
  const made = screenFrom(out.html, links);
  if (!made) {
    stopped();
    return false;
  }
  screen.replaceChildren(made);
  // The page's rules forbid styles written into the markup, so a bar's width arrives as data and is set here.
  for (const bar of screen.querySelectorAll("[data-w]")) {
    const width = Number(bar.dataset.w);
    if (Number.isFinite(width)) bar.style.width = `${Math.max(0, Math.min(100, width))}%`;
  }
  document.title = out.title && out.title !== "Money Check" ? `${out.title} · Money Check` : "Money Check";
  const heading = screen.querySelector("h1");
  if (heading) {
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  }
  window.scrollTo(0, 0);
  // Keep the phone's own Back in step: one step back from any screen is the first screen.
  if (out.home && deep) {
    deep = false;
    skipPop = true;
    history.back();
  } else if (!out.home && !deep) {
    deep = true;
    history.pushState({ deep: true }, "");
  }
  return true;
}

async function run(cmd, args = {}, files = null, words = "") {
  if (working || !ready) return;
  working = true;
  setBusy(true, words);
  if (cmd === "about") args = { ...args, ready_ms: readyMs, look_ms: lookMs };
  const began = performance.now();
  let out;
  try {
    out = await send(cmd, args, files);
  } finally {
    working = false;
    asking = false;    // the answer is here
    setBusy(false);
  }
  if (!out.ok) return trouble(out.error);
  if (cmd === "start" && Array.isArray(out.links)) links = new Set(out.links.filter((address) => typeof address === "string"));
  if (!show(out)) return;
  // The program put up another screen than the one asked for, because something failed: the screen that hands over
  // a key SimpleFIN just gave (finlib/phone.py, _failed). Nothing that was to follow the asked-for screen follows.
  if (out.failed) return;
  if (cmd === "start") readyMs = Math.round(performance.now());    // performance.now() counts from the page being opened
  else if (LOOKS.has(cmd)) lookMs = Math.round(performance.now() - began);
  // The program can ask for one more step straight away: after a key arrives, the list of accounts.
  const next = out.next;
  if (next && typeof next.cmd === "string" && COMMAND.test(next.cmd)) {
    await run(next.cmd, {}, null, typeof next.busy === "string" ? next.busy : "");
  }
}

window.addEventListener("popstate", (event) => {
  if (skipPop) {
    skipPop = false;
  } else if (event.state && event.state.deep) {
    skipPop = true;      // Forward, onto a screen that is no longer kept: stay on the first screen
    history.back();
  } else {
    deep = false;
    run("home");
  }
});

// ---------------------------------------------------------------- taps and forms

async function submit(form) {
  const args = {};
  const picked = [];
  for (const control of form.elements) {
    if (!control.name) continue;
    if (control.type === "file") picked.push(...control.files);
    else if (control.type === "checkbox" || control.type === "radio") {
      if (control.checked) args[control.name] = control.type === "radio" ? control.value : "on";
    } else args[control.name] = control.value;
  }
  let files = null;
  if (form.querySelector("input[type=file]")) {
    if (!picked.length) return trouble("Pick one or more files first.");
    if (picked.length > MAX_FILES) return trouble(`That is ${picked.length} files. This page reads up to ${MAX_FILES} at a time.`);
    const big = picked.find((file) => file.size > MAX_FILE);
    if (big) return trouble(`"${big.name}" is larger than this page can read (20 MB). Export a shorter stretch of time.`);
    // Checked before any file is opened: together they all have to fit in this page's memory.
    if (picked.reduce((sum, file) => sum + file.size, 0) > MAX_TOTAL) {
      return trouble("Together those files are larger than this page can read (40 MB). Pick fewer, or export a shorter stretch of time.");
    }
    try {
      files = await Promise.all(picked.map(async (file) => ({ name: file.name, data: await file.arrayBuffer() })));
    } catch {
      return trouble("Those files could not be opened. Pick them again.");
    }
  }
  return run(form.dataset.cmd, args, files, form.dataset.busy || "");
}

async function shareAddress(button) {
  const url = button.dataset.share;
  if (navigator.share) {
    try {
      await navigator.share({ title: button.dataset.shareTitle || "Money Check", url });
    } catch {
      // closed without sending: nothing to do
    }
    return;
  }
  const label = button.textContent;
  try {
    await navigator.clipboard.writeText(url);
    button.textContent = "Address copied";
  } catch {
    button.textContent = "Copy the address above";
  }
  setTimeout(() => { button.textContent = label; }, 2500);
}

// What the page says around each thing the program hands over to be copied. There are two: the SimpleFIN key, for
// its owner's password manager, and the summary to paste into an AI chat, which has no key in it. When the browser
// will not copy the key, its owner can ask to see it (cannotCopy). The summary is already on its screen.
const COPIES = {
  key_copy: {
    done: "Copied. Paste it somewhere safe.",
  },
  ai_copy: {
    refused: "This browser will not let the page copy. Press and hold the summary below, choose Select All, then Copy.",
    failed: "This browser would not copy the summary. Press and hold the text below, choose Select All, then Copy.",
    done: "Copied. Now paste it into your chat.",
  },
};

// Copies what the program hands over to the phone's clipboard. It goes from the program to the clipboard and
// nowhere else. The key is put on a screen only when the browser will not copy it and its owner then asks to see it
// (cannotCopy). The summary is the text already shown on its screen.
async function copyOut(button) {
  const says = COPIES[button.dataset.copy];
  if (!says || working || !ready) return;
  if (!navigator.clipboard) {
    notCopied(button, says.refused);
    return;
  }
  working = true;
  const label = button.textContent;
  let answer = null;
  const handed = send(button.dataset.copy, {}).then((out) => {
    answer = out;
    if (!out.ok || typeof out.copy !== "string" || !out.copy) throw new Error("nothing to copy");
    return out.copy;
  });
  handed.catch(() => {});
  let copied = false;
  try {
    // Safari lets a page copy only while a tap is being handled, so the clipboard is handed a promise now and
    // the text when it arrives.
    const text = handed.then((value) => new Blob([value], { type: "text/plain" }));
    await navigator.clipboard.write([new ClipboardItem({ "text/plain": text })]);
    copied = true;
  } catch {
    try {
      await navigator.clipboard.writeText(await handed);   // browsers that take only plain text
      copied = true;
    } catch {
      copied = false;
    }
  } finally {
    working = false;
  }
  if (answer && answer.ok && typeof answer.html === "string") {
    show(answer);    // there was nothing to copy, and the program sent a screen saying so
    return;
  }
  if (!copied) {
    notCopied(button, says.failed);
    return;
  }
  button.textContent = says.done;
  setTimeout(() => { button.textContent = label; }, 4000);
}

// The browser would not copy. The key gets a way to copy it by hand; the summary is on the screen already.
function notCopied(button, words) {
  if (button.dataset.copy === "key_copy") cannotCopy(button);
  else trouble(words);
}

// The browser would not copy the key, so its owner can copy it by hand: "Show my key" puts it in a box under the copy
// button, where it can be selected. The words name only that button and the one beside it, which every screen with a
// copy button has. The box is made here, never by the program, and it goes when the screen changes.
function cannotCopy(button) {
  for (const old of screen.querySelectorAll(".by-hand")) old.remove();
  const note = document.createElement("p");
  note.className = "notice by-hand";
  note.setAttribute("role", "alert");
  note.textContent = "This browser would not copy the key. “Show my key” puts it on this screen, so that you can select it and copy it yourself.";
  const reveal = document.createElement("button");
  reveal.type = "button";
  reveal.className = "btn quiet by-hand";
  reveal.textContent = "Show my key";
  reveal.addEventListener("click", () => showKey(reveal, button.dataset.copy));
  button.after(note, reveal);
}

async function showKey(reveal, cmd) {
  if (working || !ready) return;
  const shown = screen.querySelector("textarea.by-hand");
  if (shown) {
    shown.remove();
    reveal.textContent = "Show my key";
    return;
  }
  working = true;
  let out;
  try {
    out = await send(cmd, {});
  } finally {
    working = false;
  }
  if (!out.ok || typeof out.copy !== "string" || !out.copy) {
    if (out.ok && typeof out.html === "string") show(out);    // there was no key, and the program sent a screen saying so
    else trouble(typeof out.error === "string" ? out.error : BROKEN);
    return;
  }
  const box = document.createElement("textarea");
  box.className = "key by-hand";
  box.readOnly = true;
  box.rows = 4;
  for (const [name, value] of [["autocomplete", "off"], ["autocapitalize", "off"], ["autocorrect", "off"], ["spellcheck", "false"],
    ["aria-label", "Your SimpleFIN key"]]) box.setAttribute(name, value);
  box.value = out.copy;
  box.addEventListener("focus", () => box.select());
  reveal.after(box);
  reveal.textContent = "Hide my key";
  box.focus();
  box.select();
}

screen.addEventListener("click", (event) => {
  const share = event.target.closest("button[data-share]");
  if (share) {
    shareAddress(share);
    return;
  }
  const copy = event.target.closest("button[data-copy]");
  if (copy) {
    if (!copy.disabled) copyOut(copy);
    return;
  }
  const button = event.target.closest("button[data-cmd]");
  if (button && !button.disabled) run(button.dataset.cmd, {}, null, button.dataset.busy || "");
});

// The worker, and whatever it is stuck on, goes with the page. Never while an answer from SimpleFIN may be coming.
busyStop.addEventListener("click", () => {
  if (!asking) location.reload();
});

// While an answer from SimpleFIN may be coming, the browser is asked to check before it leaves the page. Phones
// often skip that question, which is why the words on the screen say it too.
window.addEventListener("beforeunload", (event) => {
  if (!asking) return;
  event.preventDefault();
  event.returnValue = true;    // older browsers ask only when this is set
});

// The browser never sends a form of this page anywhere, whatever the form says: every one is stopped here, and
// only a form that names a command goes on, to the program.
document.addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target instanceof HTMLFormElement && screen.contains(event.target) ? event.target : null;
  if (form && form.matches("form[data-cmd]")) submit(form);
});

// ---------------------------------------------------------------- one tab at a time

// Each save makes what the phone keeps match the page that saved (engine.mjs). So two open tabs would undo each
// other: one could put back a key the other had just erased. Only one tab runs the program. It holds a lock that
// the browser keeps for it, and the browser takes the lock back by itself when that tab is closed, reloaded or
// thrown out of memory. The lock is for this whole site, which is also how far what the page saves is shared.

// Asks for the lock without waiting in line. True when this page has it, and it is then held until letGo(). False
// when another tab has it. It throws when the browser refuses to say, or has not said within LOCK_WAIT. A lock granted
// after that is let go at once: by then this page has gone on without it.
function askForLock() {
  return new Promise((resolve, reject) => {
    let late = false;
    const timer = setTimeout(() => {
      late = true;
      reject(new Error("no answer"));
    }, LOCK_WAIT);
    try {
      navigator.locks.request(LOCK, { ifAvailable: true }, (lock) => {
        clearTimeout(timer);
        if (late || !lock) {
          if (!late) resolve(false);
          return undefined;    // a lock this page will not use is let go as soon as this returns
        }
        resolve(true);
        return new Promise((release) => { letGo = release; });
      }).catch((error) => {
        clearTimeout(timer);
        if (!late) reject(error);
      });
    } catch (error) {
      clearTimeout(timer);
      reject(error);
    }
  });
}

async function begin() {
  // A browser without such locks cannot keep two tabs apart. It is as old as the ones that cannot run the page.
  if (!navigator.locks || typeof navigator.locks.request !== "function") {
    cannotRun();
    return;
  }
  for (let n = 0; n < LOCK_TRIES; n++) {
    if (n) await new Promise((resolve) => setTimeout(resolve, LOCK_PAUSE));
    let mine;
    try {
      mine = await askForLock();
    } catch {
      // The browser would not say whether another tab has the page. One set to block this site's data does that.
      // The page runs all the same, but keeps nothing on this phone, so it cannot undo what another tab saved. The
      // program says so on its screens.
      startWorker(false);
      return;
    }
    if (mine) {
      startWorker(true);
      return;
    }
  }
  alreadyOpen();
}

// A browser can put a whole page away when someone leaves it, and bring it back on Back just as it was. A page
// that is put away stops for good: its worker ends and it lets the lock go, so another tab can run. If it is
// brought back it starts again, from what the phone has saved, and asks for the lock like any page that opens.
window.addEventListener("pagehide", (event) => {
  if (!event.persisted) return;
  ready = false;
  asking = false;    // with the worker gone no answer can come, so nothing is left to keep the page open for
  if (worker) worker.terminate();
  if (letGo) letGo();
  plain("This page was put away", ["Tap Try again to open it again."], { again: true });
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});

// ---------------------------------------------------------------- start

if (window.top !== window.self) {
  plain("This page only runs on its own", ["It was opened inside another page, so it stopped. Open it directly:"], { link: location.href });
} else {
  if (history.state && history.state.deep) history.replaceState(null, "");   // a reload starts on the first screen
  begin();
}
