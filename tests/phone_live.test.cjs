/* A real round trip from real browser engines to SimpleFIN's demo bank, through the phone page's own code.

     node tests/phone_live.test.cjs                          Chrome's engine, then Safari's
     FINANCE_PHONE_ENGINES=webkit node tests/phone_live.test.cjs

   This is the one test that talks to an outside service, so it is run by hand and on a schedule, not on every
   change. The bank is SimpleFIN's made-up one, with the demo token their developer page hands out. It checks what
   no made-up bank can: that SimpleFIN answers a web page at all under the phone page's rules, and that the phone
   page itself, through its own screens, connects to it, lists its accounts and reads them.
   The first part is a small page of its own that can also be opened by hand, for instance in a phone simulator:
   start `python tests/phone_fixture.py --port 8767` and open http://localhost:8767/personal-finance-skill/live/
   The last part can be opened by hand as well: a copy of the phone page that takes itself through bank sync
   (tests/phone_live/drive.js), at http://localhost:8767/personal-finance-skill-drive/ */
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { createInterface } = require("node:readline");
const path = require("node:path");
const playwright = require(process.env.FINANCE_PLAYWRIGHT_PATH || "playwright");

const ENGINES = (process.env.FINANCE_PHONE_ENGINES || "chromium,webkit").split(",").map((name) => name.trim()).filter(Boolean);
const STEPS = ["This page's rules are on", "Trade the setup token for a key", "Read the accounts", "A wrong key is refused", "A used token is refused"];
const SIMPLEFIN = /^https:\/\/[a-z-]+\.simplefin\.org$/;
const SLOW = 180_000;

