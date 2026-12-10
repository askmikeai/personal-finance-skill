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
    this.status = answer.status;
    this.responseText = answer.text;
    this.responseURL = answer.landed || this.url;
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

// The same commands in ordinary Python, on this computer.
function onComputer(commands) {
  const script = `
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(root)})
from finlib import phone
scratch = Path(tempfile.mkdtemp())
app = phone.Phone(scratch / "keep", scratch / "session", build={"repo": "https://github.com/example/money"})
print(json.dumps([app.handle(cmd, args) for cmd, args in json.loads(sys.argv[1])]))
`;
  return JSON.parse(execFileSync(python, ["-c", script, JSON.stringify(commands)], { cwd: root, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 }));
}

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
  const commands = [["start", { protected: true, can_save: true, today: TODAY }], ["home", {}], ["demo", {}], ["computer", {}], ["about", {}]];
  const here = commands.map(([cmd, args]) => JSON.parse(run(`app.handle_json(${JSON.stringify(cmd)}, ${JSON.stringify(JSON.stringify(args))})`)));
  const there = onComputer(commands);
  for (const [n, [cmd]] of commands.entries()) {
    assert.equal(here[n].ok, true, cmd);
    assert.equal(sha(here[n].html), sha(there[n].html), `${cmd}: the screen made inside Pyodide differs from the one made by ordinary Python`);
  }
  assert.match(here[2].html, /class="figure">\$222 /);
  assert.match(here[2].html, /17 subscriptions: \$221\.87 a month/);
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
