/* Small chart kit: a column chart (SVG) and ranked horizontal bars (HTML). Every label is set
   with textContent, because merchant names come straight from bank files. */
(function () {
  "use strict";
  const SVG = "http://www.w3.org/2000/svg";
  const tip = () => document.getElementById("tooltip");

  function money(cents, opts) {
    const o = Object.assign({ cents: true }, opts || {});
    return new Intl.NumberFormat("en-US", {
      style: "currency", currency: "USD",
      minimumFractionDigits: o.cents ? 2 : 0, maximumFractionDigits: o.cents ? 2 : 0,
    }).format(cents / 100);
  }

  function axisMoney(cents, compact) {
    const dollars = cents / 100;
    if (!compact) return "$" + Math.round(dollars).toLocaleString("en-US");
    return "$" + (dollars >= 1e6 ? (dollars / 1e6).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "M"
      : (dollars / 1e3).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "K");
  }

  function niceStep(raw) {
    const p = Math.pow(10, Math.floor(Math.log10(raw || 1)));
    const f = raw / p;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
  }

  function showTip(evt, value, label) {
    const t = tip();
    t.replaceChildren();
    const strong = document.createElement("strong");
    strong.textContent = value;
    const span = document.createElement("span");
    span.textContent = label;
    t.append(strong, span);
    t.hidden = false;
    let x, y;
    if (evt && "clientX" in evt && evt.clientX) { x = evt.clientX; y = evt.clientY; }
    else { const r = evt.target.getBoundingClientRect(); x = r.left + r.width / 2; y = r.top; }
    const w = t.offsetWidth, h = t.offsetHeight;
    t.style.left = Math.min(window.innerWidth - w - 8, Math.max(8, x + 12)) + "px";
    t.style.top = Math.max(8, y - h - 12) + "px";
  }
  function hideTip() { tip().hidden = true; }

  function svg(tag, attrs, parent) {
    const n = document.createElementNS(SVG, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }

  /* data: [{label, longLabel, value (cents)}] */
  function columns(container, data, opts) {
    const o = opts || {};   // height: plot height in px; label: what the chart shows, for screen readers
    container.replaceChildren();
    if (!data.length) { container.textContent = "No spending in this range."; return; }
    const width = Math.max(320, container.clientWidth || 700);
    const top = 22, plotH = o.height || 210, axisBand = 34, left = 56, right = 8;
    const height = top + plotH + axisBand;
    const plotW = width - left - right;
    const max = Math.max(...data.map(d => d.value), 1);
    const step = niceStep(max / 4);
    const yMax = Math.ceil(max / step) * step;
    const compact = yMax >= 1000000; // $10,000 in cents
    const y = v => top + plotH - (v / yMax) * plotH;
    const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img",
      "aria-label": o.label || "Column chart of spending by month" }, container);

    for (let v = 0; v <= yMax + 1; v += step) {
      svg("line", { x1: left, x2: width - right, y1: y(v), y2: y(v), class: v === 0 ? "baseline" : "gridline" }, root);
      const t = svg("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end", class: "tick" }, root);
      t.textContent = axisMoney(v, compact);
    }

    const band = plotW / data.length;
    const barW = Math.min(24, band * 0.62);
    const labelEvery = data.length > 16 ? 3 : data.length > 9 ? 2 : 1;
    const maxIdx = data.reduce((best, d, i) => (d.value > data[best].value ? i : best), 0);
    data.forEach((d, i) => {
      const cx = left + band * i + band / 2;
      const x = cx - barW / 2, h = Math.max(0, top + plotH - y(d.value));
      const r = Math.min(4, h);
      const base = top + plotH, yt = base - h;
      const hit = svg("rect", { x: left + band * i, y: top, width: band, height: plotH, class: "hit", tabindex: 0,
        role: "graphics-symbol", "aria-label": `${d.longLabel}: ${money(d.value)}` }, root);
      const col = svg("path", { class: "col",
        d: h <= 0 ? "" : `M${x},${base} V${yt + r} Q${x},${yt} ${x + r},${yt} H${x + barW - r} Q${x + barW},${yt} ${x + barW},${yt + r} V${base} Z` }, root);
      const show = e => { col.classList.add("active"); showTip(e, money(d.value), d.longLabel); };
      const hide = () => { col.classList.remove("active"); hideTip(); };
      hit.addEventListener("pointermove", show);
      hit.addEventListener("focus", show);
      hit.addEventListener("pointerleave", hide);
      hit.addEventListener("blur", hide);
      if ((data.length - 1 - i) % labelEvery === 0) {
        const t = svg("text", { x: cx, y: base + 16, "text-anchor": "middle", class: "tick" }, root);
        t.textContent = d.label;
        if (d.year) {
          const ty = svg("text", { x: cx, y: base + 29, "text-anchor": "middle", class: "tick" }, root);
          ty.textContent = d.year;
        }
      }
      // label sparingly: the latest month and the highest one
      if (i === data.length - 1 || (i === maxIdx && maxIdx !== data.length - 1)) {
        const lt = svg("text", { x: cx, y: yt - 6, "text-anchor": "middle", class: "label" }, root);
        lt.textContent = axisMoney(d.value, d.value >= 1000000);
      }
    });
  }

  /* Diverging columns around zero: blue above (earned more), red below (spent more).
     data: [{label, year, longLabel, value (signed cents), detail}] */
  function diverging(container, data) {
    container.replaceChildren();
    if (!data.length) { container.textContent = "No months yet."; return; }
    const width = Math.max(320, container.clientWidth || 700);
    const top = 22, plotH = 220, axisBand = 34, left = 64, right = 8;
    const height = top + plotH + axisBand;
    const plotW = width - left - right;
    const maxAbs = Math.max(...data.map(d => Math.abs(d.value)), 1);
    const step = niceStep(maxAbs / 2);
    const lim = Math.ceil(maxAbs / step) * step;
    const compact = lim >= 1000000;
    const y = v => top + plotH / 2 - (v / lim) * (plotH / 2);
    const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img",
      "aria-label": "Earned minus spent, by month" }, container);
    for (let v = -lim; v <= lim + 1; v += step) {
      svg("line", { x1: left, x2: width - right, y1: y(v), y2: y(v), class: v === 0 ? "baseline" : "gridline" }, root);
      const t = svg("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end", class: "tick" }, root);
      t.textContent = (v < 0 ? "−" : v > 0 ? "+" : "") + axisMoney(Math.abs(v), compact);
    }
    const band = plotW / data.length;
    const barW = Math.min(24, band * 0.62);
    const worst = data.reduce((b, d, i) => (d.value < data[b].value ? i : b), 0);
    data.forEach((d, i) => {
      const cx = left + band * i + band / 2, x = cx - barW / 2;
      const y0 = y(0), y1 = y(d.value), h = Math.abs(y1 - y0), r = Math.min(4, h);
      const hit = svg("rect", { x: left + band * i, y: top, width: band, height: plotH, class: "hit", tabindex: 0,
        role: "graphics-symbol", "aria-label": `${d.longLabel}: ${d.value < 0 ? "−" : "+"}${money(Math.abs(d.value))}` }, root);
      let path = "";
      if (h > 0 && d.value > 0) path = `M${x},${y0} V${y1 + r} Q${x},${y1} ${x + r},${y1} H${x + barW - r} Q${x + barW},${y1} ${x + barW},${y1 + r} V${y0} Z`;
      if (h > 0 && d.value < 0) path = `M${x},${y0} V${y1 - r} Q${x},${y1} ${x + r},${y1} H${x + barW - r} Q${x + barW},${y1} ${x + barW},${y1 - r} V${y0} Z`;
      const col = svg("path", { class: "col " + (d.value < 0 ? "neg-col" : "pos-col"), d: path }, root);
      const show = e => { col.classList.add("active"); showTip(e, (d.value < 0 ? "−" : "+") + money(Math.abs(d.value)), `${d.longLabel} · ${d.detail}`); };
      const hide = () => { col.classList.remove("active"); hideTip(); };
      hit.addEventListener("pointermove", show); hit.addEventListener("focus", show);
      hit.addEventListener("pointerleave", hide); hit.addEventListener("blur", hide);
      const base = top + plotH;
      if ((data.length - 1 - i) % (data.length > 9 ? 2 : 1) === 0) {
        const t = svg("text", { x: cx, y: base + 16, "text-anchor": "middle", class: "tick" }, root);
        t.textContent = d.label;
        if (d.year) { const ty = svg("text", { x: cx, y: base + 29, "text-anchor": "middle", class: "tick" }, root); ty.textContent = d.year; }
      }
      if (i === data.length - 1 || i === worst) {
        const lt = svg("text", { x: cx, y: d.value < 0 ? y1 + 14 : y1 - 6, "text-anchor": "middle", class: "label" }, root);
        lt.textContent = (d.value < 0 ? "−" : "+") + axisMoney(Math.abs(d.value), Math.abs(d.value) >= 1000000);
      }
    });
  }

  /* rows: [{name, value (cents), note}] ranked largest first */
  function bars(container, rows, opts) {
    const o = opts || {};
    container.replaceChildren();
    if (!rows.length) { container.textContent = o.empty || "Nothing in this range."; return; }
    const max = Math.max(...rows.map(r => r.value), 1);
    const total = rows.reduce((s, r) => s + r.value, 0) || 1;
    rows.forEach(r => {
      const row = document.createElement("div");
      row.className = "bar-row";
      row.tabIndex = 0;
      row.setAttribute("aria-label", `${r.name}: ${money(r.value)}`);
      const name = document.createElement("span");
      name.className = "bar-name";
      name.textContent = r.name;
      name.title = r.name;
      const track = document.createElement("span");
      track.className = "bar-track";
      const bar = document.createElement("span");
      bar.className = "bar";
      bar.style.width = `calc((100% - 92px) * ${(r.value / max).toFixed(4)})`;
      const val = document.createElement("span");
      val.className = "bar-value";
      val.textContent = money(r.value, { cents: false });
      track.append(bar, val);
      row.append(name, track);
      const label = `${r.name} · ${Math.round((r.value / (o.total || total)) * 100)}% of ${o.of || "the total"}${r.note ? " · " + r.note : ""}`;
      row.addEventListener("pointermove", e => showTip(e, money(r.value), label));
      row.addEventListener("focus", e => showTip(e, money(r.value), label));
      row.addEventListener("pointerleave", hideTip);
      row.addEventListener("blur", hideTip);
      if (o.onClick) { row.style.cursor = "pointer"; row.addEventListener("click", () => o.onClick(r)); }
      container.appendChild(row);
    });
  }

  /* Projected balance by day: a line for the expected balance, a band down to the cautious one,
     a marked $0 line and paydays. days: [{date, label, expected, low, payday, detail}] in cents.
     opts.onPick(date) is called when a day is clicked. */
  function projection(container, days, opts) {
    const o = opts || {};
    container.replaceChildren();
    if (!days.length) { container.textContent = "No forecast yet."; return; }
    const width = Math.max(320, container.clientWidth || 700);
    const top = 26, plotH = 220, axisBand = 30, left = 64, right = 62;   // room on the right for the last value
    const height = top + plotH + axisBand, plotW = width - left - right;
    const lo = Math.min(0, ...days.map(d => d.low)), hi = Math.max(0, ...days.map(d => d.expected));
    const step = niceStep((hi - lo) / 6);
    const yMin = Math.floor(lo / step) * step, yMax = Math.max(step, Math.ceil(hi / step) * step);
    const compact = Math.max(yMax, -yMin) >= 1000000;
    const signed = v => (v < 0 ? "−" : "") + axisMoney(Math.abs(v), compact);
    const exact = v => (v < 0 ? "−" : "") + money(Math.abs(v), { cents: false });
    const short = v => (Math.abs(v) < 100000 ? exact(v) : signed(v));    // under $1,000 a "K" label would round to nothing
    const x = i => left + (days.length > 1 ? (i / (days.length - 1)) * plotW : plotW / 2);
    const y = v => top + plotH - ((v - yMin) / (yMax - yMin)) * plotH;
    const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img",
      "aria-label": o.label || "Projected bank balance by day" }, container);

    if (yMin < 0) svg("rect", { x: left, y: y(0), width: plotW, height: y(yMin) - y(0), class: "below-zero" }, root);
    for (let v = yMin; v <= yMax + 1; v += step) {
      svg("line", { x1: left, x2: width - right, y1: y(v), y2: y(v), class: v === 0 ? "zero" : "gridline" }, root);
      const t = svg("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end", class: "tick" }, root);
      t.textContent = signed(v);
    }
    days.forEach((d, i) => {
      if (d.payday) {
        svg("line", { x1: x(i), x2: x(i), y1: top, y2: top + plotH, class: "payday" }, root);
        const t = svg("text", { x: x(i), y: top - 8, "text-anchor": "middle", class: "tick" }, root);
        t.textContent = "Payday";
      }
      const dt = d.day;
      if (dt.getDay() === 1 && (days.length <= 45 || Math.floor(i / 7) % 2 === 0)) {
        const t = svg("text", { x: x(i), y: top + plotH + 18, "text-anchor": "middle", class: "tick" }, root);
        t.textContent = dt.toLocaleDateString("en-US", { month: "short", day: "numeric" });
      }
    });
    const pts = k => days.map((d, i) => `${x(i).toFixed(1)},${y(d[k]).toFixed(1)}`);
    svg("path", { class: "band", d: `M${pts("expected").join(" L")} L${pts("low").reverse().join(" L")} Z` }, root);
    svg("path", { class: "line", d: `M${pts("expected").join(" L")}` }, root);

    // label sparingly: where it starts, the lowest point, and where it ends
    const lowest = days.reduce((b, d, i) => (d.expected < days[b].expected ? i : b), 0);
    const marks = [...new Set([0, lowest, days.length - 1])];
    marks.forEach(i => {
      svg("circle", { cx: x(i), cy: y(days[i].expected), r: 4, class: "dot" }, root);
      const end = i === days.length - 1 && i > 0, above = i !== lowest || days[i].expected >= 0;
      const t = svg("text", end ? { x: x(i) + 9, y: y(days[i].expected) + 4, "text-anchor": "start", class: "label" }
        : { x: x(i) + (i === 0 ? 6 : 0), y: y(days[i].expected) + (above ? -9 : 17), "text-anchor": i === 0 ? "start" : "middle", class: "label" }, root);
      t.textContent = compact ? short(days[i].expected) : exact(days[i].expected);
    });

    const cross = svg("line", { x1: 0, x2: 0, y1: top, y2: top + plotH, class: "cross", visibility: "hidden" }, root);
    const dot = svg("circle", { r: 5, class: "dot focus", visibility: "hidden" }, root);
    const band = days.length > 1 ? plotW / (days.length - 1) : plotW;
    days.forEach((d, i) => {
      const hit = svg("rect", { x: x(i) - band / 2, y: top, width: band, height: plotH, class: "hit", tabindex: 0,
        role: "graphics-symbol", "aria-label": `${d.label}: expected ${exact(d.expected)}, if spending runs heavy ${exact(d.low)}` }, root);
      const show = e => {
        cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
        dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(d.expected)); dot.setAttribute("visibility", "visible");
        showTip(e, (d.expected < 0 ? "−" : "") + money(Math.abs(d.expected), { cents: false }), `${d.label} · ${d.detail}`);
      };
      const hide = () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); hideTip(); };
      hit.addEventListener("pointermove", show); hit.addEventListener("focus", show);
      hit.addEventListener("pointerleave", hide); hit.addEventListener("blur", hide);
      if (o.onPick) { hit.style.cursor = "pointer"; hit.addEventListener("click", () => o.onPick(d.date)); }
    });
  }

  /* table view: headers [string], rows [[cell...]], numeric column indexes */
  function table(container, headers, rows, numeric) {
    const t = document.createElement("table");
    t.className = "data";
    const thead = t.createTHead().insertRow();
    headers.forEach((h, i) => {
      const th = document.createElement("th");
      th.textContent = h;
      if ((numeric || []).includes(i)) th.className = "num";
      thead.appendChild(th);
    });
    const tb = t.createTBody();
    rows.forEach(r => {
      const tr = tb.insertRow();
      r.forEach((c, i) => {
        const td = tr.insertCell();
        td.textContent = c;
        if ((numeric || []).includes(i)) td.className = "num";
      });
    });
    container.replaceChildren(t);
  }

  window.Charts = { columns, diverging, bars, projection, table, money, showTip, hideTip };
})();
