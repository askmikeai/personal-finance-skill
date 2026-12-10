// Test only. The local test server (tests/phone_fixture.py) puts this file in a copy of the phone page, at
// /personal-finance-skill-drive/, in place of the page's own start-up line. The published page never has it.
//
// It takes the page through bank sync with nobody tapping, for a browser that no test tool can steer: Safari in
// Apple's iPhone Simulator. It uses SimpleFIN's made-up demo bank, with a demo token from SimpleFIN's developer
// page, and it reloads between steps so that what the browser really saved is what the next step finds. It ends by
// erasing everything. What it saw is listed at the bottom of the page, and ends in PASSED or FAILED.
//
// Opened with #accounts, #money or #key after the address, it stops on that screen instead and gets out of the way,
// so that a person can look at the screen in that browser. What it had saved by then stays until the next run.
const NOTE = "money-check-drive";
const LOOK = location.hash.slice(1);
const state = JSON.parse(sessionStorage.getItem(NOTE) || "null") || { step: 1, lines: [], began: Date.now(), facts: "" };

const box = document.createElement("pre");
box.id = "drive";
Object.assign(box.style, { position: "fixed", left: "0", right: "0", bottom: "0", margin: "0", padding: "8px 10px", maxHeight: "45%",
  overflow: "auto", font: "12px/1.35 ui-monospace, Menlo, monospace", whiteSpace: "pre-wrap", background: "#111", color: "#f2f2f2", zIndex: "99" });
document.body.append(box);

function draw() {
  box.textContent = state.lines.join("\n");
  box.scrollTop = box.scrollHeight;
}

function say(line) {
  state.lines.push(line);
  sessionStorage.setItem(NOTE, JSON.stringify(state));
  draw();
}

// True when this run was asked to stop on the screen that is showing now.
function look(name) {
  if (LOOK !== name) return false;
  say(`STOPPED to look at "${heading()}". Open the address without #${name} to run to the end.`);
  box.style.maxHeight = "2.9em";
  return true;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const screen = () => document.getElementById("screen");
const words = () => screen().innerText.replace(/\s+/g, " ").trim();
const heading = () => { const h = screen().querySelector("h1"); return h ? h.textContent.trim() : ""; };
const idle = () => document.getElementById("busy").hidden;
const button = (label) => [...screen().querySelectorAll("button")].find((b) => b.textContent.trim() === label);

async function until(what, test, ms = 180000) {
  const end = Date.now() + ms;
  for (;;) {
    let got = null;
    try { got = test(); } catch { got = null; }
    if (got) return got;
    if (Date.now() > end) throw new Error(`waited for ${what}. The screen is "${heading()}": ${words().slice(0, 240)}`);
    await sleep(100);
  }
}

async function tap(label) {
  (await until(`the "${label}" button`, () => idle() && button(label))).click();
}

const onScreen = (title) => until(`the "${title}" screen`, () => idle() && heading() === title);
const home = () => until("the first screen", () => idle() && heading() === "Money Check" && button("Try the demo"));

function next() {
  state.step += 1;
  sessionStorage.setItem(NOTE, JSON.stringify(state));
  location.reload();
}

// What the page saved in this browser, emptied before the page starts: an earlier run may have stopped halfway.
// It is emptied and not deleted, because a delete waits until every other tab of this site has closed.
function emptied() {
  return new Promise((resolve) => {
    const asked = indexedDB.open("/keep");
    asked.onerror = () => resolve();
    asked.onsuccess = () => {
      const db = asked.result;
      const stores = [...db.objectStoreNames];
      if (!stores.length) {
        db.close();
        resolve();
        return;
      }
      const change = db.transaction(stores, "readwrite");
      for (const name of stores) change.objectStore(name).clear();
      change.oncomplete = change.onerror = change.onabort = () => {
        db.close();
        resolve();
      };
    };
  });
}

const STEPS = {
  async 1() {
    await home();
    if (!button("Connect my banks")) throw new Error("bank sync is not offered here. The first screen says: " + words().slice(0, 300));
    say("1. The page started, and found its safety rules on.");
    const got = await (await fetch("/__test__/demo-token")).json();
    if (!got.token) throw new Error(got.error || "no demo token");
    await tap("Connect my banks");
    await onScreen("Connect my banks");
    screen().querySelector('input[name="token"]').value = got.token;
    await tap("Connect");
    await onScreen("Your accounts");
    const listed = screen().querySelectorAll("select").length;
    if (!listed) throw new Error("no accounts are listed: " + words().slice(0, 300));
    if (!words().includes("This phone is holding it for now, so that a reload cannot lose it.")) throw new Error("the key is not being held: " + words().slice(0, 300));
    say(`   SimpleFIN's demo bank gave a key and listed ${listed} accounts. The phone is holding the key.`);
    if (look("accounts")) return;
    next();
  },
  async 2() {
    await home();
    if (!button("My money")) throw new Error("after a reload the key was gone. The first screen says: " + words().slice(0, 300));
    say("2. After a reload the held key was still there.");
    await tap("My money");
    await onScreen("Your accounts");
    await tap("Read these accounts");
    await onScreen("My money");
    const read = /(\d+) accounts?, ([\d,]+) transactions?, /.exec(words());
    if (!read) throw new Error("no transactions were read: " + words().slice(0, 300));
    state.facts = read[0];
    say(`   Read: ${read[1]} accounts, ${read[2]} transactions.`);
    if (look("money")) return;
    await tap("Key and data");
    await onScreen("Key and data");
    if (look("key")) return;
    await tap("Remember on this phone");
    await until("the page to say it is saved", () => idle() && words().includes("Saved on this phone, together with your bank history."));
    say("   Remember on this phone: the page says the key and the history are saved.");
    next();
  },
  async 3() {
    await home();
    if (!button("My money")) throw new Error("after a reload nothing was remembered. The first screen says: " + words().slice(0, 300));
    await tap("My money");
    await onScreen("My money");
    if (!words().includes(state.facts)) throw new Error(`the history is not what was read (${state.facts}): ` + words().slice(0, 300));
    say("3. After a reload the key and the history were still there, with the same count.");
    await tap("Key and data");
    await onScreen("Key and data");
    await tap("Erase everything…");
    await onScreen("Erase everything?");
    await tap("Erase everything");
    await until("the page to say it is erased", () => idle() && words().includes("Everything this page had saved on this phone is erased."));
    say("   Erase everything: the page says it is erased.");
    next();
  },
  async 4() {
    await home();
    if (!button("Connect my banks") || button("My money")) throw new Error("something was left after erasing. The first screen says: " + words().slice(0, 300));
    say("4. After a reload nothing was left.");
    say(`PASSED in ${Math.round((Date.now() - state.began) / 1000)} seconds.`);
  },
};

draw();
(async () => {
  try {
    if (state.step === 1) await emptied();
    await import("./app.js");
    await STEPS[state.step]();
  } catch (error) {
    say(`FAILED at step ${state.step}: ${error && error.message ? error.message : error}`);
  }
  if (/^(PASSED|FAILED|STOPPED)/.test(state.lines[state.lines.length - 1] || "")) sessionStorage.removeItem(NOTE);   // a reload starts over
})();
