// Shop Air instruments panel (st.components.v2, no build step). Python sends `data` about once a second
// (ui/instruments.py):
//   hist        thinned session.history: t, P, T, m, comp_on, W_c, T2, T3, mdot_c, mdot_tool, P_settled, and stop
//               (1 on a row taken at the instant the compressor stopped)
//               (P_settled is null while the mission hides it)
//   states, compressor, aftercooler, tank, tool, switch, flows, room     slices of Session.view()
//   plant       the scene's state numbers for the intake, discharge, cooler exit and tank; each stage's power and
//               discharge; the intercooler; the tools' highest minimum pressure (ui/instruments.py _plant)
//   rates       the tank's dm/dt, dU/dt and the energy terms that make it up (Session.view()["rates"])
//   totals, balances     the run's energy and mass totals and their residuals, from airlab
//   phase, paused, t, time_limit, free
// Nothing here computes thermodynamics: values are only converted for display (K to degrees C, kg/s to g/s),
// scaled, formatted and drawn.
//
// Streamlit calls the default export again on every data change with the same parentElement (the shadow
// root) and without re-inserting the HTML, so the first call wires the listeners and later calls only
// redraw. Only the dynamic SVG groups are rewritten; the air-dot paths are never replaced, so their CSS
// animation keeps its phase and only its speed changes (Web Animations API).

const instances = new WeakMap();

// The palette, the material tones and the temperature scale come from ui/theme.py: ui/instruments.py
// replaces the three placeholders below with them when it loads this file.
const PAL = __PALETTE__;
const METAL = __METAL__;
const TEMP_SCALE = __TEMP_SCALE__;
const { bg: BG, bg_raised: BG_RAISED, surface: SURFACE, rule: RULE, text: TEXT, text_dim: TEXT_DIM,
  warn: WARN, danger: DANGER } = PAL;
const BAR_W = 960;                             // length of the longer balance bar
const LIGHT_FILLS = new Set([TEXT, TEXT_DIM, METAL.steel, DANGER]);   // fills that take BG lettering (AA)
const STILL_AIR = RULE;          // dots in a pipe with no flow: no temperature is claimed for them
const FLOW_REF = 0.003;          // kg/s that moves the air dots at their base speed (same as the scene)
const K0 = 273.15;               // K at 0 degrees C, for display only

const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const ok = (x) => x !== null && x !== undefined && Number.isFinite(x);

// Temperature (K) to colour on the shared scale (theme.temp_colour, the same as the live scene): blended in
// OKLab between the anchors, flat outside them
const toLin = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const toSrgb = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055);
function oklab(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => toLin(parseInt(hex.slice(i, i + 2), 16) / 255));
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
function fromOklab([L, a, b]) {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3, m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const rgb = [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s];
  return "#" + rgb.map((c) => Math.round(clamp(toSrgb(clamp(c, 0, 1)), 0, 1) * 255).toString(16).padStart(2, "0")).join("");
}
function tempColour(T) {
  const [[T0, c0], [T1, c1], [T2, c2]] = TEMP_SCALE;
  if (!(T > T0)) return c0;
  if (T >= T2) return c2;
  const [a, b, f] = T < T1 ? [c0, c1, (T - T0) / (T1 - T0)] : [c1, c2, (T - T1) / (T2 - T1)];
  const A = oklab(a), B = oklab(b);
  return fromOklab(A.map((x, i) => x + (B[i] - x) * f));
}

// ---- number formatting
const fmt = (x, d = 0) => ok(x)
  ? x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d, useGrouping: false }) : "–";   // 1100 kPa, as in the scene
const signed = (x, d = 0) => {
  if (!ok(x)) return "–";
  const s = fmt(Math.abs(x), d);
  return Number(s.replace(/,/g, "")) === 0 ? s : (x > 0 ? "+" : "−") + s;
};
const degC = (T) => (ok(T) ? `${fmt(T - K0)}°C` : "–");
// a run time as the scene's clock shows it, m:ss (h:mm:ss past an hour)
const clockText = (t) => {
  const v = Math.max(0, Math.floor(t || 0)), h = Math.floor(v / 3600), m = Math.floor((v % 3600) / 60), sec = v % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
};
// a small residual in readable scientific notation (SVG markup: 2.3 × 10 with a raised exponent), or a plain
// number when it is not small
function sci(x) {
  if (!ok(x)) return "–";
  if (x === 0) return "0";
  const a = Math.abs(x);
  if (a >= 0.01) return (x < 0 ? "−" : "") + fmt(a, 3);
  const e = Math.floor(Math.log10(a));
  const m = a / 10 ** e;
  return `${x < 0 ? "−" : ""}${m.toFixed(1)} × 10<tspan baseline-shift="super" font-size="62%">${e < 0 ? "−" : ""}${Math.abs(e)}</tspan>`;
}

// ---- SVG strings
const attrs = (a) => Object.entries(a).map(([k, v]) => (v === null || v === undefined ? "" : ` ${k}="${esc(v)}"`)).join("");
const tag = (name, a, inner = "") => `<${name}${attrs(a)}>${inner}</${name}>`;
const text = (x, y, s, a = {}) => tag("text", { x, y, ...a }, esc(s));
const sub = (base, s) => `${esc(base)}<tspan baseline-shift="sub" font-size="72%">${esc(s)}</tspan>`;
const rich = (x, y, inner, a = {}) => tag("text", { x, y, ...a }, inner);

