// The "UK Smart meter" sidebar page of UK Smart Meter Statistics.
//
// Three tabs: History (daily and hourly charts, the default), Overview (the
// numbers that matter per meter, then the link to Bright (Glowmarkt) and a log
// of what happened) and, for administrators, Settings. What to show comes from
// the integration over websocket commands (worked out in panel.py and
// settings.py); the readings come from Home Assistant's long-term statistics.
// Charts are plain SVG drawn here: no chart library.
//
// Design rules followed (from the data-visualisation guidance): one headline
// figure per view, stat tiles before charts, thin bars with a 2px surface gap
// and 4px rounded tops, hairline grid, colour follows the meter (one validated
// colour each; import's off-peak and peak are two shades of its blue), never
// two y-axes, each meter also named by icon + label (never colour alone), status as icon + label,
// tooltips on hover and keyboard focus, and a table view for every chart.

const DOMAIN = "uk_smart_meter_statistics";
const TABS = [
  ["history", "History"],
  ["overview", "Overview"],
  ["settings", "Settings"], // administrators only
];
// One colour per meter, the same everywhere on the page. Checked with the palette
// validator on all pairs (worst CVD ΔE 12.6 light / 12.8 dark). Import's two rates
// are two shades of its blue, checked as an ordered pair (light = off-peak).
const COLORS = {
  light: {
    electricity_import: "#257de0", gas: "#f47230", electricity_export: "#00b894",
    offpeak: "#84b9f3", peak: "#1b64be",
  },
  dark: {
    electricity_import: "#338ced", gas: "#e76624", electricity_export: "#00a888",
    offpeak: "#1757ac", peak: "#6aabf1",
  },
};
// How each meter is named next to its colour, so it never rests on colour alone.
const METER = {
  electricity_import: { icon: "mdi:transmission-tower-import", glyph: "↓", note: "bought from the grid" },
  electricity_export: { icon: "mdi:transmission-tower-export", glyph: "↑", note: "sold to the grid" },
  gas: { icon: "mdi:fire", glyph: "▲", note: "gas used" },
};
const STATUS = { good: "#0aac23", warning: "#fbb315", serious: "#f18a59", critical: "#dc3c3d" };
const STATUS_ICON = { good: "✓", warning: "!", serious: "!", critical: "×", info: "i" };
const LOG_ROWS = 50; // activity rows shown before "Show all"
const QUIET_DAYS = 3; // a meter this long without data gets a banner instead of charts
const SVG = "http://www.w3.org/2000/svg";

// ------------------------------------------------------------------ helpers

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

function num(state) {
  if (!state || state.state === "unknown" || state.state === "unavailable") return null;
  const value = Number(state.state);
  return Number.isFinite(value) ? value : null;
}

function niceStep(max, ticks = 4) {
  if (max <= 0) return 1;
  const raw = max / ticks;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const unit = [1, 2, 2.5, 5, 10].find((m) => m * pow >= raw) * pow;
  return unit;
}

