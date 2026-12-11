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
let gaveUp = false;
let nextId = 1;
let bootTimer = 0;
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
  if (reason === "download") didNotLoad();
  else cannotRun();
}

function startWorker() {
  // Started from a blob so the worker lives under this page's rules. See phone/worker.mjs.
  const address = new URL("worker.mjs", import.meta.url).href;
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
    for (const done of pending.values()) done({ ok: false, error: "Something went wrong on this page. Reload the page and try again." });
    pending.clear();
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

function setBusy(on, words = "") {
  busyBox.hidden = !on;
  busyText.textContent = words || "Working…";
  // Python runs away from the screen, so the screen can still offer a way out of work that never finishes.
  clearTimeout(slowTimer);
  busyStop.hidden = true;
  if (on) {
    slowTimer = setTimeout(() => {
      busyText.textContent = "Still working. Large files take longer. If it never finishes, stop and start over.";
      busyStop.hidden = false;
    }, SLOW_WORK);
  }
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
    setBusy(false);
  }
  if (!out.ok) return trouble(out.error);
  if (cmd === "start" && Array.isArray(out.links)) links = new Set(out.links.filter((address) => typeof address === "string"));
  if (!show(out)) return;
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
// its owner's password manager, and the summary to paste into an AI chat, which has no key in it.
const COPIES = {
  key_copy: {
    refused: "This browser will not let the page copy. Use “Remember on this phone” instead.",
    failed: "This browser would not copy the key. Use “Remember on this phone” instead, or try again.",
    done: "Copied. Paste it somewhere safe.",
  },
  ai_copy: {
    refused: "This browser will not let the page copy. Press and hold the summary below, choose Select All, then Copy.",
    failed: "This browser would not copy the summary. Press and hold the text below, choose Select All, then Copy.",
    done: "Copied. Now paste it into your chat.",
  },
};

// Copies what the program hands over to the phone's clipboard. It goes from the program to the clipboard and
// nowhere else. The key is never put on a screen; the summary is the text already shown on its screen.
async function copyOut(button) {
  const says = COPIES[button.dataset.copy];
  if (!says) return;
  if (working || !ready || !navigator.clipboard) {
    if (!navigator.clipboard) trouble(says.refused);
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
    trouble(says.failed);
    return;
  }
  button.textContent = says.done;
  setTimeout(() => { button.textContent = label; }, 4000);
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

busyStop.addEventListener("click", () => location.reload());   // the worker, and whatever it is stuck on, goes with the page

// The browser never sends a form of this page anywhere, whatever the form says: every one is stopped here, and
// only a form that names a command goes on, to the program.
document.addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target instanceof HTMLFormElement && screen.contains(event.target) ? event.target : null;
  if (form && form.matches("form[data-cmd]")) submit(form);
});

// ---------------------------------------------------------------- start

if (window.top !== window.self) {
  plain("This page only runs on its own", ["It was opened inside another page, so it stopped. Open it directly:"], { link: location.href });
} else {
  if (history.state && history.state.deep) history.replaceState(null, "");   // a reload starts on the first screen
  startWorker();
}
