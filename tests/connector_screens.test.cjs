/* Money Check's screens in a stand-in for Claude's chat, in real browser engines (finlib/screens_page.py).

     node tests/connector_screens.test.cjs                       Chrome's engine, then Safari's
     FINANCE_SCREENS_ENGINES=webkit node tests/connector_screens.test.cjs
     FINANCE_SCREENSHOTS=FOLDER node tests/connector_screens.test.cjs   also saves what each step looks like

   The stand-in does for the page what Claude does for a connector's page (MCP Apps): it puts the page in a sandboxed
   frame, answers ui/initialize with the chat's theme and size, hands the page the answer, and sizes the frame to the
   height the page asks for, up to the chat's limit. Everything shown is made up (tests/screens_fixture.py). */
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const playwright = require(process.env.FINANCE_PLAYWRIGHT_PATH || "playwright");

const ENGINES = (process.env.FINANCE_SCREENS_ENGINES || "chromium,webkit").split(",").map((name) => name.trim()).filter(Boolean);
const SHOTS = process.env.FINANCE_SCREENSHOTS || "";
const PYTHON = process.env.FINANCE_TEST_PYTHON || (process.platform === "win32" ? "python" : "python3");
const SAVED_ON_COMPUTER = "Choices are saved by the dashboard on a computer.";

// What Claude does around the page, cut down to what these tests need.
const CHAT = `<!doctype html><html><head><meta charset="utf-8"><style>
  :root { --chat: #faf9f5; } :root.dark { --chat: #262624; }
  body { margin: 0; font: 14px system-ui; background: var(--chat); }
  #view { display: block; width: 100%; border: 0; height: 40px; }
</style></head><body><p>Check my money</p><iframe id="view" sandbox="allow-scripts" title="Money Check"></iframe><script>
  window.said = []; window.opened = []; window.sizes = []; window.modes = []; window.messages = []; window.contexts = [];
  window.refuse = false;          // a chat that turns a page's questions away
  window.calls = []; window.callAnswer = null;   // the page's tools/call, and what the connector answers it
  const frame = document.getElementById("view");
  let context = {}, answer = null, next = 900;
  const post = (m) => frame.contentWindow.postMessage(m, "*");
  function fit() {
    const last = window.sizes[window.sizes.length - 1];
    const dims = context.containerDimensions || {};
    if (context.displayMode === "fullscreen") frame.style.height = (dims.height || 700) + "px";
    else if (last) frame.style.height = Math.min(last.height, dims.maxHeight || Infinity) + "px";
  }
  window.addEventListener("message", (e) => {
    if (e.source !== frame.contentWindow) return;
    const m = e.data;
    window.said.push(m);
    if (!m || m.jsonrpc !== "2.0") return;
    if (m.method === "ui/initialize") {
      post({ jsonrpc: "2.0", id: m.id, result: { protocolVersion: "2026-01-26", hostInfo: { name: "stand-in", version: "1.0.0" },
        hostCapabilities: { openLinks: {} }, hostContext: context } });
    } else if (m.method === "ui/notifications/initialized") {
      post({ jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: {} } });
      if (answer) post({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: answer });
    } else if (m.method === "ui/notifications/size-changed") {
      window.sizes.push(m.params);
      fit();
    } else if (m.method === "ui/open-link") {
      window.opened.push(m.params.url);
      post({ jsonrpc: "2.0", id: m.id, result: {} });
    } else if (m.method === "ui/message") {
      window.messages.push(m.params);
      post(window.refuse ? { jsonrpc: "2.0", id: m.id, error: { code: -32000, message: "Message sending denied" } }
        : { jsonrpc: "2.0", id: m.id, result: {} });
    } else if (m.method === "ui/update-model-context") {
      window.contexts.push(m.params);
      post({ jsonrpc: "2.0", id: m.id, result: {} });
    } else if (m.method === "tools/call") {
      window.calls.push(m.params);
      post(window.callAnswer ? { jsonrpc: "2.0", id: m.id, result: window.callAnswer }
        : { jsonrpc: "2.0", id: m.id, error: { code: -32000, message: "Tool calls from the page are not allowed" } });
    } else if (m.method === "ui/request-display-mode") {
      window.modes.push(m.params.mode);
      const width = context.containerDimensions.width;
      const changed = m.params.mode === "fullscreen"
        ? { displayMode: "fullscreen", containerDimensions: { width, height: 700 } }
        : { displayMode: "inline", containerDimensions: { width, maxHeight: context.inlineMax } };
      Object.assign(context, changed);
      fit();
      post({ jsonrpc: "2.0", id: m.id, result: { mode: m.params.mode } });
      post({ jsonrpc: "2.0", method: "ui/notifications/host-context-changed", params: changed });
    }
  });
  window.start = (page, given, ctx) => {
    context = ctx; answer = given;
    document.documentElement.classList.toggle("dark", ctx.theme === "dark");    // the chat around the page, in its theme
    frame.srcdoc = page;
  };
  window.change = (changed) => {
    Object.assign(context, changed);
    document.documentElement.classList.toggle("dark", context.theme === "dark");
    post({ jsonrpc: "2.0", method: "ui/notifications/host-context-changed", params: changed });
  };
  window.teardown = () => new Promise((resolve) => {
    const id = next++;
    const on = (e) => { if (e.data && e.data.id === id) { removeEventListener("message", on); resolve(e.data); } };
    addEventListener("message", on);
    post({ jsonrpc: "2.0", id, method: "ui/resource-teardown", params: {} });
  });
</script></body></html>`;

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "money-screens-"));
execFileSync(PYTHON, ["tests/screens_fixture.py", dir], { stdio: ["ignore", "ignore", "inherit"] });
const PAGE = fs.readFileSync(path.join(dir, "page.html"), "utf8");
const ANSWERS = JSON.parse(fs.readFileSync(path.join(dir, "answers.json"), "utf8"));