function axisNumber(f, v, digits) {
  return v.toLocaleString(f.lang, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

// Decimal places needed to tell the axis labels apart (0.005 steps need 3).
function stepDigits(step) {
  let d = 0;
  while (d < 6 && Math.abs(step * 10 ** d - Math.round(step * 10 ** d)) > 1e-6) d += 1;
  return d;
}

class Fmt {
  constructor(hass) {
    this.tz = hass.config.time_zone;
    this.lang = hass.language || "en-GB";
  }
  parts(date) {
    const out = {};
    for (const p of new Intl.DateTimeFormat("en-GB", {
      timeZone: this.tz, year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(date)) out[p.type] = p.value;
    return out;
  }
  dayKey(date) {
    const p = this.parts(date);
    return `${p.year}-${p.month}-${p.day}`;
  }
  clock(date) {
    const p = this.parts(date);
    return `${p.hour}:${p.minute}`;
  }
  day(date, withYear = false) {
    return new Intl.DateTimeFormat(this.lang, {
      timeZone: this.tz, day: "numeric", month: "short", ...(withYear ? { year: "numeric" } : {}),
    }).format(date);
  }
  weekday(date) {
    return new Intl.DateTimeFormat(this.lang, { timeZone: this.tz, weekday: "short" }).format(date);
  }
  when(date) {
    if (!date) return "—";
    const today = this.dayKey(new Date());
    const yesterday = this.dayKey(new Date(Date.now() - 864e5));
    const key = this.dayKey(date);
    const label = key === today ? "today" : key === yesterday ? "yesterday" : this.day(date, true);
    return `${this.clock(date)} ${label}`;
  }
  ago(date) {
    if (!date) return "";
    const mins = Math.round((Date.now() - date.getTime()) / 60000);
    if (mins < 1) return "just now";
    if (mins < 60) return `${mins} min ago`;
    const hours = Math.round(mins / 60);
    if (hours < 48) return `${hours} h ago`;
    return `${Math.round(hours / 24)} days ago`;
  }
  kwh(v, digits = 1) {
    return v === null ? "—" : `${v.toLocaleString(this.lang, { maximumFractionDigits: digits, minimumFractionDigits: digits })} kWh`;
  }
  gbp(v) {
    return v === null ? "—" : `£${v.toLocaleString(this.lang, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
  pence(gbp, unit) {
    return gbp === null ? "—" : `${(gbp * 100).toLocaleString(this.lang, { maximumFractionDigits: 2 })}p${unit}`;
  }
  p(value) { // already in pence
    return `${value.toLocaleString(this.lang, { maximumFractionDigits: 3 })}p`;
  }
}

// Off-peak: which tariff period applies on a day, and whether a clock time is inside its window.
// A single-rate period has no window (from and to are null).
function isOffpeak(periods, dayKey, clock) {
  let period = null;
  for (const p of periods) if (p.start <= dayKey) period = p;
  if (!period || !period.from || !period.to) return false;
  const { from, to } = period;
  return from <= to ? clock >= from && clock < to : clock >= from || clock < to;
}

// ------------------------------------------------------------------- charts

// A bar chart: one bar per item, stacked when there are two series.
// items: [{ key, label, tick, values: [..], tip }], series: [{ name, color }]
function barChart(fmt, { title, subtitle, series, items, unit, format }) {
  const legend = series.length > 1
    ? el("div", { class: "legend" }, series.map((s) =>
      el("span", { class: "key" }, el("i", { style: `background:${s.color}` }), s.name)))
    : null;
  const plot = el("div", { class: "plot" });
  const tip = el("div", { class: "tip", role: "status" });
  const table = el("table", { class: "data", hidden: true },
    el("thead", {}, el("tr", {}, el("th", {}, ""), series.map((s) => el("th", {}, s.name)),
      series.length > 1 ? el("th", {}, "Total") : null)),
    el("tbody", {}, items.map((it) => el("tr", {}, el("td", {}, it.label),
      it.values.map((v) => el("td", {}, v === null ? "—" : format(v))),
      series.length > 1 ? el("td", {}, format(it.values.reduce((a, b) => a + (b || 0), 0))) : null))));
  const toggle = el("button", { class: "link", type: "button" }, "Table");
  toggle.addEventListener("click", () => {
    const showTable = table.hidden;
    table.hidden = !showTable;
    plot.hidden = showTable;
    toggle.textContent = showTable ? "Chart" : "Table";
  });
  const card = el("figure", { class: "chart" },
    el("div", { class: "chart-head" },
      el("div", {}, el("h3", {}, title), subtitle ? el("p", { class: "sub" }, subtitle) : null),
      toggle),
    legend, plot, table, tip);

  if (!items.length) {
    plot.append(el("p", { class: "empty" }, "No readings in this period."));
    toggle.hidden = true;
    return card;
  }

  const draw = () => {
    const width = Math.max(plot.clientWidth, 260);
    const height = 180;
    const pad = { l: 44, r: 8, t: 8, b: 24 };
    const w = width - pad.l - pad.r;
    const h = height - pad.t - pad.b;
    const totals = items.map((it) => it.values.reduce((a, b) => a + (b || 0), 0));
    const step = niceStep(Math.max(...totals, 0));
    const top = Math.max(step, Math.ceil(Math.max(...totals, 0) / step) * step);
    const band = w / items.length;
    const barW = Math.max(2, Math.min(24, band - 2));
    const digits = stepDigits(step);
    const y = (v) => pad.t + h - (v / top) * h;
    const root = svg("svg", { width, height, role: "img", "aria-label": title });
    for (let v = 0; v <= top + 1e-9; v += step) {
      const yy = Math.round(y(v)) + 0.5;
      root.append(svg("line", { x1: pad.l, x2: width - pad.r, y1: yy, y2: yy, class: v === 0 ? "base" : "grid" }));
      const t = svg("text", { x: pad.l - 6, y: yy + 4, class: "tick", "text-anchor": "end" });
      t.textContent = format(v, digits);
      root.append(t);
    }
    const every = Math.ceil(items.length / Math.max(1, Math.floor(w / 56)));
    const sparseTicks = items.some((it) => it.tick === ""); // the caller already chose which to label
    let lastTickX = -Infinity;
    items.forEach((it, i) => {
      const x = pad.l + i * band + (band - barW) / 2;
      let base = 0;
      it.values.forEach((v, s) => {
        if (!v || v <= 0) return;
        const y0 = y(base);
        const y1 = y(base + v);
        // 2px surface gap between stacked segments; the topmost one gets the rounded top.
        const isTop = it.values.slice(s + 1).every((n) => !n || n <= 0);
        const gap = base > 0 ? 2 : 0;
        const segH = Math.max(0, y0 - y1 - gap);
        if (segH <= 0) return;
        const r = isTop ? Math.min(4, barW / 2, segH) : 0;
        const yt = y1;
        const d = `M${x},${yt + segH} V${yt + r} Q${x},${yt} ${x + r},${yt} H${x + barW - r} Q${x + barW},${yt} ${x + barW},${yt + r} V${yt + segH} Z`;
        root.append(svg("path", { d, fill: series[s].color, class: "bar" }));
        base += v;
      });
      if (it.tick && (sparseTicks ? x - lastTickX >= 44 : i % every === 0)) {
        lastTickX = x;
        const t = svg("text", { x: x + barW / 2, y: height - 6, class: "tick", "text-anchor": "middle" });
        t.textContent = it.tick;
        root.append(t);
      }
      // The whole band is the hover and focus target, not just the painted bar.
      const hit = svg("rect", {
        x: pad.l + i * band, y: pad.t, width: band, height: h, class: "hit", tabindex: 0,
        "aria-label": `${it.label}: ${it.tip}`,
      });
      const show = () => {
        tip.replaceChildren(el("strong", {}, it.tip), el("span", {}, it.label));
        tip.style.left = `${Math.min(pad.l + i * band + band / 2, width - 90)}px`;
        tip.classList.add("on");
      };
      hit.addEventListener("pointerenter", show);
      hit.addEventListener("focus", show);
      hit.addEventListener("pointerleave", () => tip.classList.remove("on"));
      hit.addEventListener("blur", () => tip.classList.remove("on"));
      root.append(hit);
    });
    plot.replaceChildren(root);
  };
  new ResizeObserver(() => { if (!plot.hidden) draw(); }).observe(plot);
  return card;
}

// A small line of the last days, de-emphasised, with the newest point accented.
function sparkline(values, accent) {
  const width = 120;
  const height = 32;
  const pts = values.filter((v) => v !== null);
  if (pts.length < 2) return null;
  const max = Math.max(...pts) || 1;
  const x = (i) => 2 + (i / (values.length - 1)) * (width - 4);
  const y = (v) => height - 4 - (v / max) * (height - 8);
  const d = values.map((v, i) => (v === null ? null : `${x(i)},${y(v)}`)).filter(Boolean).join(" L");
  const root = svg("svg", { width, height, class: "spark", "aria-hidden": "true" });
  root.append(svg("path", { d: `M${d}`, class: "spark-line" }));
  const last = values.length - 1;
  if (values[last] !== null) root.append(svg("circle", { cx: x(last), cy: y(values[last]), r: 4, fill: accent, class: "spark-dot" }));
  return root;
}

// A meter's name with its colour and icon: the identity used on every card and chart.
function meterTitle(meter, color, tag = "h3", extra = null) {
  const info = METER[meter.key] || { icon: "mdi:meter-electric", glyph: "•", note: "" };
  const badge = el("span", { class: "badge", style: `background:${color}` },
    customElements.get("ha-icon") ? el("ha-icon", { icon: info.icon }) : info.glyph);
  return el(tag, { class: "meter-title" }, badge, el("span", {}, meter.title,
    info.note ? el("span", { class: "note" }, ` · ${info.note}`) : null, extra));
}

function statusChip(level, text) {
  return el("span", { class: `chip ${level}` }, el("i", { "aria-hidden": "true" }, STATUS_ICON[level] || "i"), text);
}

// ---------------------------------------------------------- settings helpers

function errorText(err) {
  return err && err.message ? err.message : String(err);
}

// A date such as "2026-04-01" as a moment that is on that day in the UK.
function noon(day) {
  return new Date(`${day}T12:00:00Z`);
}

function priceLine(f, p) {
  const two = p.offpeak_rate !== undefined;
  const price = (value, unit, label) => el("span", { class: "price" },
    el("span", { class: "value" }, f.p(value), el("small", {}, unit)), el("span", { class: "sub" }, label));
  return el("div", { class: "prices" },
    two ? price(p.offpeak_rate, "/kWh", `Off-peak ${p.offpeak_start} to ${p.offpeak_end}`) : null,
    price(p.unit_rate, "/kWh", two ? "Peak" : "All day"),
    price(p.standing_charge, "/day", "Standing charge"));
}

// The 24 hours of a day as a bar, off-peak in the lighter blue the charts use.
function dayStrip(p, colors) {
  const at = (clock) => { const [h, m] = clock.split(":").map(Number); return ((h * 60 + m) / 1440) * 100; };
  const from = at(p.offpeak_start);
  const to = at(p.offpeak_end);
  const parts = from < to ? [[from, to]] : [[0, to], [from, 100]];
  return el("div", { class: "strip", role: "img", "aria-label": `Off-peak from ${p.offpeak_start} to ${p.offpeak_end}` },
    el("div", { class: "bar24", style: `background:${colors.peak}` },
      parts.map(([a, b]) => el("i", { style: `left:${a}%;width:${b - a}%;background:${colors.offpeak}` }))),
    el("div", { class: "hours", "aria-hidden": "true" }, ["00", "06", "12", "18", "24"].map((h) => el("span", {}, h))));
}

// ------------------------------------------------------------------- panel

class UkSmartMeterPanel extends HTMLElement {
  constructor() {
    super();
    const saved = localStorage.getItem(`${DOMAIN}.tab`);
    this._tab = TABS.some(([id]) => id === saved) ? saved : "history";
    this._range = Number(localStorage.getItem(`${DOMAIN}.range`)) || 30;
    this._layout = null;
    this._narrow = false;
    this._renderedAt = 0;
    this.attachShadow({ mode: "open" }).innerHTML = `<style>${STYLE}</style>
      <div class="toolbar"><ha-menu-button></ha-menu-button><span>UK Smart meter</span></div>
      <nav class="tabs" role="tablist"></nav>
      <main class="content"><p class="message">Loading…</p></main>`;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) { menu.hass = hass; menu.narrow = this._narrow; }
    this.toggleAttribute("dark", Boolean(hass.themes && hass.themes.darkMode));
    if (first) this._start();
    // Entity states change often; redraw the overview at most once a minute.
    else if (this._tab === "overview" && Date.now() - this._renderedAt > 60000) this._render();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) menu.narrow = narrow;
  }

  set panel(_panel) {}

  disconnectedCallback() { clearInterval(this._timer); }

  get _colors() { return this.hasAttribute("dark") ? COLORS.dark : COLORS.light; }

  async _start() {
    this._fmt = new Fmt(this._hass);
    const nav = this.shadowRoot.querySelector(".tabs");
    const admin = Boolean(this._hass.user && this._hass.user.is_admin);
    if (this._tab === "settings" && !admin) this._tab = "history";
    for (const [id, label] of TABS.filter(([tab]) => admin || tab !== "settings")) {
      nav.append(el("button", {
        role: "tab", type: "button", "data-tab": id,
        onclick: () => { this._tab = id; localStorage.setItem(`${DOMAIN}.tab`, id); this._render(); },
      }, label));
    }
    try {
      this._layout = await this._hass.callWS({ type: `${DOMAIN}/panel` });
    } catch (err) {
      this._message(`The UK Smart meter page could not be loaded: ${err && err.message ? err.message : err}`);
      return;
    }
    this._render();
    clearInterval(this._timer);
    this._timer = setInterval(() => { if (this._tab === "overview") this._render(); }, 60000);
  }

  _message(text) {
    this.shadowRoot.querySelector(".content").replaceChildren(el("p", { class: "message" }, text));
  }

  async _render() {
    this._renderedAt = Date.now();
    for (const b of this.shadowRoot.querySelectorAll(".tabs button")) {
      b.setAttribute("aria-selected", String(b.dataset.tab === this._tab));
    }
    const content = this.shadowRoot.querySelector(".content");
    if (!this._layout.properties.length && this._tab !== "settings") {
      this._message("No smart meter data to show yet. Check Settings → Devices & services → UK Smart Meter Statistics, and Settings → Repairs.");
      return;
    }
    content.classList.add("busy"); // keep the old view, faded, while the new one loads
    const tab = this._tab;
    try {
      const view = tab === "history" ? await this._history()
        : tab === "settings" ? await this._settings() : await this._overview();
      if (tab !== this._tab) return; // another tab was chosen while this one loaded
      content.replaceChildren(view);
    } catch (err) {
      content.replaceChildren(el("p", { class: "message" }, `Something went wrong drawing this tab: ${err && err.message ? err.message : err}`));
    } finally {
      content.classList.remove("busy");
    }
  }

  _state(meter, kind) {
    const id = meter.entities[kind];
    return id ? this._hass.states[id] : undefined;
  }

  _latest(meter) {
    const s = this._state(meter, "latest_data");
    return s && s.state && !["unknown", "unavailable"].includes(s.state) ? new Date(s.state) : null;
  }

  _isQuiet(meter) {
    const latest = this._latest(meter);
    return latest !== null && Date.now() - latest.getTime() > QUIET_DAYS * 864e5;
  }

  async _stats(ids, days, period) {
    if (!ids.length) return {};
    const end = new Date();
    const start = new Date(end.getTime() - days * 864e5);
    return this._hass.callWS({
      type: "recorder/statistics_during_period",
      start_time: start.toISOString(), end_time: end.toISOString(),
      statistic_ids: ids, period, types: ["change"],
    });
  }

  _quietBanner(meter) {
    const f = this._fmt;
    return el("div", { class: "banner" },
      el("p", {}, `No ${meter.title.toLowerCase()} readings since ${f.when(this._latest(meter))}. `,
        "Glowmarkt hasn't received any from this meter; check the Bright app. ",
        el("button", { class: "link", type: "button", onclick: () => this._toStatus() }, "See the link to Bright")));
  }

  // ------------------------------------------------------------- overview

  async _overview() {
    const f = this._fmt;
    const meters = this._layout.properties.flatMap((p) => p.meters);
    const daily = await this._stats(
      meters.flatMap((m) => [m.usage_statistic, m.cost_statistic]).filter(Boolean), 22, "day");
    const wrap = el("div", { class: "stack" });
    const single = this._layout.properties.length === 1;
    for (const prop of this._layout.properties) {
      const section = el("section", {}, el("h2", {}, prop.title));
      // One headline figure: yesterday's cost across the property's meters (export earns, so
      // it's left out). While yesterday hasn't arrived, the newest full day stands in, labelled.
      const costMeters = prop.meters.filter((m) => m.entities.cost_yesterday && !this._isQuiet(m));
      if (single && costMeters.length) {
        const costs = costMeters.map((m) => num(this._state(m, "cost_yesterday")));
        let hero;
        if (costs.every((c) => c !== null)) {
          const complete = costMeters.every((m) => this._state(m, "cost_yesterday")?.attributes?.complete);
          hero = ["Yesterday's energy cost", f.gbp(costs.reduce((a, b) => a + b, 0)),
            statusChip(complete ? "good" : "info", complete ? "Complete" : "Still arriving")];
        } else {
          const days = costMeters.map((m) => this._fullDay(m)).filter(Boolean).sort();
          const day = days[0]; // the newest day that is full for every meter
          const total = day ? costMeters.map((m) => this._onDay(daily[m.cost_statistic], day)) : [];
          hero = day && total.every((v) => v !== null)
            ? [`Energy cost on ${f.day(new Date(`${day}T12:00:00`))}`, f.gbp(total.reduce((a, b) => a + b, 0)),
              statusChip("info", "Newest full day: readings are running late")]
            : ["Yesterday's energy cost", "—", el("span", { class: "sub" }, "Waiting for readings from Glowmarkt.")];
        }
        section.append(el("div", { class: "hero" },
          el("span", { class: "label" }, hero[0]), el("span", { class: "figure" }, hero[1]), hero[2]));
      }
      const grid = el("div", { class: "meters" });
      for (const meter of prop.meters) grid.append(this._meterCard(meter, daily));
      section.append(grid);
      wrap.append(section);
    }
    wrap.append(await this._status());
    return wrap;
  }

  // From a meter's note to the Bright link section further down the Overview.
  async _toStatus() {
    if (this._tab !== "overview") {
      this._tab = "overview";
      localStorage.setItem(`${DOMAIN}.tab`, "overview");
      await this._render();
    }
    this.shadowRoot.querySelector("#bright")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // The newest local day this meter has every hour of: the day of its newest reading if
  // that ends at midnight, otherwise the day before.
  _fullDay(meter) {
    const latest = this._latest(meter);
    if (!latest) return null;
    const f = this._fmt;
    return f.clock(latest) === "00:00" ? f.dayKey(new Date(latest.getTime() - 1))
      : f.dayKey(new Date(latest.getTime() - 864e5));
  }

  _onDay(rows, key) {
    const row = (rows || []).find((r) => this._fmt.dayKey(new Date(r.start)) === key);
    return row && row.change !== null && row.change !== undefined ? row.change : null;
  }

  _meterCard(meter, daily) {
    const f = this._fmt;
    const days = daily[meter.usage_statistic] || [];
    const latest = this._latest(meter);
    const stale = this._state(meter, "stale_data");
    const chip = latest === null ? statusChip("info", "Waiting for data")
      : stale && stale.state === "on" ? statusChip("warning", `No new data since ${f.when(latest)}`)
        : statusChip("good", `Data up to ${f.when(latest)}`);
    const color = this._colors[meter.key] || this._colors.electricity_import;
    const head = el("div", { class: "card-head" }, meterTitle(meter, color), chip);
    const card = (...body) => el("article", { class: "card meter", style: `--meter:${color}` }, head, ...body);
    if (this._isQuiet(meter)) return card(this._quietBanner(meter));

    const isExport = meter.key === "electricity_export";
    // Yesterday from the sensor; while it hasn't arrived, the newest full day from the statistics.
    let dayKey = f.dayKey(new Date(Date.now() - 864e5));
    let used = num(this._state(meter, "usage_yesterday"));
    let cost = num(this._state(meter, "cost_yesterday"));
    let note = used === null ? null : (this._state(meter, "usage_yesterday")?.attributes?.complete ? "Complete" : "Still arriving");
    let dayLabel = "yesterday";
    if (used === null && this._fullDay(meter)) {
      dayKey = this._fullDay(meter);
      used = this._onDay(days, dayKey);
      cost = meter.cost_statistic ? this._onDay(daily[meter.cost_statistic], dayKey) : null;
      dayLabel = `on ${f.day(new Date(`${dayKey}T12:00:00`))}`;
      note = used === null ? null : "Newest full day";
    }
    // Compare that day with the 7 days before it, matched by date.
    const values = days.map((d) => d.change ?? null);
    const ref = new Date(`${dayKey}T12:00:00`);
    const fromKey = f.dayKey(new Date(ref.getTime() - 7 * 864e5));
    const prior = days
      .filter((d) => { const k = f.dayKey(new Date(d.start)); return k >= fromKey && k < dayKey; })
      .map((d) => d.change)
      .filter((v) => v !== null && v !== undefined);
    const avg = prior.length ? prior.reduce((a, b) => a + b, 0) / prior.length : null;
    let delta = null;
    if (used !== null && avg) {
      const pct = Math.round(((used - avg) / avg) * 100);
      const better = isExport ? pct > 0 : pct < 0;
      delta = el("span", { class: `delta ${pct === 0 ? "" : better ? "up-good" : "up-bad"}` },
        `${pct > 0 ? "▲" : pct < 0 ? "▼" : "•"} ${Math.abs(pct)}% vs the 7 days before`);
    }
    const tiles = el("div", { class: "kpis" },
      el("div", { class: "kpi" }, el("span", { class: "label" }, `${isExport ? "Exported" : "Used"} ${dayLabel}`),
        el("span", { class: "value" }, f.kwh(used)), delta, note ? el("span", { class: "sub" }, note) : null),
      meter.entities.cost_yesterday ? el("div", { class: "kpi" }, el("span", { class: "label" }, `Cost ${dayLabel}`),
        el("span", { class: "value" }, f.gbp(cost))) : null,
      el("div", { class: "kpi" }, el("span", { class: "label" }, "Today so far"),
        el("span", { class: "value" }, f.kwh(num(this._state(meter, "usage_today")))),
        el("span", { class: "sub" }, "Readings arrive hours late")),
      meter.entities.unit_rate ? el("div", { class: "kpi" }, el("span", { class: "label" }, "Rate now"),
        el("span", { class: "value" }, f.pence(num(this._state(meter, "unit_rate")), "/kWh")),
        el("span", { class: "sub" }, `Standing ${f.pence(num(this._state(meter, "standing_charge")), "/day")}`)) : null);
    const reading = num(this._state(meter, "meter_reading"));
    const spark = sparkline(values.slice(-14), color);
    const foot = el("div", { class: "card-foot" },
      spark ? el("span", { class: "spark-wrap" }, spark, el("span", { class: "sub" }, "Last 14 days")) : null,
      reading !== null ? el("span", { class: "sub" }, `Meter reading about ${reading.toLocaleString(f.lang, { maximumFractionDigits: 0 })} kWh`) : null);
    return card(tiles, foot);
  }

  // -------------------------------------------------------------- history

  async _history() {
    const f = this._fmt;
    const c = this._colors;
    const meters = this._layout.properties.flatMap((p) => p.meters.map((m) => ({ ...m, property: p.title })));
    const live = meters.filter((m) => !this._isQuiet(m));
    const [hourly, dailyCost] = await Promise.all([
      this._stats(live.map((m) => m.usage_statistic), this._range + 7, "hour"),
      this._stats(live.map((m) => m.cost_statistic).filter(Boolean), this._range, "day"),
    ]);
    const rangeRow = el("div", { class: "filters", role: "group", "aria-label": "Period" },
      [7, 30, 90].map((d) => el("button", {
        type: "button", "aria-pressed": String(d === this._range),
        onclick: () => { this._range = d; localStorage.setItem(`${DOMAIN}.range`, d); this._render(); },
      }, `${d} days`)));
    const wrap = el("div", { class: "stack" }, rangeRow);
    const cutoff = f.dayKey(new Date(Date.now() - (this._range - 1) * 864e5));
    for (const meter of meters) {
      const color = c[meter.key] || c.electricity_import;
      const section = el("section", { class: "meter-section", style: `--meter:${color}` },
        meterTitle(meter, color, "h2", this._layout.properties.length > 1 ? ` · ${meter.property}` : null));
      if (this._isQuiet(meter)) { section.append(this._quietBanner(meter)); wrap.append(section); continue; }
      const rows = (hourly[meter.usage_statistic] || []).filter((r) => r.change !== null && r.change !== undefined);
      const split = meter.offpeak.some((p) => p.from);
      const band = (date) => (isOffpeak(meter.offpeak, f.dayKey(date), f.clock(date)) ? 0 : 1);
      // Daily use, from the hourly readings so each day splits into off-peak and peak.
      const byDay = new Map();
      for (const r of rows) {
        const date = new Date(r.start);
        const key = f.dayKey(date);
        if (key < cutoff) continue;
        const v = byDay.get(key) || { date, values: split ? [0, 0] : [0] };
        v.values[split ? band(date) : 0] += r.change;
        byDay.set(key, v);
      }
      const series = split
        ? [{ name: "Off-peak", color: c.offpeak }, { name: "Peak", color: c.peak }]
        : [{ name: meter.title, color }];
      const kwh = (v, digits) => (digits !== undefined ? axisNumber(f, v, digits) : f.kwh(v, 2));
      const dayItems = [...byDay.values()].map((d) => ({
        label: `${f.weekday(d.date)} ${f.day(d.date)}`, tick: f.day(d.date),
        values: d.values, tip: split ? `${f.kwh(d.values[0])} off-peak · ${f.kwh(d.values[1])} peak` : f.kwh(d.values[0]),
      }));
      const grid = el("div", { class: "charts" });
      grid.append(barChart(f, {
        title: meter.key === "electricity_export" ? "Exported per day" : "Used per day",
        subtitle: `Last ${this._range} days${split ? ", by rate" : ""}, kWh`, series, items: dayItems, format: kwh,
      }));
      if (meter.cost_statistic) {
        const costItems = (dailyCost[meter.cost_statistic] || []).filter((r) => r.change !== null && r.change !== undefined)
          .map((r) => { const date = new Date(r.start); return { label: `${f.weekday(date)} ${f.day(date)}`, tick: f.day(date), values: [r.change], tip: f.gbp(r.change) }; });
        grid.append(barChart(f, {
          title: "Cost per day", subtitle: `Last ${this._range} days, including the standing charge, £`,
          series: [{ name: "Cost", color }], items: costItems,
          format: (v, digits) => (digits !== undefined ? `£${axisNumber(f, v, digits)}` : f.gbp(v)),
        }));
      }
      // Hourly: the newest 48 hours that have arrived, not the 48 hours up to now.
      const last48 = rows.slice(-48);
      if (last48.length) {
        const newest = new Date(last48[last48.length - 1].start + 3600e3);
        const hourItems = last48.map((r) => {
          const date = new Date(r.start);
          const values = split ? [0, 0] : [0];
          values[split ? band(date) : 0] = r.change;
          return {
            label: `${f.weekday(date)} ${f.day(date)} ${f.clock(date)}`,
            tick: f.clock(date) === "00:00" ? f.day(date) : (f.clock(date).endsWith(":00") && Number(f.clock(date).slice(0, 2)) % 6 === 0 ? f.clock(date) : ""),
            values, tip: f.kwh(r.change, 2),
          };
        });
        grid.append(barChart(f, {
          title: "Per hour, newest readings",
          subtitle: `The 48 hours up to ${f.when(newest)}${split ? ", by rate" : ""}, kWh`, series, items: hourItems,
          format: (v, digits) => (digits !== undefined ? axisNumber(f, v, digits) : f.kwh(v, 2)),
        }));
      }
      section.append(grid);
      wrap.append(section);
    }
    return wrap;
  }

  // --------------------------------------------------------------- status

  async _status() {
    const f = this._fmt;
    const { accounts } = await this._hass.callWS({ type: `${DOMAIN}/status` });
    const wrap = el("div", { class: "stack", id: "bright" });
    for (const acc of accounts) {
      const success = acc.last_success ? new Date(acc.last_success) : null;
      const error = acc.last_error ? { ...acc.last_error, when: new Date(acc.last_error.when) } : null;
      const failing = error && (!success || error.when > success);
      const refused = acc.meters.some((m) => m.refused);
      const level = failing ? "serious" : refused ? "warning" : success ? "good" : "info";
      const headline = failing ? `Last check failed ${f.ago(error.when)}`
        : refused ? "Connected, but Glowmarkt refuses some data"
          : success ? `Connected · last check ${f.ago(success)}` : "Waiting for the first check";
      const facts = [
        ["Last successful check", success ? `${f.when(success)} (${f.ago(success)})` : "Not yet"],
        ["Next check", f.when(new Date(acc.next_poll))],
        failing ? ["Last problem", `${error.message} (${f.when(error.when)})`] : null,
        ["Sign-in renews by itself", acc.token_expires ? `current token valid until ${f.when(new Date(acc.token_expires))}` : "—"],
        ...acc.consents.map((c) => [
          `Permission to read ${c.kind === "mprn" ? "gas" : c.kind === "mpan" ? "electricity" : "meter"} (${c.kind.toUpperCase()})`,
          c.valid_until ? `${c.verified ? "valid" : "not verified"} until ${f.day(new Date(c.valid_until), true)}` : (c.verified ? "valid" : "not verified"),
        ]),
      ].filter(Boolean);
      const meterRows = acc.meters.map((m) => {
        const latest = m.latest ? new Date(m.latest) : null;
        const state = m.refused ? statusChip("critical", "Refused")
          : m.stale ? statusChip("warning", "No new data")
            : latest ? statusChip("good", "Arriving") : statusChip("info", "No data yet");
        return el("tr", {}, el("td", {}, m.title), accounts.length > 1 || acc.properties.length > 1 ? el("td", {}, m.property) : null,
          el("td", {}, latest ? `${f.when(latest)}` : "—", latest ? el("span", { class: "sub" }, ` · ${f.ago(latest)}`) : null),
          el("td", { class: "num" }, String(m.missing_half_hours)), el("td", {}, state));
      });
      // The log opens and closes (remembered), shows the newest 50, and can show all of it.
      // Both choices survive the page's once-a-minute refresh.
      const total = acc.activity.length;
      const more = el("button", { class: "link", type: "button" });
      const log = el("ol", { class: "log" });
      const drawLog = () => {
        const limit = this._logAll ? total : LOG_ROWS;
        log.replaceChildren(...acc.activity.slice(0, limit).map((e) => {
          const when = new Date(e.when);
          const mark = e.level === "error" ? statusChip("critical", "Error")
            : e.level === "warning" ? statusChip("warning", "Warning")
              : el("span", { class: "dot", "aria-label": "Info" });
          return el("li", {},
            el("span", { class: "when" }, f.when(when)),
            mark,
            el("span", { class: "msg" }, e.message,
              e.count > 1 ? el("span", { class: "sub" }, ` · ${e.count} times, last ${f.when(new Date(e.last))}`) : null));
        }));
        more.hidden = total <= LOG_ROWS;
        more.textContent = this._logAll ? "Show fewer" : `Show all ${total}`;
      };
      more.addEventListener("click", () => { this._logAll = !this._logAll; drawLog(); });
      drawLog();
      const warnings = acc.activity.filter((e) => e.level !== "info").length;
      const activity = el("details", {
        class: "card activity", open: localStorage.getItem(`${DOMAIN}.log`) !== "closed",
        ontoggle: (ev) => localStorage.setItem(`${DOMAIN}.log`, ev.target.open ? "open" : "closed"),
      },
      el("summary", {}, el("h3", {}, "Activity"),
        el("span", { class: "sub" }, `${total} entr${total === 1 ? "y" : "ies"}${warnings ? `, ${warnings} warning${warnings === 1 ? "" : "s"} or error${warnings === 1 ? "" : "s"}` : ""}`)),
      total ? log : el("p", { class: "sub" }, "Nothing logged yet."),
      el("div", { class: "log-foot" }, more));
      wrap.append(el("section", {},
        el("h2", {}, accounts.length > 1 ? `Link to Bright · ${acc.properties.join(" · ")}` : "Link to Bright"),
        el("article", { class: "card" },
          el("div", { class: "card-head" }, el("h3", {}, "Connection to Glowmarkt"), statusChip(level, headline)),
          el("dl", { class: "facts" }, facts.map(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]))),
        el("article", { class: "card" },
          el("h3", {}, "Meters"),
          el("p", { class: "sub" }, "Smart meter data reaches Glowmarkt hours late, often in batches. Missing half hours counts gaps in the last 24 hours of data."),
          el("table", { class: "data" },
            el("thead", {}, el("tr", {}, el("th", {}, "Meter"), accounts.length > 1 || acc.properties.length > 1 ? el("th", {}, "Property") : null,
              el("th", {}, "Newest reading"), el("th", { class: "num" }, "Missing half hours"), el("th", {}, "State"))),
            el("tbody", {}, meterRows))),
        activity));
    }
    return wrap;
  }

  // ------------------------------------------------------------- settings
  //
  // Everything under Configure, on the page. Each choice is saved on its own, so
  // there is no Save button to forget; a tariff period is a small form. Saving
  // restarts the account, so the tab waits for that and then reads everything
  // again. A form that is still open is left as it is meanwhile.

  async _settings() {
    // Coming back to the tab with a form half filled in: carry on with it.
    if (this._settingsView && this._settingsView.querySelector("[data-open]")) return this._settingsView;
    this._prices = new Map();
    this._note = el("p", { class: "saving", role: "status" });
    this._cards = el("div", { class: "stack" });
    this._settingsView = el("div", { class: "settings" }, this._note, this._cards);
    await this._loadSettings();
    return this._settingsView;
  }

  async _loadSettings() {
    this._set = await this._hass.callWS({ type: `${DOMAIN}/settings` });
    const old = new Map([...this._cards.querySelectorAll("[data-card]")].map((n) => [n.dataset.card, n]));
    const many = this._set.accounts.length > 1;
    const card = (acc, name, ...body) => {
      const id = `${acc.entry_id} ${name}`;
      const open = old.get(id);
      if (open && open.querySelector("[data-open]")) return open;
      return el("article", { class: "card", "data-card": id }, ...body);
    };
    this._cards.replaceChildren(...this._set.accounts.map((acc) => el("div", { class: "stack" },
      many ? el("p", { class: "account" }, `Bright account ${acc.username}`) : null,
      acc.loaded ? null : el("div", { class: "banner" }, el("p", {},
        "Not connected to Glowmarkt right now, so only the login can be changed. Home Assistant keeps trying by itself.",
        acc.problem ? ` (${acc.problem})` : "")),
      acc.meters.length ? el("section", {},
        el("h2", {}, "Your tariff"),
        el("p", { class: "lead" }, "Prices as on your bill, including VAT. They add your standing charge and check Glowmarkt's cost every day."),
        el("div", { class: "tariffs" }, acc.meters.map((m) => {
          const node = card(acc, `tariff ${m.key}`, this._tariffCard(acc, m));
          node.classList.add("meter");
          node.style.setProperty("--meter", this._colors[m.key]);
          return node;
        }))) : null,
      acc.loaded ? el("section", {},
        el("h2", {}, "Readings"),
        card(acc, "recheck", this._recheckCard(acc)),
        acc.readings.map((r) => card(acc, `reading ${r.entity_id}`, this._readingCard(acc, r)))) : null,
      acc.loaded ? el("section", {},
        el("h2", {}, "Home Assistant"),
        card(acc, "energy", this._energyCard(acc)),
        card(acc, "page", this._pageCard(acc)),
        acc.properties.length > 1 || acc.properties.some((p) => p.ignored)
          ? card(acc, "properties", this._propertiesCard(acc)) : null) : null,
      el("section", {},
        el("h2", {}, "Bright login"),
        card(acc, "login", this._loginCard(acc))))));
  }

  // Send a change. Resolves to the reply, or shows what was wrong in `out` and resolves to null.
  async _send(out, command, data) {
    out.replaceChildren();
    try {
      return await this._hass.callWS({ type: `${DOMAIN}/settings/${command}`, ...data });
    } catch (err) {
      out.replaceChildren(el("p", { class: "error", role: "alert" }, errorText(err)));
      return null;
    }
  }

  // Save a change to one card. If it would alter past costs, ask in `out` what to do about them first.
  async _change(out, command, data) {
    const reply = await this._send(out, command, data);
    if (!reply) return;
    if (reply.saved) { await this._saved(out); return; }
    const { since, rebuild } = reply.reprice;
    const f = this._fmt;
    // Only today, which is still filling in anyway: nothing worth asking about.
    if (!rebuild && since === f.dayKey(new Date())) { await this._change(out, command, { ...data, reprice: "from" }); return; }
    const from = since ? `from ${f.day(noon(since), true)}` : "from your first reading";
    const again = (mode) => () => this._change(out, command, { ...data, reprice: mode });
    this._ask(out, rebuild
      ? "This changes how past days are priced, and the whole cost history for this meter has to be worked out again."
      : `This changes the cost of days that have already happened, ${from}.`,
    rebuild
      ? [["Work it out again", again("all"), "Takes a few minutes."],
        ["Only from now on", again("keep"), "Days before today keep their prices."]]
      : [[since ? `Update costs ${from}` : "Update past costs", again("from"), since ? "Earlier days stay as they are." : null],
        ["Only from now on", again("keep"), "Days before today keep their prices."],
        since ? ["Rebuild all costs", again("all"), "If an earlier price was wrong too."] : null].filter(Boolean));
  }

  // A question where the change was made: a button per answer, and Cancel.
  _ask(out, question, answers) {
    out.replaceChildren(el("div", { class: "ask", role: "group", "data-open": "", "aria-label": question },
      el("p", {}, question),
      answers.map(([label, onclick, note], i) => el("div", { class: "answer" },
        el("button", { type: "button", class: i === 0 ? "btn primary" : "btn", onclick }, label),
        note ? el("span", { class: "sub" }, note) : null)),
      el("div", { class: "answer" }, el("button", {
        type: "button", class: "link",
        // Asked by a form: back to the form, with what was typed still in it.
        onclick: () => (out.closest("form") ? out.replaceChildren() : this._loadCard(out)),
      }, "Cancel"))));
    out.querySelector("button").focus();
  }

  // Close whatever is open in this card, and draw the settings as they are.
  async _loadCard(node) {
    this._close(node);
    await this._loadSettings();
  }

  _close(node) {
    const card = node.closest("[data-card]");
    if (card) for (const open of card.querySelectorAll("[data-open]")) open.removeAttribute("data-open");
  }

  async _saved(node) {
    this._close(node);
    const run = {};
    this._run = run; // a newer save takes over from this one
    const view = this._settingsView;
    this._cards.inert = true;
    this._note.replaceChildren("Saving…");
    this._note.classList.add("on");
    const started = Date.now();
    const current = () => this._run === run && this.isConnected;
    try {
      for (;;) {
        const { accounts } = await this._hass.callWS({ type: `${DOMAIN}/settings` });
        if (!accounts.some((a) => a.busy)) break;
        if (Date.now() - started > 8000) this._note.replaceChildren("Saved. Waiting for an import to finish before it takes effect; this can take a few minutes.");
        await new Promise((done) => { setTimeout(done, 500); });
        if (!current()) return;
      }
      this._layout = await this._hass.callWS({ type: `${DOMAIN}/panel` });
      if (!current() || view !== this._settingsView) return;
      this._prices.clear();
      await this._loadSettings();
      this._note.replaceChildren("Saved ✓");
    } catch (err) {
      this._note.replaceChildren(`Saved, but this page couldn't be refreshed: ${errorText(err)}`);
    } finally {
      if (this._run === run) this._cards.inert = false;
    }
    setTimeout(() => { if (this._run === run) this._note.classList.remove("on"); }, 4000);
  }

  // -- tariff

  _tariffCard(acc, meter) {
    const f = this._fmt;
    const today = f.dayKey(new Date());
    const { periods } = meter;
    const nowAt = periods.findLastIndex((p) => p.start <= today);
    const out = el("div", { class: "out" });
    const list = el("ol", { class: "periods" }, periods.map((p, i) => {
      const next = periods[i + 1];
      const dates = `${f.day(noon(p.start), true)} ${next ? `to ${f.day(new Date(noon(next.start).getTime() - 864e5), true)}` : "onwards"}`;
      const row = el("li", { class: i === nowAt ? "now" : i < nowAt ? "past" : "next" });
      const slot = el("div", { class: "out" });
      const edit = () => this._openPeriod(acc, meter, slot, p, p.start);
      const remove = () => this._ask(slot, `Remove the prices for ${dates}?`, [
        ["Remove", () => this._change(slot, "tariff", { entry_id: acc.entry_id, meter: meter.key, replaces: p.start })]]);
      row.append(
        el("div", { class: "period-head" },
          el("span", {}, el("strong", {}, i === nowAt ? "Now" : i < nowAt ? "Ended" : "Coming up"), el("span", { class: "sub" }, ` · ${dates}`)),
          acc.loaded ? el("span", { class: "actions" },
            el("button", { type: "button", class: "link", "aria-label": `Edit the prices for ${dates}`, onclick: edit }, "Edit"),
            el("button", { type: "button", class: "link", "aria-label": `Remove the prices for ${dates}`, onclick: remove }, "Remove")) : null),
        priceLine(f, p), p.offpeak_rate === undefined ? null : dayStrip(p, this._colors), slot);
      return row;
    }).reverse());
    const add = (start) => this._openPeriod(acc, meter, out, start, null);
    const source = (value, label) => el("button", {
      type: "button", "aria-pressed": String(meter.source === value),
      disabled: !acc.loaded || (value === "tariff" && !periods.length),
      onclick: () => {
        if (meter.source !== value) this._change(out, "options", { entry_id: acc.entry_id, changes: { cost_source: { [meter.key]: value } } });
      },
    }, label);
    return [
      el("div", { class: "card-head" }, meterTitle(meter, this._colors[meter.key])),
      el("div", { class: "field" }, el("span", { class: "label" }, "Work out cost from"),
        el("div", { class: "segments", role: "group", "aria-label": `Work out ${meter.title.toLowerCase()} cost from` },
          source("glow", "Glowmarkt's cost"), source("tariff", "My tariff")),
        periods.length ? null : el("span", { class: "sub" }, "Add your tariff first to choose it here.")),
      periods.length ? list : null,
      acc.loaded ? el("div", { class: "add" },
        el("button", { type: "button", class: "btn", onclick: () => add(periods.length ? { ...periods[periods.length - 1], start: "" } : null) },
          periods.length ? "Add a price change" : "Add your tariff"),
        !periods.length && meter.glow ? el("button", { type: "button", class: "link", onclick: () => add(meter.glow) },
          `Start from Glowmarkt's: ${f.p(meter.glow.unit_rate)}/kWh, ${f.p(meter.glow.standing_charge)}/day`) : null) : null,
      out,
    ];
  }

  // The form for one tariff period. `replaces` is the start of the one being edited.
  _openPeriod(acc, meter, slot, from, replaces) {
    const f = this._fmt;
    const start = from || {};
    const box = (name, label, unit, attrs) => {
      const input = el("input", { name, id: `${name}-${acc.entry_id}-${meter.key}`, ...attrs, value: start[name] ?? attrs.value });
      return el("div", { class: "field" }, el("label", { for: input.id }, label),
        el("span", { class: "with-unit" }, input, unit ? el("span", { class: "sub" }, unit) : null));
    };
    const pence = { type: "number", min: 0, max: 1000, step: "any", inputmode: "decimal", required: true };
    const two = start.offpeak_rate !== undefined && start.offpeak_rate !== null;
    const tick = el("input", { type: "checkbox", checked: two });
    const cheap = el("fieldset", { class: "fields" },
      box("offpeak_rate", "Off-peak rate", "p/kWh", pence),
      box("offpeak_start", "From", null, { type: "time", required: true, value: "00:00" }),
      box("offpeak_end", "Until", null, { type: "time", required: true, value: "07:00" }));
    const rateLabel = el("span", {}, "Unit rate");
    const rate = box("unit_rate", "", "p/kWh", pence);
    rate.querySelector("label").append(rateLabel);
    const live = el("div", { class: "live" });
    const out = el("div", { class: "out" });
    const read = () => {
      const value = (name) => form.elements[name].value;
      const price = (name) => (value(name) === "" ? null : Number(value(name)));
      return {
        start: value("start"), standing_charge: price("standing_charge"), unit_rate: price("unit_rate"),
        ...(tick.checked ? { offpeak_rate: price("offpeak_rate"), offpeak_start: value("offpeak_start"), offpeak_end: value("offpeak_end") } : {}),
      };
    };
    const update = async () => {
      out.replaceChildren(); // an error or question about what was typed before
      cheap.hidden = !tick.checked;
      cheap.disabled = !tick.checked; // so its empty boxes don't stop the form
      rateLabel.textContent = tick.checked ? "Peak rate" : "Unit rate";
      const p = read();
      const usable = p.standing_charge !== null && p.unit_rate !== null
        && (!tick.checked || (p.offpeak_rate !== null && p.offpeak_start && p.offpeak_end && p.offpeak_start !== p.offpeak_end));
      if (!usable) { live.replaceChildren(); return; }
      const strip = tick.checked ? dayStrip(p, this._colors) : null;
      const text = live.querySelector(".estimate") || el("p", { class: "estimate" });
      live.replaceChildren(...[strip, text].filter(Boolean));
      const asked = {};
      live.asked = asked;
      const found = await this._estimate(meter, p);
      if (live.asked !== asked) return;
      text.replaceChildren(...(found ? [
        "Your last ", found.days === 1 ? "full day" : `${found.days} full days`, ` (${f.kwh(found.kwh, 0)}) at these prices: about `,
        el("strong", {}, f.gbp(found.cost)), ".",
        found.recorded === null ? "" : ` Recorded cost: ${f.gbp(found.recorded)}.`] : []));
    };
    const form = el("form", {
      class: "period-form", "data-open": "", oninput: update,
      onsubmit: (ev) => {
        ev.preventDefault();
        this._change(out, "tariff", { entry_id: acc.entry_id, meter: meter.key, period: read(), replaces });
      },
    },
    el("div", { class: "fields" },
      box("start", "First day", null, { type: "date", required: true }),
      box("standing_charge", "Standing charge", "p/day", pence), rate),
    el("label", { class: "check" }, tick, "Cheaper at certain times of day"),
    cheap, live,
    el("div", { class: "answer" },
      el("button", { type: "submit", class: "btn primary" }, "Save"),
      el("button", { type: "button", class: "link", onclick: () => this._loadCard(form) }, "Cancel")),
    out);
    // One form at a time in a card.
    const card = slot.closest("[data-card]");
    for (const other of card.querySelectorAll("[data-open]")) other.remove();
    slot.replaceChildren(form);
    if (!form.elements.start.value) form.elements.start.value = f.dayKey(new Date());
    update();
    form.elements[replaces ? "unit_rate" : "start"].focus();
  }

  // What the last 30 full days would have cost at these prices, from the hourly statistics.
  async _estimate(meter, period) {
    if (!meter.statistics.length) return null;
    const id = meter.statistics.map((s) => s.usage).join();
    if (!this._prices.has(id)) {
      this._prices.set(id, Promise.all([
        this._stats(meter.statistics.map((s) => s.usage), 32, "hour"),
        this._stats(meter.statistics.map((s) => s.cost).filter(Boolean), 32, "day"),
      ]));
    }
    let hourly, daily;
    try { [hourly, daily] = await this._prices.get(id); } catch { this._prices.delete(id); return null; }
    const f = this._fmt;
    const windows = period.offpeak_rate === undefined ? []
      : [{ start: "", from: period.offpeak_start, to: period.offpeak_end }];
    let kwh = 0, pence = 0, recorded = 0, most = 0;
    for (const { usage, cost } of meter.statistics) {
      const days = new Map();
      for (const r of hourly[usage] || []) {
        if (r.change === null || r.change === undefined) continue;
        const date = new Date(r.start);
        const key = f.dayKey(date);
        const day = days.get(key) || { hours: 0, kwh: 0, pence: 0 };
        day.hours += 1;
        day.kwh += r.change;
        day.pence += r.change * (isOffpeak(windows, key, f.clock(date)) ? period.offpeak_rate : period.unit_rate);
        days.set(key, day);
      }
      // Full days only: 23 hours covers the day the clocks go forward.
      const full = [...days].filter(([, d]) => d.hours >= 23).sort(([a], [b]) => (a < b ? -1 : 1)).slice(-30);
      most = Math.max(most, full.length);
      for (const [key, d] of full) {
        kwh += d.kwh;
        pence += d.pence + period.standing_charge;
        const was = cost ? this._onDay(daily[cost], key) : null;
        recorded = recorded === null || was === null ? null : recorded + was;
      }
    }
    return most ? { days: most, kwh, cost: pence / 100, recorded } : null;
  }

  // -- the other cards

  _recheckCard(acc) {
    const out = el("div", { class: "out" });
    const names = { 0: "Off", 365: "1 year" };
    const now = async () => {
      out.replaceChildren(el("p", { class: "sub", role: "status" }, "Checking. You can leave this page; what it finds goes in the activity log on the Overview."));
      try {
        await this._hass.callService(DOMAIN, "recheck_gaps", {});
        out.replaceChildren(el("p", { class: "sub", role: "status" }, "Done. See the activity log on the Overview."));
      } catch (err) { out.replaceChildren(el("p", { class: "error", role: "alert" }, errorText(err))); }
    };
    return [
      el("h3", {}, "Look again for late readings"),
      el("p", { class: "lead" }, "Glowmarkt sometimes fills in readings days or weeks late. Once a day, go back over this many days and add any that have turned up."),
      el("div", { class: "row" },
        el("div", { class: "segments", role: "group", "aria-label": "How far back to look" }, this._set.recheck_choices.map((d) => el("button", {
          type: "button", "aria-pressed": String(d === acc.recheck_days),
          onclick: () => { if (d !== acc.recheck_days) this._change(out, "options", { entry_id: acc.entry_id, changes: { recheck_days: d } }); },
        }, names[d] || `${d} days`))),
        acc.recheck_days ? el("button", { type: "button", class: "link", onclick: now }, "Check now") : null),
      out,
    ];
  }

  _readingCard(acc, r) {
    const f = this._fmt;
    const out = el("div", { class: "out" });
    const estimate = num(this._hass.states[r.entity_id]);
    const whole = (v) => v.toLocaleString(f.lang, { maximumFractionDigits: 0 });
    const now = new Date();
    const id = (name) => `${name}-${r.entity_id}`;
    const open = () => {
      const form = el("form", {
        class: "period-form", "data-open": "",
        onsubmit: async (ev) => {
          ev.preventDefault();
          try {
            await this._hass.callService(DOMAIN, "set_meter_reading",
              { reading: Number(form.elements.reading.value), taken_at: form.elements.taken_at.value }, { entity_id: r.entity_id });
            await this._saved(form);
          } catch (err) { problem.replaceChildren(el("p", { class: "error", role: "alert" }, errorText(err))); }
        },
      },
      el("div", { class: "fields" },
        el("div", { class: "field" }, el("label", { for: id("reading") }, "Reading on the meter"),
          el("span", { class: "with-unit" }, el("input", { id: id("reading"), name: "reading", type: "number", min: 0, max: 9999999, step: "any", inputmode: "decimal", required: true }), el("span", { class: "sub" }, "kWh"))),
        el("div", { class: "field" }, el("label", { for: id("taken") }, "Taken at"),
          el("input", { id: id("taken"), name: "taken_at", type: "datetime-local", required: true, value: `${f.dayKey(now)}T${f.clock(now)}` }))),
      el("div", { class: "answer" }, el("button", { type: "submit", class: "btn primary" }, "Save"),
        el("button", { type: "button", class: "link", onclick: () => this._loadCard(form) }, "Cancel")));
      const problem = el("div", { class: "out" });
      form.append(problem);
      out.replaceChildren(form);
      form.elements.reading.focus();
    };
    return [
      el("h3", {}, `Meter reading · ${r.title}`, acc.properties.length > 1 ? el("span", { class: "sub" }, ` · ${r.property}`) : null),
      el("p", { class: "lead" }, r.reading === null
        ? "Type in what your meter shows once, and a sensor keeps it up to date from your usage."
        : `${estimate === null ? "" : `About ${whole(estimate)} kWh now. `}Counted from ${whole(r.reading)} kWh at ${f.when(new Date(r.taken_at))}.`),
      el("button", { type: "button", class: "btn", onclick: open }, r.reading === null ? "Enter a reading" : "Enter a new reading"),
      out,
    ];
  }

  _energyCard(acc) {
    const out = el("div", { class: "out" });
    const status = this._set.energy;
    const add = async () => {
      const reply = await this._send(out, "energy", { entry_id: acc.entry_id });
      if (!reply) return;
      if (reply.outcome === "added") { await this._loadSettings(); return; }
      out.replaceChildren(el("p", { class: "error", role: "alert" }, reply.outcome === "already_set_up"
        ? "It already has a grid or gas source, so nothing was changed."
        : "They couldn't be added automatically. Add them under Settings → Dashboards → Energy."));
    };
    return [
      el("div", { class: "card-head" }, el("h3", {}, "Energy dashboard"), status === "ours" ? statusChip("good", "Using these statistics") : null),
      el("p", { class: "lead" }, status === "ours" ? "To change which statistics it uses, edit it under Settings → Dashboards → Energy."
        : status === "other" ? "It already has another grid or gas source, so it is left alone. To use these statistics instead, edit it under Settings → Dashboards → Energy and pick the ones that start with “Smart meter”."
          : "Adds your electricity (with export, if you have it) and gas as its grid and gas sources."),
      status === "ours" || status === "other" ? null : el("button", { type: "button", class: "btn", onclick: add }, "Add to the Energy dashboard"),
      out,
    ];
  }

  _pageCard(acc) {
    const out = el("div", { class: "out" });
    const set = (show) => () => this._change(out, "options", { entry_id: acc.entry_id, changes: { show_panel: show } });
    return [
      el("h3", {}, "This page"),
      el("p", { class: "lead" }, acc.show_panel ? "Shown in the sidebar for everyone who uses this Home Assistant."
        : "This account doesn't ask for the page; it is here because another account does."),
      el("button", {
        type: "button", class: "btn",
        onclick: acc.show_panel ? () => this._ask(out,
          "Hide this page? To bring it back, go to Settings → Devices & services → UK Smart Meter Statistics → Configure → Sidebar page.",
          [["Hide it", set(false)]]) : set(true),
      }, acc.show_panel ? "Hide from the sidebar" : "Show in the sidebar"),
      out,
    ];
  }

  _propertiesCard(acc) {
    const out = el("div", { class: "out" });
    const ignored = acc.properties.filter((p) => p.ignored).map((p) => p.id);
    const save = (list) => this._change(out, "options", { entry_id: acc.entry_id, changes: { ignored_properties: list } });
    return [
      el("h3", {}, "Properties"),
      el("p", { class: "lead" }, "Ignore one you have moved out of, or that Glowmarkt refuses data for."),
      el("ul", { class: "properties" }, acc.properties.map((p) => el("li", {},
        el("span", {}, p.name, p.ignored ? el("span", { class: "sub" }, " · ignored") : null),
        el("button", {
          type: "button", class: "link", "aria-label": `${p.ignored ? "Bring back" : "Ignore"} ${p.name}`,
          onclick: () => (p.ignored ? save(ignored.filter((i) => i !== p.id))
            : this._ask(out, `Ignore ${p.name}? Its devices and sensors are removed and nothing more is imported for it. Statistics you already have are kept, and you can bring it back.`,
              [["Ignore it", () => save([...ignored, p.id])]])),
        }, p.ignored ? "Bring back" : "Ignore")))),
      out,
    ];
  }

  _loginCard(acc) {
    const out = el("div", { class: "out" });
    const id = (name) => `${name}-${acc.entry_id}`;
    const open = () => {
      const problem = el("div", { class: "out" });
      const button = el("button", { type: "submit", class: "btn primary" }, "Check and save");
      const form = el("form", {
        class: "period-form", "data-open": "",
        onsubmit: async (ev) => {
          ev.preventDefault();
          button.disabled = true;
          button.textContent = "Checking with Bright…";
          const reply = await this._send(problem, "login", {
            entry_id: acc.entry_id, username: form.elements.username.value, password: form.elements.password.value,
          });
          button.disabled = false;
          button.textContent = "Check and save";
          if (reply) await this._saved(form);
        },
      },
      el("div", { class: "fields" },
        el("div", { class: "field" }, el("label", { for: id("username") }, "Email address"),
          el("input", { id: id("username"), name: "username", type: "email", autocomplete: "username", required: true, value: acc.username })),
        el("div", { class: "field" }, el("label", { for: id("password") }, "Password"),
          el("input", { id: id("password"), name: "password", type: "password", autocomplete: "current-password", required: true }))),
      el("div", { class: "answer" }, button, el("button", { type: "button", class: "link", onclick: () => this._loadCard(form) }, "Cancel")),
      problem);
      out.replaceChildren(form);
      form.elements.password.focus();
    };
    return [
      el("p", { class: "lead" }, "Signed in as ", el("strong", {}, acc.username), ". Changed your password in the Bright app? Enter the new one here."),
      el("button", { type: "button", class: "btn", onclick: open }, "Change login"),
      out,
    ];
  }
}

const STYLE = `
:host { display:block; min-height:100%; background:var(--primary-background-color); color:var(--primary-text-color);
  font-family: var(--ha-font-family-body, system-ui, -apple-system, "Segoe UI", sans-serif);
  --surface: var(--card-background-color, #fff); --ink-2: var(--secondary-text-color, #666);
  --hair: var(--divider-color, rgba(0,0,0,.12)); --radius: var(--ha-card-border-radius, 12px);
  --good:${STATUS.good}; --warning:${STATUS.warning}; --serious:${STATUS.serious}; --critical:${STATUS.critical}; }
.toolbar { display:flex; align-items:center; gap:8px; height:var(--header-height,56px); padding:0 12px;
  background:var(--app-header-background-color, var(--primary-color)); color:var(--app-header-text-color, var(--text-primary-color)); font-size:20px; }
.tabs { display:flex; gap:4px; padding:0 16px; overflow-x:auto; border-bottom:1px solid var(--hair); background:var(--app-header-background-color, transparent); }
.tabs button { background:none; border:0; border-bottom:2px solid transparent; color:var(--app-header-text-color, var(--ink-2));
  opacity:.75; padding:12px 14px; font:inherit; font-weight:500; cursor:pointer; white-space:nowrap; }
.tabs button[aria-selected="true"] { opacity:1; border-bottom-color:var(--primary-color); }
.content { padding:16px; max-width:1400px; margin:0 auto; transition:opacity .15s; }
.content.busy { opacity:.55; }
.message, .empty { padding:24px 4px; color:var(--ink-2); }
.stack > section + section { margin-top:28px; }
h2 { margin:8px 4px 12px; font-size:1.25rem; font-weight:500; }
h3 { margin:0; font-size:1rem; font-weight:500; }
.sub { color:var(--ink-2); font-size:.85rem; }
.meter-title { display:flex; align-items:center; gap:10px; margin:0; }
.meter-title .note { color:var(--ink-2); font-weight:400; font-size:.85em; }
.badge { width:28px; height:28px; border-radius:8px; display:inline-grid; place-items:center; flex:none;
  color:#fff; font-weight:700; --mdc-icon-size:18px; }
h2.meter-title .badge { width:32px; height:32px; --mdc-icon-size:20px; }
.card.meter { border-left:4px solid var(--meter); }
.meter-section .chart { border-top:3px solid var(--meter); }
.card, .chart { background:var(--surface); border-radius:var(--radius); padding:16px;
  box-shadow:var(--ha-card-box-shadow, none); border:1px solid var(--ha-card-border-color, var(--hair)); margin:0; }
.stack .card + .card { margin-top:16px; }
.stack .meters > .card { margin-top:0; } /* side by side in the grid, not stacked */
.card-head, .chart-head { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap; margin-bottom:12px; }
.hero { display:flex; flex-direction:column; gap:6px; margin:4px 4px 20px; }
.hero .label { color:var(--ink-2); }
.hero > .chip, .hero > .sub { align-self:flex-start; }
.hero .figure { font-size:52px; font-weight:600; line-height:1.05; }
.meters { display:grid; gap:16px; grid-template-columns:repeat(auto-fill, minmax(min(100%, 420px), 1fr)); align-items:start; }
.kpis { display:grid; gap:16px 20px; grid-template-columns:repeat(auto-fit, minmax(130px, 1fr)); }
.kpi { display:flex; flex-direction:column; gap:2px; }
.kpi .label { color:var(--ink-2); font-size:.85rem; }
.kpi .value { font-size:1.6rem; font-weight:600; }
.delta { font-size:.85rem; color:var(--ink-2); }
.delta.up-good { color: var(--success-color, #0aac23); }
.delta.up-bad { color: var(--critical); }
.card-foot { display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap;
  margin-top:16px; padding-top:12px; border-top:1px solid var(--hair); }
.spark-wrap { display:flex; align-items:center; gap:8px; }
.spark-line { fill:none; stroke:var(--ink-2); stroke-width:2; stroke-linejoin:round; stroke-linecap:round; opacity:.7; }
.spark-dot { stroke:var(--surface); stroke-width:2; }
.chip { display:inline-flex; align-items:center; gap:6px; font-size:.85rem; padding:2px 10px 2px 4px; border-radius:999px;
  border:1px solid var(--hair); white-space:nowrap; color:var(--primary-text-color); }
.chip i { font-style:normal; font-weight:700; font-size:.75rem; width:18px; height:18px; border-radius:50%;
  display:inline-grid; place-items:center; color:#fff; background:var(--ink-2); }
.chip.good i { background:var(--good); } .chip.warning i { background:var(--warning); color:#0b0b0b; }
.chip.serious i { background:var(--serious); color:#0b0b0b; } .chip.critical i { background:var(--critical); }
.banner { display:flex; flex-direction:column; gap:8px; padding:12px; border-radius:8px; border:1px solid var(--hair); }
.banner p { margin:0; }
.filters { display:flex; gap:8px; margin:4px 4px 8px; flex-wrap:wrap; }
.filters button { font:inherit; padding:6px 14px; border-radius:999px; border:1px solid var(--hair);
  background:var(--surface); color:var(--primary-text-color); cursor:pointer; }
.filters button[aria-pressed="true"] { border-color:var(--primary-color); box-shadow: inset 0 0 0 1px var(--primary-color); font-weight:600; }
.charts { display:grid; gap:16px; grid-template-columns:repeat(auto-fill, minmax(min(100%, 460px), 1fr)); }
.chart { position:relative; }
.chart .sub { margin:2px 0 0; }
.legend { display:flex; gap:16px; margin:-4px 0 8px; font-size:.85rem; color:var(--ink-2); }
.legend .key { display:inline-flex; align-items:center; gap:6px; }
.legend i { width:12px; height:12px; border-radius:3px; display:inline-block; }
.plot { width:100%; min-height:180px; }
.plot svg { display:block; overflow:visible; }
.grid { stroke:var(--hair); stroke-width:1; }
.base { stroke:var(--ink-2); stroke-width:1; opacity:.5; }
.tick { fill:var(--ink-2); font-size:11px; font-variant-numeric:tabular-nums; }
.hit { fill:transparent; outline:none; cursor:default; }
.hit:hover, .hit:focus { fill:var(--primary-text-color); fill-opacity:.06; }
.tip { position:absolute; top:56px; transform:translateX(-50%); pointer-events:none; opacity:0; transition:opacity .1s;
  background:var(--surface); border:1px solid var(--hair); border-radius:8px; padding:6px 10px; font-size:.85rem;
  display:flex; flex-direction:column; box-shadow:0 2px 8px rgba(0,0,0,.2); z-index:2; white-space:nowrap; }
.tip.on { opacity:1; }
.link { background:none; border:0; padding:0; font:inherit; color:var(--primary-color); cursor:pointer; }
table.data { width:100%; border-collapse:collapse; font-size:.9rem; }
table.data th, table.data td { text-align:left; padding:8px 6px; border-bottom:1px solid var(--hair); vertical-align:top; }
table.data th { color:var(--ink-2); font-weight:500; }
table.data .num, table.data td:not(:first-child) { font-variant-numeric:tabular-nums; }
.facts { display:grid; grid-template-columns:max-content 1fr; gap:8px 20px; margin:0; }
.facts dt { color:var(--ink-2); } .facts dd { margin:0; }
details.activity > summary { display:flex; align-items:baseline; gap:12px; cursor:pointer; list-style:none; }
details.activity > summary::-webkit-details-marker { display:none; }
details.activity > summary::before { content:"▸"; color:var(--ink-2); transition:transform .15s; }
details.activity[open] > summary::before { transform:rotate(90deg); }
details.activity[open] > summary { margin-bottom:8px; }
.log-foot { padding-top:8px; }
.stack details.card { margin-top:16px; }
.log { list-style:none; margin:0; padding:0; }
.log li { display:grid; grid-template-columns:10.5em max-content 1fr; gap:6px 12px; align-items:baseline;
  padding:8px 0; border-bottom:1px solid var(--hair); }
.log .dot { width:8px; height:8px; border-radius:50%; background:var(--ink-2); opacity:.6; justify-self:center; }
.log .when { color:var(--ink-2); font-size:.85rem; font-variant-numeric:tabular-nums; }
/* settings */
.settings { max-width:1000px; margin:0 auto; }
.settings section { margin-top:28px; } .settings .stack > section:first-child { margin-top:0; }
.settings [inert] { opacity:.6; }
.lead { margin:0 0 12px; color:var(--ink-2); font-size:.9rem; line-height:1.45; max-width:70ch; }
h2 + .lead { margin-left:4px; }
.settings h3 + .lead { margin-top:4px; }
.account { margin:0 4px 8px; font-weight:500; }
.saving { position:sticky; top:8px; z-index:3; width:fit-content; max-width:100%; box-sizing:border-box; margin:0 auto; padding:8px 16px;
  border-radius:999px; background:var(--primary-text-color); color:var(--primary-background-color); font-size:.9rem; visibility:hidden; height:0; padding-block:0; overflow:hidden; }
.saving.on { visibility:visible; height:auto; padding-block:8px; margin-bottom:8px; }
.tariffs { display:grid; gap:16px; grid-template-columns:repeat(auto-fit, minmax(min(100%, 400px), 1fr)); align-items:start; }
.stack .tariffs > .card { margin-top:0; }
.field { display:flex; flex-direction:column; gap:4px; min-width:0; }
.field > label, .field > .label { font-size:.85rem; color:var(--ink-2); }
.segments { display:inline-flex; flex-wrap:wrap; gap:4px; padding:3px; border-radius:10px; border:1px solid var(--hair); align-self:flex-start; }
.segments button { font:inherit; font-size:.9rem; border:0; background:none; color:var(--primary-text-color); padding:6px 12px; border-radius:7px; cursor:pointer; }
.segments button[aria-pressed="true"] { background:var(--primary-text-color); color:var(--surface); font-weight:500; }
.segments button:disabled { color:var(--ink-2); opacity:.6; cursor:default; }
.row, .add, .answer { display:flex; flex-wrap:wrap; align-items:center; gap:8px 16px; }
.add { margin-top:16px; }
.btn { font:inherit; font-size:.9rem; font-weight:500; padding:8px 16px; border-radius:8px; border:1px solid var(--hair); background:none; color:var(--primary-text-color); cursor:pointer; }
.btn.primary { background:var(--primary-color); border-color:var(--primary-color); color:var(--text-primary-color, #fff); }
.btn:disabled { opacity:.6; cursor:default; }
.settings :is(button, input, select):focus-visible { outline:2px solid var(--primary-color); outline-offset:2px; }
.periods, .properties { list-style:none; margin:16px 0 0; padding:0; }
.periods li { padding:12px 0; border-top:1px solid var(--hair); }
.periods li.past .prices { opacity:.8; }
.period-head { display:flex; flex-wrap:wrap; justify-content:space-between; gap:4px 12px; }
.actions { display:flex; gap:16px; font-size:.9rem; }
.prices { display:flex; flex-wrap:wrap; gap:8px 24px; margin-top:8px; }
.price { display:flex; flex-direction:column; }
.price .value { font-size:1.25rem; font-weight:600; font-variant-numeric:tabular-nums; }
.price small { font-size:.8rem; font-weight:400; color:var(--ink-2); }
.strip { margin-top:12px; }
.bar24 { position:relative; height:10px; border-radius:5px; overflow:hidden; }
.bar24 i { position:absolute; top:0; bottom:0; }
.hours { display:flex; justify-content:space-between; font-size:.75rem; color:var(--ink-2); margin-top:2px; font-variant-numeric:tabular-nums; }
.out:not(:empty) { margin-top:12px; }
.period-form, .ask { display:flex; flex-direction:column; gap:14px; padding:14px; border:1px solid var(--hair); border-radius:10px; background:var(--primary-background-color); }
.ask { gap:10px; } .ask p { margin:0; line-height:1.45; }
.period-form .out:empty, .live:empty { display:none; }
.fields { display:grid; gap:12px 16px; grid-template-columns:repeat(auto-fit, minmax(140px, 1fr)); border:0; margin:0; padding:0; min-width:0; }
.fields[hidden] { display:none; }
.period-form input:not([type="checkbox"]) { font:inherit; width:100%; min-width:0; box-sizing:border-box; padding:8px 10px; border-radius:8px;
  border:1px solid var(--ink-2); background:var(--surface); color:var(--primary-text-color); color-scheme:light; }
:host([dark]) .period-form input { color-scheme:dark; }
.with-unit { display:flex; align-items:center; gap:8px; }
.check { display:flex; align-items:center; gap:8px; cursor:pointer; }
.check input { width:18px; height:18px; margin:0; accent-color:var(--primary-color); }
.live .strip { margin-top:0; } .estimate { margin:10px 0 0; line-height:1.45; } .live .estimate:first-child { margin-top:0; }
.error { margin:0; color:var(--error-color, #db4437); }
.properties { margin-top:0; } .properties li { display:flex; justify-content:space-between; gap:12px; padding:10px 0; border-top:1px solid var(--hair); }
@media (max-width: 600px) {
  .content { padding:12px 8px; } .hero .figure { font-size:44px; }
  .facts { grid-template-columns:1fr; gap:2px; } .facts dd { margin-bottom:8px; }
  .log li { grid-template-columns:1fr; gap:4px; }
}
`;

if (!customElements.get("uk-smart-meter-panel")) {
  customElements.define("uk-smart-meter-panel", UkSmartMeterPanel);
}
