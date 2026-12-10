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
const os = require("node:os");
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

// Screens holding something no screen of this page uses. The page shows a screen only if every piece of it is on
// its own short list (phone/screen.mjs), so each of these has to be turned away whole.
const refusedScreens = (trap) => [
  // tags that send the browser somewhere, or fetch something, with nobody tapping anything
  `<meta http-equiv="refresh" content="0;url=${trap}refresh">`,
  `<p>fine</p><meta http-equiv="refresh" content="0;url=${trap}refresh">`,
  `<link rel="dns-prefetch" href="${trap}">`,
  `<link rel="preconnect" href="${trap}">`,
  `<link rel="stylesheet" href="${trap}style.css">`,
  `<base href="${trap}">`,
  `<script>window.ran = 1</script>`,
  `<img src="${trap}image">`,
  `<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">`,
  `<iframe src="${trap}frame"></iframe>`,
  `<object data="${trap}object"></object>`,
  `<embed src="${trap}embed">`,
  `<video src="${trap}video"></video>`,
  `<audio src="${trap}audio"></audio>`,
  `<svg><a href="${trap}svg"><text>x</text></a></svg>`,
  `<math><mi>x</mi></math>`,
  `<style>p{color:red}</style>`,
  `<template><p>x</p></template>`,
  `<!-- a comment --><p>x</p>`,
  // attributes no screen carries
  `<p style="color:red">x</p>`,
  `<p onclick="window.ran = 1">x</p>`,
  `<p id="busy">x</p>`,
  `<section id="screen"></section>`,
  `<p role="alert">x</p>`,
  `<details open><summary>x</summary></details>`,
  // links: only https, always opened apart from this page, never with a login in them
  `<a href="${trap}link">x</a>`,
  `<a href="${trap}link" target="_blank" rel="noopener noreferrer">x</a>`,
  `<a href="javascript:window.ran=1" target="_blank" rel="noopener noreferrer">x</a>`,
  `<a href="data:text/html,x" target="_blank" rel="noopener noreferrer">x</a>`,
  `<a href="https://user:pw@example.com/" target="_blank" rel="noopener noreferrer">x</a>`,
  // an address the program did list (LISTED, below), but not opened apart from this page, or not without telling
  // the other site where the tap came from
  `<a href="https://example.com/x" target="_self" rel="noopener noreferrer">x</a>`,
  `<a href="https://example.com/x" target="_top" rel="noopener noreferrer">x</a>`,
  `<a href="https://example.com/x" target="_blank" rel="noopener">x</a>`,
  `<a href="https://example.com/x" target="_blank" rel="noreferrer">x</a>`,
  `<a href="https://example.com/x" target="_blank" rel="opener">x</a>`,
  `<a href="https://example.com/x" target="_blank">x</a>`,
  `<a href="https://example.com/x" rel="noopener noreferrer">x</a>`,
  `<a href="https://example.com/x">x</a>`,
  `<a href="NOTICE.txt">x</a>`,
  `<a href="NOTICE.txt" target="_self" rel="noopener noreferrer">x</a>`,
  `<a href="https://example.com/a?b=c&stolen=1" target="_blank" rel="noopener noreferrer">x</a>`,   // not an address the program listed
  `<a href="https://elsewhere.example/" target="_blank" rel="noopener noreferrer">x</a>`,
  `<a href="HTTPS://EXAMPLE.COM/a?b=c" target="_blank" rel="noopener noreferrer">x</a>`,
  `<button type="button" data-share="https://elsewhere.example/">x</button>`,
  `<a href="other.html" target="_blank" rel="noopener noreferrer">x</a>`,
  `<a target="_blank" rel="noopener noreferrer">x</a>`,
  // buttons, forms and boxes: only the ones this page has
  `<button data-cmd="about">x</button>`,
  `<button type="reset" data-cmd="about">x</button>`,
  `<button type="button" data-cmd="about now">x</button>`,
  `<button type="button" data-share="${trap}share">x</button>`,
  `<button type="submit" formaction="${trap}form">x</button>`,
  `<form action="${trap}form" data-cmd="look"></form>`,
  `<form data-cmd="LOOK"></form>`,
  // a form always names its command: one that names none would be left to the browser to send
  `<form></form>`,
  `<form data-busy="x"><button type="submit">x</button></form>`,
  // a box named after one of the browser's own words for a form. The form then answers to that word with the box.
  `<form data-cmd="look"><input type="checkbox" name="attributes"></form>`,
  `<form data-cmd="look"><input type="checkbox" name="localName"></form>`,
  `<form data-cmd="look"><input type="checkbox" name="namespaceURI"></form>`,
  `<form data-cmd="look"><input type="checkbox" name="nodeType"></form>`,
  `<form data-cmd="look"><input type="checkbox" name="getAttributeNames"></form>`,
  `<form data-cmd="look"><input type="checkbox" name="hasAttribute"></form>`,
  `<form data-cmd="look" action="${trap}form"><input type="checkbox" name="attributes"></form>`,
  `<form data-cmd="look" action="${trap}form"><select name="getAttributeNames"></select></form>`,
  `<input name="files">`,
  `<input type="text" name="files">`,
  `<input type="password" name="files">`,
  `<input type="file" name="upload">`,
  `<input type="checkbox" name="separate" value="x">`,
  `<select name="kind:0" onchange="window.ran = 1"></select>`,
  `<select name="other"></select>`,
  `<span data-w="100%"></span>`,
  `<span data-w="1e3"></span>`,
  `<textarea></textarea>`,
  `<h4>x</h4>`,
  `<b>x</b>`,
  `<table><tr><td>x</td></tr></table>`,
];
// And pieces every screen is made of, which have to get through. The two addresses stand in for the ones the program lists.
const LISTED = ["https://example.com/a?b=c", "https://example.com/x"];
const shownScreens = [
  "",
  "plain words, and &lt;these&gt; too",
  `<header><h1>x</h1></header><section class="card" id="reread"><h2>x</h2><p class="notice" role="status">x</p></section>`,
  `<p><a href="NOTICE.txt" target="_blank" rel="noopener noreferrer">x</a> <a class="open" href="https://example.com/a?b=c" target="_blank" rel="noopener noreferrer">y</a></p>`,
  `<button type="button" class="btn" data-cmd="look_again" data-busy="x" data-share="https://example.com/x" data-share-title="y">x</button>`,
  `<form data-cmd="look" data-busy="x"><label class="field"><span>x</span><input type="file" name="files" multiple accept=".csv"></label>`
    + `<fieldset><legend>&lt;img&gt;</legend><select name="kind:39"><option value="" selected>x</option></select></fieldset>`
    + `<label class="check"><input type="checkbox" name="separate" checked></label><button type="submit" class="btn">x</button></form>`,
  `<ul class="bars"><li title="x"><div class="line"><span class="bar" data-w="42.5"></span></div></li></ul>`
    + `<details><summary>x</summary><p>y</p></details><footer><p>x</p></footer><p class="key"><i></i>x</p><h3>x</h3>`,
];

