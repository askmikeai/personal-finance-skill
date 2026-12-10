/* The phone page in real browser engines, at phone size (docs/phone-page.md).

     node tests/phone.test.cjs                          Chrome's engine, then Safari's
     FINANCE_PHONE_ENGINES=webkit node tests/phone.test.cjs

   tests/phone_fixture.py builds the page and serves it the way the published page is served. Everything picked
   or shown here is made up. */
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { createInterface } = require("node:readline");
const fs = require("node:fs");
const path = require("node:path");
const playwright = require(process.env.FINANCE_PLAYWRIGHT_PATH || "playwright");

const ENGINES = (process.env.FINANCE_PHONE_ENGINES || "chromium,webkit").split(",").map((name) => name.trim()).filter(Boolean);
const SLOW = 120_000;   // ms allowed for Python to start, on a slow test machine

// A bank file whose name and whose payee are both written as code. Neither may ever run or become part of the page.
const CODE_NAME = "<img src=x onerror=alert(1)>.csv";
const CODE_FILE = "Date,Description,Amount\n" + [5, 6, 7, 8, 9, 10, 11].map((m) => {
  const month = String(m).padStart(2, "0");
  return `2026-${month}-01,PAYROLL ACME CORP,2500.00\n`
    + `2026-${month}-05,<i id=code-mark>GYM</i> <img src=x onerror=alert(1)> CLUB,-31.17\n`
    + `2026-${month}-12,CORNER GROCERY,-${40 + m}.10\n`;
}).join("");

function csvFiles(folder) {
  const found = [];
  for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
    const full = path.join(folder, entry.name);
    if (entry.isDirectory()) found.push(...csvFiles(full));
    else if (entry.name.toLowerCase().endsWith(".csv")) found.push(full);
  }
  return found.sort();
}

const asPicked = (file, type = "text/csv") => ({ name: path.basename(file), mimeType: type, buffer: fs.readFileSync(file) });