function niceTicks(lo, hi, n = 5) {
  if (!(hi > lo)) hi = lo + 1;
  const raw = (hi - lo) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw * 0.999);
  const ticks = [];
  for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-9; v += step) ticks.push(Number(v.toFixed(10)));
  return { ticks, step };
}
// round an axis end outward to a tick, so the axis stays put while the data grows inside it
function niceRange(lo, hi, n = 5) {
  const { step } = niceTicks(lo, hi, n);
  return [Math.floor(lo / step + 1e-9) * step, Math.ceil(hi / step - 1e-9) * step];
}
// decimal places that print every multiple of `step` exactly (0.25 -> 2, 50 -> 0)
function decimals(step) {
  let d = 0;
  while (d < 6 && Math.abs(step * 10 ** d - Math.round(step * 10 ** d)) > 1e-6) d++;
  return d;
}

// push direct labels apart vertically so that none overlap (each keeps its order)
function spread(labels, gap, lo, hi) {
  labels.sort((a, b) => a.y - b.y);
  for (let i = 1; i < labels.length; i++) labels[i].y = Math.max(labels[i].y, labels[i - 1].y + gap);
  const over = labels.length ? labels[labels.length - 1].y - hi : 0;
  if (over > 0) labels.forEach((l) => { l.y -= over; });
  for (let i = labels.length - 2; i >= 0; i--) labels[i].y = Math.min(labels[i].y, labels[i + 1].y - gap);
  labels.forEach((l) => { l.y = Math.max(l.y, lo); });
  return labels;
}

