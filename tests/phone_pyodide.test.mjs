// The Python program inside the real Pyodide: the same files the phone page loads, run here without a browser.
//
//   node --test tests/phone_pyodide.test.mjs       (needs `npm ci --ignore-scripts`; every name and number is invented)
//
// It builds the page (phone/build.py), starts Pyodide from the built folder, unpacks the built finlib.zip into it,
// and checks that the program gives the same screens there as ordinary Python gives on a computer.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import test, { after, before } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const python = process.env.FINANCE_TEST_PYTHON || "python";
const TODAY = "2026-12-10";
const sha = (text) => createHash("sha256").update(text, "utf8").digest("hex");

// A stand-in for the browser's XMLHttpRequest. Python reaches it the way it reaches the real one, through `js`.
const asked = [];
let answer = { status: 200, text: "" };
globalThis.XMLHttpRequest = class {
  open(method, url, waitInBackground) { this.url = url; asked.push(["open", method, url, waitInBackground]); }
  setRequestHeader(name, value) { asked.push(["header", name, value]); }
  send(...body) {
    asked.push(["send", ...body]);
    if (answer.fail) throw new Error(answer.fail);
    // answer.by: a made-up SimpleFIN that answers each request by what was asked (tests/phone_bank.py).
    const now = answer.by ? answer.by(asked) : answer;
    this.status = now.status;
    this.responseText = now.text;
    this.responseURL = now.landed || this.url;
  }
};

let folder;
let pyodide;
let run;

before(async () => {
  folder = mkdtempSync(path.join(os.tmpdir(), "finance-phone-pyodide-"));
  const page = path.join(folder, "page");
  execFileSync(python, [path.join(root, "phone", "build.py"), "--origin", "http://localhost:8767", "--out", page, "--commit", ""], { cwd: root });
  const { loadPyodide } = await import(pathToFileURL(path.join(page, "pyodide", "pyodide.mjs")).href);
  pyodide = await loadPyodide({ stdout: () => {}, stderr: () => {} });
  pyodide.unpackArchive(new Uint8Array(readFileSync(path.join(page, "finlib.zip"))), "zip", { extractDir: "/app" });
  pyodide.runPython(`
import json, sys
sys.path.insert(0, "/app")
from finlib import browser_http, phone, simplefin
browser_http.install(True)
app = phone.Phone("/keep", "/session", build={"repo": "https://github.com/example/money"})
`);
  run = (code) => pyodide.runPython(code);
});

after(() => {
  if (folder) rmSync(folder, { recursive: true, force: true });
});

// The same commands in ordinary Python, on this computer. A command may bring picked files: their text, in order.
function onComputer(commands) {
  const script = `
import json, shutil, sys, tempfile
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(root)})
from finlib import phone
scratch = Path(tempfile.mkdtemp())
app = phone.Phone(scratch / "keep", scratch / "session", build={"repo": "https://github.com/example/money"})
out = []
for cmd, args, *picked in json.loads(sys.argv[1]):
    for n, text in enumerate(picked[0] if picked else []):
        app.incoming.mkdir(parents=True, exist_ok=True)
        (app.incoming / str(n)).write_bytes(text.encode("utf-8"))
    out.append(app.handle(cmd, args))
shutil.rmtree(scratch, ignore_errors=True)
print(json.dumps(out))
`;
  return JSON.parse(execFileSync(python, ["-c", script, JSON.stringify(commands)], { cwd: root, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 }));
}

// And here, inside Pyodide.
function onPhone([cmd, args, picked = []]) {
  picked.forEach((text, n) => {
    pyodide.FS.mkdirTree("/session/incoming");
    pyodide.FS.writeFile(`/session/incoming/${n}`, new TextEncoder().encode(text));
  });
  return JSON.parse(run(`app.handle_json(${JSON.stringify(cmd)}, ${JSON.stringify(JSON.stringify(args))})`));
}