async function startFixture() {
  const fixture = spawn(process.env.FINANCE_TEST_PYTHON || "python", ["-u", "tests/phone_fixture.py"],
    { cwd: path.join(__dirname, ".."), stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
  let fixtureError = "";
  fixture.stderr.on("data", (chunk) => { fixtureError += chunk; });
  const lines = createInterface({ input: fixture.stdout });
  const line = await Promise.race([
    once(lines, "line").then(([first]) => first),
    once(fixture, "exit").then(() => { throw new Error("Fixture exited: " + fixtureError); }),
  ]);
  return { where: JSON.parse(line), async stop() { lines.close(); fixture.stdin.end("\n"); await once(fixture, "exit"); } };
}

async function trapSeen(where, reset = false) {
  const response = await fetch(where.control + (reset ? "/reset" : ""));
  return (await response.json()).seen;
}

// Every way a page has of sending something out, tried from the screen's side and from the worker that runs Python.
// What matters is whether the trap server heard anything, so nothing is read back from these.
async function knock(page, trap) {
  await page.evaluate(async (address) => {
    const settle = (start) => new Promise((done) => { try { start(done); } catch { done(); } setTimeout(done, 1500); });
    await settle((done) => { fetch(address + "page-fetch", { mode: "no-cors" }).then(done, done); });
    await settle((done) => { const x = new XMLHttpRequest(); x.open("GET", address + "page-xhr"); x.onloadend = done; x.send(); });
    await settle((done) => { navigator.sendBeacon(address + "page-beacon", "x"); done(); });
    await settle((done) => { const i = new Image(); i.onload = i.onerror = done; i.src = address + "page-image"; });
    await settle((done) => { const s = document.createElement("script"); s.onload = s.onerror = done; s.src = address + "page-script.js"; document.head.append(s); });
    await settle((done) => { const l = document.createElement("link"); l.rel = "stylesheet"; l.onload = l.onerror = done; l.href = address + "page-style.css"; document.head.append(l); });
    await settle((done) => { const f = document.createElement("iframe"); f.name = "trap-frame"; f.onload = done; f.src = address + "page-frame"; document.body.append(f); });
    await settle((done) => {
      const form = document.createElement("form");
      form.method = "post"; form.action = address + "page-form"; form.target = "trap-frame";
      document.body.append(form); form.submit(); setTimeout(done, 400);
    });
    await settle((done) => { const w = new WebSocket(address.replace(/^http/, "ws") + "page-socket"); w.onopen = w.onerror = w.onclose = done; });
  }, trap);
  const workers = page.workers();
  assert.equal(workers.length, 1, "the page runs Python in exactly one worker");
  await workers[0].evaluate(async (address) => {
    const settle = (start) => new Promise((done) => { try { start(done); } catch { done(); } setTimeout(done, 1500); });
    await settle((done) => { fetch(address + "worker-fetch", { mode: "no-cors" }).then(done, done); });
    await settle((done) => { const x = new XMLHttpRequest(); x.open("GET", address + "worker-xhr", false); x.send(); done(); });
    await settle((done) => { import(address + "worker-import.js").then(done, done); });
    await settle((done) => { const w = new WebSocket(address.replace(/^http/, "ws") + "worker-socket"); w.onopen = w.onerror = w.onclose = done; });
  }, trap);
  await page.waitForTimeout(500);
}

const KNOCKS = ["page-fetch", "page-xhr", "page-beacon", "page-image", "page-script.js", "page-style.css", "page-frame", "page-form",
  "page-socket", "worker-fetch", "worker-xhr", "worker-import.js", "worker-socket"];

async function check(engine, where) {
  const device = playwright.devices[engine === "webkit" ? "iPhone 14" : "Pixel 7"];
  const browser = await playwright[engine].launch({ headless: true,
    ...(engine === "chromium" && process.env.FINANCE_BROWSER_CHANNEL ? { channel: process.env.FINANCE_BROWSER_CHANNEL } : {}) });
  try {
    const context = await browser.newContext({ ...device });
    const page = await context.newPage();
    const errors = [];
    const elsewhere = [];
    let watching = true;
    page.on("pageerror", (error) => { if (watching) errors.push("page error: " + error.message); });
    // The page checks its own rules at the start by making a request they must refuse. Some engines log that refusal.
    page.on("console", (message) => { if (watching && message.type() === "error" && !message.text().includes("rules-check")) errors.push("console: " + message.text()); });
    page.on("dialog", (dialog) => { errors.push("a dialog opened: " + dialog.message()); dialog.dismiss(); });
    page.on("request", (request) => {
      const url = request.url();
      if (watching && !url.startsWith(where.origin + "/") && !url.startsWith("blob:") && !url.startsWith("data:")) elsewhere.push(url);
    });
    const button = (name) => page.getByRole("button", { name, exact: true });
    const heading = (name) => page.getByRole("heading", { name, exact: true, level: 1 });
    const home = button("Try the demo");
    const screenText = async () => (await page.locator("#screen").innerText()).replace(/\s+/g, " ");
    const open = async (address) => { await page.goto(address); await home.waitFor({ timeout: SLOW }); };

    // ---- it starts, and says what it is
    await page.addInitScript(() => {
      // Every line the page shows while it loads, in order.
      window.loadingLines = [];
      new MutationObserver(() => {
        const line = document.getElementById("boot")?.textContent;
        if (line && line !== window.loadingLines.at(-1)) window.loadingLines.push(line);
      }).observe(document, { subtree: true, childList: true, characterData: true });
    });
    const began = Date.now();
    await open(where.page);
    const startedIn = Date.now() - began;
    const lines = await page.evaluate(() => window.loadingLines);
    assert.equal(lines.some((line) => /^Loading Python… \d+%$/.test(line)), true, "the download shows how far it is: " + lines.join(" | "));
    assert.deepEqual(lines.slice(-2), ["Starting Python…", "Loading the program…"],
      "once everything has arrived the line says what is happening, and does not sit at 99%: " + lines.join(" | "));
    assert.equal(await page.getByText("Test version", { exact: true }).count(), 1, "the page says it is a test version");
    assert.equal(await page.title(), "Money Check");

    // ---- the rules are on, and this is a first visit
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    let text = await screenText();
    assert.match(text, /is applying the page's safety rules/);
    assert.match(text, /looks like a first visit/);
    assert.match(text, /Not affiliated with SimpleFIN or any bank/);
    const ready = /Speed on this phone This time the page was ready (\d+\.\d) seconds after it was opened\./.exec(text);
    assert.ok(ready, "the About screen says how long the page took to start: " + text);
    assert.ok(Number(ready[1]) > 0 && Number(ready[1]) * 1000 <= startedIn + 100,
      `the page's own count (${ready[1]} s) is no longer than the wait seen from outside (${startedIn} ms)`);
    assert.doesNotMatch(text, /The last look took/, "nothing has been looked at yet");
    const notices = await page.getByRole("link", { name: "Open-source notices" }).evaluate((link) => link.href);
    assert.equal(notices, where.page + "NOTICE.txt");
    const notice = await context.request.get(notices);
    assert.equal(notice.status(), 200);
    assert.match(await notice.text(), /Mozilla Public License 2\.0/);
    await button("Back").click();
    await home.waitFor();

    // ---- the demo, with the same figure the computer version gives for the same made-up files
    await home.click();
    await heading("A quick look at your money").waitFor({ timeout: SLOW });
    assert.match(await page.locator(".hero .figure").innerText(), /^\$222/);
    assert.equal(await page.getByText("Demo: made-up files, not anyone's accounts", { exact: true }).count(), 1, "the demo says its data is made up");
    const bars = await page.evaluate(() => [...document.querySelectorAll("#screen .bar")].map((bar) => bar.style.width));
    assert.equal(bars.length > 3 && bars.every((width) => /^\d+(\.\d+)?%$/.test(width)), true, "every bar gets its width: " + bars.slice(0, 4));
    assert.equal(await page.locator("#screen [style]").evaluateAll((all) => all.filter((el) => !el.classList.contains("bar")).length), 0);

    // ---- the phone's own Back goes to the first screen, and Forward does not bring a forgotten screen back
    await page.goBack();
    await home.waitFor();
    await page.goForward();
    await page.waitForTimeout(400);
    assert.equal(await home.isVisible(), true, "Forward stays on the first screen");
    assert.equal(await page.evaluate(() => history.state), null);

    // ---- after a look, the About screen also says how long that took
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    assert.match(await screenText(), /seconds after it was opened\. The last look took \d+\.\d seconds\. Measured by this page on this visit\./);
    await button("Back").click();
    await home.waitFor();

    // ---- nothing picked
    await button("Look at these files").click();
    await page.getByText("Pick one or more files first.", { exact: true }).waitFor();

    // ---- my own files: the made-up year, one rules file, and one file written as code
    const demoFiles = csvFiles(path.join(where.files, "demo"));
    assert.equal(demoFiles.length > 10, true);
    await page.locator('input[type="file"]').setInputFiles([
      ...demoFiles.map((file) => asPicked(file)),
      asPicked(path.join(where.files, "rules.json"), "application/json"),
      { name: CODE_NAME, mimeType: "text/csv", buffer: Buffer.from(CODE_FILE) },
    ]);
    await button("Look at these files").click();
    await heading("A quick look at your money").waitFor({ timeout: SLOW });
    text = await screenText();
    assert.match(text, /Rules file, rule 1/, "a rules file picked with the bank files is used");
    assert.equal(text.includes(CODE_NAME), true, "a file name written as code is shown as plain words");
    assert.equal(await page.locator("#screen img, #screen #code-mark, #screen script").count(), 0, "nothing from a file becomes part of the page");
    assert.doesNotMatch(text, /--(bank|rules|spending-positive|spending-negative|card|invest)\b/, "no command-line options on a phone screen");
    const legends = await page.locator("#reread legend").allInnerTexts();
    assert.equal(legends.length, demoFiles.length + 1, "every bank file can be read another way");
    assert.equal(legends.includes(CODE_NAME), true);

    // ---- change how one file was read, and look again
    await page.locator("#screen > *").first().evaluate((element) => element.setAttribute("data-before", "1"));
    await page.locator('select[name="kind:0"]').selectOption("credit");
    await page.locator('input[name="separate"]').check();
    await button("Look again").click();
    await page.locator("#screen [data-before]").waitFor({ state: "detached", timeout: SLOW });
    await page.locator("#reread").waitFor();
    assert.equal(await page.locator('select[name="kind:0"]').inputValue(), "credit", "the choice is kept and shown");
    assert.equal(await page.locator('input[name="separate"]').isChecked(), true);

    // ---- forget them
    await button("Forget these files").click();
    await page.getByText("Those files are forgotten.", { exact: true }).waitFor();

    // ---- a file that is not a bank file, and a rules file alone
    await page.locator('input[type="file"]').setInputFiles([asPicked(path.join(where.files, "not-a-bank-file.csv"))]);
    await button("Look at these files").click();
    await heading("These files could not be read").waitFor();
    assert.match(await screenText(), /not-a-bank-file\.csv could not be read/);
    await button("Back").click();
    await home.waitFor();
    await page.locator('input[type="file"]').setInputFiles([asPicked(path.join(where.files, "rules.json"), "application/json")]);
    await button("Look at these files").click();
    await heading("Those files did not load").waitFor();
    assert.match(await screenText(), /A rules file was picked, but no bank or card file/);
    await button("Back").click();
    await home.waitFor();

    // ---- what the phone cannot do yet says so, and points at the computer
    await button("Continue on your computer").click();
    await heading("Continue on your computer").waitFor();
    assert.match(await screenText(), /github\.com\/example\/personal-finance-skill/);
    await button("Back").click();
    await home.waitFor();

    // ---- nothing was kept where other pages or later visits could read it, except the count of visits
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    assert.equal(await page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).length), 0);
    assert.equal(await page.evaluate(() => document.cookie), "");
    assert.deepEqual(errors, [], "the page must not log errors");
    assert.deepEqual(elsewhere, [], "every request goes to the page's own address");

    // ---- with the rules on, nothing reaches another server
    watching = false;
    await trapSeen(where, true);
    await knock(page, where.trap);
    assert.deepEqual(await trapSeen(where), [], "the page's rules stop every request to another server");

    // ---- a second visit finds what the first one saved
    watching = true;
    await open(where.page);
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    assert.match(await screenText(), /kept a note from an earlier visit \(visit 2\)/, "saving on the phone works");
    assert.deepEqual(errors, [], "the page must not log errors on a second visit");

    // ---- the same knocks on the same page without its rules do arrive: the check above can fail
    watching = false;
    await open(where.open);
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    assert.match(await screenText(), /is not applying the page's safety rules/, "the page notices when its rules are missing");
    await trapSeen(where, true);
    await knock(page, where.trap);
    const heard = (await trapSeen(where)).join(" ");
    for (const name of KNOCKS) assert.equal(heard.includes("/" + name), true, `without the rules, ${name} reaches the other server`);

    // ---- inside another page's frame it refuses to start
    await page.goto(where.frame);
    await page.frameLocator("#inner").getByRole("heading", { name: "This page only runs on its own", exact: true }).waitFor({ timeout: SLOW });
    assert.equal(page.workers().length, 0, "no Python is started inside a frame");

    // ---- a file that does not arrive: the page says so and offers to try again, where Pyodide alone would wait forever
    for (const file of ["pyodide.asm.wasm", "python_stdlib.zip", "finlib.zip"]) {
      await page.route("**/" + file, (route) => route.abort());
      await page.goto(where.page);
      await heading("The page did not finish loading").waitFor({ timeout: SLOW });
      assert.equal(await button("Try again").count(), 1, file + " missing: the page offers to try again");
      await page.unroute("**/" + file);
    }

    // ---- a browser that cannot run it: the page says so and points at the computer
    await page.route("**/pyodide.asm.wasm", (route) => route.fulfill({ status: 200, contentType: "application/wasm", body: Buffer.from("this is not a program") }));
    await page.goto(where.page);
    await heading("This phone's browser can't run this page").waitFor({ timeout: SLOW });
    assert.match(await screenText(), /continue on your computer: github\.com\/example\/personal-finance-skill/);
    await page.unroute("**/pyodide.asm.wasm");
    await page.route("**/engine.mjs", (route) => route.abort());
    await page.goto(where.page);
    await heading("This phone's browser can't run this page").waitFor({ timeout: SLOW });
    await page.unroute("**/engine.mjs");

    console.log(`${engine}: passed. The page was ready in ${startedIn} ms.`);
  } finally {
    await browser.close();
  }
}

async function run() {
  const fixture = await startFixture();
  try {
    for (const engine of ENGINES) await check(engine, fixture.where);
    console.log("Phone page passed in " + ENGINES.join(" and ") + ": start, demo, own files, hostile files, Back, saving, "
      + "the page's rules against a trap server (with a control), framing, and a browser that cannot run it.");
  } finally {
    await fixture.stop();
  }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