// Tags that make a browser fetch something the moment they become part of a page.
const loaders = (trap) => [
  `<img src="${trap}inert-image">`,
  `<video src="${trap}inert-video" autoplay></video>`,
  `<audio src="${trap}inert-audio" autoplay></audio>`,
  `<iframe src="${trap}inert-frame"></iframe>`,
  `<link rel="stylesheet" href="${trap}inert-style.css">`,
  `<script src="${trap}inert-script.js"></script>`,
  `<object data="${trap}inert-object"></object>`,
  `<embed src="${trap}inert-embed">`,
  `<input type="image" src="${trap}inert-input">`,
  `<svg><image href="${trap}inert-svg"></image></svg>`,
  `<p style="background:url(${trap}inert-css)">x</p>`,
  `<meta http-equiv="refresh" content="0;url=${trap}inert-refresh">`,
];

// Everything the page has saved on the phone: every database, every store in it, every entry, and a file's contents as text.
const savedOnPhone = (page) => page.evaluate(async () => {
  const asked = (request) => new Promise((done, fail) => { request.onsuccess = () => done(request.result); request.onerror = () => fail(request.error); });
  const found = [];
  for (const { name } of await indexedDB.databases()) {
    const db = await asked(indexedDB.open(name));
    for (const store of db.objectStoreNames) {
      const entries = db.transaction(store, "readonly").objectStore(store);
      const [keys, values] = await Promise.all([asked(entries.getAllKeys()), asked(entries.getAll())]);
      keys.forEach((key, n) => {
        const contents = values[n] && values[n].contents;
        found.push({ db: name, store, key: String(key), text: contents ? new TextDecoder().decode(contents) : null });
      });
    }
    db.close();
  }
  return found;
});