// The phone page itself, through its own screens, against SimpleFIN's demo bank.
async function throughThePage(engine, context, where) {
  const got = await (await fetch(where.origin + "/__test__/demo-token")).json();
  assert.ok(got.token, `${engine}: ${got.error || "no demo token"}`);
  const page = await context.newPage();
  const errors = [];
  const elsewhere = new Set();
  let watching = true;
  page.on("pageerror", (error) => errors.push("page error: " + error.message));
  const ownCheck = (text) => text.includes("rules-check") || (text.includes("blob:") && /Content Security Policy/i.test(text));
  page.on("console", (message) => { if (watching && message.type() === "error" && !ownCheck(message.text())) errors.push("console: " + message.text()); });
  page.on("request", (request) => {
    const url = request.url();
    if (!url.startsWith(where.origin + "/") && !url.startsWith("blob:") && !url.startsWith("data:")) elsewhere.add(new URL(url).origin);
  });
  const button = (name) => page.getByRole("button", { name, exact: true });
  const heading = (name) => page.getByRole("heading", { name, exact: true, level: 1 });
  const screenText = async () => (await page.locator("#screen").innerText()).replace(/\s+/g, " ");

  await page.goto(where.page);
  await button("Connect my banks").waitFor({ timeout: SLOW });
  await button("Connect my banks").click();
  await heading("Connect my banks").waitFor();
  await page.locator('input[name="token"]').fill(got.token);
  await button("Connect").click();
  await heading("Your accounts").waitFor({ timeout: SLOW });
  const listed = await page.locator("#screen select").count();
  assert.ok(listed > 0, `${engine}: SimpleFIN's demo bank lists accounts: ` + await screenText());
  assert.match(await screenText(), /This phone is holding it for now, so that a reload cannot lose it\./);
  await button("Read these accounts").click();
  await heading("My money").waitFor({ timeout: SLOW });
  const text = await screenText();
  assert.match(text, new RegExp(`Balances As your banks last reported them to SimpleFIN\\.`), `${engine}: the balances are shown: ` + text.slice(0, 300));
  assert.match(text, /Last synced /);
  const read = /(\d+) accounts?, (\d+) transactions?, /.exec(text);
  // The key and the token are never part of a screen.
  const html = await page.locator("#screen").innerHTML();
  assert.equal(html.includes(got.token), false);
  assert.doesNotMatch(html, /https:\/\/[^"<\s]*:[^"<\s]*@/, "no address with a login in it is on the screen");

  // The same token a second time: SimpleFIN refuses it, and the page says so in plain words.
  watching = false;   // the browser logs the refused request
  await button("Back").click();
  await button("Try the demo").waitFor();
  await button("My money").click();
  await heading("My money").waitFor({ timeout: SLOW });
  await button("Key and data").click();
  await heading("Key and data").waitFor();
  await button("Forget the key on this phone").click();
  await page.getByText(/^The key is forgotten on this phone\./).waitFor({ timeout: SLOW });
  await button("Back").click();
  await heading("My money").waitFor({ timeout: SLOW });
  await button("Connect").click();
  await heading("Connect my banks").waitFor();
  await page.locator('input[name="token"]').fill(got.token);
  await button("Connect").click();
  await page.getByText(/^SimpleFIN says this setup token was already used or doesn't exist\./).waitFor({ timeout: SLOW });

  assert.deepEqual(errors, [], `${engine}: the page must not log errors`);
  assert.deepEqual([...elsewhere].filter((origin) => !SIMPLEFIN.test(origin)), [], "requests went only to SimpleFIN");
  assert.equal([...elsewhere].length > 0, true, "and some did go to SimpleFIN: this was a real round trip");
  await page.close();
  return `${listed} accounts listed` + (read ? `, ${read[2]} transactions read` : ", no transactions in its last months");
}

// The copy of the page that takes itself through bank sync, reloading between steps and erasing at the end. It is
// for a browser no test tool can steer, such as Safari in the iPhone Simulator. It runs here so that it keeps working.
async function drivingItself(engine, context, where) {
  const page = await context.newPage();
  await page.goto(where.drive);
  const log = page.locator("#drive");
  await log.filter({ hasText: /^(PASSED|FAILED)/m }).waitFor({ timeout: 2 * SLOW });
  const said = await log.innerText();
  assert.match(said, /^PASSED in \d+ seconds\.$/m, `${engine}: the page that drives itself: ` + said);
  await page.close();
  const read = /Read: (.+)\./.exec(said);
  return read ? read[1] : "nothing read";
}

async function run() {
  const fixture = spawn(process.env.FINANCE_TEST_PYTHON || "python", ["-u", "tests/phone_fixture.py"],
    { cwd: path.join(__dirname, ".."), stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
  let fixtureError = "";
  fixture.stderr.on("data", (chunk) => { fixtureError += chunk; });
  const lines = createInterface({ input: fixture.stdout });
  const line = await Promise.race([
    once(lines, "line").then(([first]) => first),
    once(fixture, "exit").then(() => { throw new Error("Fixture exited: " + fixtureError); }),
  ]);
  const where = JSON.parse(line);
  try {
    for (const engine of ENGINES) {
      const browser = await playwright[engine].launch({ headless: true });
      try {
        const context = await browser.newContext({ ...playwright.devices[engine === "webkit" ? "iPhone 14" : "Pixel 7"] });
        const page = await context.newPage();
        const elsewhere = new Set();
        page.on("request", (request) => {
          const url = request.url();
          if (!url.startsWith(where.origin + "/") && !url.startsWith("blob:") && !url.startsWith("data:")) elsewhere.add(new URL(url).origin);
        });
        await page.goto(where.live);
        await page.locator("body[data-done]").waitFor({ timeout: 180_000 });
        const steps = JSON.parse(await page.locator("body").getAttribute("data-result"));
        const failed = steps.filter((step) => !step.ok).map((step) => `${step.name}: ${step.detail}`);
        assert.deepEqual(failed, [], `${engine}: the live check failed`);
        assert.deepEqual(steps.map((step) => step.name), STEPS, `${engine}: every step ran`);
        assert.deepEqual([...elsewhere].filter((origin) => !/^https:\/\/[a-z-]+\.simplefin\.org$/.test(origin)), [], "requests went only to SimpleFIN");
        console.log(`${engine}: passed (${steps.find((step) => step.name === "Read the accounts").detail} read from SimpleFIN's demo bank).`);
        console.log(`${engine}: the phone page's own screens passed (${await throughThePage(engine, context, where)}).`);
        console.log(`${engine}: the page that drives itself passed (${await drivingItself(engine, context, where)}).`);
      } finally {
        await browser.close();
      }
    }
  } finally {
    lines.close();
    fixture.stdin.end("\n");
    await once(fixture, "exit");
  }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
