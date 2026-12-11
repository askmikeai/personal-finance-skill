/* The phone page in real browser engines, at phone size (docs/phone-page.md).

     node tests/phone.test.cjs                          Chrome's engine, then Safari's
     FINANCE_PHONE_ENGINES=webkit node tests/phone.test.cjs
     FINANCE_PHONE_PARTS=bank node tests/phone.test.cjs  only bank sync (or "page", or "tabs" for one tab at a time)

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
  // the boxes for a key and a setup token: each is exactly the box this page has, and arrives empty
  `<input type="text" name="key" autocomplete="current-password">`,                       // a key's box always hides what is typed
  `<input type="password" name="key">`,
  `<input type="password" name="key" autocomplete="off">`,
  `<input type="password" name="key" autocomplete="current-password" value="filled-in">`,   // and never arrives filled in
  `<input type="text" name="token" autocomplete="off" value="filled-in">`,
  `<input type="text" name="token">`,
  `<input type="password" name="token" autocomplete="off">`,
  `<input type="text" name="username" autocomplete="username" class="aside" value="someone@example.com">`,
  `<input type="text" name="username" autocomplete="username" class="aside">`,
  `<input type="text" name="username" autocomplete="username" value="SimpleFIN key">`,
  `<input type="hidden" name="key" value="x">`,
  `<input type="checkbox" name="remember" class="aside">`,
  `<input type="text" name="other" autocomplete="off">`,
  `<input type="text" name="token" autocomplete="off" autocapitalize="on">`,
  `<button type="button" data-copy="look">x</button>`,
  `<button type="button" data-copy="${trap}copy">x</button>`,
  `<select name="type:100"></select>`,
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
  `<form data-cmd="connect" data-busy="x"><label class="field"><span>x</span>`
    + `<input type="text" name="token" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"></label>`
    + `<label class="check"><input type="checkbox" name="remember"> <span>x</span></label><button type="submit" class="btn">x</button></form>`,
  `<form data-cmd="connect"><input type="text" class="aside" name="username" autocomplete="username" value="SimpleFIN key">`
    + `<input type="password" name="key" autocomplete="current-password" autocapitalize="off" autocorrect="off" spellcheck="false">`
    + `<label class="check"><input type="checkbox" name="remember" checked></label></form>`,
  `<button type="button" class="btn quiet" data-copy="key_copy">x</button><form data-cmd="accounts_save"><select name="type:7"></select></form>`,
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
    await button("What still needs a computer").click();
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
    assert.deepEqual(elsewhere, [], "every request goes to the page's own address: nothing here asked for bank sync");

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
    assert.match(await screenText(), /Bank sync is switched off in this browser\./);
    assert.equal(await button("Connect my banks").count(), 0, "no way into bank sync is offered where the rules are not on");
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
    assert.match(await screenText(), /The page could not check its safety rules in this browser, so bank sync is switched off\. Reload the page to check again\./);
    assert.equal(await button("Connect my banks").count(), 0, "and offers no way into bank sync until the check passes");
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

// ---------------------------------------------------------------- bank sync

// The made-up SimpleFIN (tests/phone_bank.py). Its login and its setup token are invented and work nowhere.
const BANK = "https://beta-bridge.simplefin.org/";
const BANK_PASSWORD = "made-up-password-9f3";
const BANK_KEY = `https://made-up-user:${BANK_PASSWORD}@beta-bridge.simplefin.org/simplefin`;
const BANK_TOKEN = Buffer.from(BANK + "simplefin/claim/MADE-UP-TOKEN-7c1").toString("base64");
// A bank whose account, whose own name and whose message to its customer are all written as code.
const CODE_ACCOUNT = `<img src=x onerror=alert(1)> "Checking" & <script>window.ran = 1</script>`;
const CODE_BANK = "<b id=code-mark>Bank</b> & Sons";
const CODE_MESSAGE = "<b>Sign in again</b> at Example Bank <img src=x onerror=alert(3)>";
const CODED = { rename: { "Wells Fargo Checking 1234": CODE_ACCOUNT }, orgs: { "Capital One": CODE_BANK },
  errlist: [{ code: "con.auth", msg: CODE_MESSAGE, conn_id: "c9" }],
  extra: [{ id: "ACT-EUR", conn_id: "c0", name: "Holiday <i>Fund</i>", currency: "EUR", balance: "90.00", "balance-date": 1795000000, transactions: [] }] };

const localDay = () => {
  const d = new Date();
  const two = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
};

async function bankReset(where, how = {}) {
  await fetch(where.bank + "/reset", { method: "POST", body: JSON.stringify(how) });
}

const bankAsked = async (where) => (await (await fetch(where.bank + "/asked")).json()).asked;

// Every request the page makes to SimpleFIN's address is caught here and answered by the made-up bank, so the page
// and its program run exactly as published. A request to any other address is left to the page's rules.
async function standInForSimpleFin(context, where) {
  await context.route(BANK + "**", async (route) => {
    const request = route.request();
    const cors = { "access-control-allow-origin": where.origin, "access-control-allow-headers": "authorization", "access-control-allow-methods": "GET, POST" };
    if (request.method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    const headers = request.headers();
    const said = await (await fetch(where.bank, { method: "POST", body: JSON.stringify({ method: request.method(), address: request.url(),
      authorization: headers.authorization || "", today: localDay(), headers: Object.keys(headers), body: (request.postDataBuffer() || Buffer.alloc(0)).length }) })).json();
    if (said.down) return route.abort("internetdisconnected");
    return route.fulfill({ status: said.status, headers: { ...cors, "content-type": "application/json" }, body: said.text });
  });
}

// The files this page has saved on the phone, by name, and which of them hold the made-up key.
async function savedFiles(page) {
  const files = (await savedOnPhone(page)).filter((entry) => entry.text !== null);
  return { names: files.map((entry) => entry.key).sort(), withKey: files.filter((entry) => entry.text.includes(BANK_PASSWORD)).map((entry) => entry.key).sort(),
    note: JSON.parse((files.find((entry) => entry.key === "/keep/phone.json") || { text: "null" }).text) };
}

async function bank(engine, where) {
  const device = playwright.devices[engine === "webkit" ? "iPhone 14" : "Pixel 7"];
  const browser = await playwright[engine].launch({ headless: true,
    ...(engine === "chromium" && process.env.FINANCE_BROWSER_CHANNEL ? { channel: process.env.FINANCE_BROWSER_CHANNEL } : {}) });
  try {
    const context = await browser.newContext({ ...device });
    // Chrome's engine lets a test read the clipboard back. Safari's does not, so there the test keeps what the page hands over.
    const realClipboard = engine === "chromium";
    if (realClipboard) await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: where.origin });
    else {
      await context.addInitScript(() => {
        window.handedOver = [];
        const keep = async (text) => { window.handedOver.push(await text); };
        navigator.clipboard.write = async (items) => { for (const item of items) await keep((await item.getType("text/plain")).text()); };
        navigator.clipboard.writeText = (text) => keep(text);
      });
    }
    const clipboard = (page) => (realClipboard ? page.evaluate(() => navigator.clipboard.readText()) : page.evaluate(() => window.handedOver.at(-1)));
    await standInForSimpleFin(context, where);
    const page = await context.newPage();
    const errors = [];
    const elsewhere = [];
    let watching = true;
    page.on("pageerror", (error) => errors.push("page error: " + error.message));
    const ownCheck = (text) => text.includes("rules-check") || (text.includes("blob:") && /Content Security Policy/i.test(text));
    page.on("console", (message) => { if (watching && message.type() === "error" && !ownCheck(message.text())) errors.push("console: " + message.text()); });
    page.on("dialog", (dialog) => { errors.push("a dialog opened: " + dialog.message()); dialog.dismiss(); });
    page.on("request", (request) => {
      const url = request.url();
      if (!url.startsWith(where.origin + "/") && !url.startsWith(BANK) && !url.startsWith("blob:") && !url.startsWith("data:")) elsewhere.push(url);
    });
    const button = (name) => page.getByRole("button", { name, exact: true });
    const heading = (name) => page.getByRole("heading", { name, exact: true, level: 1 });
    const home = button("Try the demo");
    const screenText = async () => (await page.locator("#screen").innerText()).replace(/\s+/g, " ");
    const screenHtml = () => page.locator("#screen").innerHTML();
    const open = async (address = where.page) => { await page.goto(address); await home.waitFor({ timeout: SLOW }); };
    const never = async (when) => {
      // The key and the token are never part of a screen, and nothing a bank sent ever runs.
      const html = await screenHtml();
      for (const secret of [BANK_PASSWORD, "made-up-user", "MADE-UP-TOKEN", BANK_TOKEN]) assert.equal(html.includes(secret), false, `${when}: the screen holds ${secret}`);
      assert.equal(await page.evaluate(() => [...document.querySelectorAll("#screen input")].some((box) => box.type === "password" && box.defaultValue !== "")), false);
      assert.equal(await page.locator("#screen img, #screen script, #screen b, #screen #code-mark").count(), 0, `${when}: something a bank sent became part of the page`);
      assert.equal(await page.evaluate(() => window.ran), undefined, `${when}: something a bank sent ran`);
    };

    // ---- the connect screen: a box for a setup token, a box for a key that hides what is typed, both empty, Remember off
    await bankReset(where, { shape: CODED });
    await open();
    await button("Connect my banks").click();
    await heading("Connect my banks").waitFor();
    const boxes = await page.evaluate(() => [...document.querySelectorAll("#screen input")].map((box) => [box.name, box.type, box.value, box.checked, box.autocomplete]));
    assert.deepEqual(boxes, [["token", "text", "", false, "off"], ["remember", "checkbox", "on", false, ""],
      ["username", "text", "SimpleFIN key", false, "username"], ["key", "password", "", false, "current-password"], ["remember", "checkbox", "on", false, ""]]);
    assert.equal(await page.locator('#screen input[name="username"]').isVisible(), false, "the label a password manager files the key under is not shown");
    assert.match(await screenText(), /It costs \$1\.50 a month, paid to SimpleFIN\./);
    assert.match(await screenText(), /This page is not part of SimpleFIN or of any bank\./);
    assert.deepEqual(await bankAsked(where), [], "looking at the screen asks SimpleFIN nothing");

    // ---- nothing pasted, and something that is not a key: neither is sent anywhere
    await button("Connect").click();
    await page.getByText("Paste your SimpleFIN setup token first.", { exact: true }).waitFor();
    await page.locator('input[name="key"]').fill("https://made-up-user:pw@simplefin.org.evil.example/simplefin");
    await button("Connect with my key").click();
    await page.getByText(/^That isn't a SimpleFIN key\./).waitFor();
    assert.equal(await page.locator('input[name="key"]').inputValue(), "", "the box is empty again");
    assert.deepEqual(await bankAsked(where), []);

    // ---- SimpleFIN cannot be reached: one try, no second one, and the page says so
    await bankReset(where, { down: true });
    watching = false;   // the browser logs the failed request
    await page.locator('input[name="token"]').fill(BANK_TOKEN);
    await button("Connect").click();
    await page.getByText("Couldn't reach SimpleFIN. Check your internet connection and try again.", { exact: true }).waitFor({ timeout: SLOW });
    assert.deepEqual((await bankAsked(where)).map((asked) => asked.method), ["POST"], "a setup token is tried once and never again by itself");
    assert.equal(await heading("Connect my banks").isVisible(), true);
    assert.deepEqual((await savedFiles(page)).withKey, []);
    watching = true;

    // ---- a setup token, with Remember left off: the key arrives, the phone holds it, and the accounts are listed
    await bankReset(where, { shape: CODED });
    await page.locator('input[name="token"]').fill(BANK_TOKEN);
    await button("Connect").click();
    await heading("Your accounts").waitFor({ timeout: SLOW });
    await never("the accounts screen");
    let saved = await savedFiles(page);
    assert.deepEqual(saved.names, ["/keep/hold/simplefin_access", "/keep/phone.json"], "with Remember off, only the held key is saved besides the page's note");
    assert.deepEqual(saved.withKey, ["/keep/hold/simplefin_access"]);
    assert.deepEqual(saved.note.asked, { day: localDay(), n: 3 }, "the page counts what it asks SimpleFIN: one try that failed, the token, the accounts");
    let text = await screenText();
    assert.match(text, /This phone is holding it for now, so that a reload cannot lose it\./);
    assert.equal(text.includes(`SimpleFIN says ${CODE_MESSAGE}`), true, "what SimpleFIN says is shown as plain words");
    assert.equal(text.includes(`Wells Fargo ${CODE_ACCOUNT}`), true, "an account name written as code is shown as plain words");
    assert.equal(text.includes(`${CODE_BANK} Capital One Card 4821`), true);
    assert.match(text, /Holiday <i>Fund<\/i> is in EUR\. Only US dollar accounts can be read, so it is left out\./);
    const guesses = await page.locator('#screen select').evaluateAll((all) => all.map((select) => [select.name, select.value]));
    assert.deepEqual(guesses, [["type:0", "bank"], ["type:1", "credit"], ["type:2", "credit"], ["type:3", "credit"], ["type:4", "credit"],
      ["type:5", "credit"], ["type:6", "credit"], ["type:7", "brokerage"]], "each account's kind is guessed from its name");

    // ---- a reload before anything was decided: the held key is found again, and the token is not needed twice
    await open();
    await button("My money").click();
    await heading("Your accounts").waitFor({ timeout: SLOW });
    assert.equal((await bankAsked(where)).filter((asked) => asked.method === "POST").length, 1, "the token was traded once");

    // ---- copy the key: it goes from the program to the clipboard, and never onto the screen
    await button("Copy my key").click();
    await button("Copied. Paste it somewhere safe.").waitFor();
    assert.equal(await clipboard(page), BANK_KEY, "the clipboard holds the key");
    await never("after copying");

    // ---- a browser that will not copy: the page says so, in words that name only what is on the screen, and
    // "Show my key" puts the key in a box of the page's own, to be copied by hand. It goes when it is hidden.
    await page.evaluate(() => {
      window.realCopy = window.realCopy || { write: navigator.clipboard.write, writeText: navigator.clipboard.writeText };
      const no = () => Promise.reject(new DOMException("Write permission denied.", "NotAllowedError"));
      navigator.clipboard.write = no;
      navigator.clipboard.writeText = no;
    });
    await button("Copy my key").click();
    await page.getByText("This browser would not copy the key. “Show my key” puts it on this screen, so that you can select it and copy it yourself.",
      { exact: true }).waitFor();
    assert.equal(await page.locator("#screen textarea").count(), 0, "the key is not shown until its owner asks");
    await button("Show my key").click();
    const byHand = page.locator("#screen textarea");
    await byHand.waitFor();
    assert.equal(await byHand.inputValue(), BANK_KEY, "the box holds the key");
    assert.equal(await byHand.evaluate((box) => box.readOnly && box.selectionStart === 0 && box.selectionEnd === box.value.length), true,
      "it cannot be changed, and all of it is selected, ready to copy");
    assert.equal((await screenHtml()).includes(BANK_PASSWORD), false, "it is not written into the screen's markup");
    await button("Hide my key").click();
    assert.equal(await page.locator("#screen textarea").count(), 0, "hidden, it is gone");
    await button("Show my key").waitFor();
    await page.evaluate(() => {
      navigator.clipboard.write = window.realCopy.write;
      navigator.clipboard.writeText = window.realCopy.writeText;
    });
    await never("after the key was shown and hidden");

    // ---- say what each account is, leave one out, and read them
    await page.locator('select[name="type:6"]').selectOption("skip");
    await button("Read these accounts").click();
    await heading("My money").waitFor({ timeout: SLOW });
    await never("the money screen");
    text = await screenText();
    const counted = /7 accounts, (\d+) transactions, /.exec(text);
    assert.ok(counted && Number(counted[1]) > 150, "the made-up bank's last months are read: " + text.slice(0, 200));
    assert.equal(text.includes(`${counted[1]} new transactions.`), true);
    assert.match(text, /\$1,750\.00 bank account · available/);
    assert.match(text, /\$250\.00 credit card · owed/);
    assert.match(text, /Fidelity Brokerage \$6,140\.00 investment account · worth/);
    assert.match(text, /Subscriptions found \$\d+ a month/);
    assert.equal(text.includes("Apple Card $"), false, "an account left out is not read");
    assert.doesNotMatch(text, /these files|CSV|export/, "nobody picked a file, so nothing speaks of one");
    const widths = await page.evaluate(() => [...document.querySelectorAll("#screen .bar")].map((bar) => bar.style.width));
    assert.equal(widths.length > 3 && widths.every((width) => /^\d+(\.\d+)?%$/.test(width)), true);

    // ---- a summary to paste into an AI chat: shown whole, copied as shown, with no key in it, and the bank is asked nothing
    await button("Make a summary for Claude").click();
    await heading("Ask Claude").waitFor({ timeout: SLOW });
    await never("the summary screen");
    const summary = await page.locator("#screen pre.copytext").textContent();
    assert.match(summary, /^MY MONEY SUMMARY, made /);
    assert.equal(summary.includes(`Wells Fargo ${CODE_ACCOUNT}`), true, "a name written as code is plain words in the summary too");
    assert.doesNotMatch(summary, /4821|7710|5678|Jordan|beta-bridge|ACT-/, "no account number, no person's name, nothing of SimpleFIN's");
    assert.doesNotMatch(summary, /these files|CSV|export/);
    assert.equal(await page.locator('#screen a[href="https://claude.ai/new"][target="_blank"]').count(), 1, "Open Claude opens apart from this page");
    await button("Copy the summary").click();
    await button("Copied. Now paste it into your chat.").waitFor();
    assert.equal(await clipboard(page), summary, "the clipboard holds the words that were on the screen, and only those");
    await page.locator('input[name="people"]').check();
    await button("Write it again").click();
    await page.getByText(/Zelle to Jordan Lee/).first().waitFor({ timeout: SLOW });
    await never("the summary, with names");
    await button("Back").click();
    await heading("My money").waitFor({ timeout: SLOW });

    // ---- what went to SimpleFIN: the token alone, then the login as a header on three requests, and nothing else
    let asked = await bankAsked(where);
    assert.deepEqual(asked.map((one) => [one.method, one.login, one.body]),
      [["POST", "none", 0], ["GET", "right", 0], ["GET", "right", 0], ["GET", "right", 0], ["GET", "right", 0]],
      "one token, the accounts (twice: once more after the reload), and two stretches of history");
    for (const one of asked) {
      assert.equal(one.address.startsWith(BANK + "simplefin/"), true);
      assert.doesNotMatch(one.address, /made-up-(user|password)/, "the login is never part of an address");
      for (const header of ["cookie", "referer", "content-type"]) assert.equal(one.headers.includes(header), false, `no ${header} goes to SimpleFIN`);
      assert.equal(one.headers.includes("authorization"), one.method === "GET");
    }
    assert.equal(asked[1].address.includes("balances-only=1"), true, "listing the accounts asks for no transactions");

    // ---- with Remember off, the history is in the page's memory: the phone still holds only the key
    saved = await savedFiles(page);
    assert.deepEqual(saved.names, ["/keep/hold/simplefin_access", "/keep/phone.json"]);

    // ---- a second sync straight away asks SimpleFIN nothing
    await button("Sync now").click();
    await page.getByText(/^Synced a few minutes ago\./).waitFor({ timeout: SLOW });
    assert.equal((await bankAsked(where)).length, asked.length);

    // ---- "I saved it myself": the phone stops holding the key, and a reload then finds nothing
    await button("I saved it myself. Stop holding it.").click();
    await page.getByText("This phone no longer holds your key. It stays in this page's memory until you close the page.", { exact: true }).waitFor();
    saved = await savedFiles(page);
    assert.deepEqual(saved.names, ["/keep/phone.json"], "nothing of bank sync is saved on the phone");
    assert.deepEqual(saved.withKey, []);
    await open();
    assert.equal(await button("Connect my banks").count(), 1, "after a reload the page has no key and no history");

    // ---- "Been here before": the key itself, with Remember switched on
    await bankReset(where);
    await button("Connect my banks").click();
    await heading("Connect my banks").waitFor();
    assert.deepEqual(await page.locator("#screen input").evaluateAll((all) => all.map((box) => box.name)),
      ["username", "key", "remember", "token", "remember"], "someone who has been here before finds the box for their key first");
    await page.locator('input[name="key"]').fill(BANK_KEY);
    await page.locator('form:has(input[name="key"]) input[name="remember"]').check();
    await button("Connect with my key").click();
    await heading("Your accounts").waitFor({ timeout: SLOW });
    assert.doesNotMatch(await screenText(), /Save your key/, "its owner has said where the key lives");
    await button("Read these accounts").click();
    await heading("My money").waitFor({ timeout: SLOW });
    asked = await bankAsked(where);
    assert.deepEqual(asked.map((one) => one.method), ["GET", "GET", "GET"], "a key is not traded: no token request is made");
    saved = await savedFiles(page);
    assert.deepEqual(saved.names, ["/keep/bank/config/accounts.json", "/keep/bank/config/balances.json", "/keep/bank/config/cards.json",
      "/keep/bank/config/simplefin_map.json", "/keep/bank/data/finances.db", "/keep/bank/data/simplefin_access",
      "/keep/bank/data/simplefin_accounts.json", "/keep/phone.json"],
      "with Remember on, the key, the accounts and the history are saved on the phone, and nothing else is");
    assert.deepEqual(saved.withKey, ["/keep/bank/data/simplefin_access"], "the key is in its own file and nowhere else");

    // ---- closed and opened again: it is all still there, and showing it asks SimpleFIN nothing
    await open();
    await button("My money").click();
    await heading("My money").waitFor({ timeout: SLOW });
    assert.match(await screenText(), /8 accounts, \d+ transactions, /);
    assert.match(await screenText(), /Subscriptions found \$\d+ a month/);
    assert.equal((await bankAsked(where)).length, asked.length);
    await never("a later visit");

    // ---- stop remembering, forget the key, erase everything
    await button("Key and data").click();
    await heading("Key and data").waitFor();
    assert.match(await screenText(), /Saved on this phone, together with your bank history\./);
    await button("Stop remembering on this phone").click();
    await page.getByText(/^Your key and your bank history are off this phone\./).waitFor({ timeout: SLOW });
    assert.deepEqual((await savedFiles(page)).names, ["/keep/phone.json"]);
    await button("Remember on this phone").click();
    await page.getByText(/^Your key and your bank history are now saved on this phone\./).waitFor({ timeout: SLOW });
    assert.deepEqual((await savedFiles(page)).withKey, ["/keep/bank/data/simplefin_access"]);
    await button("Forget the key on this phone").click();
    await page.getByText(/^The key is forgotten on this phone\./).waitFor({ timeout: SLOW });
    saved = await savedFiles(page);
    assert.deepEqual(saved.withKey, [], "no copy of the key is left on the phone");
    assert.equal(saved.names.includes("/keep/bank/data/finances.db"), true, "forgetting the key keeps the history");
    await button("Erase everything…").click();
    await heading("Erase everything?").waitFor();
    await button("Erase everything").click();
    await page.getByText("Everything this page had saved on this phone is erased.", { exact: true }).waitFor({ timeout: SLOW });
    assert.deepEqual((await savedFiles(page)).names, [], "erasing leaves nothing of this page's on the phone");
    assert.equal(await button("Connect my banks").count(), 1);

    // ---- a setup token whose answer takes its time. The request is in the phone's count for the day before it
    // leaves, and while the answer may be coming the page offers no way to stop: stopping would throw the key away
    await bankReset(where);
    await open();   // a new start, so nothing is counted for today yet: erasing took the old count with it
    await button("Connect my banks").click();
    await heading("Connect my banks").waitFor();
    assert.match(await screenText(), /keep this page open until it answers\. While it waits for SimpleFIN it does not offer to stop,/);
    let letThrough;
    let tokenLeft;
    const answerHeld = new Promise((resolve) => { letThrough = resolve; });
    const onItsWay = new Promise((resolve) => { tokenLeft = resolve; });
    const holdBack = async (route) => {
      if (route.request().method() === "POST") {
        tokenLeft();
        await answerHeld;
      }
      await route.fallback();   // on to the made-up bank
    };
    await context.route(BANK + "**", holdBack);
    await page.locator('input[name="token"]').fill(BANK_TOKEN);
    await button("Connect").click();
    await onItsWay;
    saved = await savedFiles(page);
    assert.deepEqual(saved.note.asked, { day: saved.note.last, n: 1 }, "the phone has counted the request while it is still on its way");
    assert.deepEqual(await bankAsked(where), [], "before SimpleFIN has answered it");
    // The page offers its way out of slow work after 15 seconds. This waits for that moment by what the page says then.
    await page.locator("#busy-text").filter({ hasText: /^Still waiting for SimpleFIN\. Keep this page open: if you close or reload it now, the answer is lost\.$/ })
      .waitFor({ timeout: 45_000 });
    assert.equal(await button("Stop and start over").isVisible(), false, "no way to stop is offered while the answer to a token may be coming");
    const heldUp = await page.evaluate(() => {
      window.sameVisit = true;
      document.getElementById("busy-stop").click();   // the button is not on the screen. Pressed all the same, it does nothing.
      const leaving = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(leaving);
      return leaving.defaultPrevented;
    });
    assert.equal(heldUp, true, "and the browser is asked to check with its owner before it leaves the page");
    letThrough();
    await heading("Your accounts").waitFor({ timeout: SLOW });
    await context.unroute(BANK + "**", holdBack);
    assert.equal(await page.evaluate(() => window.sameVisit), true, "the page was not reloaded, so the answer was not thrown away");
    saved = await savedFiles(page);
    assert.deepEqual(saved.withKey, ["/keep/hold/simplefin_access"], "the key that was waited for is held on the phone");
    assert.deepEqual(saved.note.asked, { day: saved.note.last, n: 2 }, "the token and the list of accounts are each counted once");
    assert.deepEqual((await bankAsked(where)).map((one) => one.method), ["POST", "GET"], "and each was sent once");
    const leavingNow = await page.evaluate(() => {
      const leaving = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(leaving);
      return leaving.defaultPrevented;
    });
    assert.equal(leavingNow, false, "with the answer here, leaving the page is not held up");

    // ---- the phone refuses a save. The page says so, calls nothing saved or removed that is not, and keeps what
    // it has. The next save that works puts that on the phone.
    const refuseSaves = () => page.workers()[0].evaluate(() => {
      self.realTransaction = self.realTransaction || IDBDatabase.prototype.transaction;
      IDBDatabase.prototype.transaction = () => { throw new Error("this phone will not save"); };
    });
    const takeSaves = () => page.workers()[0].evaluate(() => { IDBDatabase.prototype.transaction = self.realTransaction; });
    const tookTheSave = () => page.getByText("This phone took the save. What it has stored now matches this page.", { exact: true }).waitFor({ timeout: SLOW });
    await refuseSaves();
    await button("Remember on this phone").click();
    await heading("Key and data").waitFor({ timeout: SLOW });
    text = await screenText();
    assert.match(text, /This phone did not save that change, so it may be gone after a reload\./);
    assert.match(text, /Meant to be saved on this phone, together with your bank history\. But the phone did not take the last save, so the key may be only in this page's memory\. Copy it somewhere safe, then try saving again\./);
    assert.doesNotMatch(text, /are now saved on this phone|Saved on this phone, together/, "what was not saved is not called saved");
    saved = await savedFiles(page);
    assert.deepEqual(saved.names, ["/keep/hold/simplefin_access", "/keep/phone.json"], "the phone has what it had before: the held key");
    // The first screen and the About screen say how saving stands now. The phone's own Back leads to them.
    await page.goBack();
    await home.waitFor();
    assert.match(await screenText(), /This phone did not take the page's last save, so what it has stored may not match what this page shows\. Try saving again\. “Key and data”, at the bottom of this screen, has the button\./);
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    text = await screenText();
    assert.match(text, /This phone did not take the page's last save, so what it has stored may not match what the page shows\. “Key and data” has a button to try again\./);
    assert.doesNotMatch(text, /took the page's last save|will not let the page save anything/, "one refused save is not called the end of saving, nor passed over");
    // The phone takes saves again: "Try saving again" puts there what the page has.
    await takeSaves();
    await button("Key and data").click();
    await heading("Key and data").waitFor();
    await button("Try saving again").click();
    await tookTheSave();
    assert.match(await screenText(), /Saved on this phone, together with your bank history\./);
    saved = await savedFiles(page);
    assert.deepEqual(saved.withKey, ["/keep/bank/data/simplefin_access"], "the key its owner asked the phone to remember is there after all, and in one place");
    await page.goBack();
    await home.waitFor();
    await button("About this page and your data").click();
    await heading("About this page").waitFor();
    assert.match(await screenText(), /The phone took the page's last save\./, "and the About screen says saving works, which it does again");
    // Forgetting the key while the phone refuses: the key is not called forgotten, because the phone still has it.
    await button("Key and data").click();
    await heading("Key and data").waitFor();
    await refuseSaves();
    await button("Forget the key on this phone").click();
    await page.getByText("This phone would not save that change. Your key may still be stored on this phone. "
      + "Try saving again, or clear this site's data in the browser's settings.", { exact: true }).waitFor({ timeout: SLOW });
    text = await screenText();
    assert.doesNotMatch(text, /The key is forgotten/, "a key the phone still has is not called forgotten");
    assert.match(text, /This page has no key now\. Your key may still be stored on this phone until a save works\./);
    assert.deepEqual((await savedFiles(page)).withKey, ["/keep/bank/data/simplefin_access"], "and the phone does still have it");
    // Erasing while the phone refuses: nothing is called erased.
    await button("Erase everything…").click();
    await heading("Erase everything?").waitFor();
    await button("Erase everything").click();
    await page.getByText("This phone would not save that change. Your key and your bank history may still be stored on this phone. "
      + "Try saving again, or clear this site's data in the browser's settings.", { exact: true }).waitFor({ timeout: SLOW });
    assert.doesNotMatch(await screenText(), /is erased/, "what the phone still has is not called erased");
    assert.deepEqual((await savedFiles(page)).withKey, ["/keep/bank/data/simplefin_access"], "the phone has all of it still");
    await takeSaves();
    await button("Try saving again").click();
    await tookTheSave();
    assert.deepEqual((await savedFiles(page)).names, [], "once a save works, nothing of this page's is left on the phone");

    // ---- a key that arrives while the phone refuses to save stays in the page, and the next save that works
    // puts it on the phone. No later save takes away a key its owner has not yet put somewhere.
    await bankReset(where);
    await open();
    await button("Connect my banks").click();
    await heading("Connect my banks").waitFor();
    await refuseSaves();
    await page.locator('input[name="token"]').fill(BANK_TOKEN);
    await button("Connect").click();
    await heading("Key and data").waitFor({ timeout: SLOW });
    text = await screenText();
    assert.match(text, /This phone did not save that change, so it may be gone after a reload\./);
    assert.match(text, /This phone is meant to be holding it until you choose where it lives\. But the phone did not take the last save, so the key may be only in this page's memory\. Copy it somewhere safe, then try saving again\./);
    saved = await savedFiles(page);
    assert.deepEqual(saved.withKey, [], "the phone has no key");
    assert.equal(saved.note.asked, undefined, "and no count of today's requests");
    if (realClipboard) await page.evaluate(() => navigator.clipboard.writeText("something else"));
    else await page.evaluate(() => { window.handedOver.push("something else"); });
    await button("Copy my key").click();
    await button("Copied. Paste it somewhere safe.").waitFor();
    assert.equal(await clipboard(page), BANK_KEY, "the page has kept the key, and hands it over");
    await never("a key the phone would not hold");
    await takeSaves();
    await button("Back").click();
    await heading("Your accounts").waitFor({ timeout: SLOW });
    assert.match(await screenText(), /This phone is holding it for now, so that a reload cannot lose it\./);
    saved = await savedFiles(page);
    assert.deepEqual(saved.withKey, ["/keep/hold/simplefin_access"], "the next save that worked put the key on the phone. It did not take it away.");
    assert.deepEqual(saved.note.asked, { day: saved.note.last, n: 2 }, "and the count the phone had refused came with it");
    await open();
    await button("My money").click();
    await heading("Your accounts").waitFor({ timeout: SLOW });
    assert.match(await screenText(), /This phone is holding it for now, so that a reload cannot lose it\./, "so a reload finds the key");
    assert.equal((await bankAsked(where)).filter((one) => one.method === "POST").length, 1, "and the token was traded once");
    await button("I saved it myself. Stop holding it.").click();
    await heading("Key and data").waitFor();
    await button("Erase everything…").click();
    await heading("Erase everything?").waitFor();
    await button("Erase everything").click();
    await page.getByText("Everything this page had saved on this phone is erased.", { exact: true }).waitFor({ timeout: SLOW });
    assert.deepEqual((await savedFiles(page)).names, []);

    // ---- nothing was kept anywhere else, nothing went anywhere else, and the trap server heard nothing
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    assert.equal(await page.evaluate(() => document.cookie), "");
    assert.deepEqual(errors, [], "the page must not log errors");
    assert.deepEqual(elsewhere, [], "every request goes to the page's own address or to SimpleFIN's");
    watching = false;
    await trapSeen(where, true);
    await knock(page, where.trap);
    assert.deepEqual(await trapSeen(where), [], "with bank sync in the page's rules, they still stop every request to another server");

    // ---- where the browser is not applying the page's rules, nothing is sent to SimpleFIN, whatever the program is asked
    await bankReset(where);
    await open(where.open);
    assert.equal(await button("Connect my banks").count(), 0);
    await page.workers()[0].evaluate(({ token, key }) => {
      // Past the screen, straight to the program: the two commands that would ask SimpleFIN for something.
      self.onmessage({ data: { id: 900001, cmd: "connect", args: { token } } });
      self.onmessage({ data: { id: 900002, cmd: "connect", args: { key, remember: "on" } } });
      self.onmessage({ data: { id: 900003, cmd: "accounts", args: {} } });
      self.onmessage({ data: { id: 900004, cmd: "sync", args: {} } });
    }, { token: BANK_TOKEN, key: BANK_KEY });
    await page.waitForTimeout(2500);
    assert.deepEqual(await bankAsked(where), [], "no request reaches SimpleFIN from a page whose rules are not on");
    assert.deepEqual((await savedFiles(page)).withKey, [], "and no key is kept there");

    console.log(`${engine}: bank sync passed.`);
  } finally {
    await browser.close();
  }
}

// ---------------------------------------------------------------- one tab at a time

// Each save makes what the phone keeps match the page that saved, so two open tabs would undo each other's changes.
// The page runs in one tab at a time (phone/app.js). These are tabs of one browser, as on one phone.
async function tabs(engine, where) {
  const device = playwright.devices[engine === "webkit" ? "iPhone 14" : "Pixel 7"];
  const browser = await playwright[engine].launch({ headless: true,
    ...(engine === "chromium" && process.env.FINANCE_BROWSER_CHANNEL ? { channel: process.env.FINANCE_BROWSER_CHANNEL } : {}) });
  try {
    const context = await browser.newContext({ ...device });
    await standInForSimpleFin(context, where);
    const errors = [];
    const ownCheck = (text) => text.includes("rules-check") || (text.includes("blob:") && /Content Security Policy/i.test(text));
    const tab = async (from = context) => {
      const page = await from.newPage();
      page.on("pageerror", (error) => errors.push("page error: " + error.message));
      page.on("console", (message) => { if (message.type() === "error" && !ownCheck(message.text())) errors.push("console: " + message.text()); });
      page.on("dialog", (dialog) => { errors.push("a dialog opened: " + dialog.message()); dialog.dismiss(); });
      return page;
    };
    const button = (page, name) => page.getByRole("button", { name, exact: true });
    const heading = (page, name) => page.getByRole("heading", { name, exact: true, level: 1 });
    const started = (page) => button(page, "Try the demo").waitFor({ timeout: SLOW });
    const TAKEN = "This page is already open in another tab";
    // Tap the one button a notice has, and wait for the page that comes after it.
    const tryAgain = async (page) => {
      const loaded = page.waitForEvent("load");
      await button(page, "Try again").click();
      await loaded;
    };
    // A tab that was turned away: the one notice, no Python, and nothing to put a key, a token or a file into.
    const turnedAway = async (page, when) => {
      await heading(page, TAKEN).waitFor({ timeout: SLOW });
      assert.equal(page.workers().length, 0, `${when}: no Python is started`);
      assert.equal(await page.locator("input, select, textarea, form").count(), 0, `${when}: nothing to type a key or a token into, and no way to pick a file`);
      assert.deepEqual(await page.locator("#screen button").allInnerTexts(), ["Try again"], `${when}: the notice has one button`);
      assert.match((await page.locator("#screen").innerText()).replace(/\s+/g, " "),
        /It works in one tab at a time on this phone, so that two tabs cannot undo each other's changes\. Use the other tab\. Or close it, then tap Try again here\./);
    };
    // Waits for something to become so, looking again every little while. It is not a pause of a fixed length.
    const until = async (what, test) => {
      for (let n = 0; n < 300; n += 1) {
        if (await test()) return;
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
      assert.fail("waited 30 seconds for " + what);
    };

    // ---- the first tab connects with a setup token, so the phone is holding a key
    await bankReset(where);
    const first = await tab();
    await first.goto(where.page);
    await started(first);
    await button(first, "Connect my banks").click();
    await heading(first, "Connect my banks").waitFor();
    await first.locator('input[name="token"]').fill(BANK_TOKEN);
    await button(first, "Connect").click();
    await heading(first, "Your accounts").waitFor({ timeout: SLOW });
    assert.deepEqual((await savedFiles(first)).withKey, ["/keep/hold/simplefin_access"]);
    const before = JSON.stringify(await savedOnPhone(first));

    // ---- a second tab is turned away, also when it tries again, and changes nothing the phone has saved
    const second = await tab();
    await second.goto(where.page);
    await turnedAway(second, "a second tab");
    await tryAgain(second);
    await turnedAway(second, "a second tab that tried again while the first was open");
    assert.equal(JSON.stringify(await savedOnPhone(first)), before, "the second tab changed nothing the phone has saved");

    // ---- so is a tab at another address of the same site, because what the page saves is shared that far
    const third = await tab();
    await third.goto(where.open);
    await turnedAway(third, "a tab at another address of this site");
    assert.equal(JSON.stringify(await savedOnPhone(first)), before, "the third tab changed nothing the phone has saved");
    await third.close();

    // ---- the first tab goes on working, and what it saves stays saved
    await button(first, "Remember on this phone").click();
    await first.getByText(/^Your key and your bank history are now saved on this phone\./).waitFor({ timeout: SLOW });
    assert.deepEqual((await savedFiles(first)).withKey, ["/keep/bank/data/simplefin_access"]);

    // ---- the first tab is closed: "Try again" now starts the page in the second, from what the phone has saved
    await first.close();
    await tryAgain(second);
    await started(second);
    assert.equal(second.workers().length, 1, "the tab that has the page runs Python, in one worker");
    await button(second, "My money").click();
    await heading(second, "Your accounts").waitFor({ timeout: SLOW });
    assert.deepEqual((await savedFiles(second)).withKey, ["/keep/bank/data/simplefin_access"], "it found the key the first tab left on the phone");
    assert.equal((await bankAsked(where)).filter((one) => one.method === "POST").length, 1, "the token was traded once, by the first tab");

    // ---- the tab that has the page is reloaded: it has the page again. The page it replaced let go as it went.
    await second.reload();
    await started(second);

    // ---- a phone freezes a tab it is not showing. Frozen, the tab still has the page, because it comes back as it
    // was. So another tab is still turned away. Only Chrome's engine lets a test freeze a tab.
    if (engine === "chromium") {
      const tools = await context.newCDPSession(second);
      await tools.send("Page.setWebLifecycleState", { state: "frozen" });
      const meanwhile = await tab();
      await meanwhile.goto(where.page);
      await turnedAway(meanwhile, "a tab opened while the one that has the page is frozen");
      await meanwhile.close();
      await tools.send("Page.setWebLifecycleState", { state: "active" });
      await tools.detach();
      await button(second, "About this page and your data").click();
      await heading(second, "About this page").waitFor({ timeout: SLOW });
      await button(second, "Back").click();
      await started(second);
    }

    // ---- a page the browser puts away whole, to bring back on Back, stops and lets go, so that another tab can run
    const other = await tab();
    await other.goto(where.page);
    await turnedAway(other, "a tab opened while another has the page");
    await second.evaluate(() => { window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true })); });
    await heading(second, "This page was put away").waitFor();
    await until("the page that was put away to end its Python", () => second.workers().length === 0);
    await tryAgain(other);
    await started(other);
    // Brought back, it starts over like any page that is opened. By now another tab has the page.
    const broughtBack = second.waitForEvent("load");
    await second.evaluate(() => { setTimeout(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })), 0); });
    await broughtBack;
    await turnedAway(second, "a page brought back while another tab has the page");

    // ---- a browser with no such locks cannot keep two tabs apart. It is told what any browser too old for the page is told.
    const oldBrowser = await browser.newContext({ ...device });
    const old = await tab(oldBrowser);
    await old.addInitScript(() => { Object.defineProperty(Navigator.prototype, "locks", { get: () => undefined, configurable: true }); });
    await old.goto(where.page);
    await heading(old, "This phone's browser can't run this page").waitFor({ timeout: SLOW });
    assert.equal(old.workers().length, 0, "a browser with no locks starts no Python");
    assert.equal(await old.locator("input, select, textarea, form").count(), 0);
    await oldBrowser.close();

    // ---- a browser that will not say whether another tab has the page runs it, and keeps nothing on the phone:
    // the page opens no storage, so it neither reads nor changes what another tab saved, and it says so.
    const KEPT = "This browser is not letting the page keep anything on this phone, so on this visit nothing is saved here.";
    const keepsNothing = async (page, when) => {
      await started(page);
      assert.equal(page.workers().length, 1, `${when}: the page runs`);
      assert.match((await page.locator("#screen").innerText()).replace(/\s+/g, " "), new RegExp(KEPT.replace(/[.]/g, "\\.")), `${when}: and says why it keeps nothing`);
      await button(page, "About this page and your data").click();
      await heading(page, "About this page").waitFor({ timeout: SLOW });
      assert.match((await page.locator("#screen").innerText()).replace(/\s+/g, " "),
        /This browser is not letting the page keep anything on this phone, so on this visit the page is saving nothing here\./);
      await button(page, "Back").click();
      await started(page);
    };
    const storageOf = (page) => page.evaluate(async () => (await indexedDB.databases()).map((db) => db.name));
    const refuseLock = () => { LockManager.prototype.request = () => Promise.reject(new DOMException("The request was denied.", "SecurityError")); };
    const keepWaiting = () => { LockManager.prototype.request = () => new Promise(() => {}); };
    // The phone already has a key and a history, saved by the tab that has the page.
    const savedBefore = JSON.stringify(await savedOnPhone(other));
    const refused = await tab();
    await refused.addInitScript(refuseLock);
    await refused.goto(where.page);
    await keepsNothing(refused, "a tab the browser would not tell about the lock");
    assert.equal(await button(refused, "Connect my banks").count(), 1, "it did not read the key the phone has");
    await button(refused, "Try the demo").click();
    await heading(refused, "A quick look at your money").waitFor({ timeout: SLOW });
    assert.equal(JSON.stringify(await savedOnPhone(other)), savedBefore, "and it changed nothing the phone has saved");
    await refused.close();
    // A browser that never answers: after a few seconds the page goes on the same way, and never opens the storage.
    const quiet = await browser.newContext({ ...device });
    const waiting = await tab(quiet);
    await waiting.addInitScript(keepWaiting);
    await waiting.goto(where.page);
    await keepsNothing(waiting, "a tab the browser never answered about the lock");
    await button(waiting, "Try the demo").click();
    await heading(waiting, "A quick look at your money").waitFor({ timeout: SLOW });
    assert.deepEqual(await storageOf(waiting), [], "the phone's storage was never opened");
    await quiet.close();
    // An answer that comes too late: the page has gone on without the lock, so it lets it go at once, and the
    // next tab gets it.
    const tardy = await browser.newContext({ ...device });
    const slowLock = await tab(tardy);
    await slowLock.addInitScript(() => {
      const real = LockManager.prototype.request;
      LockManager.prototype.request = function (...asked) {
        return new Promise((resolve, reject) => setTimeout(() => real.apply(this, asked).then(resolve, reject), 7000));
      };
    });
    await slowLock.goto(where.page);
    await keepsNothing(slowLock, "a tab whose lock came too late");
    await until("the late lock to be granted and let go", async () => (await slowLock.evaluate(async () => {
      const now = await navigator.locks.query();
      return now.held.length === 0 && now.pending.length === 0 && performance.now() > 7500;
    })));
    const next = await tab(tardy);
    await next.goto(where.page);
    await started(next);
    assert.doesNotMatch((await next.locator("#screen").innerText()).replace(/\s+/g, " "), /not letting the page keep anything/, "the next tab has the lock");
    await tardy.close();

    // ---- a page that could not start lets the lock go, so another tab can run
    const failing = await browser.newContext({ ...device });
    const broken = await failing.newPage();    // its missing file is reported as an error by the browser, so it is not watched for one
    await broken.route("**/finlib.zip", (route) => route.abort());
    await broken.goto(where.page);
    await heading(broken, "The page did not finish loading").waitFor({ timeout: SLOW });
    assert.deepEqual(await broken.evaluate(async () => (await navigator.locks.query()).held.map((lock) => lock.name)), [], "it holds no lock");
    const after = await tab(failing);
    await after.goto(where.page);
    await started(after);
    await failing.close();

    // ---- in Chrome's engine: a browser set to block this site's data. It refuses the lock in this way.
    if (engine === "chromium") {
      const profile = fs.mkdtempSync(path.join(os.tmpdir(), "finance-phone-blocked-"));
      fs.mkdirSync(path.join(profile, "Default"), { recursive: true });
      fs.writeFileSync(path.join(profile, "Default", "Preferences"), JSON.stringify({ profile: { default_content_setting_values: { cookies: 2 } } }));
      // The full Chromium honours the profile's setting. The smaller headless build does not.
      const blocked = await playwright.chromium.launchPersistentContext(profile, { headless: true, ...device,
        channel: process.env.FINANCE_BROWSER_CHANNEL || "chromium" });
      try {
        const page = blocked.pages()[0] || await blocked.newPage();
        page.on("pageerror", (error) => errors.push("page error: " + error.message));
        await page.goto(where.page);
        const lockSays = await page.evaluate(async () => {
          try {
            await navigator.locks.request("probe", { ifAvailable: true }, () => {});
            return "granted";
          } catch (error) {
            return error.name;
          }
        });
        assert.equal(lockSays, "SecurityError", "this browser refuses the lock, as the page expects of one that blocks site data");
        await keepsNothing(page, "a browser set to block site data");
      } finally {
        await blocked.close();
        fs.rmSync(profile, { recursive: true, force: true });
      }
    }

    // ---- two tabs opened at the same moment: one runs the page, and the other is turned away
    const together = await browser.newContext({ ...device });
    const pair = [await tab(together), await tab(together)];
    await Promise.all(pair.map((page) => page.goto(where.page)));
    const shows = async (page) => {
      await button(page, "Try the demo").or(heading(page, TAKEN)).waitFor({ timeout: SLOW });
      return (await heading(page, TAKEN).count()) ? "turned away" : "running";
    };
    assert.deepEqual([await shows(pair[0]), await shows(pair[1])].sort(), ["running", "turned away"], "of two tabs opened together, one runs the page");
    assert.equal(pair[0].workers().length + pair[1].workers().length, 1, "and there is one worker between them");
    await together.close();

    assert.deepEqual(errors, [], "no tab logged an error");
    console.log(`${engine}: one tab at a time passed.`);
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
    const parts = (process.env.FINANCE_PHONE_PARTS || "page,bank,tabs").split(",");
    for (const engine of ENGINES) {
      if (parts.includes("page")) await check(engine, fixture.where, bigFiles);
      if (parts.includes("bank")) await bank(engine, fixture.where);
      if (parts.includes("tabs")) await tabs(engine, fixture.where);
    }
    const covered = [];
    if (parts.includes("page")) {
      covered.push("start, demo, own files, hostile files, hostile screens, a look that never ends, Back, saving, the page's rules "
        + "against a trap server (with a control), framing, and a browser that cannot run it");
    }
    if (parts.includes("bank")) {
      covered.push("bank sync against a made-up SimpleFIN (token, key, accounts, sync, what is saved on the phone, a token whose "
        + "answer takes its time, a browser that will not copy, a phone that refuses a save, forgetting and erasing)");
    }
    if (parts.includes("tabs")) {
      covered.push("one tab at a time (a second tab, a closed tab, a reload, a frozen tab where the engine can freeze one, a page put "
        + "away, two tabs at once, a browser with no locks, a lock refused, never granted or granted late, a page that could not "
        + "start, and a browser that blocks site data where the engine allows it)");
    }
    console.log("Phone page passed in " + ENGINES.join(" and ") + ": " + covered.join("; ") + ".");
  } finally {
    fs.rmSync(bigFolder, { recursive: true, force: true });
    await fixture.stop();
  }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