// ------------------------------------------------------------------ charts
// One line chart inside an SVG. Returns its markup and the scales the hover layer needs.
//   box {x0, x1, y0, y1}   plot area;  t, tMax   time axis;  yLo, yHi   value axis
//   series [{label, values, color, width, dash, fmt, mask}]   mask: draw only where mask[i] is truthy
//   lines  [{y, label, color, width, dash}]   bands [{lo, hi}]   title, labelX (direct labels)
//   endLabels false: no direct labels for the series;  endValues false: names only, without the last value
function lineChart(c) {
  const { box, t } = c;
  const X = (v) => box.x0 + (v / c.tMax) * (box.x1 - box.x0);
  const Y = (v) => box.y1 - ((v - c.yLo) / (c.yHi - c.yLo)) * (box.y1 - box.y0);
  let out = "";
  out += rich(box.x0 - c.padL, box.y0 - 18, c.title, { "font-size": 17, "font-weight": 800 });
  const yt = niceTicks(c.yLo, c.yHi, c.yTicks || 4);
  const yd = c.yDecimals ?? decimals(yt.step);
  for (const v of yt.ticks) {
    out += tag("line", { x1: box.x0, x2: box.x1, y1: Y(v), y2: Y(v), stroke: RULE, "stroke-width": 1 });
    out += text(box.x0 - 10, Y(v) + 5, fmt(v, yd), { "font-size": 13, "font-weight": 600, "text-anchor": "end", fill: TEXT_DIM });
  }
  for (const b of c.bands || []) {
    const y1 = Y(clamp(b.hi, c.yLo, c.yHi)), y2 = Y(clamp(b.lo, c.yLo, c.yHi));
    out += tag("rect", { x: box.x0, y: y1, width: box.x1 - box.x0, height: Math.max(0, y2 - y1), fill: BG_RAISED });
  }
  const labels = [];
  for (const l of c.lines || []) {
    if (!(l.y >= c.yLo && l.y <= c.yHi)) continue;
    out += tag("line", { x1: box.x0, x2: box.x1, y1: Y(l.y), y2: Y(l.y), stroke: l.color, "stroke-width": l.width || 3, "stroke-linecap": "round", "stroke-dasharray": l.dash || null });
    if (l.label) labels.push({ y: Y(l.y) + 5, text: l.label, color: l.color, dash: l.dash });
  }
  const n = t.length;
  for (const s of c.series) {
    let d = "", pen = false;
    for (let i = 0; i < n; i++) {
      const v = s.values[i];
      if (!ok(v) || (s.mask && !s.mask[i])) { pen = false; continue; }
      d += `${pen ? "L" : "M"}${X(t[i]).toFixed(1)} ${Y(v).toFixed(1)}`;
      pen = true;
    }
    if (d) out += tag("path", { d, fill: "none", stroke: s.color, "stroke-width": s.width || 4, "stroke-linejoin": "round", "stroke-linecap": "round", "stroke-dasharray": s.dash || null });
    if (c.endLabels !== false && n) {
      let last = -1;
      for (let i = n - 1; i >= 0; i--) if (ok(s.values[i]) && !(s.mask && !s.mask[i])) { last = i; break; }
      if (last >= 0) {
        const value = s.fmt && c.endValues !== false ? ` ${s.fmt(s.values[last])}` : "";
        labels.push({ y: Y(s.values[last]) + 5, text: s.label + value, color: s.color, dash: s.dash, strong: true });
      }
    }
  }
  if (n < 2) out += text((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2, "Start the run to draw this plot.", { "font-size": 17, "font-weight": 600, "text-anchor": "middle", fill: TEXT_DIM });
  // the time axis: a TEXT_DIM line on the floor of the plot
  out += tag("line", { x1: box.x0, x2: box.x1, y1: box.y1, y2: box.y1, stroke: TEXT_DIM, "stroke-width": 2, "stroke-linecap": "round" });
  const xt = niceTicks(0, c.tMax, c.xTicks || 6);
  xt.ticks.forEach((v, i) => {
    out += tag("line", { x1: X(v), x2: X(v), y1: box.y1, y2: box.y1 + 6, stroke: TEXT_DIM, "stroke-width": 2 });
    const last = i === xt.ticks.length - 1;
    out += text(X(v), box.y1 + 24, fmt(v, decimals(xt.step)) + (last ? " s" : ""), { "font-size": 13, "font-weight": 600, "text-anchor": "middle", fill: TEXT_DIM });
  });
  for (const l of spread(labels, 18, box.y0 - 4, box.y1 + 4)) {
    out += tag("line", { x1: c.labelX, x2: c.labelX + 16, y1: l.y - 5, y2: l.y - 5, stroke: l.color, "stroke-width": 4, "stroke-linecap": l.dash ? "butt" : "round", "stroke-dasharray": l.dash ? "6 4" : null });
    out += text(c.labelX + 22, l.y, l.text, { "font-size": 14, "font-weight": l.strong ? 800 : 600, fill: l.strong ? TEXT : TEXT_DIM });
  }
  return { svg: out, X, Y, box, tMax: c.tMax, series: c.series };
}

function timeMax(d) {
  const t = d.hist.t;
  const last = t.length ? t[t.length - 1] : 0;
  if (!d.free && ok(d.time_limit) && last <= d.time_limit) return d.time_limit;
  return niceRange(0, Math.max(60, last * 1.04), 6)[1];
}

function drawCharts(s, d) {
  const h = d.hist, t = h.t;
  const tMax = timeMax(d);
  // the discharge lines are drawn while air flows, and to the instant the compressor stops (a `stop` row,
  // see ui/instruments.py), so a line that ends at a cut-out ends at its true last value
  const flowing = h.comp_on.map((x, i) => x > 0.5 || (h.stop && h.stop[i] > 0.5));
  const maxOf = (...arrays) => Math.max(...arrays.flat().filter(ok));
  s.charts = [];

  // tank pressure with the switch band, the tool's pressure and (when shown) the settled pressure
  const sw = d.switch, Ptool = d.plant.tool_need, toolWord = d.plant.n_tools > 1 ? "tools need up to" : "tool needs";
  const P_hi = maxOf(h.P, h.P_settled || [], [sw.P_high, Ptool]);
  // the axis starts from a round number below the lowest pressure shown, not from zero, so a cycling tank
  // fills the plot height
  const P_lo = Math.min(...h.P.filter(ok), sw.P_low, Ptool);
  const [pLo, pHi] = niceRange(Math.max(0, P_lo * 0.92), P_hi * 1.04, 5);
  const pSeries = [{ label: "tank", values: h.P, color: TEXT, width: 5, fmt: (v) => `${fmt(v)} kPa` }];
  // pressure is not a temperature: its second series is a neutral dashed line (the colour scale is kept for
  // temperatures only)
  if (h.P_settled) pSeries.push({ label: "once cooled", values: h.P_settled, color: TEXT_DIM, width: 3, dash: "10 6", fmt: (v) => `${fmt(v)} kPa` });
  const lines = [
    { y: sw.P_high, label: `cut-out ${fmt(sw.P_high)}`, color: TEXT_DIM, width: 2, dash: "8 6" },
    { y: sw.P_low, label: `cut-in ${fmt(sw.P_low)}`, color: TEXT_DIM, width: 2, dash: "8 6" },
    { y: Ptool, label: `${toolWord} ${fmt(Ptool)}`, color: WARN, width: 2 },
  ];
  if (d.tank.P_relief <= pHi) lines.push({ y: d.tank.P_relief, label: `relief ${fmt(d.tank.P_relief)}`, color: DANGER, width: 2 });
  const cP = lineChart({ box: { x0: 70, x1: 1030, y0: 46, y1: 262 }, padL: 70, t, tMax, yLo: pLo, yHi: pHi, title: "Tank pressure, kPa (switch band and tool pressure as set now)",
    series: pSeries, lines, bands: [{ lo: sw.P_low, hi: sw.P_high }], labelX: 1044 });
  s.svgP.innerHTML = cP.svg + '<g class="hover"></g><rect class="hit"/>';
  s.charts.push({ svg: s.svgP, parts: [cP] });

  // temperatures in degrees C: the tank, the discharge T2 and the aftercooler exit T3 while air flows
  const tc = (arr) => arr.map((T) => (ok(T) ? T - K0 : null));
  const tank = tc(h.T), T2 = tc(h.T2), T3 = tc(h.T3);
  const room = d.room.T - K0;
  const noCooler = !d.aftercooler.fitted;      // then state 3 is state 2 and only T2 is drawn
  // each stream's line is coloured on the temperature scale at its latest value while air flows (as the air
  // on the game screen is), the tank in TEXT; each line is named by its state number on the scene
  const lastT = (arr) => { for (let i = arr.length - 1; i >= 0; i--) if (flowing[i] && ok(arr[i])) return arr[i] + K0; return null; };
  const streamColour = (arr) => { const T = lastT(arr); return T == null ? TEXT_DIM : tempColour(T); };
  const pl = d.plant, dis = pl.stages.length > 1 ? `stage 2 discharge, T${pl.discharge}` : `discharge, T${pl.discharge}`;
  const tSeries = [{ label: "tank", values: tank, color: TEXT, width: 4, fmt: (v) => `${fmt(v)}°C` },
    { label: dis, values: T2, color: streamColour(T2), width: 4, mask: flowing, fmt: (v) => `${fmt(v)}°C` }];
  if (!noCooler) tSeries.push({ label: `after the cooler, T${pl.cooled}`, values: T3, color: streamColour(T3), width: 4, mask: flowing, fmt: (v) => `${fmt(v)}°C` });
  const shownT = [tank, T2.filter((_, i) => flowing[i]), noCooler ? [] : T3.filter((_, i) => flowing[i]), [room]];
  const [tLo, tHi] = niceRange(Math.min(room, ...shownT.flat().filter(ok)) - 4, maxOf(...shownT) * 1.04 + 4, 5);
  const cT = lineChart({ box: { x0: 70, x1: 1030, y0: 46, y1: 252 }, padL: 70, t, tMax, yLo: tLo, yHi: tHi,
    title: "Temperature, °C (discharge lines only while air flows)", series: tSeries,
    lines: [{ y: room, label: `room ${fmt(room)}°C`, color: TEXT_DIM, width: 2, dash: "8 6" }], labelX: 1044 });
  s.svgT.innerHTML = cT.svg + '<g class="hover"></g><rect class="hit"/>';
  s.charts.push({ svg: s.svgT, parts: [cT] });

  // three small plots on one time axis each: mass in the tank, compressor power, the two mass flows
  const gs = (arr) => arr.map((x) => (ok(x) ? x * 1000 : null));
  const small = (i, title, series, yHi, dec, extra = {}) => lineChart({
    box: { x0: i * 414 + 48, x1: i * 414 + 300, y0: 46, y1: 214 }, padL: 48, t, tMax, yLo: 0, yHi, title, series,
    labelX: i * 414 + 308, xTicks: 3, yTicks: 4, yDecimals: dec, ...extra });
  const mHi = niceRange(0, Math.max(maxOf(h.m, [0.1]) * 1.08), 4)[1];
  const wHi = niceRange(0, maxOf(h.W_c, [0.1]) * 1.1, 4)[1];
  const fHi = niceRange(0, maxOf(gs(h.mdot_c), gs(h.mdot_tool), [d.compressor.mdot_rated * 1000, 1]) * 1.12, 4)[1];
  const cm = small(0, "Air in the tank, kg", [{ label: "", values: h.m, color: TEXT, fmt: (v) => `${fmt(v, 2)} kg` }], mHi, undefined, { endLabels: false });
  const cw = small(1, "Compressor shaft power, kW", [{ label: "", values: h.W_c, color: TEXT, fmt: (v) => `${fmt(v, 2)} kW` }], wHi, undefined, { endLabels: false });
  const cf = small(2, "Mass flow, g/s", [
    { label: "compressor", values: gs(h.mdot_c), color: TEXT, fmt: (v) => `${fmt(v, 1)} g/s` },
    { label: d.plant.n_tools > 1 ? "tools" : "tool", values: gs(h.mdot_tool), color: TEXT_DIM, width: 3, fmt: (v) => `${fmt(v, 1)} g/s` }], fHi, undefined, { endValues: false });
  s.svgS.innerHTML = cm.svg + cw.svg + cf.svg + '<g class="hover"></g><rect class="hit"/>';
  s.charts.push({ svg: s.svgS, parts: [cm, cw, cf] });

  for (const ch of s.charts) {
    const hit = ch.svg.querySelector("rect.hit");
    const vb = ch.svg.viewBox.baseVal;
    Object.entries({ x: 0, y: 0, width: vb.width, height: vb.height }).forEach(([k, v]) => hit.setAttribute(k, v));
  }
  if (s.hoverT !== null) drawHover(s);
}

// ---- the hover layer: one instant read off every plot at once
function nearestIndex(t, v) {
  let lo = 0, hi = t.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (t[mid] < v) lo = mid; else hi = mid; }
  return Math.abs(t[hi] - v) < Math.abs(t[lo] - v) ? hi : lo;
}

