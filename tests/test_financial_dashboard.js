/* Run with: node --test tests/test_financial_dashboard.js */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

// A Windows checkout can have \r\n line ends, and the slices below look for "\n".
const source = fs.readFileSync(path.join(__dirname, "..", "dashboard", "app.js"), "utf8").replace(/\r\n/g, "\n");
const hero = source.slice(source.indexOf("  function renderHero() {"), source.indexOf("  // ---------- today:"));
const warnings = source.slice(source.indexOf("  function financialWarnings() {"), source.indexOf("  function renderFinancialWarnings() {"));
const badges = source.slice(source.indexOf("  function badgeList(s) {"), source.indexOf("  // A letter on the company's colour"));
const calName = source.slice(source.indexOf("  function calName(e) {"), source.indexOf("\n  }\n", source.indexOf("  function calName(e) {")) + 4);

function badgesFor(s, waste) {
  const context = { s, state: { data: { waste } }, el: (tag, props = {}) => props, money: value => String(value), shortDate: day => day };
  vm.runInNewContext(badges + "\nresult = badgeList(s);", context);
  return Array.from(context.result, b => b.text);   // an array of this realm, for deepEqual
}

test("a double charge shows on the subscription that bills that account, at its price", () => {
  const waste = { two_accounts: [], double_charges: [
    { merchant_key: "app-store", accounts: ["cash"], amount_cents: 1199, date: "2026-10-14", times: 2 }] };
  const sub = (key, accounts, cents) => ({ key, merchant_key: "app-store", accounts, typical_cents: cents, price_change: null, variable: false });
  assert.deepEqual(badgesFor(sub("app-store|account:cash|1199", ["cash"], 1199), waste), ["Charged 2× on 2026-10-14"]);
  assert.deepEqual(badgesFor(sub("app-store|account:cash|2299", ["cash"], 2299), waste), []);   // another plan, at another price
  assert.deepEqual(badgesFor(sub("app-store|account:card", ["card"], 1199), waste), []);        // another account
  assert.deepEqual(badgesFor(sub("app-store|account:cash", ["cash"], 499), waste), ["Charged 2× on 2026-10-14"]);   // its only plan
});

test("a bill whose day has passed says it's late", () => {
  const context = {};
  vm.runInNewContext(calName + "\nlate = calName({ name: 'Rent', kind: 'bill', late: true });\nonTime = calName({ name: 'Rent', kind: 'bill' });", context);
  assert.equal(context.late, "Rent (late)");
  assert.equal(context.onTime, "Rent");
});

function render(overrides = {}) {
  const nodes = new Map();
  function node() {
    return { textContent: "", children: [], append(...children) { this.children.push(...children); },
      replaceChildren(...children) { this.children = children; } };
  }
  const health = {
    level: "ok", headline: "Afloat", spending: { history_days: 30 }, cards: [], monthly: [],
    drowning: { gap_month_cents: 10000, spend_month_cents: 20000, income_month_cents: 10000,
      never_paid_off: [], debt_cents: 0, interest_month_cents: 0, cash_cents: 10000, due_14_days_cents: 0 },
    income: { pay: null }, debt: { limits_cents: 0, total_cents: 0, interest_fees_12m_cents: 0 }, ...overrides,
  };
  const context = {
    state: { data: { health } },
    $: id => { if (!nodes.has(id)) nodes.set(id, node()); return nodes.get(id); },
    el: (tag, props = {}, ...kids) => Object.assign(node(), props, { children: kids }),
    mini: (label, value, sub, level) => ({ label, value, sub, level }),
    whole: value => String(value), money: value => String(value),
    window: { Charts: { diverging() {}, table() {} } }, monthPoint() {},
  };
  vm.runInNewContext(hero + "\nrenderHero();", context);
  return nodes;
}

test("monthly summary describes observed coverage", () => {
  const nodes = render();
  assert.match(nodes.get("hero-sub").textContent, /30 observed days/);
  assert.doesNotMatch(nodes.get("hero-sub").textContent, /last 6 months/);
});

test("unknown APR cannot produce an all-cards payoff assurance", () => {
  const nodes = render({ cards: [{ name: "Unknown-rate card", balance_cents: 100000, payoff: { status: "unknown rate" } }] });
  const payoff = nodes.get("hero-tiles").children.at(-1);
  assert.match(payoff.sub, /Payoff unknown for Unknown-rate card/);
  assert.doesNotMatch(payoff.sub, /Every card/);
  assert.equal(payoff.level, "warning");
});

test("missing earlier history is unknown rather than a zero monthly surplus", () => {
  const nodes = render({ spending: { history_days: 0 } });
  assert.equal(nodes.get("hero-figure").children[0], "Unknown");
  assert.match(nodes.get("hero-sub").textContent, /No transaction history/);
});

test("known payoff estimates and zero balances have distinct explanations", () => {
  const known = render({ cards: [{ name: "Card", balance_cents: 10000, payoff: { status: "ok", months: 10 } }] });
  assert.match(known.get("hero-tiles").children.at(-1).sub, /estimated payoff time/);
  assert.match(render().get("hero-tiles").children.at(-1).sub, /No card balances/);
});

test("unknown quality without details still produces a visible warning", () => {
  const context = { state: { data: { health: { data_quality: { status: "unknown", warnings: [] } } } } };
  vm.runInNewContext(warnings + "\nresult = financialWarnings();", context);
  assert.equal(context.result.length, 1);
  assert.match(context.result[0], /unknown/);
  context.state.data.health = { data_quality: { status: "unknown", warnings: ["Check history"] }, warnings: ["Check history"] };
  vm.runInNewContext("result = financialWarnings();", context);
  assert.equal(context.result.length, 1);
  assert.equal(context.result[0], "Check history");
});
