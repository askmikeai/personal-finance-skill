// The worker's part in saving (phone/worker.mjs), with a stand-in for the engine: when it asks the phone to save,
// and what it tells the program when the phone refuses or something fails. Each of those words matters only to a
// later screen, so a browser test rarely sees them go missing. Here each one is checked by itself.
//
// The worker is loaded as it is, with its two imports and its own address swapped for stand-ins. The real engine,
// with the real Python, is in tests/phone_pyodide.test.mjs and tests/phone.test.cjs.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const SOURCE = readFileSync(new URL("../phone/worker.mjs", import.meta.url), "utf8");
let loads = 0;

// A stand-in engine. `answers` gives what the program says to each command (a value, or a function of its details);
// `saves` gives what each save returns, in turn, and every save after those works.
function engine({ canSave = true, saves = [], answers = {} } = {}) {
  const calls = [];
  const left = [...saves];
  return {
    calls,
    canSave,
    call(cmd, args) {
      calls.push([cmd, args]);
      const answer = answers[cmd];
      return typeof answer === "function" ? answer(args) : answer || { ok: true, html: `<p>${cmd}</p>`, title: cmd };
    },
    putFiles(files) {
      if (!Array.isArray(files)) throw new Error("not a list");
      return files.map((file, slot) => ({ slot, name: file.name }));
    },
    async save() {
      calls.push(["(save)"]);
      return left.length ? left.shift() : true;
    },
  };
}