function drawHover(s) {
  const t = s.data.hist.t;
  for (const ch of s.charts) {
    const g = ch.svg.querySelector("g.hover");
    if (s.hoverT === null || t.length < 2) { g.innerHTML = ""; continue; }
    const i = nearestIndex(t, s.hoverT);
    let out = "";
    for (const p of ch.parts) {
      const x = p.X(t[i]);
      out += tag("line", { x1: x, x2: x, y1: p.box.y0 - 6, y2: p.box.y1, stroke: TEXT_DIM, "stroke-width": 2 });
      const rows = [`${fmt(t[i])} s`];
      for (const sr of p.series) {
        const v = sr.values[i];
        const shown = ok(v) && !(sr.mask && !sr.mask[i]);
        if (shown) out += tag("circle", { cx: x, cy: p.Y(v), r: 6, fill: sr.color, stroke: BG, "stroke-width": 2 });
        if (sr.fmt) rows.push(`${sr.label ? sr.label + " " : ""}${shown ? sr.fmt(v) : "no flow"}`);
      }
      const w = Math.max(...rows.map((r) => r.length)) * 7.6 + 24, hgt = rows.length * 19 + 14;
      const bx = x + 14 + w > p.box.x1 + 40 ? x - 14 - w : x + 14;
      out += tag("rect", { x: bx, y: p.box.y0 - 4, width: w, height: hgt, rx: 12, fill: SURFACE });
      rows.forEach((r, k) => { out += text(bx + 12, p.box.y0 + 15 + k * 19, r, { "font-size": 14, "font-weight": k ? 700 : 600, fill: k ? TEXT : TEXT_DIM }); });
    }
    g.innerHTML = out;
  }
}

function hookHover(s, svg) {
  const move = (e) => {
    const ch = s.charts.find((c) => c.svg === svg);
    if (!ch || s.data.hist.t.length < 2) return;
    const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const part = ch.parts.find((p) => pt.x >= p.box.x0 - 10 && pt.x <= p.box.x1 + 10) || null;
    const was = s.hoverT;
    s.hoverT = part ? clamp((pt.x - part.box.x0) / (part.box.x1 - part.box.x0), 0, 1) * part.tMax : null;
    if (s.hoverT !== was) drawHover(s);
  };
  svg.addEventListener("pointermove", move);
  svg.addEventListener("pointerleave", () => { s.hoverT = null; drawHover(s); });
}

