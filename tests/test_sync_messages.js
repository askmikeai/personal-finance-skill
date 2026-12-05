/* Run with: node --test tests/test_sync_messages.js */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "..", "dashboard", "app.js"), "utf8");
const alert = source.slice(source.indexOf("  function renderBankAlert() {"), source.indexOf("  function renderSettings() {"));
const bank = source.slice(source.indexOf("  // ---------- bank connection (SimpleFIN)"),
  source.indexOf("  // ---------- projected balance:"));

function render(connection = {}, manage = false) {
  const nodes = new Map();
  function node(props = {}, children = []) {
    return { ...props, children, addEventListener() {},
      replaceChildren(...children) { this.children = children; } };
  }
  const context = {
    state: {
      bank: { busy: false, manage, note: "", confirmDisconnect: false }, matchEdits: {},
      data: {
        health: { balances: {}, data_quality: { status: "ok", warnings: [] } },
        connection: { available: true, connected: true, needs_matching: 0, messages: [],
          accounts: [], choices: [{ id: "checking", name: "Example checking" }],
          bridge_url: "https://example.test/simplefin", ...connection },
      },
    },
    $: id => { if (!nodes.has(id)) nodes.set(id, node()); return nodes.get(id); },
    el: (tag, props = {}, ...children) => node({ tag, ...props }, children),
    statusBadge: (level, text) => node({ level, text }),
    linkBtn: (cls, text, href) => node({ tag: "a", class: cls, text, href }),
    code: text => node({ text }),
    money: cents => "$" + (cents / 100).toFixed(2),
    financialWarnings: () => [],
  };
  vm.runInNewContext(bank + alert + "\nrenderBank(); renderBankAlert();", context);
  return nodes;
}

function text(node) {
  if (node == null) return "";
  if (typeof node !== "object") return String(node);
  return [node.text || "", node.textContent || "", ...(node.children || []).map(text)].join(" ");
}

test("dashboard notices are attributed to the app in Today and Settings", () => {
  for (const code of ["account.remap", "account.currency"]) {
    const nodes = render({ messages: [{ source: "app", code, msg: "Example savings needs a review." }] });
    for (const id of ["bank-alert", "bank-card"]) {
      assert.match(text(nodes.get(id)), /Dashboard notice/);
      assert.match(text(nodes.get(id)), /Example savings needs a review/);
      assert.doesNotMatch(text(nodes.get(id)), /SimpleFIN says/);
    }
    assert.doesNotMatch(text(nodes.get("bank-card")), /Fix it in SimpleFIN/);
  }
});

test("provider messages keep their label and authentication repair link, including legacy notices", () => {
  for (const source of ["simplefin", undefined]) {
    const nodes = render({ messages: [{ source, code: "con.auth", msg: "Example Bank needs a sign-in." }] });
    for (const id of ["bank-alert", "bank-card"]) {
      assert.match(text(nodes.get(id)), /SimpleFIN says/);
      assert.match(text(nodes.get(id)), /Example Bank needs a sign-in/);
    }
    assert.match(text(nodes.get("bank-card")), /Fix it in SimpleFIN/);
  }
});

test("dashboard notices never offer a provider connection repair link", () => {
  for (const message of [
    { source: "app", code: "con.auth", msg: "Example account review." },
    { source: "app", code: "account.remap", msg: "Example account match changed." },
    { source: "app", code: "account.currency", msg: "Example currency notice." },
  ]) {
    assert.doesNotMatch(text(render({ messages: [message] }).get("bank-card")), /Fix it in SimpleFIN/);
  }
});

test("unsupported currency balances never display as dollars in account matching", () => {
  const account = { id: "remote-euro", name: "Example euro savings", org: "Example Bank",
    account: "checking", balance_cents: 12345, currency: "EUR" };
  const nodes = render({ accounts: [account] }, true);
  assert.match(text(nodes.get("bank-card")), /EUR.*not supported/);
  assert.doesNotMatch(text(nodes.get("bank-card")), /\$123\.45/);
});

test("USD and legacy balances keep their dollar formatting", () => {
  for (const currency of ["USD", undefined]) {
    const account = { id: "remote-usd", name: "Example checking", org: "Example Bank",
      account: "checking", balance_cents: -12345, currency };
    assert.match(text(render({ accounts: [account] }, true).get("bank-card")), /−\$123\.45/);
  }
});

test("unknown currencies never fall back to dollar balances", () => {
  const account = { id: "remote-unknown", name: "Example account", org: "Example Bank",
    account: "checking", balance_cents: 12345, currency: "" };
  const nodes = render({ accounts: [account] }, true);
  assert.match(text(nodes.get("bank-card")), /Unknown currency.*not supported/);
  assert.doesNotMatch(text(nodes.get("bank-card")), /\$123\.45/);
});

test("unsupported currencies are excluded from the syncing account count", () => {
  const accounts = [
    { id: "remote-euro", name: "Example euro savings", account: "checking", currency: "EUR" },
    { id: "remote-usd", name: "Example checking", account: "checking", currency: "USD" },
  ];
  assert.match(text(render({ accounts }).get("bank-card")), /1 account syncing/);
});