// Starts a fresh copy of the worker on that engine. Returns a way to send it a command and get the answer.
async function worker(stand, { keep = true } = {}) {
  const posted = [];
  const started = [];
  globalThis.self = globalThis;
  globalThis.postMessage = (message) => posted.push(message);
  globalThis.__worker = {
    config: { repo: "https://github.com/example/money", commit: "", version: "", test: true, python_bytes: 0 },
    rulesAreOn: async () => true,
    startEngine: async (options) => {
      started.push(options);
      return stand;
    },
    url: `https://example.test/phone/worker.mjs${keep ? "" : "?keep=off"}`,
  };
  const code = SOURCE
    .replace('import config from "./config.mjs";', "const config = globalThis.__worker.config;")
    .replace('import { rulesAreOn, startEngine } from "./engine.mjs";', "const { rulesAreOn, startEngine } = globalThis.__worker;")
    .replaceAll("import.meta.url", "globalThis.__worker.url");
  assert.doesNotMatch(code, /^import /m, "every import was swapped for a stand-in");
  loads += 1;
  await import(`data:text/javascript;base64,${Buffer.from(`${code}\n// copy ${loads}\n`).toString("base64")}`);
  assert.deepEqual(posted.at(-1), { event: "ready" });
  const onmessage = globalThis.onmessage;
  let nextId = 1;
  const ask = async (cmd, args = {}, files = null) => {
    const id = nextId++;
    onmessage({ data: { id, cmd, args, files } });
    for (let n = 0; n < 200; n += 1) {
      const answer = posted.find((message) => message.id === id && !message.event);
      if (answer) return answer;
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    throw new Error(`no answer to ${cmd}`);
  };
  return { ask, posted, started };
}

const names = (stand) => stand.calls.map(([cmd]) => cmd);

test("the count is saved before a command that may ask SimpleFIN, and a refused save of it is told to the program", async () => {
  const stand = engine({ saves: [false], answers: { count_ahead: { asks: 1, save: true }, not_saved: {} } });
  const { ask, posted } = await worker(stand);
  await ask("accounts");
  assert.deepEqual(names(stand), ["count_ahead", "(save)", "not_saved", "accounts"]);
  assert.deepEqual(stand.calls[2][1], { during: "count_ahead" });
  assert.ok(posted.some((message) => message.event === "asking"), "the screen is told a request may be on its way");
});

test("a save the phone takes is not reported, and a count that needs no save is not saved", async () => {
  const stand = engine({ answers: { count_ahead: { asks: 1, save: true }, accounts: { ok: true, html: "<p>a</p>", save: true } } });
  const { ask } = await worker(stand);
  const out = await ask("accounts");
  assert.deepEqual(names(stand), ["count_ahead", "(save)", "accounts", "(save)"]);
  assert.equal(out.saved, true);
  const quiet = engine({ answers: { count_ahead: { asks: 0 } } });
  await (await worker(quiet)).ask("home");
  assert.deepEqual(names(quiet), ["count_ahead", "home"]);
});

test("a refused save after a command is told to the program, and its screen is shown in place of the command's", async () => {
  const stand = engine({ saves: [false], answers: { count_ahead: { asks: 0 }, key_forget: { ok: true, html: "<p>forgotten</p>", save: true },
    not_saved: { ok: true, html: "<p>not saved</p>", title: "Key and data" } } });
  const out = await (await worker(stand)).ask("key_forget");
  assert.deepEqual(names(stand), ["count_ahead", "key_forget", "(save)", "not_saved"]);
  assert.deepEqual(stand.calls[3][1], { during: "key_forget" });
  assert.equal(out.html, "<p>not saved</p>");
  assert.equal(out.saved, false);
});

test("where the phone saves nothing, a save that does not happen is not called a refusal", async () => {
  const stand = engine({ canSave: false, saves: [false, false], answers: { count_ahead: { asks: 1, save: true }, accounts: { ok: true, html: "<p>a</p>", save: true } } });
  await (await worker(stand)).ask("accounts");
  assert.equal(names(stand).includes("not_saved"), false);
});

test("the start tells the program whether the page made sure it is the only open tab", async () => {
  const alone = engine();
  const one = await worker(alone);
  await one.ask("start");
  assert.equal(one.started[0].keep, true, "the engine may open the phone's storage");
  assert.equal(alone.calls.find(([cmd]) => cmd === "start")[1].alone, true);
  const unsure = engine({ canSave: false });
  const other = await worker(unsure, { keep: false });
  await other.ask("start");
  assert.equal(other.started[0].keep, false, "the engine is told to leave the phone's storage closed");
  const start = unsure.calls.find(([cmd]) => cmd === "start")[1];
  assert.equal(start.alone, false);
  assert.equal(start.can_save, false);
});

test("a failure outside the program saves first, then asks the program what to show", async () => {
  const rescue = { ok: true, failed: true, html: "<p>Copy your key now</p>", title: "Copy your key" };
  const stand = engine({ answers: { page_failed: rescue } });
  const out = await (await worker(stand)).ask("look", {}, "not a list of files");
  assert.deepEqual(names(stand), ["(save)", "page_failed"], "the save comes before anything is said");
  assert.deepEqual(stand.calls[1][1], { saved: true });
  assert.equal(out.html, rescue.html);
  // The phone refuses that save: the program is told so.
  const refusing = engine({ saves: [false], answers: { page_failed: rescue } });
  await (await worker(refusing)).ask("look", {}, "not a list of files");
  assert.deepEqual(refusing.calls.at(-1), ["page_failed", { saved: false }]);
  // A phone that saves nothing is not asked to.
  const nowhere = engine({ canSave: false, answers: { page_failed: rescue } });
  await (await worker(nowhere)).ask("look", {}, "not a list of files");
  assert.deepEqual(names(nowhere), ["page_failed"]);
  assert.deepEqual(nowhere.calls[0][1], { saved: false });
});

test("when even the program cannot say what to show, the plain words go up", async () => {
  const broken = { ok: false, error: "Something went wrong on this page. Reload the page and try again." };
  const throws = engine({ answers: { page_failed: () => { throw new Error("the engine has stopped"); } } });
  assert.deepEqual(await (await worker(throws)).ask("look", {}, "not a list of files"), { id: 1, ...broken });
  const odd = engine({ answers: { page_failed: { html: "<p>no ok and no error</p>" } } });
  assert.deepEqual(await (await worker(odd)).ask("look", {}, "not a list of files"), { id: 1, ...broken });
});

test("the page can ask what to show after an error of the worker's own, and gets the same", async () => {
  const stand = engine({ answers: { page_failed: { ok: false, error: "plain" } } });
  const out = await (await worker(stand)).ask("page_failed");
  assert.deepEqual(names(stand), ["(save)", "page_failed"], "nothing is counted or run first");
  assert.equal(out.error, "plain");
});