// ------------------------------------------------------------------ steady flow next to transient, right now
function drawNow(s, d) {
  const st = d.states, comp = d.compressor, ac = d.aftercooler, tank = d.tank, r = d.rates;
  const flow = comp.on && comp.mdot > 0;
  const g = (x) => fmt(x * 1000, 1);

  // the parts, drawn as simple technical illustrations inside their dashed control-volume boundaries. Colour
  // is temperature where air is shown (from the model's states); everything else is metal.
  const M = METAL;
  const airT2 = flow ? tempColour(st["2"].T) : STILL_AIR;
  let blocks = "";
  // compressor: flywheel, crankcase, finned cylinder cut away to show the piston, head
  blocks += tag("circle", { cx: 168, cy: 226, r: 26, fill: M.iron_dark }) + tag("circle", { cx: 168, cy: 226, r: 19, fill: BG })
    + [0, 60, 120].map((a) => tag("line", { x1: 168, y1: 207, x2: 168, y2: 245, stroke: M.iron, "stroke-width": 5, transform: `rotate(${a} 168 226)` })).join("")
    + tag("circle", { cx: 168, cy: 226, r: 5, fill: M.steel_light })
    + tag("rect", { x: 182, y: 206, width: 78, height: 46, rx: 8, fill: M.iron })
    + [146, 156, 166, 176, 186, 196].map((y) => tag("rect", { x: 182, y, width: 76, height: 4, rx: 2, fill: M.alu })).join("")
    + tag("rect", { x: 196, y: 138, width: 50, height: 70, fill: M.iron })
    + tag("rect", { x: 205, y: 140, width: 32, height: 66, fill: BG })
    + tag("rect", { x: 205, y: 140, width: 32, height: 30, fill: airT2 })
    + tag("rect", { x: 206, y: 170, width: 30, height: 20, rx: 2, fill: M.steel_light })
    + tag("line", { x1: 221, y1: 184, x2: 221, y2: 226, stroke: M.steel, "stroke-width": 6, "stroke-linecap": "round" })
    + tag("rect", { x: 190, y: 124, width: 62, height: 16, rx: 4, fill: M.iron });
  if (ac.fitted) {
    // finned-tube aftercooler: four tube passes between headers, the air in them going from the
    // discharge temperature to the exit temperature; a fan in its shroud above. Bypassed: no air in the tubes.
    const live = ac.on && flow;
    const t = [0, 1, 2, 3].map((k) => (live ? tempColour(st["2"].T + (st["3"].T - st["2"].T) * k / 3) : STILL_AIR));
    blocks += tag("rect", { x: 450, y: 144, width: 12, height: 104, rx: 3, fill: M.steel })
      + tag("rect", { x: 548, y: 144, width: 12, height: 104, rx: 3, fill: M.steel })
      + tag("rect", { x: 462, y: 146, width: 86, height: 100, fill: M.iron_dark })
      + Array.from({ length: 21 }, (_, k) => tag("rect", { x: 464 + k * 4, y: 146, width: 1.6, height: 100, fill: M.alu })).join("")
      + [160, 184, 208, 232].map((y, k) => tag("rect", { x: 458, y: y - 5, width: 94, height: 10, rx: 5, fill: M.steel_dark })
        + tag("line", { x1: 462, x2: 548, y1: y, y2: y, stroke: t[k], "stroke-width": 4, "stroke-linecap": "round" })).join("")
      + tag("circle", { cx: 505, cy: 112, r: 26, fill: M.iron_dark }) + tag("circle", { cx: 505, cy: 112, r: 21, fill: BG })
      + [0, 72, 144, 216, 288].map((a) => tag("ellipse", { cx: 505, cy: 100, rx: 5, ry: 11, fill: live ? M.steel : RULE, transform: `rotate(${a} 505 112)` })).join("")
      + tag("rect", { x: 500, y: 138, width: 10, height: 8, fill: M.iron_dark });
  } else {
    blocks += tag("rect", { x: 450, y: 144, width: 110, height: 104, rx: 12, fill: "none", stroke: RULE, "stroke-width": 2, "stroke-dasharray": "6 6" });
  }
  // the tank: a welded vessel with dished heads, cut away so the fill height shows pressure (up to the
  // relief setting) and its colour temperature; a gauge on top whose needle turns with the same ratio
  const frac = clamp(tank.P / tank.P_relief, 0, 1);
  const fillH = 190 * frac;
  const ang = -120 + 240 * frac;
  blocks += tag("rect", { x: 850, y: 104, width: 100, height: 224, rx: 46, fill: M.paint_lit })
    + tag("rect", { x: 866, y: 120, width: 68, height: 190, rx: 28, fill: BG })
    + tag("rect", { x: 866, y: 310 - fillH, width: 68, height: fillH, rx: Math.min(28, fillH / 2), fill: tempColour(tank.T) })
    + tag("rect", { x: 858, y: 326, width: 14, height: 14, fill: M.iron_dark }) + tag("rect", { x: 928, y: 326, width: 14, height: 14, fill: M.iron_dark })
    + tag("rect", { x: 896, y: 98, width: 8, height: 8, fill: M.steel })
    + tag("circle", { cx: 900, cy: 90, r: 11, fill: M.steel_light }) + tag("circle", { cx: 900, cy: 90, r: 8.5, fill: TEXT })
    + tag("line", { x1: 900, y1: 90, x2: 900, y2: 83, stroke: DANGER, "stroke-width": 2.5, "stroke-linecap": "round", transform: `rotate(${ang.toFixed(1)} 900 90)` });
  // dashed control-volume boundaries: two steady-flow devices and the transient tank
  const cv = (x, y, w, h) => tag("rect", { x, y, width: w, height: h, rx: 16, fill: "none", stroke: TEXT_DIM, "stroke-width": 2, "stroke-dasharray": "10 7" });
  blocks += cv(136, 108, 140, 156) + (ac.fitted ? cv(438, 80, 134, 182) : "") + cv(836, 72, 128, 282);
  // state markers on the pipe, numbered as on the scene (no cooler: the discharge goes straight to the tank)
  const P = d.plant;
  [[80, P.intake], [360, P.discharge], ...(ac.fitted ? [[705, P.cooled]] : [])].forEach(([x, n]) => {
    blocks += tag("circle", { cx: x, cy: 196, r: 15, fill: SURFACE }) + text(x, 202, n, { "font-size": 16, "font-weight": 800, "text-anchor": "middle" });
  });
  s.root.querySelector("#now-blocks").innerHTML = blocks;

  // numbers beside the things they describe
  let tx = "";
  // the panel refreshes about once a second, so it names the instant it shows
  const when = d.phase === "finished" ? "at the end" : `at ${clockText(d.t)}`;
  tx += text(0, 30, `Steady flow, ${when}`, { "font-size": 30, "font-weight": 900 });
  tx += text(0, 58, "Compressor and aftercooler: what goes in comes out, nothing is stored", { "font-size": 16, "font-weight": 500, fill: TEXT_DIM });
  tx += text(790, 30, `Transient, ${when}`, { "font-size": 30, "font-weight": 900 });
  tx += text(790, 58, "The tank: its mass and energy change", { "font-size": 16, "font-weight": 500, fill: TEXT_DIM });
  const stateLabel = (x, T, P, live) => {
    tx += text(x, 160, live ? degC(T) : "no flow", { "font-size": live ? 24 : 16, "font-weight": 800, "text-anchor": "middle" });
    tx += text(x, 238, live ? `${fmt(P)} kPa` : "", { "font-size": 15, "font-weight": 600, "text-anchor": "middle", fill: TEXT_DIM });
  };
  stateLabel(80, st["1"].T, st["1"].P, true);
  stateLabel(360, st["2"].T, st["2"].P, flow);
  if (ac.fitted) stateLabel(705, st["3"].T, st["3"].P, flow);

  const two = P.stages.length > 1;
  tx += text(215, 286, two ? "Two-stage compressor" : "Compressor", { "font-size": 19, "font-weight": 800, "text-anchor": "middle" });
  if (flow && two) {
    // each stage's shaft power, then stage 1's discharge and what the intercooler between them removes
    const icLine = !P.ic.fitted ? "no intercooler" : !P.ic.on ? "intercooler bypassed" : `intercooler ${fmt(P.ic.Q, 2)} kW out`;
    tx += text(215, 310, `${P.stages.map((sg) => fmt(sg.W, 2)).join(" + ")} kW shaft power in`, { "font-size": 15, "font-weight": 600, "text-anchor": "middle" });
    tx += text(215, 331, `stage 1 out ${degC(P.stages[0].T_out)}, ${icLine}`, { "font-size": 15, "font-weight": 600, "text-anchor": "middle" });
  } else if (flow) {
    tx += rich(215, 310, `${fmt(comp.W, 2)} kW shaft power in`, { "font-size": 15, "font-weight": 600, "text-anchor": "middle" });
    tx += rich(215, 331, `η ${fmt(comp.eta, 2)}, isentropic exit T${"<tspan baseline-shift='sub' font-size='72%'>2s</tspan>"} ${esc(degC(st["2"].T2s))}`, { "font-size": 15, "font-weight": 600, "text-anchor": "middle" });
  } else {
    tx += text(215, 310, `off (η ${fmt(comp.eta, 2)})`, { "font-size": 15, "font-weight": 600, "text-anchor": "middle" });
  }
  tx += text(505, 286, "Aftercooler", { "font-size": 19, "font-weight": 800, "text-anchor": "middle" });
  const acLine = !ac.fitted ? "none fitted" : !ac.on ? "bypassed" : flow ? `${fmt(ac.Q, 2)} kW heat removed` : "no flow";
  tx += text(505, 310, acLine, { "font-size": 15, "font-weight": 600, "text-anchor": "middle" });
  if (ac.fitted && ac.on) tx += text(505, 331, `exit set to ${degC(ac.T_set)}`, { "font-size": 15, "font-weight": 600, "text-anchor": "middle" });

  const steady = flow
    ? ac.fitted
      ? `${g(d.flows.intake)} g/s in = ${g(d.flows.discharge)} g/s out of the compressor = ${g(d.flows.to_tank)} g/s out of the aftercooler: dm/dt = 0 and dE/dt = 0 in each.`
      : `${g(d.flows.intake)} g/s in = ${g(d.flows.discharge)} g/s out of the compressor, straight into the tank: dm/dt = 0 and dE/dt = 0 in the compressor.`
    : `Compressor off: nothing flows through the steady-flow devices, so the states after the compressor do not exist right now.`;
  tx += text(0, 386, steady, { "font-size": 17, "font-weight": 700 });

  // the transient tank: its state and its rates of change, built from the terms that make them up
  const x = 978;
  tx += text(x, 118, `${fmt(tank.P)} kPa`, { "font-size": 34, "font-weight": 900 });
  tx += text(x, 144, `${degC(tank.T)}, ${fmt(tank.m, 3)} kg`, { "font-size": 17, "font-weight": 700 });
  tx += rich(x, 196, `dm/dt ${esc(signed(r.dm_dt * 1000, 2))} g/s`, { "font-size": 25, "font-weight": 900 });
  tx += text(x, 218, `${fmt(r.m_in * 1000, 2)} in, ${fmt(r.m_out * 1000, 2)} out`, { "font-size": 14, "font-weight": 600 });
  tx += rich(x, 268, `dU/dt ${esc(signed(r.dU_dt, 2))} kW`, { "font-size": 25, "font-weight": 900 });
  tx += text(x, 290, `air in ${signed(r.H_in, 2)}, air out ${signed(-r.H_out, 2)}`, { "font-size": 14, "font-weight": 600 });
  tx += text(x, 309, `wall ${signed(-r.Q_loss, 2)} kW`, { "font-size": 14, "font-weight": 600 });
  const tiny = 1e-7;                // kg/s: below this the tank is neither filling nor emptying
  const storing = r.dm_dt > tiny ? "Storing air: in is more than out." : r.dm_dt < -tiny ? "Giving up air: out is more than in."
    : r.m_in > 0 || r.m_out > 0 ? "In equals out: the tank holds steady." : "Nothing in or out at this instant.";
  tx += text(x, 340, storing, { "font-size": 14, "font-weight": 600 });
  s.root.querySelector("#now-text").innerHTML = tx;

  // the air dots: colour is temperature, speed is mass flow; grey and still when nothing flows or paused
  const rate = d.paused || !flow ? 0 : clamp(comp.mdot / FLOW_REF, 0.15, 4);
  [["air-a", st["1"].T], ["air-b", st["2"].T], ["air-c", st["3"].T]].forEach(([id, T]) => {
    const el = s.root.querySelector("#" + id);
    el.setAttribute("stroke", flow ? tempColour(T) : STILL_AIR);
    const anim = el.getAnimations ? el.getAnimations()[0] : null;
    if (anim && anim.playbackRate !== rate) anim.updatePlaybackRate(rate);
  });
}

