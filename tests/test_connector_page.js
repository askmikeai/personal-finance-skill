/* The two small scripts on the connector's setup pages (finlib/connector.py), run here against stand-ins for a page.
   Run with: node --test tests/test_connector_page.js */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "..", "finlib", "connector.py"), "utf8");

function script(name) {
  const found = source.match(new RegExp(`\\n${name} = """\\r?\\n([\\s\\S]*?)"""\\r?\\n`));
  assert.ok(found, `${name} is in finlib/connector.py`);
  return found[1];
}

// The page with the token box: one form, one button. The same page has the form for saved choices (action).
function tokenPage(action = "/key") {
  const heard = { document: {}, window: {} };
  const button = { disabled: false, textContent: "Get my key" };
  const form = { getAttribute: name => (name === "action" ? action : null), querySelector: what => (what === "button" ? button : null) };
  vm.runInNewContext(script("_ONCE"), {
    document: { addEventListener: (kind, fn) => { heard.document[kind] = fn; },
      querySelector: what => (what === "form button" ? button : null) },
    window: { addEventListener: (kind, fn) => { heard.window[kind] = fn; } },
  });
  return {
    button,
    // A tap on the button, as the page hears it. Returns whether the form was let go.
    tap() {
      const event = { target: form, stopped: false, preventDefault() { this.stopped = true; } };
      heard.document.submit(event);
      return !event.stopped;
    },
    shown: persisted => heard.window.pageshow({ persisted }),
  };
}

test("the token form is sent once, however often the button is tapped", () => {
  const page = tokenPage();
  assert.equal(page.tap(), true, "the first tap sends the form");
  assert.deepEqual([page.button.disabled, page.button.textContent], [true, "Asking SimpleFIN. Keep this page open."]);
  assert.equal(page.tap(), false, "a second tap sends nothing: a token works once");
  assert.equal(page.tap(), false);
});

test("the saved-choices form on the same page is left alone: it can be sent again, and says nothing of SimpleFIN", () => {
  const page = tokenPage("/settings/download");
  assert.equal(page.tap(), true);
  assert.equal(page.tap(), true, "a download leaves the page where it is, so it can be asked again");
  assert.deepEqual([page.button.disabled, page.button.textContent], [false, "Get my key"]);
});

test("a page brought back with Back can be used again", () => {
  const page = tokenPage();
  page.tap();
  page.shown(false);                      // an ordinary load of the page changes nothing
  assert.equal(page.tap(), false);
  page.shown(true);                       // the browser kept the page and showed it again
  assert.deepEqual([page.button.disabled, page.button.textContent], [false, "Get my key"]);
  assert.equal(page.tap(), true);
});

// The page with the key: a box that hides it, and a button that copies it.
function keyPage(clipboard) {
  const heard = {};
  const did = [];
  const button = { textContent: "Copy my key" };
  const box = { value: "made-up-key", type: "password", focus: () => did.push("focus"), select: () => did.push("select") };
  vm.runInNewContext(script("_COPY"), {
    document: { addEventListener: (kind, fn) => { heard[kind] = fn; }, getElementById: id => (id === "key" ? box : null) },
    navigator: clipboard ? { clipboard } : {},
  });
  const click = on => heard.click({ target: { closest: what => (on && what === "[data-copy]" ? button : null) } });
  return { button, box, did, click };
}

test("the copy button puts the key on the clipboard and nowhere else", async () => {
  const copied = [];
  const page = keyPage({ writeText: value => { copied.push(value); return Promise.resolve(); } });
  page.click(false);                      // a tap anywhere else does nothing
  assert.deepEqual(copied, []);
  page.click(true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(copied, ["made-up-key"]);
  assert.equal(page.button.textContent, "Copied. Now add it to Claude.");
  assert.equal(page.box.type, "password", "the key stays hidden");
});

test("where the phone will not copy, the key is shown to be copied by hand", async () => {
  for (const clipboard of [null, { writeText: () => Promise.reject(new Error("not allowed")) }]) {
    const page = keyPage(clipboard);
    page.click(true);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(page.box.type, "text");
    assert.deepEqual(page.did, ["focus", "select"]);
    assert.equal(page.button.textContent, "Select it all, then Copy");
  }
});

test("neither script can send anything anywhere or keep anything", () => {
  for (const name of ["_ONCE", "_COPY"]) {
    assert.doesNotMatch(script(name), /fetch|XMLHttpRequest|sendBeacon|WebSocket|import|eval|location|cookie|Storage|src\b|href/, name);
  }
});