const months = [5, 6, 7, 8, 9, 10, 11].map((m) => String(m).padStart(2, "0"));
const CARD = "Date,Description,Amount\n" + months.map((m) => `2026-${m}-03,STREAMBOX MONTHLY,-13.49\n2026-${m}-17,CORNER GROCERY,-${30 + Number(m)}.25\n`).join("");
const BANK = "Date,Description,Amount,Balance\n" + months.map((m) => `2026-${m}-01,ACME STUDIO PAYROLL,2100.00,\n2026-${m}-05,PAPERTRAIL NOTES,-12.62,\n`).join("");
const listed = (folder) => pyodide.FS.readdir(folder).filter((name) => name !== "." && name !== "..");

test("the whole program loads inside Pyodide", () => {
  const loaded = JSON.parse(run(`
import importlib, pkgutil, finlib
json.dumps(sorted(m.name for m in pkgutil.iter_modules(finlib.__path__) if importlib.import_module("finlib." + m.name)))
`));
  for (const name of ["browser_http", "categorize", "db", "demo", "importer", "look", "parsers", "phone", "recurring", "report", "simplefin"]) {
    assert.equal(loaded.includes(name), true, name + " did not load: " + loaded.join(" "));
  }
  assert.equal(run("import sqlite3, ssl, zipfile, csv, hashlib, decimal; sqlite3.sqlite_version_info >= (3, 35)"), true);
});