// ------------------------------------------------------------------ the balances since the start
// Two stacked bars on one scale: what came in, and where it went. A term that turned negative (the tank
// drained, or the room heated a cold tank) is moved to the other side under a name that says so.
function stackBar(y, h, segs, scale) {
  let out = "", x = 0, lx = 0, ly = y + h + 30;
  const placed = [], rowLabels = [];   // [left, right] of the labels on the rows above, and on this row
  for (const sg of segs) {
    const w = sg.v * scale;
    if (w > 0.5) out += tag("rect", { x, y, width: Math.max(0.5, w - 2), height: h, rx: 6, fill: sg.color });
    const width = Math.max(sg.plain.length * 6.8, sg.value.length * 9) + 24;
    if (w >= width) {
      // the label fits inside its segment: BG lettering on the light fills, TEXT on the dark ones
      const ink = LIGHT_FILLS.has(sg.color) ? BG : TEXT;
      out += rich(x + 12, y + h / 2 - 3, sg.name, { "font-size": 14, "font-weight": 600, style: `fill:${ink}` });
      out += text(x + 12, y + h / 2 + 17, sg.value, { "font-size": 16, "font-weight": 800, style: `fill:${ink}` });
    } else {
      // otherwise under the bar, on a leader line dropped from the middle of its segment: a swatch of the
      // segment's colour, its name and its value. Labels that would collide move along the row, or down to
      // a new row. A leader that would drop through a label on a row above goes round it on the left: along
      // just under the bar, down left of that label, then across to its own swatch.
      const kw = sg.plain.length * 6.8 + sg.value.length * 9 + 56;
      const mid = x + w / 2;
      let at = clamp(mid - 12, lx, Math.max(lx, BAR_W - kw));
      if (at + kw > BAR_W && lx > 0) {
        placed.push(...rowLabels); rowLabels.length = 0;
        lx = 0; ly += 28; at = clamp(mid - 12, 0, Math.max(0, BAR_W - kw));
      }
      let xr = mid;
      for (let guard = 0; guard < placed.length; guard++) {
        const hit = placed.find(([l, r]) => xr >= l - 6 && xr <= r + 6);
        if (!hit) break;
        xr = Math.max(2, hit[0] - 12);
      }
      const d = xr === mid ? `M${mid} ${y + h + 2}V${ly - 16}H${at + 8}`
        : `M${mid} ${y + h + 2}V${y + h + 8}H${xr}V${ly - 16}H${at + 8}`;
      out += tag("path", { d, fill: "none", stroke: TEXT_DIM, "stroke-width": 2 });
      rowLabels.push([at, at + kw]);
      out += tag("rect", { x: at, y: ly - 13, width: 16, height: 16, rx: 4, fill: sg.color });
      out += rich(at + 24, ly, `${sg.name}  <tspan font-weight="800" font-size="16">${esc(sg.value)}</tspan>`, { "font-size": 14, "font-weight": 600 });
      lx = at + kw;
    }
    x += w;
  }
  return { svg: out, width: x };
}