async function open(browser, engine, viewport, answer, context, name) {
  const page = await browser.newPage({ viewport, hasTouch: !!context.deviceCapabilities?.touch });
  const asked = [];
  page.on("request", (r) => { if (!r.url().startsWith("data:") && r.url() !== "about:srcdoc") asked.push(r.url()); });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.setContent(CHAT);
  await page.evaluate(([html, given, ctx]) => window.start(html, given, ctx), [PAGE, answer, context]);
  const view = page.frameLocator("#view");
  const shot = async (step) => {
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `${engine}-${name}-${step}.png`), fullPage: true });
  };
  return { page, view, asked, errors, shot };
}

async function frameHeight(page) {
  return page.evaluate(() => document.getElementById("view").getBoundingClientRect().height);
}

async function onAPhone(browser, engine) {
  const inlineMax = 640;
  const { page, view, asked, errors, shot } = await open(browser, engine, { width: 390, height: 844 }, ANSWERS.full, {
    theme: "light", displayMode: "inline", availableDisplayModes: ["inline"], inlineMax, platform: "mobile",
    containerDimensions: { width: 390, maxHeight: inlineMax }, deviceCapabilities: { touch: true, hover: false },
    safeAreaInsets: { top: 0, right: 0, bottom: 0, left: 0 },
  }, "phone");
  await view.locator("#subtitle").filter({ hasText: "transactions" }).waitFor({ timeout: 20_000 });
  await view.locator("#chat-parts:not([hidden]) button").first().waitFor();
  await page.waitForTimeout(300);
  assert.equal(await view.locator("h1").textContent(), "Money Check");
  assert.ok(await frameHeight(page) <= inlineMax + 1, "the frame never asks for more than the chat shows");
  await shot("today");
  const seen = async () => page.evaluate(() => window.contexts.map((c) => c.content[0].text));
  assert.deepEqual(await seen(), ["The person has Money Check's Today screen open."], "Claude is told what is on screen, once");

  // the forecast's limits, picked as a part of their own, open straight to the list
  await view.locator("#chat-parts button", { hasText: "Check first" }).click();
  await view.locator("#financial-warnings:not([data-chat-hidden]) details[open]").waitFor();
  assert.ok(await view.locator("#financial-warnings li").first().isVisible(), "the list, not one more tap");

  // the cards, one part of Today at a time
  const parts = await view.locator("#chat-parts button").allTextContents();
  assert.ok(parts.includes("Your cards") && parts.includes("Your bank accounts") && parts.includes("To do"), parts.join(" | "));
  const lowest = async (which) => view.locator(which).evaluateAll((all) => Math.min(...all.map((b) => b.getBoundingClientRect().height)));
  assert.ok(await lowest("#tabs button") >= 44, "every tab is a finger tall");
  assert.ok(await lowest("#chat-parts button") >= 36, "every part's button is a finger tall");
  await view.locator("#chat-parts button", { hasText: "Your cards" }).click();
  await view.locator("#wallet-card:not([data-chat-hidden]) .pcard").first().waitFor();
  const [inside, bar] = await view.locator("#chat-parts").evaluate((row) => {
    const b = row.querySelector('[aria-pressed="true"]').getBoundingClientRect(), r = row.getBoundingClientRect();
    return [b.left >= r.left - 1 && b.right <= r.right + 1, `${Math.round(b.left)}-${Math.round(b.right)} in ${Math.round(r.left)}-${Math.round(r.right)}`];
  });
  assert.ok(inside, `the part that was picked is in view, not cut off: ${bar}`);
  assert.equal(await view.locator("#accounts-card").isVisible(), false, "one part at a time");
  const wallet = await view.locator("#wallet").textContent();
  assert.match(wallet, /Not sent/, "a minimum the bank does not send is said to be not sent, never $0");
  assert.doesNotMatch(wallet, /\$0\.00 due|autopay is on|Autopay on/i);
  await page.waitForTimeout(200);
  await shot("cards");
  await view.locator("#chat-parts button", { hasText: "Your bank accounts" }).click();
  await view.locator("#accounts-card .acct, #accounts-card details").first().waitFor();
  await shot("banks");

  // Ask Claude puts a ready question into the chat
  await view.locator("#chat-parts button", { hasText: "To do" }).click();
  const group = view.locator("#actions details.act-group").first();       // the made-up to-dos are in groups that open
  await group.locator("summary").click();
  const askTodo = group.locator(".btn.ask").first();
  await askTodo.click();
  await page.waitForFunction(() => window.messages.length === 1);
  const [message] = await page.evaluate(() => window.messages);
  assert.equal(message.role, "user");
  assert.match(message.content.text, /^Help me with this from my Money Check: ".+"\. What should I do, step by step\?$/);
  await view.locator("#chat-note:not([hidden])", { hasText: "Asked in the chat." }).waitFor();

  // the bill calendar
  await view.locator('#tabs [data-tab="calendar"]').click();
  await view.locator("#chat-parts button").first().waitFor();
  assert.equal((await seen()).slice(-1)[0], "The person has Money Check's Calendar screen open.");
  const calendarParts = await view.locator("#chat-parts button").allTextContents();
  assert.ok(calendarParts.length >= 2, calendarParts.join(" | "));
  assert.equal(calendarParts[calendarParts.length - 1], "Check first", "what to check before relying on it is a part");
  await view.locator("#chat-parts button", { hasText: /20\d\d$/ }).click();      // the month, by its name
  await view.locator("#calendar-section:not([data-chat-hidden])").waitFor();
  await page.waitForTimeout(200);
  assert.ok(await frameHeight(page) <= inlineMax + 1);
  const month = await view.locator("html").evaluate(() => {
    const days = [...document.querySelectorAll("#calendar-chart .cal-day")], app = document.getElementById("app").getBoundingClientRect();
    const rows = new Set(days.map((d) => Math.round(d.getBoundingClientRect().height)));
    return { cut: document.documentElement.hasAttribute("data-cut"), last: days[days.length - 1].getBoundingClientRect().bottom, bottom: app.bottom, rows: [...rows] };
  });
  assert.equal(month.cut, false, "the whole month shows in the chat, nothing faded out");
  assert.ok(month.last <= month.bottom, `the last week shows: ${month.last} in ${month.bottom}`);
  assert.equal(month.rows.length, 1, `every week is as tall as the others: ${month.rows}`);
  await shot("calendar");
  await view.locator("#calendar-chart .cal-day.today").click();
  await view.locator("#day-panel:not([hidden])").waitFor();
  await page.waitForTimeout(200);
  const picked = await view.locator("html").evaluate(() => {
    const panel = document.getElementById("day-panel").getBoundingClientRect(), app = document.getElementById("app").getBoundingClientRect();
    return { top: panel.top, bottom: app.bottom, totals: getComputedStyle(document.getElementById("cal-sum")).display };
  });
  assert.ok(picked.top < picked.bottom - 60, `a picked day's list shows in the chat, not under the fold: ${picked.top} in ${picked.bottom}`);
  assert.equal(picked.totals, "none", "the list takes the place of the month's totals");
  assert.match((await seen()).slice(-1)[0], /^The person has Money Check's Calendar screen open, with \w+day, \w+ \d+, 20\d\d picked\.$/);
  assert.equal(await view.locator("#day-panel .day-ask .btn.ask").count(), 1, "a day can be asked about");
  await shot("calendar-day");
  await view.locator("#day-panel button", { hasText: "Close" }).click();
  await view.locator("#day-panel[hidden]").waitFor({ state: "attached" });

  // a save says where saving happens, and nothing is sent anywhere
  await view.locator('#tabs [data-tab="subs"]').click();
  const decide = view.locator("#subs-groups button:visible", { hasText: /^(Keep|Cancel)$/ });
  for (const chip of await view.locator("#chat-parts button").all()) {
    if (await decide.count()) break;
    await chip.click();
  }
  await decide.first().click();
  await view.locator("#chat-note:not([hidden])").waitFor();
  assert.match(await view.locator("#chat-note").textContent(), new RegExp(SAVED_ON_COMPUTER.replace(/\./g, "\\.")));
  await shot("save");

  // a chat that turns the question away: the button says what to type instead, and stops asking
  await page.evaluate(() => { window.refuse = true; });
  const askSub = view.locator("#subs-groups .btn.ask:visible").first();
  await askSub.click();
  await view.locator("#chat-note:not([hidden])", { hasText: 'Type this in the chat: "Tell me about the ' }).waitFor();
  await askSub.click();
  await page.waitForTimeout(200);
  assert.equal(await page.evaluate(() => window.messages.length), 2, "once turned away, it is not asked again");

  // the Subscriptions tab and Claude's text count the same subscriptions: both quote the engine (finlib/regular.py)
  const heading = ANSWERS.full.content[0].text.match(/^== SUBSCRIPTIONS: (\d+), /m);
  assert.ok(heading, "the text answer counts the subscriptions");
  const tabSays = await view.locator("#subs-sub").textContent();
  assert.ok(tabSays.includes(` for ${heading[1]} subscription`), `the tab counts ${heading[1]} subscriptions as the text does, not "${tabSays}"`);

  // Claude turns dark
  await page.evaluate(() => window.change({ theme: "dark" }));
  await view.locator('html[data-theme="dark"]').waitFor();
  const surface = await view.locator("#subs-story").evaluate((el) => getComputedStyle(el).backgroundColor);
  const [r, g, b] = surface.match(/\d+/g).map(Number);
  assert.ok(r + g + b < 200, `a dark card in a dark chat, not ${surface}`);
  await shot("dark");

  // a link opens through the chat
  const links = view.locator('a[href^="http"]');
  assert.ok(await links.count(), "the made-up subscriptions have pages to cancel them on");
  const url = await links.first().getAttribute("href");
  await links.first().dispatchEvent("click");
  await page.waitForFunction(() => window.opened.length > 0);
  assert.deepEqual(await page.evaluate(() => window.opened), [url], "a link opens through the chat, and the page stays");
  const ended = await page.evaluate(() => window.teardown());
  assert.deepEqual(ended.result, {}, "the page answers the chat when it is closed");
  const sizes = await page.evaluate(() => window.sizes);
  assert.ok(sizes.length && sizes.every((s) => s.height > 0), "the page never asks to be 0 tall");
  assert.deepEqual(asked, [], "the page asks no address of its own");
  assert.deepEqual(errors, []);
  await page.close();
}

async function onAComputer(browser, engine) {
  const { page, view, asked, errors, shot } = await open(browser, engine, { width: 900, height: 900 }, ANSWERS.full, {
    theme: "dark", displayMode: "inline", availableDisplayModes: ["inline", "fullscreen"], platform: "web",
    containerDimensions: { width: 760 },
  }, "computer");
  await view.locator("#subtitle").filter({ hasText: "transactions" }).waitFor({ timeout: 20_000 });
  await page.waitForTimeout(300);
  assert.equal(await view.locator("#chat-parts").isHidden(), true, "with room for all of it, it is all shown");
  assert.equal(await view.locator("#wallet-card").isVisible(), true);
  assert.equal(await view.locator("#accounts-card").isVisible(), true);
  // all of Today at once: the forecast's limits are one line that opens, so the money comes first
  const limits = view.locator("#financial-warnings details");
  assert.equal(await limits.count(), 1, "the limits fold into one line");
  assert.match(await limits.locator("summary").textContent(), /^\d+ limits? to check before relying on the forecast$/);
  assert.ok(await limits.locator("summary").evaluate((s) => s.getBoundingClientRect().height <= 40), "one line, not a box");
  assert.equal(await limits.evaluate((d) => d.open), false, "closed until asked");
  assert.equal(await limits.locator("li").first().isVisible(), false);
  await limits.locator("summary").click();
  assert.ok(await limits.locator("li").first().isVisible(), "a tap opens it");
  await limits.locator("summary").click();
  await shot("today");
  await view.locator('#tabs [data-tab="calendar"]').click();
  await view.locator("#calendar-section").waitFor();
  await page.waitForTimeout(200);
  await shot("calendar");
  const whole = view.locator("#chat-whole");
  assert.equal(await whole.textContent(), "Full view");
  await whole.click();
  await page.waitForFunction(() => window.modes.includes("fullscreen"));
  await view.locator("#chat-whole", { hasText: "Back to the chat" }).waitFor();
  await view.locator("#chat-whole").click();
  await page.waitForFunction(() => window.modes.length === 2);
  assert.deepEqual(asked, []);
  assert.deepEqual(errors, []);
  await page.close();
}

// Where Money Check can save (a stand-in store, tests/screens_fixture.py), a tap goes to it through the chat
// (tools/call) and the screens are drawn again from its answer. A chat that won't pass the call on gets a note that
// says what to tell Claude instead.
async function savesThroughTheChat(browser, engine) {
  if (!ANSWERS.saving) {
    console.log(`${engine}: saving from the screens not tried: the cryptography package is not installed`);
    return;
  }
  const { page, view, asked, errors, shot } = await open(browser, engine, { width: 900, height: 900 }, ANSWERS.saving, {
    theme: "light", displayMode: "inline", availableDisplayModes: ["inline", "fullscreen"], platform: "web",
    containerDimensions: { width: 760 },
  }, "saving");
  await view.locator("#subtitle").filter({ hasText: "transactions" }).waitFor({ timeout: 20_000 });
  await view.locator('#tabs [data-tab="subs"]').click();
  const netflix = () => view.locator("#subs-groups article.sub-card:visible").filter({ hasText: "Netflix" }).first();
  await netflix().waitFor();

  // turned away: nothing changes, and the note says what to tell Claude
  await netflix().locator("button", { hasText: /^Keep$/ }).click();
  await view.locator("#chat-note:not([hidden])", { hasText: 'If Money Check can save it, tell Claude: "Remember to keep Netflix."' }).waitFor();
  const first = await page.evaluate(() => window.calls[0]);
  const want = ANSWERS.saved_request;
  assert.equal(first.name, "save_from_screens");
  assert.deepEqual(first.arguments, { path: want.path, body: want.body, asked: want.asked }, "what the dashboard sends, as it sends it");
  assert.equal(await netflix().locator("button", { hasText: /^Keep$/ }).count(), 1, "nothing changed");

  // passed on: Money Check's answer draws the screens again, with Netflix kept
  await page.evaluate((answer) => { window.callAnswer = answer; }, ANSWERS.saved);
  await netflix().locator("button", { hasText: /^Keep$/ }).click();
  await view.locator("#chat-note:not([hidden])", { hasText: "Saved. Money Check remembers it in your next chat too." }).waitFor();
  await netflix().locator("button", { hasText: "Cancel it" }).waitFor();
  assert.equal(await netflix().locator("button", { hasText: /^Keep$/ }).count(), 0, "kept: only Cancel it is left");
  assert.equal(await page.evaluate(() => window.calls.length), 2);
  await shot("saved");
  assert.deepEqual(asked, []);
  assert.deepEqual(errors, []);
  await page.close();
}

// Claude can hand the page its own design tokens (MCP Apps: hostContext.styles). The page takes them, by name, and
// nothing that could load something from elsewhere.
async function inClaudesLook(browser, engine) {
  const styles = {
    variables: {
      "--color-text-primary": "rgb(1, 2, 3)", "--font-sans": "Georgia, serif", "--border-radius-xl": "3px",
      "--font-heading-2xl-size": "31px",
      "--color-text-danger": "url(https://example.invalid/x.png)", "--color-text-success": "red; background: url(x)",
      "--not-a-token": "rgb(9, 9, 9)",
    },
    css: { fonts: '@font-face { font-family: "Chat Sans"; src: local("Helvetica"); }' },
  };
  const { page, view, asked, errors, shot } = await open(browser, engine, { width: 390, height: 844 }, ANSWERS.full, {
    theme: "light", displayMode: "inline", availableDisplayModes: ["inline", "fullscreen"], platform: "mobile",
    containerDimensions: { width: 390, maxHeight: 4000 }, deviceCapabilities: { touch: true, hover: false }, styles,
  }, "claude-look");
  await view.locator("#subtitle").filter({ hasText: "transactions" }).waitFor({ timeout: 20_000 });
  const seen = await view.locator("#avail-card").evaluate((card) => {
    const root = getComputedStyle(document.documentElement), h2 = card.querySelector("h2");
    return { color: getComputedStyle(h2).color, font: getComputedStyle(h2).fontFamily, corner: getComputedStyle(card).borderTopLeftRadius,
      figure: getComputedStyle(card.querySelector(".avail-amount")).fontSize,
      danger: root.getPropertyValue("--color-text-danger"), success: root.getPropertyValue("--color-text-success"),
      other: root.getPropertyValue("--not-a-token"), fonts: (document.getElementById("chat-fonts") || {}).textContent || "" };
  });
  assert.equal(seen.color, "rgb(1, 2, 3)", "Claude's text color");
  assert.doesNotMatch(seen.font, /Georgia/, "not the chat's font, which the page could not fetch: the phone's own");
  assert.match(seen.font, /apple-system|system-ui/, "the phone's own font");
  assert.equal(seen.corner, "3px", "Claude's corners");
  assert.equal(seen.figure, "31px", "Claude's size for a big figure");
  assert.equal(seen.danger.trim(), "", "a token that would load something is left out");
  assert.equal(seen.success.trim(), "", "a token that would break out of its value is left out");
  assert.equal(seen.other.trim(), "", "only design tokens are taken");
  assert.equal(seen.fonts, "", "the chat's font files are not asked for");
  await shot("today");
  await page.evaluate(() => window.change({ styles: { variables: { "--color-text-primary": "rgb(4, 5, 6)" } } }));
  await view.locator("#avail-card h2").evaluate((h2) => new Promise((done) => {
    const check = () => (getComputedStyle(h2).color === "rgb(4, 5, 6)" ? done() : requestAnimationFrame(check));
    check();
  }));
  assert.deepEqual(asked, [], "a font the chat names is not fetched from anywhere by the page");
  assert.deepEqual(errors, []);
  await page.close();
}

async function withoutScreens(browser, engine) {
  const cases = [
    ["no_balances", "This answer came without screens."],
    ["failed", "Money Check didn't finish this read"],
    ["unreadable", "These screens could not be read."],
  ];
  for (const [name, words] of cases) {
    const { page, view, asked, errors } = await open(browser, engine, { width: 390, height: 700 }, ANSWERS[name], {
      theme: "light", displayMode: "inline", containerDimensions: { width: 390, maxHeight: 640 },
    }, name);
    await view.locator("#load-error:not([hidden])").waitFor({ timeout: 20_000 });
    assert.match(await view.locator("#load-error").textContent(), new RegExp(words.replace(/[.]/g, "\\.")), name);
    assert.deepEqual(asked, []);
    assert.deepEqual(errors, []);
    await page.close();
  }
}

(async () => {
  if (SHOTS) fs.mkdirSync(SHOTS, { recursive: true });
  for (const engine of ENGINES) {
    const browser = await playwright[engine].launch({ headless: true });
    try {
      await onAPhone(browser, engine);
      await onAComputer(browser, engine);
      await savesThroughTheChat(browser, engine);
      await inClaudesLook(browser, engine);
      await withoutScreens(browser, engine);
      console.log(`${engine}: the screens draw in a chat, in its look, a part at a time on a phone, save through the chat, and ask nothing of the network`);
    } finally {
      await browser.close();
    }
  }
  fs.rmSync(dir, { recursive: true, force: true });
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
