/* A real round trip from real browser engines to SimpleFIN's demo bank, through the phone page's own code.

     node tests/phone_live.test.cjs                          Chrome's engine, then Safari's
     FINANCE_PHONE_ENGINES=webkit node tests/phone_live.test.cjs

   This is the one test that talks to an outside service, so it is run by hand and on a schedule, not on every
   change. The bank is SimpleFIN's made-up one, with the demo token their developer page hands out. It checks what
   no made-up browser can: that SimpleFIN answers a web page at all, under the phone page's rules with SimpleFIN
   added to them. (The phone page's own rules do not let it reach SimpleFIN until bank sync is built.)
   The same page can be opened by hand, for instance in a phone simulator: start `python tests/phone_fixture.py
   --port 8767` and open http://localhost:8767/personal-finance-skill/live/ */
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { createInterface } = require("node:readline");
const path = require("node:path");
const playwright = require(process.env.FINANCE_PLAYWRIGHT_PATH || "playwright");

const ENGINES = (process.env.FINANCE_PHONE_ENGINES || "chromium,webkit").split(",").map((name) => name.trim()).filter(Boolean);
const STEPS = ["This page's rules are on", "Trade the setup token for a key", "Read the accounts", "A wrong key is refused", "A used token is refused"];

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