// The one file the page keeps is its count of visits. Nothing a person picked, and nothing worked out from it, is among what is saved.
async function onlyTheCountIsSaved(page, when) {
  const saved = await savedOnPhone(page);
  const files = saved.filter((entry) => entry.text !== null);
  assert.deepEqual(files.map((entry) => entry.key), ["/keep/phone.json"], `${when}, the phone holds one file of this page's: ` + JSON.stringify(saved.map((e) => e.key)));
  assert.deepEqual(Object.keys(JSON.parse(files[0].text)).sort(), ["last", "visits"]);
  assert.equal(saved.every((entry) => entry.key === "/keep" || entry.key.startsWith("/keep/")), true, "and nothing outside the folder it keeps");
  const everything = JSON.stringify(saved);
  for (const word of ["GROCERY", "PAYROLL", "GYM", "code-mark", "onerror", "STREAMBOX", "Date,Description"]) {
    assert.equal(everything.includes(word), false, `${when}, nothing from a picked file is saved on the phone: ${word}`);
  }
}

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
    await settle((done) => { const e = new EventSource(address + "page-events"); e.onopen = e.onerror = () => { e.close(); done(); }; });
    await settle((done) => { new FontFace("knock", `url(${address}page-font)`).load().then(done, done); });
  }, trap);
  const workers = page.workers();
  assert.equal(workers.length, 1, "the page runs Python in exactly one worker");
  await workers[0].evaluate(async (address) => {
    const settle = (start) => new Promise((done) => { try { start(done); } catch { done(); } setTimeout(done, 1500); });
    await settle((done) => { fetch(address + "worker-fetch", { mode: "no-cors" }).then(done, done); });
    await settle((done) => { const x = new XMLHttpRequest(); x.open("GET", address + "worker-xhr", false); x.send(); done(); });
    await settle((done) => { import(address + "worker-import.js").then(done, done); });
    await settle((done) => { const w = new WebSocket(address.replace(/^http/, "ws") + "worker-socket"); w.onopen = w.onerror = w.onclose = done; });
    await settle((done) => { const e = new EventSource(address + "worker-events"); e.onopen = e.onerror = () => { e.close(); done(); }; });
  }, trap);
  await page.waitForTimeout(500);
}

const KNOCKS = ["page-fetch", "page-xhr", "page-beacon", "page-image", "page-script.js", "page-style.css", "page-frame", "page-form",
  "page-socket", "page-events", "page-font", "worker-fetch", "worker-xhr", "worker-import.js", "worker-socket", "worker-events"];