test("the phone gives the same screens as a computer, to the byte", () => {
  // Every kind of screen this version has: the first one, the demo, the two fixed ones, a look at picked files, the
  // same files read another way, forgetting them, a file that is not a bank file, and a rules file picked alone.
  const commands = [
    ["start", { protected: true, can_save: true, today: TODAY }], ["home", {}], ["demo", {}], ["computer", {}], ["about", {}],
    // A name with letters a screen has to escape, and none that Windows refuses in a file name: this runs there too.
    ["look", { files: [{ slot: 0, name: "card.csv" }, { slot: 1, name: "bank & co's.csv" }] }, [CARD, BANK]],
    ["look_again", { "kind:0": "credit", "sign:1": "positive", separate: "on" }],
    ["about", { ready_ms: 1234, look_ms: 567 }],
    ["forget", {}],
    ["look_again", {}],
    ["look", { files: [{ slot: 0, name: "notes.csv" }] }, ["just some words\nand some more of them\n"]],
    ["look", { files: [{ slot: 0, name: "rules.json" }] }, ['{"rules": []}']],
    ["look", { files: [] }],
  ];
  const here = commands.map(onPhone);
  const there = onComputer(commands);
  for (const [n, [cmd]] of commands.entries()) {
    assert.equal(here[n].ok, true, cmd);
    assert.equal(there[n].ok, true, cmd);
    assert.equal(sha(here[n].html), sha(there[n].html), `${cmd} (step ${n + 1}): the screen made inside Pyodide differs from the one made by ordinary Python`);
  }
  assert.match(here[2].html, /class="figure">\$222 /);
  assert.match(here[2].html, /17 subscriptions: \$221\.87 a month/);
  assert.match(here[5].html, /A quick look at your money/);
  assert.match(here[5].html, /bank &amp; co&#x27;s\.csv/, "a file's name is escaped on its way to the screen");
  assert.match(here[8].html, /Those files are forgotten\./);
  assert.match(here[10].html, /These files could not be read/);
  assert.match(here[11].html, /Those files did not load/);
  assert.deepEqual(listed("/session"), [], "and nothing of the files is left in the page's memory");
});

test("picked files are read from the page's memory", () => {
  const card = "Date,Description,Amount\n" + [5, 6, 7, 8, 9, 10, 11].map((m) =>
    `2026-${String(m).padStart(2, "0")}-03,STREAMBOX MONTHLY,-13.49\n2026-${String(m).padStart(2, "0")}-17,CORNER GROCERY,-${30 + m}.25\n`).join("");
  pyodide.FS.mkdirTree("/session/incoming");
  pyodide.FS.writeFile("/session/incoming/0", new TextEncoder().encode(card));
  const out = JSON.parse(run(`app.handle_json("look", json.dumps({"files": [{"slot": 0, "name": "<b>card.csv"}]}))`));
  assert.equal(out.ok, true);
  assert.match(out.html, /A quick look at your money/);
  assert.match(out.html, /&lt;b&gt;card\.csv/);
  assert.doesNotMatch(out.html, /<b>card/);
  assert.equal(JSON.parse(run(`app.handle_json("forget", "{}")`)).ok, true);
  assert.deepEqual(pyodide.FS.readdir("/session").filter((name) => !name.startsWith(".")), []);
});

test("a file with a very long name is read, and is gone when the page says it is forgotten", () => {
  // The folders in a page's memory take a name over 255 bytes and then list it cut short, so nothing can find it
  // again to delete it. Letters outside English are two to four bytes each, so such a name need not look long.
  const names = ["\u6f22".repeat(83) + ".csv", "\u6f22".repeat(100) + ".csv", "\u{1d518}".repeat(116) + ".csv", "a".repeat(300) + ".csv", "\u00e9".repeat(200)];
  const before = listed("/tmp");
  const out = onPhone(["look", { files: names.map((name, slot) => ({ slot, name })) }, names.map(() => CARD)]);
  assert.equal(out.ok, true, run("app.last_error"));
  assert.match(out.html, /A quick look at your money/);
  for (const name of listed("/session/files")) assert.equal(new TextEncoder().encode(name).length <= 190, true, "kept under a name the page can list: " + name.length);
  assert.equal(listed("/session/files").length, names.length);
  assert.deepEqual(listed("/session").sort(), ["files"], "the look's own copies are gone as soon as it is done");
  const forgot = onPhone(["forget", {}]);
  assert.match(forgot.html, /Those files are forgotten\./);
  assert.deepEqual(listed("/session"), []);
  assert.deepEqual(listed("/tmp"), before, "and no copy was made anywhere else");

  // And if a name the page cannot list ever did get in, it says the files are still there. It does not say they are gone.
  const stuck = "/session/files/" + "a".repeat(300) + ".csv";
  pyodide.FS.mkdirTree("/session/files");
  pyodide.FS.writeFile(stuck, "Date,Description,Amount\n");
  const honest = onPhone(["forget", {}]);
  assert.equal(honest.ok, true);
  assert.doesNotMatch(honest.html, /forgotten/);
  assert.match(honest.html, /could not be cleared from this page&#x27;s memory\. Close this page, or reload it, and they are gone\./);
  pyodide.FS.unlink(stuck);    // by its whole name, which is the one way left to reach it
  pyodide.FS.rmdir("/session/files");
  assert.match(onPhone(["forget", {}]).html, /Those files are forgotten\./);
});

test("a visit is counted in the folder the phone keeps", () => {
  assert.deepEqual(JSON.parse(pyodide.FS.readFile("/keep/phone.json", { encoding: "utf8" })), { visits: 1, last: TODAY });
});

test("a bank request goes out through the browser, with the login and nothing else", () => {
  const claim = "https://beta-bridge.simplefin.org/simplefin/claim/MADE-UP-TOKEN-7c1";
  const access = "https://made-up-user:made-up-password-9f3@beta-bridge.simplefin.org/simplefin";
  asked.length = 0;
  answer = { status: 200, text: access };
  assert.equal(run(`simplefin.claim(${JSON.stringify(Buffer.from(claim).toString("base64"))})`), access);
  assert.deepEqual(asked, [["open", "POST", claim, false], ["send"]]);

  asked.length = 0;
  answer = { status: 200, text: JSON.stringify({ accounts: [{ id: "made-up" }], errlist: [] }) };
  assert.equal(run(`len(simplefin.fetch(${JSON.stringify(access)}, balances_only=True)["accounts"])`), 1);
  assert.equal(asked.length, 3);
  assert.deepEqual(asked[0].slice(0, 2), ["open", "GET"]);
  assert.equal(asked[0][2].startsWith("https://beta-bridge.simplefin.org/simplefin/accounts?version=2"), true);
  assert.equal(asked[0][2].includes("made-up-password"), false, "the login is not part of the address");
  assert.deepEqual(asked[1], ["header", "Authorization", "Basic " + Buffer.from("made-up-user:made-up-password-9f3").toString("base64")]);
  assert.deepEqual(asked[2], ["send"]);
});

test("nothing goes to a bank unless the page found its rules on", () => {
  // phone/engine.mjs hands Python what the page's check found, as JavaScript's true or false. Only a real yes counts.
  const claim = Buffer.from("https://beta-bridge.simplefin.org/simplefin/claim/MADE-UP-TOKEN-7c1").toString("base64");
  const access = "https://made-up-user:made-up-password-9f3@beta-bridge.simplefin.org/simplefin";
  const tried = (code) => run(`
try:
    ${code}
    said = "it was sent"
except simplefin.SimpleFinError as e:
    said = str(e)
said
`);
  answer = { status: 200, text: access };
  try {
    for (const found of [false, null, undefined, 1, "true", {}]) {
      pyodide.globals.set("_found", found);
      run("browser_http.install(_found)");
      asked.length = 0;
      for (const code of [`simplefin.claim(${JSON.stringify(claim)})`, `simplefin.fetch(${JSON.stringify(access)})`]) {
        const said = tried(code);
        assert.match(said, /not applying the page's safety rules, so bank sync is switched off here/, String(found));
        assert.equal(said.includes("made-up-password"), false);
      }
      assert.deepEqual(asked, [], `with ${String(found)}, the browser is never asked to send anything`);
    }
    pyodide.globals.set("_found", true);
    run("browser_http.install(_found)");
    assert.equal(tried(`simplefin.claim(${JSON.stringify(claim)})`), "it was sent");
    assert.equal(asked.length, 2);
  } finally {
    run("browser_http.install(True)");
  }
});

test("what goes wrong on the way comes back in plain words, without the key", () => {
  const access = "https://made-up-user:made-up-password-9f3@beta-bridge.simplefin.org/simplefin";
  const said = (code) => run(`
try:
    ${code}
    said = "nothing went wrong"
except simplefin.SimpleFinError as e:
    said = str(e)
said
`);
  answer = { status: 403, text: "" };
  assert.match(said(`simplefin.fetch(${JSON.stringify(access)})`), /SimpleFIN refused the connection/);
  answer = { status: 0, text: "" };
  assert.match(said(`simplefin.fetch(${JSON.stringify(access)})`), /Couldn't reach SimpleFIN/);
  answer = { fail: `NetworkError when attempting to fetch ${access}` };
  const words = said(`simplefin.fetch(${JSON.stringify(access)})`);
  assert.match(words, /Couldn't reach SimpleFIN/);
  assert.equal(words.includes("made-up-password"), false);
  answer = { status: 200, text: "{}", landed: "https://evil.example/simplefin/accounts" };
  assert.match(said(`simplefin.fetch(${JSON.stringify(access)})`), /an address this page does not trust/);
  asked.length = 0;
  assert.match(said(`simplefin.fetch("https://made-up-user:pw@evil.example\\\\@beta-bridge.simplefin.org/simplefin")`), /doesn't look like a SimpleFIN address/);
  assert.match(said(`simplefin.fetch("https://made-up-user:pw@simplefin.org.evil.example/simplefin")`), /doesn't look like a SimpleFIN address/);
  assert.deepEqual(asked, [], "nothing is sent to an address that is not SimpleFIN's");
});


// ---------------------------------------------------------------- bank sync

const BANK_DAY = "2026-12-01";   // tests/phone_bank.py, TODAY: the made-up bank's year ends the day before
const bankScript = path.join(root, "tests", "phone_bank.py");
const secrets = ["made-up-password-9f3", "made-up-user", "MADE-UP-TOKEN-7c1"];

// The made-up SimpleFIN, asked the way a browser would ask the real one: by the last request Python made.
function madeUpBank(log) {
  const sent = log.lastIndexOf(log.findLast((entry) => entry[0] === "open"));
  const [, method, url] = log[sent];
  const login = log.slice(sent).find((entry) => entry[0] === "header" && entry[1] === "Authorization");
  return JSON.parse(execFileSync(python, [bankScript, method, url, login ? login[2] : "-", BANK_DAY], { cwd: root, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 }));
}

// The same commands in ordinary Python on this computer, where the made-up bank is asked directly.
function bankOnComputer(commands) {
  const script = `
import json, shutil, sys, tempfile
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(root)})
sys.path.insert(0, ${JSON.stringify(path.join(root, "tests"))})
import phone_bank
from finlib import phone
scratch = Path(tempfile.mkdtemp())
app = phone.Phone(scratch / "keep", scratch / "session", build={"repo": "https://github.com/example/money"},
                  claimer=phone_bank.claimer(), fetcher=phone_bank.fetcher())
out = [app.handle(cmd, args) for cmd, args in json.loads(sys.argv[1])]
shutil.rmtree(scratch, ignore_errors=True)
print(json.dumps(out))
`;
  return JSON.parse(execFileSync(python, ["-c", script, JSON.stringify(commands)], { cwd: root, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 }));
}

test("bank sync gives the same screens inside Pyodide as on a computer, and sends SimpleFIN only the login", () => {
  const token = Buffer.from("https://beta-bridge.simplefin.org/simplefin/claim/MADE-UP-TOKEN-7c1").toString("base64");
  // count_ahead is what the page asks before a command that may send a request (phone/worker.mjs). not_saved is
  // what it asks when the phone refuses a save, here as if it had refused the one after key_remember.
  const commands = [
    ["start", { protected: true, can_save: true, today: BANK_DAY }], ["bank", {}], ["count_ahead", { cmd: "connect", args: { token } }],
    ["connect", { token }], ["accounts", {}], ["accounts_save", { "type:6": "skip" }], ["key", {}], ["sync", {}], ["key_remember", {}],
    ["not_saved", { during: "key_remember" }], ["save_again", {}], ["bank", {}], ["home", {}],
    ["key_unremember", {}], ["key_saved", {}], ["key_forget", {}], ["bank", {}], ["erase", {}], ["erase_go", {}],
  ];
  run(`bank = phone.Phone("/bank-keep", "/bank-session", build={"repo": "https://github.com/example/money"})`);
  const onBank = ([cmd, args]) => JSON.parse(run(`bank.handle_json(${JSON.stringify(cmd)}, ${JSON.stringify(JSON.stringify(args))})`));
  const where = {};
  asked.length = 0;
  answer = { by: madeUpBank };
  let here;
  try {
    here = commands.map((command) => {
      const out = onBank(command);
      // What is where on the phone after each step, by the names of the files alone.
      where[command[0]] = JSON.parse(run(`
import os
json.dumps(sorted(os.path.join(folder, name)[1:] for top in ("/bank-keep", "/bank-session") for folder, _, names in os.walk(top) for name in names))
`));
      return out;
    });
  } finally {
    answer = { status: 200, text: "" };
  }
  const there = bankOnComputer(commands);
  // Two things differ by design, both read from the clock: the hour of the sync, and how many minutes are left to
  // wait before the next one (a second ticking over between the two runs moves that count from 11 to 10).
  const steady = (html) => html.replace(/Last synced [A-Z][a-z]{2} \d{1,2}, \d{4} at \d\d:\d\d\./g, "Last synced.")
    .replace(/try again in \d+ minutes?\./g, "try again in a few minutes.");
  const at = (cmd) => here[commands.findIndex(([name]) => name === cmd)];
  for (const [n, [cmd]] of commands.entries()) {
    assert.equal(here[n].ok, true, `${cmd}: ${run("bank.last_error")}`);
    assert.equal(there[n].ok, true, cmd);
    // Counting ahead answers with a number and no screen.
    assert.equal(typeof here[n].html, cmd === "count_ahead" ? "undefined" : "string", cmd);
    assert.equal(sha(steady(here[n].html || "")), sha(steady(there[n].html || "")), `${cmd} (step ${n + 1}): the screen made inside Pyodide differs from the one made by ordinary Python`);
    assert.deepEqual([here[n].save, here[n].next, here[n].title, here[n].asks], [there[n].save, there[n].next, there[n].title, there[n].asks], cmd);
    for (const secret of secrets) assert.equal(JSON.stringify(here[n]).includes(secret), false, `${cmd}: a screen holds part of the key or the token`);
  }
  assert.deepEqual([at("count_ahead").asks, at("count_ahead").save], [1, true], "the request for the token is counted, and saved, before it is sent");
  assert.match(at("accounts_save").html, /7 accounts, \d+ transactions,/);
  assert.match(at("accounts_save").html, /Subscriptions found/);
  assert.match(at("sync").html, /Synced a few minutes ago\./);
  assert.match(at("not_saved").html, /Meant to be saved on this phone, together with your bank history\. But the phone did not take the last save/);
  assert.match(at("save_again").html, /This phone took the save\. What it has stored now matches this page\./);

  // Where the key and the history were, step by step.
  assert.deepEqual(where.connect, ["bank-keep/hold/simplefin_access", "bank-keep/phone.json", "bank-session/bank/data/simplefin_access"]);
  assert.equal(where.accounts_save.includes("bank-session/bank/data/finances.db"), true);
  assert.equal(where.accounts_save.some((name) => name.startsWith("bank-keep/bank/")), false, "Remember was off: nothing of bank sync is saved but the held key");
  assert.equal(where.key_remember.includes("bank-keep/bank/data/finances.db"), true);
  assert.equal(where.key_remember.includes("bank-keep/bank/data/simplefin_access"), true);
  assert.equal(where.key_remember.some((name) => name.startsWith("bank-session/") || name.includes("hold")), false);
  assert.equal(where.key_unremember.some((name) => name.startsWith("bank-keep/bank")), false);
  assert.equal(where.key_forget.some((name) => name.endsWith("simplefin_access")), false);
  assert.equal(where.key_forget.includes("bank-session/bank/data/finances.db"), true, "forgetting the key keeps the history");
  assert.deepEqual(where.erase_go, []);

  // What left for SimpleFIN: one claim with nothing attached, then three requests carrying the login as a header.
  const opened = asked.filter((entry) => entry[0] === "open");
  assert.deepEqual(opened.map((entry) => entry[1]), ["POST", "GET", "GET", "GET"]);
  assert.deepEqual(opened.map((entry) => entry[3]), [false, false, false, false]);
  assert.equal(opened[0][2], "https://beta-bridge.simplefin.org/simplefin/claim/MADE-UP-TOKEN-7c1");
  for (const [, , url] of opened.slice(1)) {
    assert.equal(url.startsWith("https://beta-bridge.simplefin.org/simplefin/accounts?version=2"), true);
    assert.equal(secrets.some((secret) => url.includes(secret)), false, "the login is never part of an address");
  }
  assert.equal(opened[1][2].includes("balances-only=1"), true, "the list of accounts asks for no transactions");
  const headers = asked.filter((entry) => entry[0] === "header");
  assert.deepEqual(headers, Array(3).fill(["header", "Authorization", "Basic " + Buffer.from("made-up-user:made-up-password-9f3").toString("base64")]));
  assert.deepEqual(asked.filter((entry) => entry[0] === "send"), Array(4).fill(["send"]), "and no request carries a body");
  const nothing = onBank(["key_copy", {}]);
  assert.equal(nothing.ok, true);
  assert.equal("copy" in nothing, false, "after erasing there is no key to hand over");
  assert.equal(run("bank.last_error"), "");
});

