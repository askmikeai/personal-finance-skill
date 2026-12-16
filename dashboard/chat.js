/* Money Check inside a Claude chat. finlib/screens_page.py puts this file in front of the dashboard's own charts.js
   and app.js, and Claude shows that page under a Money Check answer. It talks to the chat the way MCP Apps say:
   JSON-RPC messages with the window around it (window.parent), never with the network.

   The dashboard asks its own server for /api/data and posts choices back to it. In a chat there is no such server.
   So this file answers /api/data with the data that came with the answer (finlib/connector.py, _pack). A choice
   tapped here (keep or cancel, done or later, a budget limit, a category) goes to Money Check through the chat
   (tools/call, save_from_screens), where the connector can save it: it keeps the person's choices locked with their
   own key, and answers with the screens drawn again. Where Money Check refuses it, or the chat won't pass the call
   on, a note says what to tell Claude instead. Where the copy has no saving set up, nothing is sent and a note says
   choices are saved on the computer. This file keeps nothing itself.

   Two things go the other way, both by MCP Apps' own messages: an "Ask Claude" button puts a ready question into the
   chat (ui/message), and which screen is open is passed to Claude for its next answer (ui/update-model-context). */
(function () {
  "use strict";
  const PROTOCOL = "2026-01-26";
  const KEY = "askmikeai-money/screens";            // where in the answer's _meta the data rides
  const SAVED_ON_COMPUTER = "Choices are saved by the dashboard on a computer. Here in the chat, these screens show your money and change nothing.";
  const NOT_FROM_CHAT = "Only the dashboard on a computer saves this choice, not the chat.";   // where other taps do save
  const CANNOT = {
    failed: "Money Check didn't finish this read, so there is nothing to draw. Its answer says why.",
    none: "This answer came without screens. Its text is the whole answer.",
    old: "These screens need a newer phone or browser. The answer's text sums up the same data.",
    broken: "These screens could not be read. The answer's text sums up the same data.",
    refused: "This chat would not start these screens. Claude still has the answer's text.",
    stopped: "The check was stopped before it finished.",
    alone: "This page shows a Money Check answer inside Claude. Opened by itself, it has nothing to show.",
  };
  const $ = id => document.getElementById(id);
  const root = document.documentElement;

  // ---------- talking to the chat
  let next = 1, context = {};
  const waiting = new Map();
  const send = message => window.parent.postMessage(message, "*");
  const tell = (method, params) => send({ jsonrpc: "2.0", method, params: params || {} });
  function ask(method, params) {
    const id = next++;
    send({ jsonrpc: "2.0", id, method, params: params || {} });
    return new Promise((resolve, reject) => waiting.set(id, { resolve, reject }));
  }

  // ---------- the data, which the dashboard asks for as /api/data
  let deliver;
  const arrived = new Promise(resolve => { deliver = resolve; });
  async function unpack(packed) {
    const bytes = Uint8Array.from(atob(packed.gzip), c => c.charCodeAt(0));
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
    return JSON.parse(await new Response(stream).text());
  }
  async function received(result) {
    const packed = result && result._meta && result._meta[KEY];
    if (!result || result.isError) return deliver({ error: CANNOT.failed });
    if (!packed || packed.v !== 1 || typeof packed.gzip !== "string") return deliver({ error: CANNOT.none });
    if (typeof DecompressionStream !== "function") return deliver({ error: CANNOT.old });
    try {
      const data = await unpack(packed);
      deliver(data && typeof data === "object" && Array.isArray(data.transactions) ? data : { error: CANNOT.broken });
    } catch (e) {
      deliver({ error: CANNOT.broken });
    }
  }
  const reply = (body, status) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  let current = null;                                // the data drawn again after a save
  window.fetch = async function (url, options) {
    const method = String((options && options.method) || "GET").toUpperCase();
    const path = String(url);
    if (method === "GET" && path === "/api/data") {
      const data = current || await arrived;
      return reply(data, data.error ? 503 : 200);
    }
    if (method === "POST" && SAVES.includes(path)) {
      let body = {};
      try { body = JSON.parse((options && options.body) || "{}"); } catch (e) { /* an empty choice */ }
      return save(path, body);
    }
    note(NOT_FROM_CHAT);
    return reply({ ok: false, error: NOT_FROM_CHAT }, 200);
  };

  // ---------- a choice tapped here, saved by Money Check through the chat
  const SAVES = ["/api/status", "/api/action", "/api/budget", "/api/category"];
  const WAIT = 60000;                                // a save reads the banks again, which can take a while
  async function save(path, body) {
    const data = current || await arrived;
    const chat = (data && data.chat) || {};
    if (!chat.saving) {
      note(SAVED_ON_COMPUTER);
      return reply({ ok: false, error: SAVED_ON_COMPUTER }, 200);
    }
    const instead = tellClaude(path, body, data);
    let result = null;
    try {
      result = await Promise.race([
        ask("tools/call", { name: "save_from_screens", arguments: { path, body, asked: chat.asked || {} } }),
        new Promise((_, reject) => setTimeout(() => reject(new Error("no answer")), WAIT)),
      ]);
    } catch (e) { result = null; }
    const packed = result && !result.isError && result._meta && result._meta[KEY];
    if (packed && packed.v === 1 && typeof packed.gzip === "string") {
      try {
        const fresh = await unpack(packed);
        if (fresh && typeof fresh === "object" && Array.isArray(fresh.transactions)) {
          current = fresh;
          note("Saved. Money Check remembers it in your next chat too.");
          return reply({ ok: true }, 200);
        }
      } catch (e) { /* said below */ }
    }
    const why = result && result.isError && Array.isArray(result.content) && result.content[0] && result.content[0].text;
    const text = (why ? String(why).slice(0, 300) + " " : "") + instead;
    note(text);
    return reply({ ok: false, error: text }, 200);
  }
  // What to say to Claude for the same choice (save_my_settings), which saves it only where Money Check can.
  function tellClaude(path, body, data) {
    const plain = s => String(s || "").replace(/\s*·\s*\$[\d,.]+/, "").trim();
    let wish = "";
    if (path === "/api/status") {
      const s = (data.recurring || []).find(r => r.key === body.key);
      const name = s ? plain(s.name) : "that subscription";
      wish = { keep: `keep ${name}`, cancel: `cancel ${name}`, review: `mark ${name} undecided`, canceled: `mark ${name} cancelled`,
        ignore: `stop counting ${name} as a subscription` }[body.status] || `keep ${name}`;
    } else if (path === "/api/action") {
      const h = data.health || {};
      const a = [...(h.actions || []), ...(h.actions_hidden || [])].find(x => x.id === body.id);
      const title = (a && a.title) || body.title || "that to-do";
      wish = body.status === "done" ? `mark "${title}" done` : body.status === "later" ? `put off "${title}" until tomorrow`
        : `put "${title}" back on my list`;
    } else if (path === "/api/budget") {
      const [category, dollars] = Object.entries(body.limits || {})[0] || ["that category", null];
      wish = dollars == null || dollars === "" ? `stop tracking a budget for ${category}` : `set my ${category} budget to $${dollars} a month`;
    } else if (path === "/api/category") {
      const t = (data.transactions || []).find(x => x.merchant_key === body.merchant_key);
      wish = `count ${(t && t.merchant) || "that payee"} as ${body.category}`;
    }
    return `If Money Check can save it, tell Claude: "Remember to ${wish}."`;
  }

  // ---------- a save says where saving happens, next to what was tapped
  let tapped = null;
  document.addEventListener("pointerdown", e => { tapped = e.target; }, true);
  document.addEventListener("keydown", e => { tapped = e.target; }, true);
  function note(text) {
    const page = document.querySelector(".viz-root") || document.body;   // where the dashboard's colors are set
    let box = $("chat-note");
    if (!box) {
      box = document.createElement("p");
      box.id = "chat-note";
      box.className = "chat-note";
      box.setAttribute("role", "status");
      page.append(box);
    }
    box.textContent = text;
    const near = tapped && tapped.isConnected ? tapped.getBoundingClientRect() : null;
    box.style.top = Math.max(8, (near ? near.bottom + 8 : 8) - page.getBoundingClientRect().top) + "px";
    box.hidden = false;
    clearTimeout(note.timer);
    note.timer = setTimeout(() => { box.hidden = true; }, 7000);
  }

  // ---------- links open through the chat: a page in a chat cannot open one itself
  document.addEventListener("click", e => {
    const link = e.target.closest && e.target.closest("a[href]");
    if (!link) return;
    const url = link.href;
    if (!/^https?:/i.test(url) || new URL(url).href.split("#")[0] === location.href.split("#")[0]) return;
    e.preventDefault();
    ask("ui/open-link", { url }).catch(() => {});
  }, true);

  // ---------- how tall the page is, which the chat sizes its frame to
  let lastSize = "";
  function measure() {
    const before = root.style.height;
    root.style.height = "max-content";
    const height = Math.ceil(root.getBoundingClientRect().height);
    root.style.height = before;
    const width = Math.ceil(window.innerWidth);
    if (height > 0 && `${width}x${height}` !== lastSize) {
      lastSize = `${width}x${height}`;
      tell("ui/notifications/size-changed", { width, height });
    }
  }
  let queued = false;
  const soon = () => { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; measure(); }); } };

  // ---------- a screen taller than the chat shows: one part of the tab at a time
  // In the chat a screen is only so tall (containerDimensions.maxHeight), and on a phone a swipe up or down inside it
  // scrolls the chat, not the screen. So when a tab is taller than that, a row of buttons under the tabs picks which
  // part of it shows: the same cards as on the computer, one at a time.
  const chosen = {};
  let parts = [];
  const currentTab = () => { const b = document.querySelector('#tabs [aria-selected="true"]'); return b ? b.dataset.tab : "today"; };
  const shown = el => el && !el.hidden;
  function titleOf(els) {
    for (const el of els) {
      const h = el.querySelector && el.querySelector("h2, h3");
      const text = h && h.textContent.trim();
      if (text) return text.length > 26 ? text.slice(0, 25) + "…" : text;
    }
    return "More";
  }
  function partsOf(tab) {
    const out = [];
    const add = (els, label) => { els = els.filter(shown); if (els.length) out.push({ els, label: label || titleOf(els) }); };
    if (tab === "today") {
      const top = ["greet", "greet-sub", "bank-alert"].map($).filter(el => shown(el) && el.textContent.trim());
      const cards = [...document.querySelectorAll("#today-section > .card")].filter(shown);
      cards.forEach((card, i) => add(i === 0 ? [...top, card] : [card]));
      if (!cards.length && top.length) add(top, "Today");
      add(["todo-title", "actions", "actions-foot", "actions-hidden"].map($), "To do");
      return withLimits(out);
    }
    for (const sec of document.querySelectorAll(`main > [data-tab="${tab}"]`)) {
      if (!shown(sec)) continue;
      const cards = sec.classList.contains("card") ? []
        : [...sec.querySelectorAll(".card")].filter(c => !c.parentElement.closest(".card") && sec.contains(c));
      if (cards.length) cards.forEach(c => add([c])); else add([sec]);
    }
    return withLimits(out);
  }
  // what to check before relying on the forecast, which the dashboard puts above every tab, is a part of its own
  function withLimits(out) {
    const limits = $("financial-warnings");
    if (shown(limits) && out.length) out.push({ els: [limits], label: "Check first" });
    return out;
  }
  let laidWidth = 0;
  function layout() {
    const bar = $("chat-parts"), app = $("app");
    if (!bar || !app) return;
    laidWidth = window.innerWidth;
    root.removeAttribute("data-capped");
    root.removeAttribute("data-cut");
    document.querySelectorAll("[data-chat-hidden]").forEach(el => el.removeAttribute("data-chat-hidden"));
    bar.hidden = true;
    const dims = context.containerDimensions || {};
    const max = context.displayMode === "fullscreen" ? 0 : Number(dims.maxHeight) || 0;
    const tab = currentTab();
    parts = app.hidden ? [] : partsOf(tab);
    const tabs = $("tabs");
    inView(tabs, tabs && tabs.querySelector('[aria-selected="true"]'));
    edges(tabs);
    if (!max || parts.length < 2) return soon();
    root.style.height = "max-content";
    const natural = root.getBoundingClientRect().height;
    root.style.height = "";
    if (natural <= max) return soon();
    root.setAttribute("data-capped", "");
    const pick = Math.min(chosen[tab] || 0, parts.length - 1);
    bar.hidden = false;
    bar.replaceChildren(...parts.map((part, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = part.label;
      b.setAttribute("aria-pressed", String(i === pick));
      b.addEventListener("click", () => { chosen[tab] = i; layout(); });
      return b;
    }));
    parts.forEach((part, i) => { if (i !== pick) part.els.forEach(el => el.setAttribute("data-chat-hidden", "")); });
    const limits = $("financial-warnings"), fold = limits && limits.querySelector("details");
    if (fold && parts[pick].els.includes(limits)) fold.open = true;     // picked as a part of its own: the list, not one more tap
    inView(bar, bar.children[pick]);
    edges(bar);
    // what is left of the frame for the part, under the header and the buttons, with room for the line under it
    const top = app.getBoundingClientRect().top + window.scrollY;
    const room = Math.max(160, Math.floor(max - top - 44));
    root.style.setProperty("--chat-room", room + "px");
    if (app.scrollHeight > room + 2) root.setAttribute("data-cut", "");
    soon();
  }
  let laying = false;
  const relayout = () => { if (!laying) { laying = true; requestAnimationFrame(() => { laying = false; layout(); }); } };

  // ---------- the chat's own look: its colors, corners, hairlines, shadows and sizes (MCP Apps: hostContext.styles)
  // Claude can hand a page its design tokens, so that what the page draws looks like the chat around it. They are
  // put on the page as they come, by name; the page's CSS uses them where they are given and Claude's published
  // values where they are not (dashboard/chat.css). Not the chat's font: it would be fetched from the chat's servers,
  // and this page fetches nothing, so a font named here would fall back to whatever the phone has for it.
  const TOKEN = /^--(?:color|border|shadow|font-weight|font-text|font-heading)-[a-z0-9-]{1,60}$/;
  function look(styles) {
    if (!styles || typeof styles !== "object") return;
    const vars = styles.variables;
    if (vars && typeof vars === "object") {
      for (const [name, value] of Object.entries(vars)) {
        if (TOKEN.test(name) && typeof value === "string" && value.length <= 300 && !/url\(|[;{}<>\\]/i.test(value)) root.style.setProperty(name, value);
      }
    }
  }

  // ---------- a row that scrolls sideways shows its chosen button, not half of one
  function inView(bar, chosenButton) {
    if (!bar || !chosenButton || bar.scrollWidth <= bar.clientWidth) return;
    const left = chosenButton.offsetLeft - bar.offsetLeft, right = left + chosenButton.offsetWidth;
    if (left < bar.scrollLeft + 16) bar.scrollLeft = Math.max(0, left - 16);
    else if (right > bar.scrollLeft + bar.clientWidth - 16) bar.scrollLeft = right - bar.clientWidth + 16;
  }
  function edges(bar) {             // fades where there is more to scroll to, so a cut-off button reads as "more"
    if (!bar) return;
    bar.toggleAttribute("data-more-left", bar.scrollLeft > 2);
    bar.toggleAttribute("data-more-right", bar.scrollLeft + bar.clientWidth < bar.scrollWidth - 2);
  }

  // ---------- the chat's theme, size and display mode
  function apply(changed) {
    context = Object.assign({}, context, changed || {});
    if (changed && changed.styles) look(changed.styles);
    if (context.theme === "dark" || context.theme === "light") root.setAttribute("data-theme", context.theme);
    root.setAttribute("data-platform", ["mobile", "desktop", "web"].includes(context.platform) ? context.platform : "web");
    const can = context.deviceCapabilities || {};
    root.toggleAttribute("data-touch", can.touch === true);
    const inset = context.safeAreaInsets;
    for (const side of ["top", "right", "bottom", "left"]) root.style.setProperty("--inset-" + side, ((inset && Number(inset[side])) || 0) + "px");
    root.setAttribute("data-mode", context.displayMode === "fullscreen" ? "fullscreen" : "inline");
    const whole = $("chat-whole");
    if (whole) {
      const modes = context.availableDisplayModes || [];
      whole.hidden = !modes.includes("fullscreen");
      whole.textContent = context.displayMode === "fullscreen" ? "Back to the chat" : "Full view";
    }
    relayout();
  }
  function chrome() {
    const tabs = $("tabs");
    if (tabs && !tabs.dataset.watched) {
      tabs.dataset.watched = "1";
      tabs.addEventListener("scroll", () => edges(tabs), { passive: true });
    }
    if (tabs && !$("chat-whole")) {
      const whole = document.createElement("button");
      whole.type = "button";
      whole.id = "chat-whole";
      whole.className = "btn chat-whole";
      whole.hidden = true;
      whole.addEventListener("click", () => {
        const mode = context.displayMode === "fullscreen" ? "inline" : "fullscreen";
        ask("ui/request-display-mode", { mode }).then(r => { if (r && r.mode) apply({ displayMode: r.mode }); }).catch(() => {});
      });
      tabs.after(whole);
    }
    const app = $("app");
    if (app && !$("chat-parts")) {
      const bar = document.createElement("nav");
      bar.id = "chat-parts";
      bar.className = "chat-parts";
      bar.setAttribute("aria-label", "Parts of this tab");
      bar.hidden = true;
      bar.addEventListener("scroll", () => edges(bar), { passive: true });
      app.before(bar);
      const more = document.createElement("p");
      more.className = "chat-more muted small";
      more.textContent = "There is more on the computer's dashboard, or ask Claude about it.";
      app.after(more);
      // a tab or part that comes or goes changes what fits
      new MutationObserver(relayout).observe(app, { attributes: true, attributeFilter: ["hidden"], subtree: true });
    }
  }

  // ---------- the conversation with the chat
  window.addEventListener("message", event => {
    if (event.source !== window.parent || event.source === window) return;
    const m = event.data;
    if (!m || typeof m !== "object" || m.jsonrpc !== "2.0") return;
    if (!("method" in m)) {                              // an answer to something this page asked
      const w = waiting.get(m.id);
      if (!w) return;
      waiting.delete(m.id);
      return m.error ? w.reject(m.error) : w.resolve(m.result);
    }
    const p = m.params || {};
    switch (m.method) {
      case "ui/notifications/tool-input": {
        const sub = $("subtitle");
        if (sub && sub.textContent === "Loading…") sub.textContent = "Reading your banks through SimpleFIN…";
        break;
      }
      case "ui/notifications/tool-result": received(p); break;
      case "ui/notifications/tool-cancelled": deliver({ error: CANNOT.stopped }); break;
      case "ui/notifications/host-context-changed": apply(p); break;
      case "ui/resource-teardown":
      case "ping": break;
      default:
        if ("id" in m) send({ jsonrpc: "2.0", id: m.id, error: { code: -32601, message: "Method not found" } });
        return;
    }
    if ("id" in m) send({ jsonrpc: "2.0", id: m.id, result: {} });
  });

  function start() {
    chrome();
    new ResizeObserver(soon).observe(root);
    window.addEventListener("resize", () => { if (window.innerWidth !== laidWidth) relayout(); else soon(); });
    if (window.parent === window) return deliver({ error: CANNOT.alone });
    ask("ui/initialize", {
      protocolVersion: PROTOCOL,
      appInfo: { name: "money-check-screens", title: "Money Check", version: "1.0.0" },
      appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] },
    }).then(result => {
      apply((result && result.hostContext) || {});
      tell("ui/notifications/initialized");
    }).catch(() => deliver({ error: CANNOT.refused }));
  }
  // the page's parts are there once the document is read; app.js runs after this file and draws into them
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  arrived.then(() => setTimeout(relayout, 0));
  // app.js asks here before it would open Settings, which saves to the computer
  const onComputer = what => note(`${what} on the dashboard on a computer, not in the chat.`);

  // ---------- a question for Claude, put into the chat by a button (ui/message). The chat may ask the person first,
  // or not take messages from a page at all: then the button says what to type instead, from then on.
  let asking = true;
  const typeThis = question => note(`Type this in the chat: "${question}"`);
  function askButton(question) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn small ask";
    b.textContent = "Ask Claude";
    b.title = question;
    b.addEventListener("click", () => {
      if (!asking) return typeThis(question);
      let answered = false;
      ask("ui/message", { role: "user", content: { type: "text", text: question } })
        .then(() => { answered = true; note("Asked in the chat."); },
              () => { answered = true; asking = false; typeThis(question); });
      setTimeout(() => { if (!answered) note(`If nothing shows up in the chat, type: "${question}"`); }, 8000);
    });
    return b;
  }
  // ---------- what is on screen, for Claude's next answer (ui/update-model-context): the same words once only
  let seen = "";
  function looking(text) {
    if (!text || text === seen || window.parent === window) return;
    seen = text;
    ask("ui/update-model-context", { content: [{ type: "text", text }] }).catch(() => {});
  }
  window.MoneyCheckChat = { relayout, onComputer, askButton, looking };
})();