async function check(engine, where, bigFiles) {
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
    // The two requests the page makes to check its rules: both are refused, and some engines log each refusal.
    const ownCheck = (text) => text.includes("rules-check") || (text.includes("blob:") && /Content Security Policy/i.test(text));
    page.on("console", (message) => { if (watching && message.type() === "error" && !ownCheck(message.text())) errors.push("console: " + message.text()); });
    page.on("dialog", (dialog) => { errors.push("a dialog opened: " + dialog.message()); dialog.dismiss(); });
    page.on("request", (request) => {
      const url = request.url();
      if (watching && !url.startsWith(where.origin + "/") && !url.startsWith("blob:") && !url.startsWith("data:")) elsewhere.push(url);
    });
    const button = (name) => page.getByRole("button", { name, exact: true });
    const heading = (name) => page.getByRole("heading", { name, exact: true, level: 1 });
    const home = button("Try the demo");
    const screenText = async () => (await page.locator("#screen").innerText()).replace(/\s+/g, " ");
    let visits = 0;   // times the page has started here. The phone keeps that count, and nothing else.
    const open = async (address) => { await page.goto(address); await home.waitFor({ timeout: SLOW }); visits += 1; };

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
    assert.doesNotMatch(await screenText(), /safety rules/, "with its rules on, the first screen has no warning to give");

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

    // ---- the page's own door: a screen is shown only if every piece of it is one this page's screens use
    await trapSeen(where, true);
    watching = false;   // a browser may log that it would not apply a style written into one of these. That is the point.
    const verdicts = await page.evaluate(async ({ refused, shown, listed }) => {
      const { screenFrom } = await import(new URL("screen.mjs", document.baseURI).href);
      const links = new Set(listed);
      const link = `<p><a href="${listed[0]}" target="_blank" rel="noopener noreferrer">x</a></p>`;
      return { refused: refused.map((html) => screenFrom(html, links) === null), shown: shown.map((html) => screenFrom(html, links) !== null),
        number: screenFrom(42, links) === null && screenFrom(null, links) === null && screenFrom({ toString: () => "<p>x</p>" }, links) === null,
        unlisted: screenFrom(link, links) !== null && screenFrom(link) === null && screenFrom(link, new Set()) === null && screenFrom(link, listed) === null,
        ran: window.ran || 0 };
    }, { refused: refusedScreens(where.trap), shown: shownScreens, listed: LISTED });
    refusedScreens(where.trap).forEach((html, n) => assert.equal(verdicts.refused[n], true, "this should have been turned away: " + html));
    shownScreens.forEach((html, n) => assert.equal(verdicts.shown[n], true, "this is what screens are made of: " + html));
    assert.equal(verdicts.number, true, "only text is ever read as a screen");
    assert.equal(verdicts.unlisted, true, "a link is shown only when the program listed its address");
    assert.equal(verdicts.ran, 0, "nothing in a refused screen ran");
    watching = true;

    // ---- and the page uses it: a screen that slipped past Python's escaping is stopped, whole, before any of it shows
    // First a screen that is well made in every way but one: its link goes somewhere the program never listed.
    const swapScreens = (html) => page.workers()[0].evaluate((slipped) => {
      self.realPost = self.realPost || self.postMessage.bind(self);
      self.postMessage = (message, ...rest) => self.realPost(message && message.id ? { ...message, html: slipped } : message, ...rest);
    }, html);
    await swapScreens(`<header><h1>About this page</h1></header><p><a href="https://elsewhere.example/?what=was+on+the+screen" target="_blank" rel="noopener noreferrer">Open the page</a></p>`);
    await button("About this page and your data").click();
    await heading("The page stopped itself").waitFor();
    assert.equal(await page.locator("#screen a[href*='elsewhere']").count(), 0, "a link to an unlisted address is not shown");
    await button("Try again").click();
    await home.waitFor({ timeout: SLOW });
    visits += 1;
    // Then one holding a tag that would take the browser away without anyone tapping anything.
    const slipped = `<header><h1>About this page</h1></header><meta http-equiv="refresh" content="0;url=${where.trap}refresh">`
      + `<a href="${where.trap}link" target="_blank" rel="noopener noreferrer">Tap me</a><img src="${where.trap}image">`;
    await swapScreens(slipped);
    await button("About this page and your data").click();
    await heading("The page stopped itself").waitFor();
    await page.waitForTimeout(1500);   // long enough for that tag to have taken the browser away, had it been shown
    assert.equal(page.url(), where.page, "the browser was not sent anywhere");
    assert.equal(await page.locator("#screen meta, #screen img, #screen a[href*='link']").count(), 0, "none of the screen was shown");
    assert.match(await screenText(), /it showed nothing instead\. Your files were not sent anywhere\./);
    assert.deepEqual(await trapSeen(where), [], "reading a screen apart from the page fetches nothing");
    await button("Try again").click();
    await home.waitFor({ timeout: SLOW });
    visits += 1;

    // ---- nothing picked
    await button("Look at these files").click();
    await page.getByText("Pick one or more files first.", { exact: true }).waitFor();

    // ---- files too large together are turned away before any of them is opened
    await page.locator('input[type="file"]').setInputFiles(bigFiles);
    await button("Look at these files").click();
    await page.getByText("Together those files are larger than this page can read (40 MB). Pick fewer, or export a shorter stretch of time.", { exact: true }).waitFor();
    assert.equal(await home.isVisible(), true, "the first screen stays up");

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

    // ---- the picked files are in the page's memory, and not in what the phone has saved
    await onlyTheCountIsSaved(page, "with files picked");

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

    // ---- a look that never finishes can be stopped from the page: here a rules file whose pattern runs forever
    await page.locator('input[type="file"]').setInputFiles([
      asPicked(path.join(where.files, "slow", "card.csv")), asPicked(path.join(where.files, "slow", "rules.json"), "application/json")]);
    await button("Look at these files").click();
    const stop = button("Stop and start over");
    await page.locator("#busy").waitFor();
    assert.equal(await stop.isVisible(), false, "the way out is offered only once the work has been slow");
    await stop.waitFor({ timeout: 40_000 });
    assert.match(await page.locator("#busy-text").innerText(), /^Still working\. Large files take longer\./);
    await stop.click();
    await home.waitFor({ timeout: SLOW });
    visits += 1;
    assert.equal(page.workers().length, 1, "the worker that was stuck went with the old page");
    assert.equal(await page.locator("#busy").isVisible(), false);

    // ---- what the phone cannot do yet says so, and points at the computer
    await button("Continue on your computer").click();
    await heading("Continue on your computer").waitFor();
    assert.match(await screenText(), /github\.com\/example\/personal-finance-skill/);
    await button("Back").click();
    await home.waitFor();

    // ---- nothing was kept where other pages or later visits could read it, except the count of visits
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    await onlyTheCountIsSaved(page, "after every look");
    assert.equal(await page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).length), 0);
    assert.equal(await page.evaluate(() => document.cookie), "");
    assert.deepEqual(errors, [], "the page must not log errors");
    assert.deepEqual(elsewhere, [], "every request goes to the page's own address");

    // ---- with the rules on, nothing reaches another server
    watching = false;
    await trapSeen(where, true);
    await knock(page, where.trap);
    assert.deepEqual(await trapSeen(where), [], "the page's rules stop every request to another server");

    // ---- what the rules cannot stop: a tag that sends the browser away. Put on the page past its own door, it works,
    // which is why that door (screen.mjs, checked above) turns such a tag away.
    await page.evaluate((address) => {
      document.getElementById("screen").insertAdjacentHTML("beforeend", `<meta http-equiv="refresh" content="0;url=${address}refresh">`);
    }, where.trap);
    await page.waitForURL(where.trap + "refresh", { timeout: 15_000 });
    assert.equal((await trapSeen(where)).join(" ").includes("/refresh"), true, "the rules alone do not stop a refresh tag");

    // ---- a second visit finds what the first one saved
    watching = true;
    await open(where.page);
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    assert.equal((await screenText()).includes(`kept a note from an earlier visit (visit ${visits})`), true,
      `saving on the phone works: this is start number ${visits} here. ` + await screenText());
    assert.deepEqual(errors, [], "the page must not log errors on a second visit");

    // ---- the same knocks on the same page without its rules do arrive: the check above can fail
    watching = false;
    await open(where.open);
    assert.match(await screenText(), /This browser is not applying this page's safety rules\./, "the first screen says so when the rules are missing");
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    assert.match(await screenText(), /is not applying the page's safety rules/, "the page notices when its rules are missing");
    assert.match(await screenText(), /Bank sync will stay switched off in this browser\./);
    // ---- a screen is read apart from the page, so nothing in it is fetched while it is read: here, where no rule would stop it
    await trapSeen(where, true);
    const turnedAway = await page.evaluate(async (all) => {
      const { screenFrom } = await import(new URL("screen.mjs", document.baseURI).href);
      return all.map((html) => screenFrom(html, new Set()) === null);
    }, loaders(where.trap));
    await page.waitForTimeout(1500);
    assert.equal(turnedAway.every(Boolean), true, "each of these is turned away");
    assert.deepEqual(await trapSeen(where), [], "and reading them fetched nothing, with no rules to thank for it");
    assert.equal(page.url(), where.open, "nor sent the browser anywhere");
    // The same words read as part of the page are fetched at once: the check above can fail.
    await page.evaluate((all) => { window.readLive = document.createElement("div"); window.readLive.innerHTML = all.join(""); }, loaders(where.trap).slice(0, 3));
    await page.waitForTimeout(1500);
    assert.equal((await trapSeen(where)).join(" ").includes("/inert-image"), true, "read as part of the page, the image is fetched");

    // ---- a form that names no command is not left to the browser to send, here where no rule forbids that either
    await page.evaluate(() => {
      document.getElementById("screen").insertAdjacentHTML("beforeend",
        `<form id="stray"><input type="checkbox" name="separate" checked><button type="submit" id="stray-go">Send</button></form>`);
    });
    await page.locator("#stray-go").click();
    await page.waitForTimeout(800);
    assert.equal(page.url(), where.open, "the browser did not send the form: its address is unchanged");
    assert.equal(await heading("About this page").isVisible(), true, "and the screen it was on is still there");
    await page.evaluate(() => document.getElementById("stray").remove());

    await trapSeen(where, true);
    await knock(page, where.trap);
    const heard = (await trapSeen(where)).join(" ");
    for (const name of KNOCKS) assert.equal(heard.includes("/" + name), true, `without the rules, ${name} reaches the other server`);

    // ---- inside another page's frame it refuses to start
    await page.goto(where.frame);
    await page.frameLocator("#inner").getByRole("heading", { name: "This page only runs on its own", exact: true }).waitFor({ timeout: SLOW });
    assert.equal(page.workers().length, 0, "no Python is started inside a frame");

    // ---- when the check itself cannot be made, the page does not claim its rules are on
    // The check asks for one of the page's own files a second time. Here that one request fails, and the loading of the file does not.
    await page.route("**/config.mjs", (route) => (route.request().resourceType() === "fetch" ? route.abort() : route.continue()));
    await open(where.page);
    assert.match(await screenText(), /The page could not check its safety rules in this browser\. Reload the page to check again\./);
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    assert.match(await screenText(), /could not check whether this browser is applying its safety rules/);
    assert.doesNotMatch(await screenText(), /is applying the page's safety rules/);
    await page.unroute("**/config.mjs");

    // ---- rules that are only partly applied are not taken for rules that are on. The check makes two requests the
    // rules must refuse. Here the page is served with rules that let one of the two through.
    for (const [allowed, what] of [["blob:", "a piece of the worker's own memory"], ["data:", "words written into an address"]]) {
      await page.route(where.page, async (route) => {
        const response = await route.fetch();
        const html = await response.text();
        const loosened = html.replace(/connect-src ([^;]+);/, `connect-src $1 ${allowed};`);
        assert.notEqual(loosened, html, "the test found the page's rules to loosen");
        await route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", headers: { "cache-control": "no-store" }, body: loosened });
      });
      await open(where.page);
      assert.match(await screenText(), /This browser is not applying this page's safety rules\./, `rules that let ${what} be fetched are not on`);
      await page.unroute(where.page);
    }
    await open(where.page);
    assert.doesNotMatch(await screenText(), /safety rules/, "and with its own rules back, the check passes again");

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
  // Three files that are each under the page's limit for one file, and over its limit together.
  const bigFolder = fs.mkdtempSync(path.join(os.tmpdir(), "finance-phone-big-"));
  const bigFiles = [1, 2, 3].map((n) => path.join(bigFolder, `big-${n}.csv`));
  try {
    for (const file of bigFiles) fs.writeFileSync(file, Buffer.alloc(14_000_000, "a"));
    for (const engine of ENGINES) await check(engine, fixture.where, bigFiles);
    console.log("Phone page passed in " + ENGINES.join(" and ") + ": start, demo, own files, hostile files, hostile screens, "
      + "a look that never ends, Back, saving, the page's rules against a trap server (with a control), framing, "
      + "and a browser that cannot run it.");
  } finally {
    fs.rmSync(bigFolder, { recursive: true, force: true });
    await fixture.stop();
  }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