function drawBalance(s, d) {
  const T = d.totals, B = d.balances;
  const terms = (list) => {
    const left = [], right = [];
    for (const tm of list) {
      if (!ok(tm.v) || Math.abs(tm.v) < 1e-12) continue;
      if (tm.v > 0) (tm.side === "in" ? left : right).push(tm);
      else if (tm.neg)        // a term that cannot turn negative (W_c, Q_ac, E_out, masses) is never moved
        (tm.side === "in" ? right : left).push({ ...tm, v: Math.abs(tm.v), name: tm.neg, plain: tm.negPlain, color: tm.negColor || tm.color });
    }
    return [left, right];
  };
  const kJ = (v) => `${fmt(v, 1)} kJ`;
  const kg = (v) => `${fmt(v, 3)} kg`;
  const energy = terms([
    // segments are told apart by tone step and by the name written in or under each one, not by hue
    { side: "in", v: T.W_c, color: TEXT, name: `Shaft work, ${sub("W", "c")}`, plain: "Shaft work, Wc" },
    { side: "in", v: T.H_in, color: TEXT_DIM, name: `Enthalpy of the air drawn in, ${sub("m", "in")}${sub("h", "1")}`, plain: "Enthalpy of the air drawn in, m_in h1" },
    { side: "out", v: T.dU, color: TEXT, name: "Stored in the tank, ΔU", plain: "Stored in the tank, dU",
      neg: "Drawn from the tank's store, −ΔU", negPlain: "Drawn from the tank's store, -dU", negColor: RULE },
    { side: "out", v: T.Q_ac, color: TEXT_DIM, name: `Removed by the aftercooler, ${sub("Q", "ac")}`, plain: "Removed by the aftercooler, Qac" },
    { side: "out", v: T.Q_ic, color: METAL.steel_dark, name: `Removed by the intercooler, ${sub("Q", "ic")}`, plain: "Removed by the intercooler, Qic" },
    { side: "out", v: T.Q_loss, color: RULE, name: `Lost through the tank wall, ${sub("Q", "loss")}`, plain: "Lost through the tank wall, Qloss",
      neg: `Gained through the tank wall, −${sub("Q", "loss")}`, negPlain: "Gained through the tank wall, -Qloss" },
    { side: "out", v: T.E_out, color: METAL.steel, name: `Carried out with the air, ${sub("E", "out")}`, plain: "Carried out with the air, Eout" },
  ]);
  const mass = terms([
    { side: "in", v: T.m_in, color: TEXT_DIM, name: `Delivered by the compressor, ${sub("m", "in")}`, plain: "Delivered by the compressor, m_in" },
    { side: "out", v: T.dm, color: TEXT, name: "Stored in the tank, Δm", plain: "Stored in the tank, dm",
      neg: "Drawn from the tank, −Δm", negPlain: "Drawn from the tank, -dm", negColor: RULE },
    { side: "out", v: T.m_tool, color: METAL.steel, name: d.plant.n_tools > 1 ? "Used by the tools" : "Used by the tool",
      plain: d.plant.n_tools > 1 ? "Used by the tools" : "Used by the tool" },
    { side: "out", v: T.m_relief, color: DANGER, name: "Vented by the relief valve", plain: "Vented by the relief valve" },
  ]);
  const sum = (a) => a.reduce((x, y) => x + y.v, 0);
  let out = "";
  const pair = (y0, sides, unitFmt, h, titleIn, titleOut, res, rel, resUnit, emptyText) => {
    const [L, R] = sides;
    const total = Math.max(sum(L), sum(R));
    out += text(0, y0, titleIn, { "font-size": 17, "font-weight": 800 });
    if (!(total > 0)) {
      out += text(0, y0 + 34, emptyText, { "font-size": 17, "font-weight": 600 });
      return [0, 0];
    }
    const scale = BAR_W / total;
    const a = stackBar(y0 + 12, h, L.map((x) => ({ ...x, value: unitFmt(x.v) })), scale);
    const yb = y0 + 12 + h + 92;
    out += a.svg + text(0, yb, titleOut, { "font-size": 17, "font-weight": 800 });
    const b = stackBar(yb + 12, h, R.map((x) => ({ ...x, value: unitFmt(x.v) })), scale);
    out += b.svg;
    // the residual: what the two sides miss each other by
    const rx = 1000;
    out += text(rx, y0 + 4, "Residual, in minus out", { "font-size": 15, "font-weight": 700, fill: TEXT_DIM });
    out += rich(rx, y0 + 42, `${sci(res)} ${resUnit}`, { "font-size": 28, "font-weight": 900 });
    out += rich(rx, y0 + 66, `relative ${sci(rel)}`, { "font-size": 15, "font-weight": 600, fill: TEXT_DIM });
    return [a.width, b.width];
  };
  const ew = pair(18, energy, kJ, 58, "Energy in", "Where it went", B.energy_res, B.energy_rel, "kJ", "Nothing has moved yet: start the run.");
  const mw = pair(380, mass, kg, 52, "Mass in", "Where it went", B.mass_res, B.mass_rel, "kg", "No air has moved yet.");
  s.svgB.innerHTML = out;
  Object.assign(s.root.querySelector("#ins").dataset, {
    energyIn: sum(energy[0]), energyOut: sum(energy[1]), energyLeftPx: ew[0], energyRightPx: ew[1],
    massLeftPx: mw[0], massRightPx: mw[1], energyRel: B.energy_rel, massRel: B.mass_rel,
  });
}

// ------------------------------------------------------------------ wiring
function mount(root) {
  const s = { root, data: null, charts: [], hoverT: null, updates: 0 };
  s.svgP = root.querySelector("#ch-P");
  s.svgT = root.querySelector("#ch-T");
  s.svgS = root.querySelector("#ch-S");
  s.svgB = root.querySelector("#bal");
  [s.svgP, s.svgT, s.svgS].forEach((svg) => hookHover(s, svg));
  return s;
}

function apply(s, d) {
  s.data = d;
  s.updates += 1;
  drawNow(s, d);
  drawCharts(s, d);
  drawBalance(s, d);
  const h = d.hist;
  Object.assign(s.root.querySelector("#ins").dataset, {
    phase: d.phase, t: d.t, n: h.t.length, updates: s.updates, settled: h.P_settled ? "shown" : "hidden",
    lastP: h.P.length ? h.P[h.P.length - 1] : "",
  });
}

export default function (component) {
  const { data, parentElement } = component;
  let s = instances.get(parentElement);
  if (!s) {
    s = mount(parentElement);
    instances.set(parentElement, s);
  }
  if (data) apply(s, data);
}
