// Shop Air live scene (st.components.v2, no build step). Python sends `data` about five times a second:
//   v        airlab.game.Session.view(), the single source of every number drawn here
//   shop     the catalog per slot with what each option would cost (computed by airlab.catalog)
//   art      catalog facts the drawing needs: tank volumes and length/diameter ratio, the ratio of specific
//            heats k (airlab.properties.K), all read from airlab at run time
//   trace    tank pressure history (t, P) for the trace on the floor
//   replay   Predict the Sag only: the fast-forwarded cooling, played back after the prediction
//   seq, ack, paused, speed, speeds, free, part_slots, msg   (see ui/play.py)
// Nothing here computes thermodynamics: values are only formatted, positioned, coloured and tweened.
//
// Streamlit calls the default export again on every data change with the same parentElement (the shadow
// root) and without re-inserting the HTML, so the first call builds the instance (listeners, animation
// loop) and keeps it in a WeakMap; later calls only hand it the new data. The machines are drawn once per
// layout and equipment choice (both fixed while a run plays), so the DOM never changes during a run; between
// updates the animation loop moves the mechanism and tweens the GEOMETRY (fill level and colour, the gauge
// needle, the clock's seconds). Every number written as text comes from the newest snapshot, so two labels
// never disagree about one quantity.
//
// The mechanism animation is an illustration. Its speed is proportional to the mass flow through the part
// (and rises with the game speed, capped so the parts stay readable), its colours are the model's
// temperatures, and the compressor's discharge valve opens at the point of the stroke set by the stage's
// pressure ratio. It shows no number the model does not compute. It stops while paused, and it does not move
// at all for a viewer who asks the system for reduced motion.
//
// The scene is also the clock: it sends a "tick" trigger (which re-runs Python's _live fragment) d.tick_ms
// after the previous answer arrived, never while one is outstanding, and again only when an answer looks
// lost: after TICK_RETRY_MS, or three times the slowest recent answer if that is longer, doubling after each
// unanswered retry up to TICK_RETRY_MAX_MS. A new tick interrupts a run that is still working, so a retry
// that came too soon would keep cancelling slow answers (a large plant at high speed on a busy server, which
// froze the screen for up to half a minute); with the wait set by the answers, a slow server only lowers
// the update rate (see ui/play.py).
//
// Player actions go to Python through a durable outbox: each event gets an increasing id and the list of
// unacknowledged events is the component state "events". Python applies the ids it has not seen and
// echoes the newest as data.ack; the outbox then drops them. A lost message is repaired by the next one.

const instances = new WeakMap();
// Module scope survives a remount (the module is cached by content hash), so a remount caused by a full
// app rerun resumes the animation phase, the last values, the event ids, the open pop-out and whether the
// player has opened a part yet (the build tip then stays away for the rest of the page's life).
const memory = { eventId: 0, motion: null, target: null, open: null, tipDone: false };

const WORLD_W = 1440, WORLD_H = 900;
// The interface palette, the illustration's metal tones and the temperature scale come from ui/theme.py:
// ui/play.py writes them in for the three placeholders below when it loads this file, so the scene, the
// instruments, the plots and the colour key on How it works use the very same values.
const PAL = __PALETTE__;
const METAL = __METAL__;
const TEMP_SCALE = __TEMP_SCALE__;
const C = {
  bg: PAL.bg, raised: PAL.bg_raised, surface: PAL.surface, rule: PAL.rule, text: PAL.text, dim: PAL.text_dim,
  cool: PAL.cool, warm: PAL.warm, hot: PAL.hot, ok: PAL.ok, warn: PAL.warn, danger: PAL.danger,
};
// Illustration metal tones: neutral greys only, so that every colour that is not grey means a temperature
// (the air) or a state (a warning).
const M = {
  iron: METAL.iron, ironLit: METAL.iron_lit, ironDark: METAL.iron_dark,
  steel: METAL.steel, steelDark: METAL.steel_dark, steelLit: METAL.steel_light,
  alu: METAL.alu, aluDark: METAL.alu_dark,
  paint: METAL.paint, paintLit: METAL.paint_lit, paintDark: METAL.paint_dark,
  rubber: METAL.rubber_dark, rubberLit: METAL.rubber, cut: METAL.cut, composite: METAL.composite,
  compositeLit: METAL.composite_lit, face: METAL.face,
};
const STILL_AIR = C.dim;         // particles in a pipe with no flow: no temperature is claimed for them
const FLOW_REF = 0.003;          // kg/s that moves the air and the mechanism at their base speed
const BASE_HZ = 1.1;             // crank revolutions per second at FLOW_REF (illustrative)
const AIR_SPEED = 70;            // world units per second of the air particles at FLOW_REF
const HEAT_REF = 0.5;            // kW that moves the heat waves at their base speed
const REPLAY_MS = 4000;          // length of the Predict the Sag cooling playback
const TICK_RETRY_MS = 1000;      // ask for the next step again if no answer came back within this time ...
const TICK_RETRY_MAX_MS = 12000; // ... or within three times the slowest recent answer, never longer than this
const STEADY_FLOW = 0.00005;     // kg/s (0.05 g/s): a net flow into the tank this small reads as holding steady
const CONFIRM_MS = 4000;         // how long "Leave this run?" waits for the second click on Menu
const FLOOR_Y = 680;             // world y of the shop floor the equipment stands on
const TANK_PX_PER_M = 205;       // drawing scale of the receivers (true proportions from the catalog)
const TRANSPORT_TOP = 786;       // world y above which pop-outs, badges and banners must stay

const lerp = (a, b, f) => a + (b - a) * f;
const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const reducedMotion = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

// ---- temperature to colour: the interface's temperature scale (theme.TEMP_SCALE: COOL at 20°C and below,
// WARM at 150°C, HOT at 300°C and above), blended in OKLab between its anchors so the steps are even.
const [[T_COOL], [T_WARM], [T_HOT]] = TEMP_SCALE;
const hex2rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
const toLin = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const toSrgb = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055);
function oklab(hex) {
  const [r, g, b] = hex2rgb(hex).map(toLin);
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
const LAB = TEMP_SCALE.map(([, hex]) => oklab(hex));
function tempColour(T) {
  if (!(T > T_COOL)) return TEMP_SCALE[0][1];
  if (T >= T_HOT) return TEMP_SCALE[2][1];
  const [a, b, f] = T < T_WARM ? [LAB[0], LAB[1], (T - T_COOL) / (T_WARM - T_COOL)] : [LAB[1], LAB[2], (T - T_WARM) / (T_HOT - T_WARM)];
  return fromOklab(a.map((x, i) => lerp(x, b[i], f)));
}

// ---- number formatting (units as the engine gives them: kPa abs, K, kg, kg/s, kW, $, s)
const fmt = {
  kpa: (p) => (p == null ? "-" : `${Math.round(p)} kPa`),
  c: (T) => (T == null ? "-" : `${Math.round(T - 273.15)}°C`),
  gps: (m) => `${(m * 1000).toFixed(1)} g/s`,
  kw: (q) => `${Math.abs(q).toFixed(2)} kW`,
  money: (x) => (x == null ? "-" : `$${Math.round(x).toLocaleString("en-US")}`),
  cents: (x) => `$${x.toFixed(2)}`,
  left: (t) => (t < 1 ? "under 1 s" : `about ${Math.round(t)} s`),     // a forecast never reads "0 s"
  clock: (s) => {
    s = Math.max(0, Math.floor(s || 0));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
  },
};
// an objective's value in its own unit (temperatures, which the engine keeps in K, in °C like the scene)
function quantity(x, unit) {
  if (x == null) return "";
  if (unit === "K") return fmt.c(x);
  const d = { kg: 2, "%": 1, "starts/h": 1 }[unit] ?? 0;
  return `${x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d })} ${unit}`;
}
// a limit and its unit ("≥ 735 kPa") never break across lines
const symbols = (s) => String(s).replace(/>=/g, "≥").replace(/<=/g, "≤")
  .replace(/([≥≤]) ([\d.,]+) ([^\s,;)]+)/g, "$1 $2 $3");
// catalog names to a main line and a detail line: "2.0 g/s (3.5 CFM)" -> "2.0 g/s" / "3.5 CFM"
const tidy = (s) => s.replace(/\beta (\d)/, "η $1").replace(/(\d) C\b/, "$1°C");
function splitName(name) {
  const m = name.match(/^(.*?) \((.*)\)$/) || name.match(/^(.*?), (.*)$/);
  return m ? [tidy(m[1]), tidy(m[2])] : [tidy(name), ""];
}

// Archivo is linked from the main document: @font-face inside a shadow root is ignored.
function ensureFont() {
  if (document.getElementById("shop-air-font")) return;
  const link = document.createElement("link");
  link.id = "shop-air-font";
  link.rel = "stylesheet";
  link.href = "https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,100..900&display=swap";
  document.head.appendChild(link);
}

// ---- icons used in the HUD and the warnings
const ICONS = {
  passed: `<svg viewBox="0 0 18 18"><circle cx="9" cy="9" r="9" fill="${C.ok}"/><path d="M5 9.5l3 3l5-6" fill="none" stroke="${C.bg}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  pending: `<svg viewBox="0 0 18 18"><circle cx="9" cy="9" r="7.3" fill="none" stroke="${C.dim}" stroke-width="2.6"/></svg>`,
  failed: `<svg viewBox="0 0 18 18"><circle cx="9" cy="9" r="9" fill="${C.danger}"/><path d="M6 6l6 6M12 6l-6 6" stroke="${C.bg}" stroke-width="2.4" stroke-linecap="round"/></svg>`,
  limit: `<svg class="icon" viewBox="0 0 44 44"><circle cx="22" cy="22" r="19" fill="none" stroke="${C.danger}" stroke-width="5"/><path d="M22 12v14" stroke="${C.danger}" stroke-width="5" stroke-linecap="round"/><circle cx="22" cy="32" r="3.2" fill="${C.danger}"/></svg>`,
  forecast: `<svg class="icon" viewBox="0 0 44 44"><circle cx="22" cy="22" r="19" fill="none" stroke="${C.warn}" stroke-width="5"/><path d="M22 12v11l7 5" fill="none" stroke="${C.warn}" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  close: `<svg viewBox="0 0 20 20" width="20" height="20"><path d="M5 5l10 10M15 5l-10 10" stroke="currentColor" stroke-width="3" stroke-linecap="round"/></svg>`,
};

// =========================================================================================== the plant model
// The engine describes the plant as parts (airlab.game.plant_view, in Session.view() for every mode):
//   v.layout  stages (1 or 2), intercooler (null, "none", "std", "hp"), aftercooler (null or a cooler key),
//             tanks [{key, wall}], regulator (bool), tools [{index, key, name}], and the numbered state points
//             along the air's path, points [{id, role, label}] (roles: intake, compressor_out or stage_1_out,
//             intercooler_out, stage_2_out, aftercooler_out, tank, regulator_out; only those that exist)
//   v.rated   each part's catalog attributes: compressor {name, eta, mdot, stages, price}, intercooler and
//             aftercooler {name, T_set, price}, tanks [{V, wall_name, UA, price}], tank_total, regulator,
//             tools [{name, demand, P_min, price}], relief
//   v.live    points {id: {P, T, mdot}} and devices {stage_1, stage_2: {W, P_in, P_out, T_in, T_out, running},
//             intercooler, aftercooler: {Q, on, T_set}, tank, regulator: {P_set, P_in, P_out},
//             tool_1..3: {open, demand, flow, P_min, starved}, relief: {open, flow, P_set}}
// plantModel is the one adapter from the payload to the drawing (a renamed view key changes only here).
// objects merged key by key (the test preview's values over the view); arrays and numbers are replaced
function merged(a, b) {
  if (!b || typeof b !== "object" || Array.isArray(b) || !a || typeof a !== "object" || Array.isArray(a)) return b === undefined ? a : b;
  const out = { ...a };
  for (const k of Object.keys(b)) out[k] = merged(a[k], b[k]);
  return out;
}
function plantModel(d) {
  const v = d.v, lay = v.layout, rated = v.rated, live = v.live, dev = live.devices;
  const two = lay.stages === 2;
  const L = {
    stages: two ? 2 : 1, intercooler: two ? lay.intercooler || "none" : null, aftercooler: lay.aftercooler || "none",
    tanks: (lay.tanks || []).slice(0, 2).map((t) => ({ tank: t.key, wall: t.wall })),
    regulator: !!lay.regulator, tools: (lay.tools || [{}]).slice(0, 3).map((t) => ({ name: t.name, key: t.key })),
  };
  // numbered state points with their live values
  const points = (lay.points || []).map((p) => ({ id: String(p.id), role: p.role, label: p.label, ...(live.points[p.id] || {}) }));
  const at = (role) => points.find((p) => p.role === role);
  const stages = [1, 2].map((i) => dev[`stage_${i}`]).filter(Boolean);
  const running = stages.length ? !!stages[0].running : !!v.compressor.on;
  const disLast = at(two ? "stage_2_out" : "compressor_out");
  const intoTank = at("aftercooler_out") || disLast;
  const tank = at("tank");
  const ac = { fitted: L.aftercooler !== "none", kind: L.aftercooler, on: !!(dev.aftercooler && dev.aftercooler.on),
    Q: dev.aftercooler ? dev.aftercooler.Q : 0, T_set: rated.aftercooler ? rated.aftercooler.T_set : null };
  const ic = two ? { fitted: L.intercooler !== "none", kind: L.intercooler, on: !!(dev.intercooler && dev.intercooler.on),
    Q: dev.intercooler ? dev.intercooler.Q : 0, T_set: rated.intercooler ? rated.intercooler.T_set : null } : null;
  const reg = L.regulator ? { ...(dev.regulator || {}) } : null;
  const tools = L.tools.map((t, i) => {
    const r = (rated.tools || [])[i] || {}, lv = dev[`tool_${i + 1}`] || {};
    return { name: t.name || r.name || "Tool", open: !!lv.open, demand: lv.demand ?? r.demand ?? 0, flow: lv.flow || 0,
      P_required: lv.P_min ?? r.P_min, starved: !!lv.starved };
  });
  const mdot = (p) => (p && p.mdot) || 0;
  const flows = { intake: mdot(at("intake")), ic: mdot(at("stage_1_out")), discharge: mdot(disLast),
    cooler: ac.fitted && ac.on ? mdot(disLast) : 0, bypass: ac.fitted && !ac.on ? mdot(disLast) : 0,
    to_tank: mdot(intoTank), to_tool: tools.reduce((a, t) => a + t.flow, 0), none: 0 };
  tools.forEach((t, i) => { flows["tool" + i] = t.flow; });
  const W = stages.reduce((a, sg) => a + (sg.W || 0), 0);
  return { layout: L, two, points, at, stages, running, ac, ic, reg, tools, flows, W, tank, intoTank, disLast,
    rated, build: { size: rated.compressor.size || v.build.size, grade: rated.compressor.grade || v.build.grade } };
}

// =========================================================================================== geometry
// Every coordinate of the scene comes from here: one pass from the layout to the parts' boxes, the pipe
// runs, the state points and the caption anchors. The parts are packed left to right along the air's path
// (compressor, aftercooler, receivers with their scale, tools). Each gap first gets the room its state labels
// need, the compressor takes what is left up to its full drawing size, and the rest is shared out. The
// regulator stands under the receivers' scale, on the line to the tools.
// Drawn size grows with the delivery. At the largest (COMP_SCALE x 1) the discharge port is still below the
// aftercooler's top, so the discharge labels stay under the aftercooler's captions.
const SIZE_SCALE = { s2: 0.86, s3: 0.9, s45: 0.95, s6: 1.0 };
const HUD_RIGHT = 498;           // world x where the mission text column ends (scene.css .hud-left)
const CAPTION_HALF = 152;        // half the width of the aftercooler's widest caption line
const COMP_SCALE = 1.18;
const CV_PAD = 10;                // world units between the compressor's drawing and its dashed boundary
const IC_TOP = 236;              // the intercooler core's top above the crank centre, in drawing units
// On a two-stage machine the values of states 2 and 3 (the intercooler's inlet and outlet) stand in a band
// IC_BAND world units tall above the core, each over its own riser, inside the compressor's boundary.
const IC_BAND = 52;
// The tools' rows on the manifold: each row is a tool's drawing above its branch and its three caption lines
// below it (TOOL_CAP below the branch, TOOL_LINE apart), so a row's captions end clear of the next tool's
// drawing, including the parts that stand above its box (the spray gun's cup).
const TOOL_ROW = 160, TOOL_CAP = 27, TOOL_LINE = 21;
function tankDims(art, key, pxPerM) {
  const V = (art && art.volumes && art.volumes[key]) || 0.2, A = (art && art.tank_aspect) || 3;
  const D = Math.cbrt((4 * V) / (Math.PI * A));
  return { V, w: D * pxPerM, h: A * D * pxPerM };
}
// Build mode keeps room for the parts the player can still add (ghost = which add points the plant has: a
// second stage, a second tank, a regulator, more tools), in the build phase and during the run alike, so the
// plant never moves when the run starts; the add points themselves are shown only in the build phase.
const ADD_STAGE_H = 66;          // world units reserved above the compressor for the "second stage" add point
function ghostsOf(pm, buildmode) {
  const L = pm.layout;
  if (!buildmode) return { stage: false, tank: false, reg: false, tools: 0 };
  return { stage: L.stages === 1, tank: L.tanks.length < 2, reg: !L.regulator, tools: 3 - L.tools.length };
}
function compose(pm, art, hudBottom = 0, ghost = ghostsOf(pm, false)) {
  const L = pm.layout, two = pm.two;
  const nTanks = L.tanks.length + (ghost.tank ? 1 : 0), nTools = L.tools.length + ghost.tools;
  const hasReg = L.regulator || ghost.reg;
  const big = two || ghost.stage || nTanks > 1 || nTools > 1 || hasReg;
  const belt = pm.build.grade !== "g60";              // the economy grade is direct drive (catalog note)
  // ---- widths of each column, then the gaps
  const comp = { belt, two };
  const compLeft = belt ? 236 : 150, compRight = two ? 104 : 92;
  const coolerK = big ? 0.86 : 1;
  const cooler = { w: 176 * coolerK, h: 104 * coolerK, k: coolerK, kind: L.aftercooler || "none" };
  const pxPerM = nTanks > 1 ? TANK_PX_PER_M * 0.88 : TANK_PX_PER_M;
  const tanks = L.tanks.map((t) => ({ ...tankDims(art, t.tank, pxPerM), key: t.tank, wall: t.wall }));
  // the second tank's add point is the outline of a receiver like the last one, bare
  const ghostTank = ghost.tank ? { ...tankDims(art, L.tanks[L.tanks.length - 1].tank, pxPerM), wall: "bare", ghost: true } : null;
  const tankGap = 28;
  const tanksW = [...tanks, ...(ghostTank ? [ghostTank] : [])].reduce((s, t) => s + t.w + (t.wall === "finned" ? 24 : 0), 0)
    + tankGap * (nTanks - 1);
  const gaugeW = 172;                                  // the scale and its labels (and the regulator under them)
  const toolW = 230;
  const x0 = 56, x1 = 1404;
  // minimum gaps: the discharge state's labels before the cooler, the inlet state and the pressure switch
  // before the receivers, a margin before the tools
  const minGap = [136, 112, 18], weights = [1, 1.3, 0.4];
  const others = cooler.w + tanksW + gaugeW + toolW + minGap.reduce((a, b) => a + b, 0);
  // ... and keeps its top (FLOOR_Y less TOP_FACTOR x scale, plus the intercooler's captions or the second
  // stage's add point) under the mission text in the top-left corner
  const topFactor = two ? 92 + IC_TOP : 247, topExtra = two ? 104 + IC_BAND : ghost.stage ? ADD_STAGE_H : 0;
  const sz = Math.min(COMP_SCALE * (SIZE_SCALE[pm.build.size] || 1) * (big ? 0.9 : 1), (x1 - x0 - others) / (compLeft + compRight),
    (FLOOR_Y - hudBottom - 18 - topExtra) / topFactor);
  comp.sz = sz; comp.left = compLeft * sz; comp.right = compRight * sz;
  const spare = Math.max(0, x1 - x0 - others - comp.left - comp.right);
  const gaps = minGap.map((m, i) => m + (spare * weights[i]) / weights.reduce((a, b) => a + b, 0));
  let x = x0;
  comp.cx = x + comp.left; comp.cy = FLOOR_Y - 92 * sz; x += comp.left + comp.right + gaps[0];
  cooler.x = x; cooler.y = big ? 452 : 430;
  if (hudBottom > cooler.y - 120) {                   // the mission text reaches the captions' band: keep right of it
    const shift = Math.max(0, HUD_RIGHT + 8 - (cooler.x + cooler.w / 2 - CAPTION_HALF));
    const take = Math.min(shift, gaps[1] - minGap[1]);
    cooler.x += take; gaps[1] -= take;
  }
  cooler.cx = cooler.x + cooler.w / 2; x = cooler.x + cooler.w + gaps[1];
  const tankX0 = x;
  const place = (t) => {
    const fin = t.wall === "finned" ? 12 : 0;
    t.x = x + fin; t.cx = t.x + t.w / 2; t.right = t.x + t.w; t.bottom = FLOOR_Y - 26; t.y = t.bottom - t.h;
    t.head = t.w * 0.26;                              // depth of each dished head
    // the level window in the shell: pressure (fill) and temperature (colour) of the tank's air
    t.win = { x: t.cx - t.w * 0.17, w: t.w * 0.34, y: t.y + t.head + 14, h: t.h - 2 * t.head - 64 };
    x = t.right + fin + tankGap;
  };
  tanks.forEach(place);
  if (ghostTank) place(ghostTank);
  x = x - tankGap;
  const last = tanks[tanks.length - 1], t1 = tanks[0];
  // the scale beside the receivers: right of the second tank's add point, which has the same window
  const gauge = { x: x + 14 + (last.wall === "finned" && !ghostTank ? 14 : 0) };
  const toolsX = x1 - toolW;
  const PIPE_Y = FLOOR_Y - 60;                         // the floor-level line from the coolers to the receivers
  const outY = PIPE_Y + 18;                            // the line from the receivers to the tools
  const manX = toolsX + 18;
  const reg = hasReg ? { cx: gauge.x + 58, x: gauge.x + 24, ghost: !L.regulator } : null;

  // ---- the compressor: crank centre, cylinders (axis angle from vertical, bore), heads, ports
  const cyl = (alpha, bore, topIntake) => {
    const a = (alpha * Math.PI) / 180, rot = (x, y) => [comp.cx + (x * Math.cos(a) - y * Math.sin(a)) * sz,
      comp.cy + (x * Math.sin(a) + y * Math.cos(a)) * sz];
    const bw = bore / 2;
    // the intake filter sits on the intake side of the head, or on top of it (first stage of a V)
    const mouth = topIntake ? rot(0, -182) : rot(-(bw + 15) - 62, -115);
    const outside = topIntake ? rot(0, -226) : rot(-(bw + 15) - 106, -115);
    return { alpha, bore, bw, rot, topIntake, intake: rot(-(bw + 15), -115), discharge: rot(bw + 15, -115),
      mouth, outside, head: rot(0, -115) };
  };
  comp.cyls = two ? [cyl(-45, 56, true), cyl(45, 40, false)] : [cyl(0, 54, false)];
  comp.rc = 15; comp.rod = 66; comp.ph = 30;
  comp.motor = belt ? { x: comp.cx - 176 * sz, y: FLOOR_Y - 62 * sz, r: 46 * sz } : { x: comp.cx, y: comp.cy, r: 66 * sz };
  comp.fw = 74 * sz;
  comp.x = comp.cx - comp.left; comp.w = comp.left + comp.right;
  const top = two ? comp.cy - IC_TOP * sz - IC_BAND : Math.min(...comp.cyls.map((c) => c.head[1])) - 40 * sz;
  comp.y = top; comp.h = FLOOR_Y - top;
  const dis = comp.cyls[comp.cyls.length - 1].discharge;
  // the compressor's alert disc (short-cycling, cannot keep up): on the motor of a one-stage machine; on a V,
  // in the top-left corner of the machine beside the intercooler, where its warnings' column sits just above
  comp.alert = two ? [comp.x + 20, comp.y + 22] : [comp.motor.x + comp.motor.r * 0.9, comp.motor.y - comp.motor.r * 0.9];
  // the second stage's add point: a dashed outline above the first cylinder's head
  if (ghost.stage) comp.addStage = { x: comp.cyls[0].head[0] - 90, y: top - 8 - 12 - 42, w: 180, h: 42 };

  // ---- pipe runs. Each is [name, path, flow key, width]: the particles in it move at that flow
  const pipes = [];
  const m1 = comp.cyls[0].mouth, o1 = comp.cyls[0].outside;
  pipes.push(["intake", `M${r1(o1[0])} ${r1(o1[1])}L${r1(m1[0])} ${r1(m1[1])}`, "intake", 1]);
  if (two) {
    // the intercooler: a finned-tube core on a frame above the V, wider than the gap between the heads. The
    // first stage's discharge rises into it at the left, the cooled air drops out at the right into the
    // second stage's intake.
    const a = comp.cyls[0].discharge, b = comp.cyls[1].intake;
    const w = Math.max(b[0] - a[0] + 84 * sz, 150 * sz), h = 58 * sz, cxm = (a[0] + b[0]) / 2;
    const ic = { x: cxm - w / 2, y: comp.cy - IC_TOP * sz + 6 * sz, w, h, a, b, k: sz };
    ic.bottom = ic.y + h; ic.x0 = ic.x; ic.x1 = ic.x + w;
    comp.ic = ic;
    if (pm.ic && pm.ic.fitted) {
      pipes.push(["ic_in", `M${r1(a[0])} ${r1(a[1])}V${r1(ic.bottom)}`, "ic", 1]);
      pipes.push(["ic_out", `M${r1(b[0])} ${r1(ic.bottom)}V${r1(b[1])}`, "ic", 1]);
    } else {                                           // no intercooler: a bare pipe arches across instead
      const yb = ic.y + h / 2, r = 14;
      pipes.push(["ic_in", `M${r1(a[0])} ${r1(a[1])}V${r1(yb + r)}Q${r1(a[0])} ${r1(yb)} ${r1(a[0] + r)} ${r1(yb)}` +
        `H${r1(b[0] - r)}Q${r1(b[0])} ${r1(yb)} ${r1(b[0])} ${r1(yb + r)}V${r1(b[1])}`, "ic", 1]);
    }
  }
  // compressor discharge to the aftercooler (in at its top pass, out at its bottom pass), then down to the
  // floor line and into the first receiver
  const cIn = [cooler.x, cooler.y + 18 * coolerK], cOut = [cooler.x + cooler.w, cooler.y + cooler.h - 18 * coolerK];
  cooler.inY = cIn[1]; cooler.outY = cOut[1];
  const riseX = cooler.x - 22;
  pipes.push(["discharge", `M${dis[0]} ${dis[1]}H${riseX - 16}Q${riseX} ${dis[1]} ${riseX} ${dis[1] - 16}V${cIn[1] + 16}Q${riseX} ${cIn[1]} ${riseX + 16} ${cIn[1]}H${cIn[0]}`, "discharge", 1]);
  // the bypass leg under the aftercooler (only when one is fitted): the air takes it when cooling is bypassed
  const byY = cooler.y + cooler.h + 30;
  if (cooler.kind !== "none") {
    pipes.push(["bypass", `M${riseX} ${cIn[1] + 30}V${byY - 16}Q${riseX} ${byY} ${riseX + 16} ${byY}H${cOut[0] + 6}Q${cOut[0] + 22} ${byY} ${cOut[0] + 22} ${byY - 16}V${cOut[1] + 16}`, "bypass", 1]);
  }
  const dropX = cOut[0] + 22;
  pipes.push(["to_tank", `M${cOut[0]} ${cOut[1]}H${dropX - 16}Q${dropX} ${cOut[1]} ${dropX} ${cOut[1] + 16}V${PIPE_Y - 16}Q${dropX} ${PIPE_Y} ${dropX + 16} ${PIPE_Y}H${t1.x}`, "to_tank", 1]);
  if (tanks.length > 1) {                              // a short large pipe joins the two receivers: one volume
    pipes.push(["join", `M${t1.right} ${t1.bottom - 24}H${tanks[1].x}`, "none", 1.5]);
  }
  // receiver outlet (through the regulator) to the tool manifold
  pipes.push(["to_tool", `M${last.right} ${outY}H${manX}`, "to_tool", 1]);
  // the tools: stacked on the manifold, the first at the bottom; each tool's drawing above its branch and
  // its captions below. A tool the player can still add is an outline in the next row up.
  const toolK = nTools > 1 ? 0.95 : 1.2, rowH = TOOL_ROW;
  const row = (i) => {
    const y = outY - i * rowH;
    return { i, k: toolK, x: manX + 40, y: y - 6 - 72 * toolK, branchY: y, w: 112 * toolK, h: 72 * toolK, labelX: manX + 40 };
  };
  const tools = L.tools.map((_, i) => row(i));
  const ghostTools = Array.from({ length: ghost.tools }, (_, j) => ({ ...row(L.tools.length + j), ghost: true }));
  const n = tools.length;
  if (n > 1) {
    pipes.push(["manifold", `M${manX} ${outY}V${tools[n - 1].branchY}`, "to_tool", 1]);
    tools.slice(1).forEach((t) => pipes.push([`branch${t.i}`, `M${manX} ${t.branchY}H${manX + 22}`, `tool${t.i}`, 1]));
  }

  // ---- the engine's numbered state points, each at its place on the drawing, with where its two values go
  // ("h": temperature above, pressure below; "b": both below; "a": both in the band above the intercooler,
  // centred near lx and kept between lo and hi; "read": the tank, whose values are its big readout). `kind`
  // is the drawing's name for the place.
  const pts = {};
  pts.intake = two ? { kind: "intake", x: o1[0] - 24, y: o1[1] - 6, mode: "b" } : { kind: "intake", x: m1[0] - 26, y: m1[1], mode: "h" };
  if (two) {
    // the points sit on the pipes just under the core; their values stand above the core in IC_BAND, each
    // over its own riser (state 2 left of the middle, state 3 right of it), so each is nearest its own number
    // and well away from state 1's at the intake (placeStateLabels keeps them inside the boundary)
    const ic = comp.ic, yP = ic.bottom + 16, mid = (ic.a[0] + ic.b[0]) / 2;
    pts.stage_1_out = { kind: "dis1", x: ic.a[0], y: yP, mode: "a", lx: ic.a[0] - 16, ty: ic.y - 32,
      lo: comp.x - CV_PAD + 8, hi: mid - 8 };
    pts.intercooler_out = { kind: "ic_out", x: ic.b[0], y: yP, mode: "a", lx: ic.b[0] + 16, ty: ic.y - 32,
      lo: mid + 8, hi: comp.x + comp.w + CV_PAD - 8 };
    pts.stage_2_out = { kind: "dis2", x: (comp.x + comp.w + CV_PAD + riseX) / 2, y: dis[1], mode: "b" };
  } else {
    pts.compressor_out = { kind: "dis1", x: (comp.x + comp.w + CV_PAD + riseX) / 2, y: dis[1], mode: "h" };
  }
  pts.aftercooler_out = { kind: "tank_in", x: dropX + (t1.x - dropX) / 2 - 4, y: PIPE_Y, mode: "h" };
  pts.tank = { kind: "tank", mode: "read" };
  if (L.regulator) pts.regulator_out = { kind: "reg_out", x: (reg.cx + 34 + manX) / 2, y: outY, mode: "h" };
  const states = pm.points.filter((p) => pts[p.role]).map((p) => ({ n: p.id, role: p.role, ...pts[p.role] }));

  // ---- the tank readout above the receivers, clear of the relief valve, the HUD and the cooler captions
  const tallest = Math.min(...tanks.map((t) => t.y));
  const readBottom = Math.min(330, tallest - 58);
  const readCx = clamp((tankX0 + last.right) / 2, 640, 1000);
  const read = { cx: readCx, bottom: readBottom };

  // ---- control-volume boundaries (dashed): each steady-flow device, and the receivers together
  const cvs = [
    { kind: "steady", x: comp.x - CV_PAD, y: comp.y - 8, w: comp.w + 2 * CV_PAD, h: FLOOR_Y + 10 - comp.y },
    { kind: "steady", x: cooler.x - 12, y: cooler.y - 12, w: cooler.w + 24, h: cooler.h + 24 },
    { kind: "transient", x: tankX0 - 16, y: tallest - 46, w: last.right - tankX0 + 32 + (last.wall === "finned" ? 12 : 0),
      h: FLOOR_Y + 8 - tallest + 46 },
  ];
  if (L.regulator) cvs.push({ kind: "steady", x: reg.cx - 40, y: outY - 84, w: 100, h: 112 });

  return { comp, cooler, tanks, ghostTank, tank: last, first: t1, gauge, reg, tools, ghostTools, pipes, states, read,
    cvs, PIPE_Y, outY, toolsX, manX, riseX, byY, big };
}

// Where each warning is pinned, by alarm id: in a column beside the part in trouble (see badgeSpot), the
// compressor's (with both stages' discharges), the tank's relief valve's or the tools'. The part itself is
// marked too: a red ring on a discharge state that is too hot, an alert disc on the compressor for the others.
// A warning is one short line plus its number; a click opens its full sentence in a pop-out placed where it
// covers no live value (placeNear). Over budget is not a warning badge: the money figure turns red and says
// by how much.
const BADGE_PLACE = {
  short_cycle: "comp", cannot_keep_up: "comp", hot_discharge: "comp", hot_discharge_2: "comp",
  relief_open: "relief", tool_starved: "tool", reserve_low: "tool", tool_starved_2: "tool", tool_starved_3: "tool",
  tools_starved: "tool",
};
// Titles short enough never to wrap at 1280 x 720; the alarm's own title heads its opened sentence.
const SHORT_TITLE = { short_cycle: "Short-cycling", cannot_keep_up: "Can't keep up", hot_discharge: "Too hot",
  hot_discharge_2: "Stage 2 too hot", relief_open: "Relief venting", tool_starved: "Tool starved",
  tool_starved_2: "Tool 2 starved", tool_starved_3: "Tool 3 starved", reserve_low: "Reserve low" };
function shortTitle(a, pm) {
  if (a.id === "tools_starved") return a.title;
  if (a.id === "hot_discharge" && pm.two) return "Stage 1 too hot";
  if (a.id === "tool_starved" && pm.tools.length > 1) return "Tool 1 starved";
  return SHORT_TITLE[a.id] || a.title;
}

// =========================================================================================== the drawings
// Technical cutaway illustrations in flat fills with a few tone steps for metal. Every builder returns SVG
// markup; the parts that move carry ids (prefixed per instance) that the animation loop transforms.
const r1 = (x) => Math.round(x * 10) / 10;
const pts2 = (a) => a.map(([x, y]) => `${r1(x)} ${r1(y)}`).join(" ");
function defs() {
  // section hatching for the cut faces of castings, as in an engineering drawing
  return `<defs><pattern id="hatch" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
    <rect width="7" height="7" fill="${M.iron}"/><path d="M0 0V7" stroke="${M.cut}" stroke-width="1.6"/></pattern>
    <pattern id="hatch-alu" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
    <rect width="7" height="7" fill="${M.aluDark}"/><path d="M0 0V7" stroke="${M.alu}" stroke-width="1.6"/></pattern></defs>`;
}

// One cylinder of the compressor, in its own frame: the crank centre at the origin and the cylinder axis
// pointing up (the group is rotated to the cylinder's angle). Bore, piston, rings, finned barrel, head with
// an intake reed (opens into the cylinder) and a discharge reed (opens into the discharge port).
function artCylinder(p, c, comp, castIron, filter, moving = false) {
  const bw = c.bw, rc = comp.rc, L = comp.rod, ph = comp.ph;
  const deck = -(rc + L + ph * 0.6 + 3), base = -44, wall = 7, headH = 26;
  const metal = castIron ? "url(#hatch)" : "url(#hatch-alu)", fin = castIron ? M.ironLit : M.alu;
  let s = `<g transform="translate(${comp.cx} ${comp.cy}) rotate(${c.alpha}) scale(${comp.sz})">`;
  if (moving) {
    // the air in the cylinder above the piston (height and colour set every frame), the connecting rod
    // between the crank pin and the piston pin, and the piston with two ring grooves and its pin
    return s + `<rect id="${p}-gas" x="${-bw}" y="${deck}" width="${2 * bw}" height="10" fill="${C.cool}"/>` +
      `<line id="${p}-rod" stroke="${M.steel}" stroke-width="10" stroke-linecap="round"/>` +
      `<circle id="${p}-bigend" r="8" fill="${M.steelLit}"/>` +
      `<g id="${p}-piston"><rect x="${-bw + 1.5}" y="${-ph * 0.6}" width="${2 * bw - 3}" height="${ph}" rx="2" fill="${M.steelLit}"/>` +
      `<path d="M${-bw + 1.5} ${-ph * 0.6 + 5}h${2 * bw - 3}M${-bw + 1.5} ${-ph * 0.6 + 10}h${2 * bw - 3}" stroke="${M.steelDark}" stroke-width="2"/>` +
      `<circle r="5" fill="${M.steelDark}"/></g></g>`;
  }
  // cooling fins on the barrel (outside the walls)
  for (let y = base - 7; y > deck + 4; y -= 7.5) {
    s += `<rect x="${-bw - wall - 22}" y="${y - 2.5}" width="${2 * (bw + wall + 22)}" height="4" rx="1.5" fill="${fin}"/>`;
  }
  // barrel walls (cut, hatched) and the bore
  s += `<rect x="${-bw - wall}" y="${deck}" width="${wall}" height="${base - deck}" fill="${metal}"/>`;
  s += `<rect x="${bw}" y="${deck}" width="${wall}" height="${base - deck}" fill="${metal}"/>`;
  s += `<rect x="${-bw}" y="${deck}" width="${2 * bw}" height="${base - deck + 10}" fill="${C.bg}"/>`;
  // the head: intake port on the left, discharge port on the right, a web between them
  const hw = bw + wall + 8;
  s += `<path d="M${-hw} ${deck}V${deck - headH + 6}Q${-hw} ${deck - headH} ${-hw + 6} ${deck - headH}H${hw - 6}Q${hw} ${deck - headH} ${hw} ${deck - headH + 6}V${deck}Z" fill="${metal}"/>`;
  s += `<rect x="${-bw - wall - 8}" y="${deck - 19}" width="${bw + wall + 4}" height="12" fill="${C.bg}"/>`;     // intake port
  s += `<rect x="${4}" y="${deck - 19}" width="${bw + wall + 4}" height="12" fill="${C.bg}"/>`;                     // discharge port
  s += `<rect x="${-bw + 2}" y="${deck - 7}" width="${bw - 6}" height="7" fill="${C.bg}"/>`;                        // intake passage
  s += `<rect x="${4}" y="${deck - 7}" width="${bw - 6}" height="7" fill="${C.bg}"/>`;                              // discharge passage
  s += `<rect x="${-4}" y="${deck - 21}" width="8" height="21" fill="${M.ironDark}"/>`;
  // head bolts
  for (const bx of [-hw + 5, hw - 5]) s += `<rect x="${bx - 3}" y="${deck - headH - 4}" width="6" height="6" rx="1" fill="${M.steel}"/>`;
  // the valve plate, and its reed valves: thin steel flaps hinged at their outer ends
  s += `<rect x="${-bw - wall - 8}" y="${deck - 1.5}" width="${2 * (bw + wall + 8)}" height="3" fill="${M.steelDark}"/>`;
  s += `<rect id="${p}-vin" x="${-bw + 2}" y="${deck - 1.5}" width="${bw - 6}" height="3" fill="${M.steelLit}"/>`;
  s += `<rect id="${p}-vout" x="${4}" y="${deck - 8.5}" width="${bw - 6}" height="3" fill="${M.steelLit}"/>`;
  // intake filter: a pleated element in a canister, on top of the head (first stage of a V) or on the
  // intake port at the side of the head
  if (filter && c.topIntake) {
    const fy = deck - headH - 54;
    s += `<rect x="${-bw - wall - 4}" y="${deck - headH}" width="12" height="${headH - 7}" fill="${C.bg}"/>` +
      `<rect x="-8" y="${fy + 48}" width="16" height="8" fill="${M.steelDark}"/>` +
      `<rect x="-25" y="${fy}" width="50" height="48" rx="7" fill="${M.paint}"/>` +
      `<rect x="-19" y="${fy + 6}" width="38" height="36" rx="3" fill="${M.paintDark}"/>`;
    for (let i = 0; i < 8; i++) s += `<path d="M${-15 + i * 4.3} ${fy + 8}v32" stroke="${M.face}" stroke-width="1.4" opacity=".55"/>`;
  } else if (filter) {
    const fx = -bw - wall - 8 - 44, fy = deck - 38;
    s += `<rect x="${fx + 34}" y="${deck - 19}" width="12" height="12" fill="${M.steelDark}"/>` +
      `<rect x="${fx}" y="${fy}" width="36" height="50" rx="7" fill="${M.paint}"/>` +
      `<rect x="${fx + 5}" y="${fy + 7}" width="26" height="36" rx="3" fill="${M.paintDark}"/>`;
    for (let i = 0; i < 6; i++) s += `<path d="M${fx + 8 + i * 4} ${fy + 9}v32" stroke="${M.face}" stroke-width="1.4" opacity=".55"/>`;
    s += `<rect x="${fx - 10}" y="${deck - 19}" width="12" height="12" rx="2" fill="${M.paint}"/>`;
  }
  return s + `</g>`;
}

function artCompressor(g, pm) {
  const c = g.comp, sz = c.sz, cx = c.cx, cy = c.cy;
  const castIron = ["g80", "g88"].includes(pm.build.grade);          // catalog: the industrial grade is cast iron
  let s = "";
  // base skid (steel channel) under the motor and the pump
  s += `<rect x="${c.x + 4}" y="${FLOOR_Y - 12}" width="${c.w - 8}" height="12" rx="2" fill="${M.steelDark}"/>` +
    `<rect x="${c.x + 4}" y="${FLOOR_Y - 12}" width="${c.w - 8}" height="3" fill="${M.steel}"/>`;
  const mo = c.motor;
  if (c.belt) {
    // flywheel behind the crankcase: rim, hub and curved fan spokes that blow air over the cylinder
    s += `<g id="fly-pos" transform="translate(${cx} ${cy})"><g id="fly">` +
      `<circle r="${c.fw}" fill="none" stroke="${M.paintLit}" stroke-width="${11 * sz}"/>` +
      `<circle r="${c.fw - 7 * sz}" fill="none" stroke="${M.paintDark}" stroke-width="${2.5 * sz}"/>`;
    for (let i = 0; i < 6; i++) {
      s += `<path transform="rotate(${i * 60})" d="M0 ${-12 * sz}C${16 * sz} ${-30 * sz} ${4 * sz} ${-50 * sz} ${16 * sz} ${-(c.fw - 4 * sz)}" ` +
        `fill="none" stroke="${M.paint}" stroke-width="${10 * sz}" stroke-linecap="round"/>`;
    }
    s += `</g></g>`;
    // the belt: two straight runs between the motor pulley and the flywheel groove, with moving ribs (drawn
    // after the motor, below: the pulley is on the shaft end in front of the motor, so the belt wraps it there)
    const rp = 15 * sz, rb = c.fw - 2 * sz;
    const dx = cx - mo.x, dy = cy - mo.y, D = Math.hypot(dx, dy), phi = Math.atan2(dy, dx), beta = Math.acos((rp - rb) / D);
    const P = (o, r, a) => [o[0] + r * Math.cos(a), o[1] + r * Math.sin(a)];
    const a1 = P([mo.x, mo.y], rp, phi + beta), b1 = P([cx, cy], rb, phi + beta);
    const a2 = P([mo.x, mo.y], rp, phi - beta), b2 = P([cx, cy], rb, phi - beta);
    const belt = `M${pts2([a2])}L${pts2([b2])}A${rb} ${rb} 0 1 1 ${pts2([b1])}L${pts2([a1])}A${rp} ${rp} 0 0 1 ${pts2([a2])}Z`;
    // the motor, end on: a ribbed frame (cooling fins), feet, the terminal box on top, the pulley in front
    s += `<rect x="${mo.x - mo.r * 0.75}" y="${mo.y + mo.r * 0.6}" width="${mo.r * 1.5}" height="${FLOOR_Y - 12 - mo.y - mo.r * 0.6}" fill="${M.paintDark}"/>`;
    for (let i = 0; i < 24; i++) {
      s += `<rect transform="translate(${mo.x} ${mo.y}) rotate(${i * 15})" x="${-2 * sz}" y="${-mo.r - 7 * sz}" width="${4 * sz}" height="${10 * sz}" fill="${M.paintLit}"/>`;
    }
    s += `<circle cx="${mo.x}" cy="${mo.y}" r="${mo.r}" fill="${M.paint}"/>` +
      `<circle cx="${mo.x}" cy="${mo.y}" r="${mo.r * 0.72}" fill="${M.paintDark}"/>` +
      `<rect x="${mo.x - 17 * sz}" y="${mo.y - mo.r - 26 * sz}" width="${34 * sz}" height="${22 * sz}" rx="3" fill="${M.paintLit}"/>` +
      `<rect x="${mo.x + 17 * sz}" y="${mo.y - mo.r - 18 * sz}" width="${14 * sz}" height="${7 * sz}" fill="${M.steelDark}"/>` +
      // the pulley's rim with its V-groove, then the belt seated in the groove, then the pulley's face over
      // the belt's inner edge
      `<circle cx="${mo.x}" cy="${mo.y}" r="${rp + 4 * sz}" fill="${M.steel}"/>` +
      `<path d="${belt}" fill="none" stroke="${M.rubber}" stroke-width="${7 * sz}" stroke-linejoin="round"/>` +
      `<path id="belt-ribs" d="${belt}" fill="none" stroke="${M.rubberLit}" stroke-width="${4 * sz}" stroke-dasharray="3 9"/>` +
      `<g id="pulley-pos" transform="translate(${mo.x} ${mo.y})"><g id="pulley"><circle r="${rp - 3.5 * sz}" fill="${M.steelLit}"/>` +
      `<circle r="${rp - 6 * sz}" fill="${M.steelDark}"/><rect x="${-2 * sz}" y="${-rp + 6 * sz}" width="${4 * sz}" height="${rp - 6 * sz}" fill="${M.steelLit}"/>` +
      `<circle r="${4 * sz}" fill="${M.steelLit}"/></g></g>`;
  } else {
    // direct drive: the motor sits on the crankshaft behind the crankcase, its ribbed frame showing round it
    for (let i = 0; i < 30; i++) {
      s += `<rect transform="translate(${cx} ${cy}) rotate(${i * 12})" x="${-2.2 * sz}" y="${-mo.r - 7 * sz}" width="${4.4 * sz}" height="${10 * sz}" fill="${M.paintLit}"/>`;
    }
    s += `<circle cx="${cx}" cy="${cy}" r="${mo.r}" fill="${M.paint}"/>` +
      `<rect x="${cx - mo.r * 0.7}" y="${cy + mo.r * 0.5}" width="${mo.r * 1.4}" height="${FLOOR_Y - 12 - cy - mo.r * 0.5}" fill="${M.paintDark}"/>` +
      `<rect x="${cx - mo.r - 30 * sz}" y="${cy - 14 * sz}" width="${28 * sz}" height="${26 * sz}" rx="3" fill="${M.paintLit}"/>`;
  }
  // cylinders (each with its own head and valves); the first stage carries the intake filter
  c.cyls.forEach((cyl, i) => { s += artCylinder(`c${i + 1}`, cyl, c, castIron, i === 0); });
  // the crankcase, cut away: a casting round the crank with a window onto the crank web, rod big end and pin
  const w = 56 * sz, hTop = 46 * sz, hBot = 56 * sz;
  s += `<path d="M${cx - w} ${cy - hTop + 14 * sz}Q${cx - w} ${cy - hTop} ${cx - w + 14 * sz} ${cy - hTop}H${cx + w - 14 * sz}Q${cx + w} ${cy - hTop} ${cx + w} ${cy - hTop + 14 * sz}V${cy + hBot}H${cx - w}Z" fill="url(#hatch)"/>` +
    `<rect x="${cx - w + 4 * sz}" y="${FLOOR_Y - 12 - (FLOOR_Y - 12 - cy - hBot)}" width="${2 * w - 8 * sz}" height="${FLOOR_Y - 12 - cy - hBot}" fill="${M.ironDark}"/>` +
    `<circle cx="${cx}" cy="${cy}" r="${36 * sz}" fill="${C.bg}"/>`;
  // crank web with its counterweight, turning about the main bearing
  s += `<g transform="translate(${cx} ${cy})"><g id="crank"><path d="M${-26 * sz} ${4 * sz}A${27 * sz} ${27 * sz} 0 0 0 ${26 * sz} ${4 * sz}L${8 * sz} ${-c.rc * sz}H${-8 * sz}Z" fill="${M.steelDark}"/>` +
    `<circle cy="${-c.rc * sz}" r="${7 * sz}" fill="${M.steel}"/></g><circle r="${9 * sz}" fill="${M.steelLit}"/><circle r="${4 * sz}" fill="${M.steelDark}"/></g>`;
  // the bore continues into the crankcase as a cut slot, so the rod is seen all the way to the crank
  c.cyls.forEach((cyl) => {
    s += `<g transform="translate(${cx} ${cy}) rotate(${cyl.alpha}) scale(${sz})"><rect x="${-cyl.bw}" y="-46" width="${2 * cyl.bw}" height="14" fill="${C.bg}"/></g>`;
  });
  // rods, big ends, pistons and the air above them, in front of the cut crankcase
  c.cyls.forEach((cyl, i) => { s += artCylinder(`c${i + 1}`, cyl, c, castIron, false, true); });
  return s;
}

// The aftercooler: an air-cooled finned-tube exchanger. A steel frame, a serpentine tube in three passes
// with return bends, thin fins across them. The air in the tube is coloured from its inlet temperature to its
// outlet temperature along the passes. The high-performance cooler is fan-forced: its fan, in a shroud,
// stands behind the core and blows through it, so the tube passes and their colours stay in front of it; the
// standard cooler has no fan (natural draft, as the catalog says). No cooler: an empty slot, and the pipe
// runs straight through.
const AC_SEGS = 18;
function coolerPasses(x, y, w, h, k) {
  const ys = [y + 18 * k, y + h / 2, y + h - 18 * k], xl = x + 22 * k, xr = x + w - 22 * k;
  return { ys, xl, xr, d: `M${x} ${ys[0]}H${xr}A${(ys[1] - ys[0]) / 2} ${(ys[1] - ys[0]) / 2} 0 0 1 ${xr} ${ys[1]}H${xl}` +
    `A${(ys[2] - ys[1]) / 2} ${(ys[2] - ys[1]) / 2} 0 0 0 ${xl} ${ys[2]}H${x + w}` };
}
function artCooler(id, box, kind, k) {
  const { x, y, w, h } = box;
  if (kind === "none") {
    return `<rect class="slot" x="${x}" y="${y}" width="${w}" height="${h}" rx="10"/>` +
      `<path class="plus" d="M${x + w / 2} ${y + h / 2 - 18}v36M${x + w / 2 - 18} ${y + h / 2}h36"/>`;
  }
  const ps = coolerPasses(x, y, w, h, k);
  let s = "";
  // stand legs to the floor
  s += `<path d="M${x + 14} ${y + h}V${FLOOR_Y}M${x + w - 14} ${y + h}V${FLOOR_Y}" stroke="${M.steelDark}" stroke-width="7"/>` +
    `<path d="M${x + 14} ${FLOOR_Y - 40}L${x + w - 14} ${y + h + 12}" stroke="${M.steelDark}" stroke-width="3"/>`;
  // frame side plates and the core, with the fan behind it (high-performance only)
  s += `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="4" fill="${M.paintDark}"/>`;
  if (kind === "hp") s += fanBehind(id, x + w / 2, y + h / 2, h * 0.44, 9 * k, 7);
  // tube (outer wall), then the air inside it in short segments (each coloured every frame)
  s += `<path d="${ps.d}" fill="none" stroke="${M.steelDark}" stroke-width="${15 * k}" stroke-linecap="round"/>`;
  s += `<g id="${id}-air">`;
  for (let i = 0; i < AC_SEGS; i++) s += `<path class="ac-seg" d="${ps.d}" fill="none" stroke-width="${8 * k}" pathLength="${AC_SEGS}" stroke-dasharray="1.04 ${AC_SEGS}" stroke-dashoffset="${-i}"/>`;
  s += `</g>`;
  // fins: thin aluminium plates across the tubes
  for (let fx = x + 30 * k; fx < x + w - 26 * k; fx += 7 * k) {
    s += `<path d="M${fx} ${y + 6}V${y + h - 6}" stroke="${M.alu}" stroke-width="1.3" opacity=".75"/>`;
  }
  // frame sides over the return bends
  s += `<rect x="${x}" y="${y}" width="${12 * k}" height="${h}" fill="${M.paint}"/><rect x="${x + w - 12 * k}" y="${y}" width="${12 * k}" height="${h}" fill="${M.paint}"/>`;
  return s;
}
// A cooler's fan seen through its core: the shroud ring and five blades in a muted steel tone, drawn before
// the tubes so the passes and the air's colours lie over it. `id`-fan turns while the cooling is on.
function fanBehind(id, fx, fy, R, hub, ring) {
  let s = `<g opacity=".55"><circle cx="${r1(fx)}" cy="${r1(fy)}" r="${r1(R + ring / 2)}" fill="none" stroke="${M.paint}" stroke-width="${ring}"/>` +
    `<g transform="translate(${r1(fx)} ${r1(fy)})"><g id="${id}-fan">`;
  for (let i = 0; i < 5; i++) {
    s += `<path transform="rotate(${i * 72})" d="M0 -4C${r1(R * 0.25)} ${r1(-R * 0.5)} ${r1(R * 0.55)} ${r1(-R * 0.85)} ${r1(R * 0.12)} ${r1(-R)}C${r1(-R * 0.2)} ${r1(-R * 0.7)} ${r1(-R * 0.18)} ${r1(-R * 0.35)} 0 -4Z" fill="${M.steel}"/>`;
  }
  return s + `</g><circle r="${r1(hub)}" fill="${M.steelLit}"/></g></g>`;
}

// The intercooler of a two-stage machine: the same kind of exchanger as the aftercooler, a finned-tube core
// on a frame above the V (catalog: the standard one is natural draft, the high-performance one fan-forced, with
// a fan in a shroud behind the core). The tube makes two passes, from the first stage's discharge at
// the left to the second stage's intake at the right; the air in it is coloured from the first stage's
// discharge temperature to the intercooler's exit temperature along the way. Without an intercooler a bare
// pipe arches across (see compose), and in the build phase of Build mode a dashed outline marks the place.
function icPasses(ic) {
  const y1 = ic.y + ic.h * 0.32, y2 = ic.y + ic.h * 0.7, xr = ic.x + ic.w - 16 * ic.k, rr = (y2 - y1) / 2;
  return `M${r1(ic.a[0])} ${r1(ic.bottom)}V${r1(y1 + 8)}Q${r1(ic.a[0])} ${r1(y1)} ${r1(ic.a[0] + 8)} ${r1(y1)}` +
    `H${r1(xr)}A${r1(rr)} ${r1(rr)} 0 0 1 ${r1(xr)} ${r1(y2)}H${r1(ic.b[0] + 8)}Q${r1(ic.b[0])} ${r1(y2)} ${r1(ic.b[0])} ${r1(y2 + 8)}V${r1(ic.bottom)}`;
}
function artIntercooler(g, kind, addMark) {
  const ic = g.comp.ic, k = ic.k;
  if (kind === "none") {
    return addMark ? `<g class="add-mark"><rect class="slot" x="${r1(ic.x)}" y="${r1(ic.y)}" width="${r1(ic.w)}" height="${r1(ic.h)}" rx="10"/>` +
      `<path class="plus" d="M${r1(ic.x + ic.w / 2)} ${r1(ic.y + ic.h / 2 - 13)}v26M${r1(ic.x + ic.w / 2 - 13)} ${r1(ic.y + ic.h / 2)}h26"/></g>` : "";
  }
  const d = icPasses(ic);
  let s = `<rect x="${r1(ic.x)}" y="${r1(ic.y)}" width="${r1(ic.w)}" height="${r1(ic.h)}" rx="4" fill="${M.paintDark}"/>`;
  if (kind === "hp") s += fanBehind("ic", ic.x + ic.w / 2, ic.y + ic.h / 2, ic.h * 0.42, 4 * k, 5);
  s += `<path d="${d}" fill="none" stroke="${M.steelDark}" stroke-width="${r1(13 * k)}" stroke-linecap="round"/><g id="ic-air">`;
  for (let i = 0; i < AC_SEGS; i++) s += `<path class="ac-seg" d="${d}" fill="none" stroke-width="${r1(7 * k)}" pathLength="${AC_SEGS}" stroke-dasharray="1.04 ${AC_SEGS}" stroke-dashoffset="${-i}"/>`;
  s += `</g>`;
  for (let fx = ic.x + 12 * k; fx < ic.x + ic.w - 10 * k; fx += 6 * k) {
    s += `<path d="M${r1(fx)} ${r1(ic.y + 4)}V${r1(ic.bottom - 4)}" stroke="${M.alu}" stroke-width="1.3" opacity=".75"/>`;
  }
  // frame side plates over the return bend and the ports, and the core's mounting feet on the crankcase side
  s += `<rect x="${r1(ic.x)}" y="${r1(ic.y)}" width="${r1(9 * k)}" height="${r1(ic.h)}" fill="${M.paint}"/>` +
    `<rect x="${r1(ic.x + ic.w - 9 * k)}" y="${r1(ic.y)}" width="${r1(9 * k)}" height="${r1(ic.h)}" fill="${M.paint}"/>`;
  return s;
}

// A vertical air receiver: welded steel shell with dished heads, three feet, inlet and outlet nozzles, a
// level window (fill = pressure, colour = temperature), a nameplate with its volume, a drain valve at the
// bottom. The first receiver carries the pressure gauge (needle) and the relief valve (lifts when open).
// The wall option shows: bare painted steel, a composite shell (filament-wound bands; the catalog's
// plastic-lined composite), or cooling fins with a small fan (the catalog's finned, fan-cooled wall).
function artTank(i, t, withValves) {
  const { x, y, w, h } = t, cx = t.cx, hd = t.head, b = t.bottom;
  const shell = t.wall === "insulated" ? M.composite : M.paint, lit = t.wall === "insulated" ? M.compositeLit : M.paintLit;
  let s = "";
  // feet
  s += `<path d="M${x + w * 0.16} ${b - 8}L${x + w * 0.08} ${FLOOR_Y}M${x + w * 0.84} ${b - 8}L${x + w * 0.92} ${FLOOR_Y}M${cx} ${b}V${FLOOR_Y}" stroke="${M.steelDark}" stroke-width="7" stroke-linecap="round"/>`;
  if (t.wall === "finned") {
    for (let fy = y + hd + 10; fy < b - hd - 4; fy += 15) s += `<rect x="${x - 12}" y="${fy}" width="${w + 24}" height="5" rx="2" fill="${M.alu}"/>`;
  }
  // the insulated (composite) wall: a jacket 6 units proud of the shell all round, banded by two straps, with
  // a cut-back at its upper right showing the wall in section (composite over the liner)
  if (t.wall === "insulated") {
    const J = 6;
    s += `<path d="M${x - J} ${y + hd}A${w / 2 + J} ${hd + J} 0 0 1 ${x + w + J} ${y + hd}V${b - hd}A${w / 2 + J} ${hd + J} 0 0 1 ${x - J} ${b - hd}Z" fill="${M.compositeLit}"/>`;
  }
  // shell with dished heads, a highlight band, and the circumferential welds
  s += `<path d="M${x} ${y + hd}A${w / 2} ${hd} 0 0 1 ${x + w} ${y + hd}V${b - hd}A${w / 2} ${hd} 0 0 1 ${x} ${b - hd}Z" fill="${shell}"/>` +
    `<rect x="${x + w * 0.1}" y="${y + hd}" width="${w * 0.1}" height="${h - 2 * hd}" fill="${lit}"/>` +
    `<path d="M${x} ${y + hd}H${x + w}M${x} ${b - hd}H${x + w}" stroke="${M.paintDark}" stroke-width="2.5"/>`;
  if (t.wall === "insulated") {
    // the winding, the two banding straps, and the cut-back: the jacket's thickness hatched, the liner inside
    for (let fy = y + hd + 12; fy < b - hd - 8; fy += 14) s += `<path d="M${x} ${fy}l${w} 9" stroke="${M.compositeLit}" stroke-width="2.2"/>`;
    for (const f of [0.3, 0.7]) {
      const sy = y + hd + (h - 2 * hd) * f;
      s += `<rect x="${x - 7}" y="${r1(sy - 5)}" width="${w + 14}" height="10" rx="3" fill="${M.steelDark}"/>` +
        `<rect x="${x - 7}" y="${r1(sy - 5)}" width="${w + 14}" height="3" rx="1.5" fill="${M.steel}"/>`;
    }
    const cy0 = y + hd + 6;
    s += `<path d="M${x + w + 6} ${r1(cy0)}V${r1(cy0 + 34)}L${x + w - 10} ${r1(cy0 + 34)}V${r1(cy0)}Z" fill="url(#hatch)"/>` +
      `<path d="M${x + w - 10} ${r1(cy0)}V${r1(cy0 + 34)}" stroke="${M.steelLit}" stroke-width="3"/>`;
  }
  // the level window: dark glass, the air's fill inside (set every frame)
  const wn = t.win;
  s += `<rect x="${wn.x - 4}" y="${wn.y - 4}" width="${wn.w + 8}" height="${wn.h + 8}" rx="${wn.w / 2 + 4}" fill="${M.steelDark}"/>` +
    `<clipPath id="win-clip-${i}"><rect x="${wn.x}" y="${wn.y}" width="${wn.w}" height="${wn.h}" rx="${wn.w / 2}"/></clipPath>` +
    `<rect x="${wn.x}" y="${wn.y}" width="${wn.w}" height="${wn.h}" rx="${wn.w / 2}" fill="${C.bg}"/>` +
    `<g clip-path="url(#win-clip-${i})"><rect class="tank-fill" id="tank-fill-${i}" x="${wn.x}" width="${wn.w}" y="${wn.y + wn.h}" height="0"/></g>`;
  // nameplate with the volume
  const label = `${Math.round(t.V * 1000)} L`;
  s += `<rect x="${cx - 31}" y="${b - hd - 44}" width="62" height="28" rx="3" fill="${M.face}"/>` +
    `<text x="${cx}" y="${b - hd - 24}" text-anchor="middle" font-size="18" font-weight="800" fill="${C.bg}">${label}</text>`;
  // drain valve under the bottom head
  s += `<path d="M${cx + w * 0.22} ${b - 2}v12" stroke="${M.steel}" stroke-width="5"/><rect x="${cx + w * 0.22 - 7}" y="${b + 8}" width="14" height="7" rx="2" fill="${M.steelLit}"/>`;
  // nozzles: inlet low on the left, outlet low on the right
  if (t.wall === "finned") {
    s += `<g transform="translate(${x - 4} ${b - hd - 66})"><circle r="17" fill="${M.paintDark}"/><g id="tank-fan-${i}">` +
      [0, 120, 240].map((a) => `<path transform="rotate(${a})" d="M0 -3C5 -8 6 -12 2 -15C-3 -12 -3 -7 0 -3Z" fill="${M.steel}"/>`).join("") +
      `</g><circle r="3" fill="${M.steelLit}"/></g>`;
  }
  if (withValves) {
    // relief valve on the top head: body, spring bonnet and a disc stem that lifts when it vents
    const rx = cx + w * 0.18, ry = y + hd * 0.25;
    s += `<rect x="${rx - 7}" y="${ry - 18}" width="14" height="18" fill="${M.steel}"/>` +
      `<g id="relief-stem"><rect x="${rx - 9}" y="${ry - 34}" width="18" height="16" rx="3" fill="${M.steelLit}"/><rect x="${rx - 2}" y="${ry - 44}" width="4" height="10" fill="${M.steel}"/></g>` +
      `<rect x="${rx + 7}" y="${ry - 16}" width="9" height="7" fill="${M.steelDark}"/>`;
    // pressure gauge on a stub on the top head: a dial whose needle follows the tank pressure
    const gx = cx - w * 0.2, gy = y - 8;
    s += `<path d="M${gx} ${y + hd * 0.3}V${gy + 14}" stroke="${M.steel}" stroke-width="5"/>` +
      `<circle cx="${gx}" cy="${gy}" r="19" fill="${M.steelDark}"/><circle cx="${gx}" cy="${gy}" r="15.5" fill="${M.face}"/>`;
    for (let a = -135; a <= 135; a += 33.75) s += `<path transform="translate(${gx} ${gy}) rotate(${a})" d="M0 -14v4" stroke="${C.bg}" stroke-width="1.5"/>`;
    s += `<g transform="translate(${gx} ${gy})"><g id="gauge-needle"><path d="M-1.6 2L0 -13L1.6 2Z" fill="${C.bg}"/></g><circle r="2.5" fill="${C.bg}"/></g>`;
  }
  return s;
}

// A diaphragm pressure regulator in section: a body with the inlet and outlet ports and the valve poppet, a
// diaphragm under a domed bonnet with its spring and adjusting screw, and its own gauge reading the outlet
// pressure. A throttling device: it lowers the pressure without work or heat.
function artRegulator(r, y) {
  const x = r.cx;
  let s = `<rect x="${x - 26}" y="${y - 14}" width="52" height="34" rx="4" fill="url(#hatch)"/>` +
    `<rect x="${x - 22}" y="${y - 2}" width="44" height="10" fill="${C.bg}"/><rect x="${x - 3}" y="${y - 10}" width="6" height="22" fill="${M.steelLit}"/>` +
    `<path d="M${x - 30} ${y - 14}Q${x} ${y - 70} ${x + 30} ${y - 14}Z" fill="${M.paint}"/>` +
    `<path d="M${x - 26} ${y - 16}H${x + 26}" stroke="${M.rubberLit}" stroke-width="4"/>` +
    `<path d="M${x - 9} ${y - 20}l18 -6l-18 -6l18 -6l-18 -6" fill="none" stroke="${M.steelLit}" stroke-width="2.5"/>` +
    `<rect x="${x - 4}" y="${y - 66}" width="8" height="22" fill="${M.steel}"/><rect x="${x - 12}" y="${y - 72}" width="24" height="8" rx="3" fill="${M.steelLit}"/>`;
  const gx = x + 34, gy = y - 38;
  s += `<path d="M${x + 24} ${y - 6}H${gx}V${gy + 14}" fill="none" stroke="${M.steel}" stroke-width="4"/>` +
    `<circle cx="${gx}" cy="${gy}" r="15" fill="${M.steelDark}"/><circle cx="${gx}" cy="${gy}" r="12" fill="${M.face}"/>` +
    `<g transform="translate(${gx} ${gy})"><g id="reg-needle"><path d="M-1.3 2L0 -10L1.3 2Z" fill="${C.bg}"/></g><circle r="2" fill="${C.bg}"/></g>`;
  return s;
}

// The air tools of airlab.catalog.TOOLS, each drawn in side view on its hose (local units, about 110 x 72,
// scaled by t.k). Anything not in the catalog (a mission's air tool) is drawn as the impact wrench.
//   impact_wrench  pistol grip with trigger, motor housing with exhaust slots, hammer case, square drive and a
//                  hex socket that turns while air flows
//   air_ratchet    straight handle with a lever, ratchet head and drive turning while air flows
//   die_grinder    straight motor body with a lever, collet and a burr turning while air flows
//   blow_gun       pistol grip and a long thin nozzle; air leaves the tip while it flows
//   spray_gun      pistol grip, a paint cup on top and the air cap; air leaves the cap while it flows
// A turning part shows the three visible edges of a hex passing across (path tool-flats-i, drawn every frame
// in the frame 89..109 x 9..29 and moved onto the part by TOOL_BIT); the dashed exhaust (tool-exhaust-i)
// shows that air is flowing, with no temperature claimed for it.
const TOOL_BIT = {          // [x, y, scale] of the turning part's centre, or null for a tool with none
  impact_wrench: [99, 19, 1], air_ratchet: [100, 20, 0.9], die_grinder: [101, 21, 0.6], blow_gun: null, spray_gun: null,
};
function toolArt(key) {
  const grip = `<path d="M22 34L18 70H40L44 34Z" fill="${M.rubberLit}"/><rect x="44" y="36" width="7" height="14" rx="2" fill="${M.steel}"/>`;
  switch (key) {
    case "air_ratchet":
      return { hose: [2, 20], exhaust: "M4 30v22", art:
        `<rect x="0" y="10" width="82" height="20" rx="9" fill="${M.paint}"/>` +
        `<path d="M8 16h36M8 24h36" stroke="${M.paintDark}" stroke-width="3"/>` +
        `<path d="M14 31h46l-6 6H18Z" fill="${M.steel}"/>` +
        `<rect x="80" y="6" width="34" height="28" rx="12" fill="${M.steelDark}"/><circle cx="100" cy="20" r="11" fill="${M.steel}"/>` };
    case "die_grinder":
      return { hose: [2, 21], exhaust: "M4 30v22", art:
        `<rect x="0" y="10" width="70" height="22" rx="10" fill="${M.paint}"/>` +
        `<path d="M8 15v12M14 15v12M20 15v12" stroke="${M.paintDark}" stroke-width="2.5"/>` +
        `<path d="M24 9h38l-4-5H28Z" fill="${M.steel}"/>` +
        `<rect x="68" y="14" width="14" height="14" rx="3" fill="${M.steelDark}"/><rect x="82" y="19" width="12" height="4" fill="${M.steel}"/>` +
        `<rect x="94" y="14" width="14" height="14" rx="5" fill="${M.steelLit}"/>` };
    case "blow_gun":
      return { hose: [30, 68], exhaust: "M112 22h26", art: grip +
        `<rect x="8" y="12" width="48" height="24" rx="10" fill="${M.paint}"/><rect x="54" y="20" width="56" height="5" rx="2" fill="${M.steel}"/>` +
        `<rect x="104" y="18" width="8" height="9" rx="2" fill="${M.steelDark}"/>` };
    case "spray_gun":
      return { hose: [30, 68], exhaust: "M90 28h26", art: grip +
        `<path d="M24 22L28 0H50L54 22Z" fill="${M.alu}"/><rect x="26" y="-3" width="26" height="5" rx="2" fill="${M.aluDark}"/>` +
        `<rect x="4" y="20" width="70" height="18" rx="7" fill="${M.paint}"/><rect x="72" y="18" width="16" height="22" rx="5" fill="${M.steelDark}"/>` };
    default:
      return { hose: [30, 68], exhaust: "M26 72v24", art: grip +
        `<rect x="0" y="0" width="66" height="38" rx="10" fill="${M.paint}"/>` +
        `<rect x="6" y="6" width="18" height="26" rx="3" fill="${M.paintDark}"/>` +
        `<path d="M9 12h12M9 19h12M9 26h12" stroke="${M.paintLit}" stroke-width="2"/>` +
        `<rect x="64" y="6" width="18" height="26" rx="4" fill="${M.steelDark}"/><rect x="82" y="14" width="7" height="10" fill="${M.steel}"/>` +
        `<rect x="89" y="9" width="20" height="20" rx="2" fill="${M.steel}"/>` };
  }
}
function artTool(i, t, manX, key) {
  const k = t.k, kind = key in TOOL_BIT ? key : "impact_wrench", a = toolArt(kind), bit = TOOL_BIT[kind];
  let s = "";
  // hose from the quick coupler on the manifold branch to the tool's air inlet
  const [hx, hy] = a.hose;
  s += `<path d="M${manX + 30} ${t.branchY}C${manX + 50} ${t.branchY} ${r1(t.x + hx * k - 20)} ${t.branchY} ${r1(t.x + hx * k)} ${r1(t.y + hy * k)}" fill="none" stroke="${M.rubber}" stroke-width="7" stroke-linecap="round"/>` +
    `<rect x="${manX + 14}" y="${t.branchY - 7}" width="16" height="14" rx="3" fill="${M.steelLit}"/>`;
  s += `<g transform="translate(${t.x} ${t.y}) scale(${k})">` + a.art;
  const place = bit ? `transform="translate(${r1(bit[0] - 99 * bit[2])} ${r1(bit[1] - 19 * bit[2])}) scale(${bit[2]})"` : `display="none"`;
  s += `<g ${place}><path id="tool-flats-${i}" stroke="${M.steelDark}" stroke-width="2"/></g>`;
  s += `<path id="tool-exhaust-${i}" d="${a.exhaust}" stroke="${STILL_AIR}" stroke-width="3.5" stroke-linecap="round" stroke-dasharray="2 8" opacity="0"/>`;
  return s + `</g>`;
}

// =========================================================================================== mount
// Each moving thing has a phase that the animation loop advances by its rate (per second) times the frame
// time. `anims` exposes these channels like Web Animations (playbackRate, currentTime) for tests and tools.
function channel(s, key) {
  return {
    get playbackRate() { return s.rates[key] || 0; },
    get currentTime() { return (s.motion[key] || 0) * 1000; },
  };
}
function mount(root) {
  ensureFont();
  const $ = (id) => root.getElementById(id);
  const stage = $("stage"), svg = $("world"), layer = $("layer");
  const s = {
    root, stage, svg, setState: null, outbox: [], d: null,
    mountId: Math.random().toString(36).slice(2, 10), arrivals: [], lastSeq: -1,
    prev: null, target: null, t0: 0, dur: 200, geomKey: "", g: null, pm: null,
    open: memory.open, sigs: {}, drag: null, interacting: false, toastId: null, replayStart: null,
    motion: memory.motion || { crank: 0, belt: 0, fan: 0, tool0: 0, tool1: 0, tool2: 0, heat: 0, tankfan: 0, relief: 0 },
    rates: {}, airKeys: [], preview: null,
  };
  svg.dataset.mountId = s.mountId;
  svg.__dbg = s;                                            // test hook for tests/e2e
  s.tempColour = tempColour;                                // test hook: the scale theme.py sent
  svg.dataset.restoredMs = memory.motion ? Math.round((memory.motion.crank || 0) * 1000) : 0;
  // Test-only: draw the plant for a layout descriptor with given live values (merged over the view), kept
  // across every later update until s.preview(null). Reached only through svg.__dbg, never by a player.
  s.preview = (spec) => { s.previewSpec = spec; if (s.d) apply(s, s.d); return true; };
  s.anims = {
    air: [0, 1, 2, 3].map((i) => channel(s, ["air:intake", "air:discharge", "air:to_tank", "air:to_tool"][i])),
    fly: channel(s, "crank"), fan: channel(s, "fan"), tool: channel(s, "tool0"),
    heatAc: channel(s, "heat"), heatTank: channel(s, "heatTank"),
  };

  // ---- the HTML layer follows the SVG's "meet" scaling, so both share world coordinates
  const fit = () => {
    const r = stage.getBoundingClientRect();
    const k = Math.min(r.width / WORLD_W, r.height / WORLD_H);
    s.k = k; s.ox = (r.width - WORLD_W * k) / 2; s.oy = (r.height - WORLD_H * k) / 2;
    layer.style.transform = `translate(${s.ox}px, ${s.oy}px) scale(${k})`;
  };
  new ResizeObserver(fit).observe(stage);
  fit();
  if (memory.target) s.prev = s.target = memory.target;

  // ---- events to Python
  s.emit = (kind, value = null) => {
    s.outbox.push({ id: ++memory.eventId, kind, value });
    if (s.setState) s.setState("events", s.outbox.slice());
  };

  // ---- parts open their pop-out. Its key is the part, with an index where a part has several: "tool:1" is
  // the second tool, "tank:1" the second receiver (the tank is one part with a hit area per receiver),
  // "add-tool:2" the add point in the third tool's row.
  const openPart = (el, e = null) => {
    // which receiver was clicked: the one under the pointer (its drawing lies over its hit area, so the
    // event's target is the drawing, not the hit area)
    let tank = 0;
    if (el.dataset.part === "tank" && e && s.g && s.g.tanks.length > 1) {
      const pt = svg.createSVGPoint(); pt.x = e.clientX; pt.y = e.clientY;
      const wx = pt.matrixTransform(svg.getScreenCTM().inverse()).x;
      tank = wx > (s.g.tanks[0].right + s.g.tanks[1].x) / 2 ? 1 : 0;
    }
    const part = el.dataset.part;
    const key = part === "tool" && el.dataset.tool !== "0" ? `tool:${el.dataset.tool}`
      : part === "tank" && tank ? `tank:${tank}`
        : part === "add-tool" ? `add-tool:${el.dataset.row}` : part;
    s.open = memory.open = s.open === key ? null : key; s.sigs.bubble = null;
    memory.tipDone = true; drawTip(s);
    renderBubble(s);
  };
  root.querySelectorAll(".part").forEach((el) => {
    el.addEventListener("click", (e) => { e.stopPropagation(); openPart(el, e); });
    el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openPart(el); } });
  });
  svg.addEventListener("click", () => {
    if (s.badgeOpen) { s.badgeOpen = null; drawBadges(s); }
    if (s.open && s.open !== "predict") { s.open = memory.open = null; renderBubble(s); }
  });
  // Escape closes the open warning or pop-out. Listened for on the page as well as in the scene: a click on
  // an option rebuilds the pop-out, the focused button goes away and focus falls back to the page body.
  const onEscape = (e) => {
    if (e.key !== "Escape" || !svg.isConnected) return;
    if (s.badgeOpen) { s.badgeOpen = null; drawBadges(s); return; }
    if (s.open && s.open !== "predict") { s.open = memory.open = null; renderBubble(s); }
  };
  root.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); onEscape(e); } });
  document.addEventListener("keydown", onEscape);

  // ---- transport
  // Leaving mid-run loses the run, so the first click asks and a second click within CONFIRM_MS leaves.
  $("btn-menu").addEventListener("click", () => {
    const ph = s.d && s.d.v.phase;
    const live = ph === "running" || ph === "awaiting_prediction";
    if (!live || (s.menuAsk && performance.now() < s.menuAsk)) { s.menuAsk = null; drawMenu(s); s.emit("menu"); return; }
    s.menuAsk = performance.now() + CONFIRM_MS;
    drawMenu(s);
    setTimeout(() => drawMenu(s), CONFIRM_MS + 30);
  });
  $("btn-main").addEventListener("click", () => {
    const ph = s.d && s.d.v.phase;
    if (ph === "build") s.emit("start");
    else if (ph === "running") s.emit("pause", !s.d.paused);
  });
  $("btn-reset").addEventListener("click", () => s.emit("reset"));
  $("btn-rule").addEventListener("click", () => s.emit("rule"));
  $("btn-cond").addEventListener("click", (e) => {
    e.stopPropagation();
    s.open = memory.open = s.open === "conditions" ? null : "conditions"; s.sigs.bubble = null;
    memory.tipDone = true; drawTip(s);
    renderBubble(s);
  });
  // Quick clicks step on from the speed last asked for, not from the last one Python echoed back.
  $("btn-speed").addEventListener("click", () => {
    const sp = s.d.speeds, from = s.speedAsked != null ? s.speedAsked : s.d.speed;
    s.speedAsked = sp[(sp.indexOf(from) + 1) % sp.length];
    setText($("cap-speed"), `×${s.speedAsked}`);
    s.emit("speed", s.speedAsked);
  });
  $("btn-end").addEventListener("click", () => s.emit("finish"));

  // ---- pop-out and banner controls (delegated: their HTML is rebuilt when its content changes)
  const bubble = $("bubble"), banner = $("banner");
  bubble.addEventListener("click", (e) => {
    e.stopPropagation();
    const b = e.target.closest("button");
    if (!b || b.disabled) return;
    if (b.classList.contains("close")) { s.open = memory.open = null; renderBubble(s); return; }
    if (b.dataset.slot) s.emit("option", { slot: b.dataset.slot, key: b.dataset.key });
    else if (b.dataset.plan) {                         // Build mode: a typed change to the plan (ui/build_parts.py)
      s.emit("plan", JSON.parse(b.dataset.plan));
      if (b.dataset.close) { s.open = memory.open = null; renderBubble(s); }
    }
    else if (b.dataset.start) s.emit("start_conditions", { [b.dataset.start]: Number(b.dataset.value) });
    else if (b.dataset.control === "tools_open") {       // Build mode: one tool's own trigger
      const open = [...s.d.v.operator.tools_open];
      open[Number(b.dataset.index)] = b.dataset.value === "true";
      s.emit("controls", { tools_open: open });
    } else if (b.dataset.control) {
      const raw = b.dataset.value;
      s.emit("controls", { [b.dataset.control]: raw === "true" ? true : raw === "false" ? false : raw });
    } else if (b.id === "predict-go") submitPrediction(s);
  });
  bubble.addEventListener("pointerdown", (e) => { if (e.target.type === "range") s.interacting = true; });
  bubble.addEventListener("input", (e) => { if (e.target.type === "range") rangeMoved(s, e.target); });
  bubble.addEventListener("change", (e) => { if (e.target.type === "range") { rangeMoved(s, e.target, true); s.interacting = false; } });
  bubble.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.id === "predict-input") submitPrediction(s); });
  banner.addEventListener("click", (e) => { if (e.target.closest("#banner-go")) s.emit("results"); });
  $("badge-more").addEventListener("click", (e) => {
    e.stopPropagation();
    if (e.target.closest(".close")) { s.badgeOpen = null; drawBadges(s); }
  });
  $("badges").addEventListener("click", (e) => {      // a warning opens to its full sentence, and closes again
    const b = e.target.closest(".badge");
    if (!b) return;
    e.stopPropagation();
    s.badgeOpen = s.badgeOpen === b.dataset.alarm ? null : b.dataset.alarm;
    drawBadges(s);
  });

  // ---- dragging the switch band on the tank's scale
  const toWorldY = (evt) => {
    const pt = svg.createSVGPoint();
    pt.x = evt.clientX; pt.y = evt.clientY;
    return pt.matrixTransform(svg.getScreenCTM().inverse()).y;
  };
  // Both handles share one drag: on press the mark nearer the pointer is taken; when the two marks are
  // closer than a handle (a narrow band), the first movement decides: up moves the cut-out, down the cut-in.
  const NEAR = 14;               // world units
  ["high", "low"].forEach((which) => {
    const hit = $("hit-" + which);
    hit.addEventListener("pointerdown", (e) => {
      if (hit.classList.contains("off")) return;
      e.stopPropagation();
      hit.setPointerCapture(e.pointerId);
      const sw = s.d.v.switch, y = toWorldY(e);
      const yH = pressureY(s, sw.P_high), yL = pressureY(s, sw.P_low);
      const pick = Math.abs(yH - yL) < NEAR ? null : (Math.abs(y - yH) <= Math.abs(y - yL) ? "high" : "low");
      s.drag = { owner: which, which: pick, y0: y, P_low: sw.P_low, P_high: sw.P_high, sent: 0 };
    });
    hit.addEventListener("pointermove", (e) => {
      if (!s.drag || s.drag.owner !== which) return;
      const y = toWorldY(e);
      if (!s.drag.which) {
        if (Math.abs(y - s.drag.y0) < 3) return;
        s.drag.which = y < s.drag.y0 ? "high" : "low";
      }
      dragTo(s, s.drag.which, y);
      const now = performance.now();
      if (now - s.drag.sent > 250) { s.drag.sent = now; s.emit("controls", { P_low: s.drag.P_low, P_high: s.drag.P_high }); }
    });
    const release = () => {
      if (!s.drag || s.drag.owner !== which) return;
      if (s.drag.which) {
        s.emit("controls", { P_low: s.drag.P_low, P_high: s.drag.P_high });
        s.dragHold = { P_low: s.drag.P_low, P_high: s.drag.P_high, until: performance.now() + 1500 };
      }
      s.drag = null;
    };
    hit.addEventListener("pointerup", release);
    hit.addEventListener("pointercancel", release);
    hit.addEventListener("click", (e) => e.stopPropagation());
  });

  // ---- the animation loop: advance the mechanism, tween the continuous numbers between two updates
  let lastFrame = performance.now();
  const frame = (now) => {
    if (!svg.isConnected) return;                         // unmounted: stop the loop
    const dt = Math.min(0.1, Math.max(0, (now - lastFrame) / 1000));
    lastFrame = now;
    if (!reducedMotion()) for (const k in s.rates) s.motion[k] = (s.motion[k] || 0) + s.rates[k] * dt;
    memory.motion = s.motion;
    memory.target = s.target;
    if (s.target && s.g) drawFrame(s, current(s, performance.now()));
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);

  // ---- the clock: one tick request at a time (a timer, not animation frames, so a hidden tab still ticks)
  s.tickSent = 0; s.answered = true; s.ticks = 0; s.slowAnswer = 0; s.retryWait = TICK_RETRY_MS;
  const clock = setInterval(() => {
    if (!svg.isConnected) { clearInterval(clock); return; }
    const period = s.d && s.d.tick_ms, now = performance.now();
    if (!period || !s.send) return;
    const retry = !s.answered && now - s.tickSent > s.retryWait;
    if ((s.answered && now - s.tickSent >= period) || retry) {
      // after an unanswered tick, wait twice as long before the next retry (until an answer comes back)
      s.retryWait = retry ? Math.min(TICK_RETRY_MAX_MS, s.retryWait * 2)
        : clamp(3 * s.slowAnswer, TICK_RETRY_MS, TICK_RETRY_MAX_MS);
      s.tickSent = now; s.answered = false;
      s.send("tick", ++s.ticks);
    }
  }, 40);
  return s;
}

// values at time `now`, between the previous and the newest snapshot
function current(s, now) {
  const f = clamp((now - s.t0) / s.dur, 0, 1);
  const out = {};
  for (const k in s.target) {
    const a = s.prev && s.prev[k], b = s.target[k];
    out[k] = typeof a === "number" && typeof b === "number" ? lerp(a, b, f) : b;
  }
  if (s.replay && s.replayStart != null) {                 // Predict the Sag: play the cooling back
    const r = s.replay, u = clamp((now - s.replayStart) / REPLAY_MS, 0, 1) * (r.length - 1);
    const i = Math.min(Math.floor(u), r.length - 2), g = u - i;
    if (r.length > 1) {
      for (const k of ["P", "T", "t"]) out[k] = lerp(r[i][k], r[i + 1][k], g);
      out.Qloss = lerp(r[i].Q_loss, r[i + 1].Q_loss, g);
    }
    out.replayDone = u >= r.length - 1;
  }
  return out;
}

function numbers(v, pm) {
  const out = {
    P: v.tank.P, T: v.tank.T, W: pm.W, Qac: pm.ac.Q, Qloss: v.tank.Q_loss, t: v.clock.t,
    Pset: v.tank.P_settled, store: v.flows.to_tank - v.flows.to_tool - v.flows.relief,
  };
  for (const p of pm.points) { out["T" + p.id] = p.T; out["P" + p.id] = p.P; }
  pm.stages.forEach((sg, i) => { out["W" + i] = sg.W; });
  if (pm.ic) out.Qic = pm.ic.Q;
  if (pm.reg) out.Preg = pm.reg.P_out;
  return out;
}

const setText = (el, text) => { if (el && el.textContent !== text) el.textContent = text; };

// =========================================================================================== apply data
function apply(s, d) {
  const now = performance.now();
  // the answer to the newest tick: how long the server took (the slowest recent answer sets the retry wait)
  if (!s.answered && d.tick === s.ticks) s.slowAnswer = Math.max(now - s.tickSent, s.slowAnswer * 0.8);
  s.answered = true;
  const $ = (id) => s.root.getElementById(id);
  if (s.previewSpec) d = { ...d, preview: s.previewSpec, v: merged(d.v, s.previewSpec.v || {}) };
  const v = d.v;
  if (d.seq !== s.lastSeq) {                               // a new plant step: time the tween by the arrivals
    s.arrivals.push(now);
    if (s.arrivals.length > 400) s.arrivals.shift();
    const n = s.arrivals.length;
    if (n > 2) s.dur = clamp(s.arrivals[n - 1] - s.arrivals[n - 2], 60, 1000);
    s.lastSeq = d.seq;
  }
  const pm = plantModel(d);
  s.pm = pm;
  const nums = numbers(v, pm);
  const running = v.phase === "running" && !d.paused && !(d.preview && d.preview.still);
  // tween only while the plant moves; a finished, paused or not yet started plant shows its exact numbers
  s.prev = s.target && running ? current(s, now) : nums;
  s.target = nums;
  s.t0 = now;
  s.d = d;
  s.outbox = s.outbox.filter((e) => e.id > d.ack);
  s.stage.dataset.phase = v.phase;

  // The drawing changes only with the layout and the equipment, and with the height of the mission text in
  // the top-left corner, measured in the build phase (the objectives' values hold their room, see holdValue),
  // so the DOM never changes while a run plays.
  drawHud(s);
  if (v.phase === "build" || s.hudBottom == null) {
    const lines = ["m-title", "m-brief", "m-objectives"].flatMap((id) => lineBoxes(s, $(id)));
    s.hudBottom = Math.round(Math.max(0, ...lines.map((b) => b.y + b.h)));
  }
  const gk = JSON.stringify([pm.layout, pm.points.map((p) => p.role), pm.build, s.hudBottom, !!d.buildmode]);
  if (gk !== s.geomKey) { s.geomKey = gk; s.g = compose(pm, d.art, s.hudBottom, ghostsOf(pm, !!d.buildmode)); drawEquipment(s); }
  const g = s.g;
  // Build mode's add points and its rule button exist only in the build phase
  const adding = !!d.buildmode && v.phase === "build";
  s.root.querySelectorAll(".part.add").forEach((el) => el.toggleAttribute("hidden", !(adding && el.dataset.has)));
  g.addsShown = adding;
  $("btn-rule").hidden = !adding;
  // the run's conditions (free play and Build mode) are set before it starts
  const cond = $("btn-cond");
  cond.hidden = !(d.start && v.phase === "build");
  cond.setAttribute("aria-expanded", String(s.open === "conditions"));
  if (cond.hidden && s.open === "conditions") s.open = memory.open = null;

  // rates of everything that moves: proportional to the mass flow through it, zero when paused or stopped
  const moving = running || !!(d.preview && d.preview.moving);
  const spd = Math.min(1 + Math.log10(Math.max(1, d.speed || 1)) * 0.5, 2);     // game speed, capped
  const rate = (mdot) => (moving && mdot > 0 ? clamp(mdot / FLOW_REF, 0.15, 2.5) * spd : 0);
  const on = pm.running, fl = pm.flows, acOn = pm.ac.fitted && pm.ac.on;
  s.rates.crank = on ? rate(fl.discharge) * BASE_HZ * 2 * Math.PI : 0;        // rad/s
  s.flow = fl;
  pm.tools.forEach((t, i) => { s.rates["tool" + i] = rate(t.flow) * 9; });
  for (const key of Object.keys(fl)) s.rates["air:" + key] = rate(fl[key]) * AIR_SPEED;
  s.rates.fan = on && acOn && pm.ac.kind === "hp" && moving ? 9 * spd : 0;
  s.rates.icfan = on && pm.ic && pm.ic.on && pm.ic.kind === "hp" && moving ? 9 * spd : 0;
  s.rates.tankfan = moving && g.tanks.some((t) => t.wall === "finned") ? 7 : 0;
  s.rates.heat = moving && on && (acOn || (pm.ic && pm.ic.on)) ? clamp(Math.abs(pm.ac.Q || (pm.ic && pm.ic.Q) || 0) / HEAT_REF, 0.2, 3) * 18 : 0;
  s.rates.heatTank = moving ? clamp(Math.abs(v.tank.Q_loss) / HEAT_REF, 0.2, 3) * 18 : 0;
  s.rates.relief = moving && v.relief.open ? 40 : 0;

  // the air particles: colour = temperature in that pipe, grey and faint when nothing flows
  const Tof = (p) => (p ? p.T : null), reg = pm.at("regulator_out");
  const pipeT = { intake: Tof(pm.at("intake")), ic_in: Tof(pm.at("stage_1_out")),
    ic_out: Tof(pm.at("intercooler_out") || pm.at("stage_1_out")), discharge: Tof(pm.disLast),
    bypass: Tof(pm.disLast), to_tank: Tof(pm.intoTank), join: v.tank.T, to_tool: v.tank.T,
    manifold: reg ? reg.T : v.tank.T };
  s.root.querySelectorAll(".air").forEach((el) => {
    const name = el.dataset.pipe, mdot = fl[el.dataset.flow] || 0;
    const Tp = name.startsWith("branch") ? pipeT.manifold : pipeT[name];
    el.setAttribute("stroke", mdot > 0 && Tp != null ? tempColour(Tp) : STILL_AIR);
    el.classList.toggle("still", !(mdot > 0));
  });
  $("part-aftercooler").classList.toggle("bypassed", pm.ac.fitted && !pm.ac.on);

  updateLabels(s);
  drawFrame(s, current(s, now));        // every live value written now, so placements below can avoid it
  drawGauge(s);
  drawTrace(s);
  drawBadges(s);
  drawTransport(s);
  drawTip(s);
  drawToast(s);

  // Predict the Sag: the prediction bubble opens by itself; after the answer the cooling plays back
  if (v.phase === "awaiting_prediction" && s.open !== "predict") { s.open = memory.open = "predict"; s.sigs.bubble = null; }
  if (v.phase !== "awaiting_prediction" && s.open === "predict") { s.open = memory.open = null; s.sigs.bubble = null; }
  if (d.replay && !s.replay) { s.replay = d.replay; s.replayStart = now; }
  if (!d.replay) { s.replay = null; s.replayStart = null; }
  renderBubble(s);
  drawBanner(s, now);
}

// =========================================================================================== equipment
// Draw every machine, pipe, state point and caption for the current layout and equipment. Runs when the
// layout or the equipment changes (in the build phase); never while a run plays.
function drawEquipment(s) {
  const $ = (id) => s.root.getElementById(id);
  const g = s.g, pm = s.pm, L = pm.layout;
  $("floor").setAttribute("y", FLOOR_Y); $("floor").setAttribute("height", 3000);

  // control volumes
  $("cv").innerHTML = g.cvs.map((b) => `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="12"/>`).join("");

  // pipes: casing, bore, particles. The particles are a dashed stroke whose offset the loop advances.
  let ph = "";
  for (const [name, d, flow, wide] of g.pipes) {
    const w = 18 * wide;
    ph += `<path class="pipe-case" d="${d}" stroke-width="${w}"/><path class="pipe-bore" d="${d}" stroke-width="${w - 7}"/>` +
      `<path class="air" data-pipe="${name}" data-flow="${flow}" d="${d}" stroke-width="${6 * wide}" stroke-dasharray="2 20"/>`;
  }
  // unions where the pipe meets each part
  const unions = [[g.riseX, g.cooler.inY], [g.first.x - 10, g.PIPE_Y], [g.tank.right + 10, g.outY]];
  if (g.cooler.kind !== "none") unions.push([g.cooler.x + g.cooler.w + 8, g.cooler.outY]);
  ph += unions.map(([x, y]) => `<rect class="pipe-union" x="${x - 4}" y="${y - 13}" width="8" height="26" rx="2"/>`).join("");
  $("pipes").innerHTML = ph;

  // heat leaving: waves rising over the coolers, waves beside the tank wall
  let heat = "";
  if (g.cooler.kind !== "none") {
    for (let i = 0; i < 4; i++) {
      const x = g.cooler.x + 30 + i * (g.cooler.w - 60) / 3;
      heat += `<path class="heat-wave" data-heat="ac" d="M${x} ${g.cooler.y - 6}q6 -6 0 -12t0 -12t0 -12" stroke="${C.warm}" stroke-dasharray="6 6"/>`;
    }
  }
  if (pm.two && pm.ic.fitted) {               // one wave over the middle of the core, between its states' values
    const ic = g.comp.ic, x = (ic.a[0] + ic.b[0]) / 2;
    heat += `<path class="heat-wave" data-heat="ic" d="M${r1(x)} ${r1(ic.y - 4)}q5 -5 0 -10t0 -10t0 -10" stroke="${C.warm}" stroke-dasharray="6 6"/>`;
  }
  const tk = g.first;
  heat += [0.45, 0.6].map((f) => `<path class="heat-wave" data-heat="tank" d="M${tk.x - 10} ${tk.y + tk.h * f}q-7 -6 -14 0t-14 0t-14 0" stroke="${C.warm}" stroke-dasharray="6 6"/>`).join("");
  $("heat").innerHTML = heat;

  // the machines
  const hit = (x, y, w, h) => `<rect class="hit" x="${x}" y="${y}" width="${w}" height="${h}" rx="10"/>`;
  const c = g.comp;
  $("part-compressor").innerHTML = defs() + hit(c.x - 6, c.y - 6, c.w + 12, c.h + 6) + artCompressor(g, pm) +
    `<rect id="comp-base" x="${c.x}" y="${c.y}" width="${c.w}" height="${c.h}" fill="transparent"/>` +
    `<g id="alert-comp" hidden><circle class="disc" r="19"/><circle class="ring" r="16" stroke-width="4"/>` +
    `<path class="mark" d="M0 -8v8l5 4" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/></g>`;
  // the intercooler sits on the compressor, above the V; it is a part of its own (its pop-out)
  const icEl = $("part-intercooler");
  icEl.innerHTML = pm.two ? hit(c.ic.x - 6, c.ic.y - 6, c.ic.w + 12, c.ic.h + 12) + artIntercooler(g, pm.ic.kind, s.d.buildmode) : "";
  icEl.toggleAttribute("hidden", !pm.two);
  icEl.classList.toggle("empty-slot", pm.two && !pm.ic.fitted);
  const co = g.cooler;
  $("part-aftercooler").innerHTML = hit(co.x - 8, co.y - 8, co.w + 16, (co.kind === "none" ? co.h + 16 : FLOOR_Y - co.y + 8)) + artCooler("ac", co, co.kind, co.k);
  drawAddPoints(s);
  $("part-aftercooler").classList.toggle("empty-slot", co.kind === "none");
  const tankEl = $("part-tank");
  let tankArt = "";
  g.tanks.forEach((t, i) => { tankArt += artTank(i, t, i === 0); });
  // the pressure switch on the line into the first tank: it starts and stops the compressor
  const swx = g.first.x - 22, swy = g.first.y + g.first.head + 34;
  tankArt += `<path d="M${swx + 10} ${swy - 6}H${g.first.x + 2}" stroke="${M.steel}" stroke-width="4"/>` +
    `<rect x="${swx - 14}" y="${swy - 20}" width="28" height="26" rx="4" fill="${M.paintLit}"/>` +
    `<g transform="translate(${swx - 8} ${swy - 7})"><g id="switch-lever"><rect x="0" y="-2" width="16" height="4" rx="2" fill="${M.face}"/></g></g>`;
  // one hit area per receiver (data-tank marks each; a click opens the receiver under the pointer); the gaps between them belong to the first
  const tankHits = g.tanks.map((t, i) => {
    const x0 = i ? t.x - 12 : Math.min(...g.tanks.map((u) => u.x)) - 14, x1 = i ? t.right + 14 : (g.tanks[1] ? g.tanks[1].x - 12 : t.right + 14);
    return `<rect class="hit" data-tank="${i}" x="${r1(x0)}" y="${r1(t.y - 30)}" width="${r1(x1 - x0)}" height="${r1(FLOOR_Y - t.y + 30)}" rx="10"/>`;
  }).join("");
  tankEl.innerHTML = tankHits + tankArt;
  const regEl = $("part-regulator");
  const realReg = g.reg && !g.reg.ghost;
  regEl.innerHTML = realReg ? hit(g.reg.cx - 40, g.outY - 84, 100, 112) + artRegulator(g.reg, g.outY) : "";
  regEl.toggleAttribute("hidden", !realReg);
  ["part-tool", "part-tool-2", "part-tool-3"].forEach((id, i) => {
    const t = g.tools[i], el = $(id);
    el.innerHTML = t ? hit(g.manX + 10, t.y - 8, t.x + t.w + 8 - g.manX - 10, t.branchY + 12 - t.y) + artTool(i, t, g.manX, pm.layout.tools[i] && pm.layout.tools[i].key) : "";
    el.toggleAttribute("hidden", !t);
  });
  // the relief puffs, over the relief valve
  const relX = g.first.cx + g.first.w * 0.18, relY = g.first.y + g.first.head * 0.25 - 22;
  s.relief = { x: relX + 14, y: relY };
  if (!$("relief-puff")) {
    const gp = document.createElementNS("http://www.w3.org/2000/svg", "g");
    gp.id = "relief-puff";
    $("part-tank").after(gp);
  }
  $("relief-puff").innerHTML = [0, 1, 2].map((i) => `<circle class="puff" data-i="${i}" r="5" fill="${C.dim}" opacity="0"/>`).join("");

  // state points (numbered) and their two values
  let st = "";
  for (const p of g.states) {
    // the tank's number goes beside its readout (placed with it, see tankReadout)
    st += `<g class="state-pt" id="pt-${p.n}" transform="translate(${p.x || 0} ${p.y || 0})"><circle r="14" fill="${C.text}"/>` +
      `<text y="6" font-size="18" fill="${C.bg}">${p.n}</text></g>`;
    if (p.mode === "read") { s.tankPoint = p.n; continue; }
    const big = p.kind === "dis1" && !pm.two;
    if (p.mode === "h") {
      st += `<text id="s${p.n}-T" x="${p.x}" y="${p.y - 26}" font-size="${big ? 30 : 24}"></text>` +
        `<text id="s${p.n}-P" class="txt-dim" x="${p.x}" y="${p.y + 40}" font-size="18" font-weight="600"></text>`;
    } else if (p.mode === "b") {
      st += `<text id="s${p.n}-T" x="${p.x}" y="${p.y + 44}" font-size="24"></text>` +
        `<text id="s${p.n}-P" class="txt-dim" x="${p.x}" y="${p.y + 66}" font-size="18" font-weight="600"></text>`;
    } else {                                           // "a": above the intercooler core
      st += `<text id="s${p.n}-T" x="${r1(p.lx)}" y="${r1(p.ty)}" font-size="24"></text>` +
        `<text id="s${p.n}-P" class="txt-dim" x="${r1(p.lx)}" y="${r1(p.ty + 22)}" font-size="18" font-weight="600"></text>`;
    }
  }
  $("states").innerHTML = st;

  // captions beside each part: its name with its rating, then its live values
  const cap = (id, x, y, cls = "", size = 18, weight = 600, anchor = "middle") =>
    `<text id="${id}" class="${cls}" x="${r1(x)}" y="${r1(y)}" font-size="${size}" font-weight="${weight}" text-anchor="${anchor}"></text>`;
  let lab = "";
  const ccx = Math.max(56, c.x + 4);                  // left-aligned under the machine
  lab += cap("comp-name", ccx, FLOOR_Y + 24, "", 20, 800, "start") + cap("comp-flow", ccx, FLOOR_Y + 46, "txt-dim", 18, 600, "start") +
    cap("comp-power", ccx, FLOOR_Y + 68, "txt-dim", 18, 600, "start");
  const acy = co.y - 96;
  lab += cap("ac-name", co.cx, acy, "", 20, 800) + cap("ac-flow", co.cx, acy + 22, "txt-dim") + cap("ac-heat", co.cx, acy + 44, "txt-dim");
  // the intercooler's captions above the compressor's boundary (its states' values are inside, over the core)
  if (pm.two) lab += cap("ic-name", c.ic.x + c.ic.w / 2, c.y - 8 - 36, "", 20, 800) + cap("ic-heat", c.ic.x + c.ic.w / 2, c.y - 8 - 14, "txt-dim");
  // the tank's captions under its readout, centred above the receivers
  const rd = g.read;
  lab += cap("tank-name", rd.cx, rd.bottom - 66, "", 20, 800) + cap("tank-store", rd.cx, rd.bottom - 44, "txt-dim") +
    cap("tank-loss", rd.cx, rd.bottom - 22, "txt-dim") + cap("tank-settled", rd.cx, rd.bottom, "txt-dim");
  const cv = g.cvs.find((b) => b.kind === "transient");
  lab += cap("tank-kind", cv.x + 8, cv.y + cv.h + 22, "txt-dim", 18, 700, "start");
  // the regulator's name and setting on the floor under it (its outlet pressure is its state point's label)
  if (g.reg && !g.reg.ghost) {
    lab += cap("reg-name", g.reg.cx + 10, FLOOR_Y + 46, "", 18, 700) + cap("reg-kind", g.reg.cx + 10, FLOOR_Y + 68, "txt-dim", 18, 600);
  }
  g.tools.forEach((t, i) => {
    const sfx = i ? `-${i + 1}` : "";
    lab += cap("tool-name" + sfx, t.labelX, t.branchY + TOOL_CAP, "", 20, 800, "start") +
      cap("tool-need" + sfx, t.labelX, t.branchY + TOOL_CAP + TOOL_LINE, "txt-dim", 18, 600, "start") +
      cap("tool-flow" + sfx, t.labelX, t.branchY + TOOL_CAP + 2 * TOOL_LINE, "txt-dim", 18, 600, "start");
  });
  $("labels").innerHTML = lab;
  // the readout sits above the captions
  const rp = $("tank-p");
  rp.setAttribute("y", rd.bottom - 98);
  s.sigs.tankP = null;
  s.sigs.badges = null;
}

// Build mode's add points: a dashed outline with a plus and a one-word label at every empty position the
// player can fill (a second stage above the compressor, a second tank beside the first, a regulator on the
// line to the tools, a second and third tool on the manifold). Clicking one opens what can go there. They are
// drawn for a Build session only, and shown only in its build phase (see apply).
function drawAddPoints(s) {
  const $ = (id) => s.root.getElementById(id), g = s.g, on = !!s.d.buildmode;
  // a tall outline has its plus over its label; a low one (the second stage) has them side by side
  const mark = (x, y, w, h, label, shape = null) => {
    const low = h < 70, cx = low ? x + 28 : x + w / 2, cy = low ? y + h / 2 : y + h / 2 - 10;
    const text = low ? `<text class="add-label" x="${r1(x + 50)}" y="${r1(cy + 6)}" font-size="18" font-weight="700">${label}</text>`
      : `<text class="add-label" x="${r1(cx)}" y="${r1(cy + 34)}" text-anchor="middle" font-size="18" font-weight="700">${label}</text>`;
    return `<rect class="hit" x="${r1(x - 6)}" y="${r1(y - 6)}" width="${r1(w + 12)}" height="${r1(h + 12)}" rx="10"/>` +
      `<g class="add-mark">${shape || `<rect class="slot" x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="10"/>`}` +
      `<path class="plus" d="M${r1(cx)} ${r1(cy - 11)}v22M${r1(cx - 11)} ${r1(cy)}h22"/>${text}</g>`;
  };
  const adds = {};
  const st = g.comp.addStage;
  if (on && st) adds["add-stage"] = [st.x, st.y, st.w, st.h, "second stage", null];
  const gt = g.ghostTank;
  if (on && gt) {
    const { x, y, w, h } = gt, hd = gt.head, b = gt.bottom;
    const shell = `<path class="slot" d="M${r1(x)} ${r1(y + hd)}A${r1(w / 2)} ${r1(hd)} 0 0 1 ${r1(x + w)} ${r1(y + hd)}V${r1(b - hd)}` +
      `A${r1(w / 2)} ${r1(hd)} 0 0 1 ${r1(x)} ${r1(b - hd)}Z"/>`;
    adds["add-tank"] = [x, y, w, b - y, "tank", shell];
  }
  if (on && g.reg && g.reg.ghost) adds["add-regulator"] = [g.reg.cx - 46, g.outY - 76, 112, 70, "regulator", null];
  for (const t of g.ghostTools || []) if (on) adds[`add-tool-${t.i + 1}`] = [t.x - 4, t.y - 4, t.w + 8, t.h + 8, "tool", null];
  for (const id of ["add-stage", "add-tank", "add-regulator", "add-tool-2", "add-tool-3"]) {
    const el = $("part-" + id), a = adds[id];
    el.innerHTML = a ? mark(...a) : "";
    el.dataset.has = a ? "1" : "";
  }
  g.adds = Object.fromEntries(Object.entries(adds).map(([k, a]) => [k, a.slice(0, 4)]));
}

// =========================================================================================== per update
// Text that changes with the data (not every frame).
function updateLabels(s) {
  const $ = (id) => s.root.getElementById(id);
  const d = s.d, v = d.v, pm = s.pm, g = s.g;
  const b = v.build, names = b.names || {};
  for (const p of pm.points) setText($(`s${p.id}-P`), fmt.kpa(p.P));
  // the compressor's rating (catalog: delivery and isentropic efficiency) and its live flows
  const rc = pm.rated.compressor, fl = pm.flows;
  const [delivery] = splitName(rc.name || names.size || "");
  const eta = (rc.eta ?? b.eta_c).toFixed(2);
  setText($("comp-name"), pm.two ? `Two-stage compressor, ${delivery}, η ${eta} each` : `Compressor, ${delivery}, η ${eta}`);
  setText($("comp-flow"), pm.running ? `steady flow, ${fmt.gps(fl.intake)} in = ${fmt.gps(fl.discharge)} out`
    : "off: no air flows through it");
  setText($("ac-name"), !pm.ac.fitted ? "Aftercooler slot" : `Aftercooler, exit ${fmt.c(pm.ac.T_set)}`);
  setText($("ac-flow"), !pm.ac.fitted ? "none fitted" : `steady flow, ${fmt.gps(fl.discharge)} in = ${fmt.gps(fl.to_tank)} out`);
  if (pm.two) setText($("ic-name"), !pm.ic.fitted ? "No intercooler" : `Intercooler, exit ${fmt.c(pm.ic.T_set)}`);
  const vols = g.tanks.map((t) => `${Math.round(t.V * 1000)} L`);
  const wall = ((pm.rated.tanks && pm.rated.tanks[0] && pm.rated.tanks[0].wall_name) || names.wall || "").toLowerCase();
  setText($("tank-name"), g.tanks.length > 1 ? `Receivers, ${vols.join(" + ")}, one volume` : `Receiver, ${vols[0]}, ${wall}`);
  setText($("tank-kind"), "transient");
  pm.tools.forEach((t, i) => {
    const sfx = i ? `-${i + 1}` : "";
    setText($("tool-name" + sfx), t.name);
    // with several tools, each says its number (the warnings and the pop-outs name tools by number)
    setText($("tool-need" + sfx), pm.tools.length > 1 ? `Tool ${i + 1}, needs ${fmt.kpa(t.P_required)}` : `needs ${fmt.kpa(t.P_required)}`);
    setText($("tool-flow" + sfx), t.open ? `${fmt.gps(t.flow || 0)} used` : "valve closed");
  });
  if (pm.reg) {
    setText($("reg-name"), pm.reg.P_set != null ? `Regulator, set ${fmt.kpa(pm.reg.P_set)}` : "Regulator");
    setText($("reg-kind"), "steady flow, a throttle");
  }
  // the pressure switch's contact: closed while the compressor runs
  const lever = $("switch-lever");
  if (lever) lever.setAttribute("transform", pm.running ? "rotate(0)" : "rotate(-28)");
  placeStateLabels(s);
}

// State labels sit on their pipe, centred on the state point; a label wider than the room between its
// neighbours (the compressor's head on the left, the next pipe bend on the right) is set in a smaller size,
// never below 18 units. The intake's labels stay inside the compressor's dashed control-volume boundary
// instead of straddling it, and the intercooler's ("a") stay on their own side of the core's middle. Measured
// again whenever the text, the layout or the font's load state changes.
const LABEL_CLEAR = 6;
function placeStateLabels(s) {
  const g = s.g, $ = (id) => s.root.getElementById(id);
  for (const p of g.states) {
    if (p.mode !== "h" && p.mode !== "b" && p.mode !== "a") continue;
    const dis = (p.kind === "dis1" && !s.pm.two) || p.kind === "dis2";
    // the compressor's dashed boundary stands CV_PAD outside its drawing (see compose)
    const lo = p.mode === "a" ? p.lo : dis ? g.comp.x + g.comp.w + CV_PAD + LABEL_CLEAR : p.kind === "intake" ? g.comp.x - CV_PAD + 8 : -Infinity;
    const hi = p.mode === "a" ? p.hi : dis ? g.riseX - 9 - LABEL_CLEAR : Infinity;
    const at = p.mode === "a" ? p.lx : p.x;
    for (const el of [$(`s${p.n}-T`), $(`s${p.n}-P`)]) {
      if (!el) continue;
      if (!el.dataset.base) el.dataset.base = el.getAttribute("font-size");    // the size it is drawn at
      const size = Number(el.dataset.size || el.dataset.base);
      const key = `${el.textContent}|${size}|${g.comp.x}|${document.fonts.status}`;
      if (el.dataset.placed === key) continue;
      el.dataset.placed = key;
      el.setAttribute("font-size", size);
      let w = el.getComputedTextLength();
      if (w > hi - lo) { el.setAttribute("font-size", Math.max(18, Math.floor(size * (hi - lo) / w))); w = el.getComputedTextLength(); }
      el.setAttribute("x", Math.min(Math.max(at, lo + w / 2), hi - w / 2));
    }
  }
}

// =========================================================================================== per frame
function drawFrame(s, n) {
  const $ = (id) => s.root.getElementById(id);
  const d = s.d, v = d.v, g = s.g, pm = s.pm, mo = s.motion;
  // text: the newest snapshot (or, in the Predict the Sag playback, the played-back instant)
  const x = s.replay ? n : s.target;

  // ---- the tank: fill (pressure) and colour (temperature) in each level window, gauge needle, readout
  const f = clamp((n.P - v.room.P) / (v.tank.P_relief - v.room.P), 0, 1);
  const fillCol = tempColour(n.T);
  g.tanks.forEach((t, i) => {
    const el = $(`tank-fill-${i}`), w = t.win;
    if (!el) return;
    el.setAttribute("y", w.y + w.h * (1 - f)); el.setAttribute("height", w.h * f + 1); el.setAttribute("fill", fillCol);
  });
  const needle = $("gauge-needle");
  if (needle) needle.setAttribute("transform", `rotate(${-135 + 270 * f})`);
  tankReadout(s, x);
  if (s.replay) drawTrace(s, n.replayDone ? Infinity : n.t);

  // ---- state temperatures (only meaningful while air flows through the compressor)
  const flowing = pm.running;
  for (const p of g.states) {
    const el = $(`s${p.n}-T`);
    if (!el) continue;
    const T = x["T" + p.n];
    // the room air at the intake always has its temperature; the lines after the compressor carry air
    // only while it runs
    const moves = p.kind.startsWith("dis") || p.kind === "ic_out" || p.kind === "tank_in";
    const idle = moves && !flowing;
    setText(el, idle ? "no flow" : fmt.c(T));
    // "no flow" is a note, not a reading: set smaller than a temperature
    el.dataset.base = el.dataset.base || el.getAttribute("font-size");
    el.dataset.size = idle ? 20 : el.dataset.base;
    const hot = p.kind.startsWith("dis") && flowing && T > v.limits.T2_max;
    el.classList.toggle("danger", hot);
  }
  if (s.replay) {          // the cooling playback: the sealed lines read the tank pressure being played back
    for (const p of g.states) if (p.kind !== "intake") setText($(`s${p.n}-P`), fmt.kpa(n.P));
  }
  placeStateLabels(s);
  const W = pm.two ? pm.stages.map((sg, i) => x["W" + i] ?? sg.W) : [x.W];
  setText($("comp-power"), pm.two ? `${W.map((w) => w.toFixed(2)).join(" + ")} kW shaft power in` : `${fmt.kw(x.W)} shaft power in`);
  setText($("ac-heat"), !pm.ac.fitted ? "air goes straight to the tank" :
    !pm.ac.on ? "bypassed: no heat removed" : `${fmt.kw(x.Qac)} heat removed`);
  if (pm.two) setText($("ic-heat"), !pm.ic.fitted ? "the stages are joined by a bare pipe" :
    !pm.ic.on ? "bypassed: no heat removed" : `${fmt.kw(x.Qic ?? pm.ic.Q)} heat removed`);
  const st = s.replay ? 0 : x.store;
  const anyFlow = !s.replay && (v.flows.to_tank > 0 || v.flows.to_tool + v.flows.relief > 0);
  setText($("tank-store"), Math.abs(st) >= STEADY_FLOW ? `${st > 0 ? "storing" : "drawing down"} ${fmt.gps(Math.abs(st))}`
    : anyFlow ? "holding steady: in equals out" : "sealed: nothing in or out");
  setText($("tank-loss"), `${fmt.kw(x.Qloss)} heat ${x.Qloss >= 0 ? "lost to" : "gained from"} the room`);
  setText($("tank-settled"), x.Pset == null ? (v.mission.hide_settled ? "settled pressure: your prediction" : "")
    : `${fmt.kpa(x.Pset)} ${settleWords(x.T, v.room.T)}`);
  setText($("clock"), fmt.clock(n.t));

  // ---- the mechanism
  drawMechanism(s, x);
  // ---- air particles in the pipes, heat waves, fans, tools, relief
  s.root.querySelectorAll(".air").forEach((el) => {
    const key = "air:" + el.dataset.flow;
    el.setAttribute("stroke-dashoffset", r1(-(mo[key] || 0) % 22));
  });
  const heatQ = { ac: pm.running && pm.ac.on ? x.Qac : 0, ic: pm.running && pm.ic && pm.ic.on ? (x.Qic ?? pm.ic.Q) : 0, tank: x.Qloss };
  s.root.querySelectorAll(".heat-wave").forEach((el) => {
    const q = heatQ[el.dataset.heat];
    el.classList.toggle("off", !(Math.abs(q) > 0.005));
    el.setAttribute("stroke", q >= 0 ? C.warm : C.cool);
    const ph = el.dataset.heat === "tank" ? mo.heatTank || 0 : mo.heat || 0;
    el.setAttribute("stroke-dashoffset", r1((q >= 0 ? -1 : 1) * (ph % 12)));
  });
  const fan = $("ac-fan"), icFan = $("ic-fan");
  if (fan) fan.setAttribute("transform", `rotate(${r1(((mo.fan || 0) * 57.3) % 360)})`);
  if (icFan) icFan.setAttribute("transform", `rotate(${r1(((mo.icfan || 0) * 57.3) % 360)})`);
  g.tanks.forEach((t, i) => {
    const tf = $(`tank-fan-${i}`);
    if (tf) tf.setAttribute("transform", `rotate(${r1(((mo.tankfan || 0) * 57.3) % 360)})`);
  });
  pm.tools.forEach((t, i) => {
    const flats = $(`tool-flats-${i}`), ex = $(`tool-exhaust-${i}`), tg = g.tools[i];
    if (!flats || !tg) return;
    // a hex socket seen from the side: its three visible edges pass across as it turns
    const a = mo["tool" + i] || 0;
    let dd = "";
    for (let k = 0; k < 3; k++) dd += `M89 ${r1(19 - 10 * Math.cos(a + (k * Math.PI) / 3))}h20`;
    flats.setAttribute("d", dd);
    const flow = (t.flow || 0) > 0 && s.rates["tool" + i] > 0;
    ex.setAttribute("opacity", flow ? 0.8 : 0);
    ex.setAttribute("stroke-dashoffset", r1((-a * 3) % 11));
  });
  // relief valve: the stem lifts and puffs rise while it vents
  const venting = v.relief.open && (v.phase === "running" || !!(d.preview && d.preview.moving));
  const stem = $("relief-stem");
  if (stem) stem.setAttribute("transform", venting ? "translate(0 -7)" : "");
  s.root.querySelectorAll("#relief-puff .puff").forEach((c) => {
    const k = Number(c.dataset.i), u = (((mo.relief || 0) / 40 + k / 3) % 1);
    c.setAttribute("cx", r1(s.relief.x + 6 + u * 16)); c.setAttribute("cy", r1(s.relief.y - u * 30));
    c.setAttribute("r", r1(4 + u * 6)); c.setAttribute("opacity", venting ? r1(0.7 * (1 - u) * 100) / 100 : 0);
  });
  const rn = s.root.getElementById("reg-needle");
  if (rn && pm.reg && pm.reg.P_out != null) {
    const fr = clamp((pm.reg.P_out - v.room.P) / (v.tank.P_relief - v.room.P), 0, 1);
    rn.setAttribute("transform", `rotate(${-135 + 270 * fr})`);
  }
}

// The compressor's moving parts: crank (and flywheel, pulley and belt), each cylinder's piston, rod and reed
// valves, and the air in each cylinder. Crank angle theta is measured from straight up, clockwise.
function drawMechanism(s, x) {
  const $ = (id) => s.root.getElementById(id);
  const g = s.g, c = g.comp, pm = s.pm, d = s.d, k = (d.art && d.art.k) || null;
  const th = s.motion.crank || 0, deg = (th * 180) / Math.PI;
  const crank = $("crank"), fly = $("fly"), pulley = $("pulley"), ribs = $("belt-ribs");
  if (crank) crank.setAttribute("transform", `rotate(${r1(deg % 360)})`);
  if (fly) fly.setAttribute("transform", `rotate(${r1(deg % 360)})`);
  const rp = 15, rb = c.fw / c.sz - 2;
  if (pulley) pulley.setAttribute("transform", `rotate(${r1((deg * rb / rp) % 360)})`);
  if (ribs) ribs.setAttribute("stroke-dashoffset", r1(-(th * rb * c.sz) % 12));
  const on = pm.running;
  c.cyls.forEach((cyl, i) => {
    const p = `c${i + 1}`, rc = c.rc, L = c.rod;
    const phi = th - (cyl.alpha * Math.PI) / 180;          // crank angle measured from this cylinder's axis
    const sx = rc * Math.sin(phi), sy = -rc * Math.cos(phi);
    const pin = -(rc * Math.cos(phi) + Math.sqrt(L * L - sx * sx));        // piston pin along the axis (up is -)
    const piston = $(`${p}-piston`), rod = $(`${p}-rod`), big = $(`${p}-bigend`), gas = $(`${p}-gas`);
    if (!piston) return;
    piston.setAttribute("transform", `translate(0 ${r1(pin)})`);
    rod.setAttribute("x1", r1(sx)); rod.setAttribute("y1", r1(sy)); rod.setAttribute("x2", 0); rod.setAttribute("y2", r1(pin));
    big.setAttribute("cx", r1(sx)); big.setAttribute("cy", r1(sy));
    const deck = -(rc + L + c.ph * 0.6 + 3), pTop = pin - c.ph * 0.6;
    gas.setAttribute("y", r1(deck)); gas.setAttribute("height", r1(Math.max(0, pTop - deck)));
    // where the piston is: s = travel from top dead centre as a fraction of the stroke
    const travel = (pin - -(rc + L)) / (2 * rc);             // 0 at TDC, 1 at BDC
    const sg = pm.stages[i] || pm.stages[0];
    const ratio = sg && sg.P_in > 0 ? Math.max(1, sg.P_out / sg.P_in) : 1;
    // The discharge reed opens when the trapped air reaches the discharge pressure. With the isentropic
    // relation P V^k = constant and no clearance volume, that is at V/V_bdc = ratio^(-1/k) of the stroke:
    // late in the up-stroke, and later the higher the pressure ratio (an illustration of the stage, which
    // the model treats as steady flow).
    const sOpen = k ? Math.pow(ratio, -1 / k) : 1;
    const ph2 = ((phi % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI);
    const down = ph2 < Math.PI;                              // down-stroke: the intake reed is open
    const dischargeOpen = on && !down && travel <= sOpen;
    const vin = $(`${p}-vin`), vout = $(`${p}-vout`), hw = cyl.bw;
    vin.setAttribute("transform", on && down ? `rotate(16 ${-hw + 2} ${deck})` : "");
    vout.setAttribute("transform", dischargeOpen ? `rotate(16 ${hw - 2} ${deck - 7})` : "");
    // the air in the cylinder: at the stage's intake temperature while drawn in, warming towards its
    // discharge temperature as it is compressed, at the discharge temperature while pushed out
    const Tin = sg ? sg.T_in : 0, Tout = sg ? sg.T_out : 0;
    const progress = down ? 0 : clamp((1 - travel) / Math.max(1e-6, 1 - sOpen), 0, 1);
    // stopped, the model gives no temperature for the trapped air: it is drawn as still air, as in a pipe
    // with no flow
    gas.setAttribute("fill", on ? tempColour(lerp(Tin, Tout, dischargeOpen ? 1 : progress)) : STILL_AIR);
  });
  // the air in the cooler tubes, from inlet to outlet temperature along the passes
  const seg = (id, Tin, Tout, live) => {
    const grp = $(id);
    if (!grp) return;
    [...grp.children].forEach((p, i) => p.setAttribute("stroke", live ? tempColour(lerp(Tin, Tout, i / (AC_SEGS - 1))) : STILL_AIR));
  };
  const Tx = (p) => (p ? x["T" + p.id] ?? p.T : null);
  seg("ac-air", Tx(pm.disLast), Tx(pm.at("aftercooler_out")), on && pm.ac.on);
  if (pm.two) seg("ic-air", Tx(pm.at("stage_1_out")), Tx(pm.at("intercooler_out") || pm.at("stage_1_out")), on && pm.ic.on);
}

// The settled pressure is the tank's pressure once its air reaches room temperature: it cools down to it
// from a hot tank and warms up to it from a cold one.
function settleWords(T, Troom) {
  if (T > Troom + 0.5) return "once it cools";
  if (T < Troom - 0.5) return "once it warms";
  return "at room temperature";
}

// The tank's big readout, centred above the receivers: pressure in large figures, its unit, then the air's
// temperature in the colour of the temperature scale only on the fill (the digits stay in text colour).
function tankReadout(s, n) {
  const $ = (id) => s.root.getElementById(id), rd = s.g.read, y = rd.bottom - 98;
  const p = $("tank-p"), unit = s.root.querySelector(".tank-p-unit"), t = $("tank-t");
  const text = String(Math.round(n.P)), tt = fmt.c(n.T);
  if (s.sigs.tankP !== text + tt + document.fonts.status) {
    s.sigs.tankP = text + tt + document.fonts.status;
    p.textContent = text; t.textContent = tt;
    const wp = p.getComputedTextLength(), wu = unit.getComputedTextLength(), wt = t.getComputedTextLength();
    const total = wp + 8 + wu + 22 + wt, x0 = rd.cx - total / 2;
    p.setAttribute("x", r1(x0 + wp)); p.setAttribute("y", y);
    unit.setAttribute("x", r1(x0 + wp + 8)); unit.setAttribute("y", y);
    t.setAttribute("x", r1(x0 + wp + 8 + wu + 22)); t.setAttribute("y", y);
    // the tank's state number, left of its pressure
    const disc = s.tankPoint && $(`pt-${s.tankPoint}`);
    if (disc) disc.setAttribute("transform", `translate(${r1(x0 - 26)} ${y - 18})`);
  }
}

// The pressure the tools need, marked on the tank's scale and the trace: the highest minimum pressure among
// the fitted tools (one tool: its own), and the word that labels it. With `open` only the open tools count,
// as in the engine's warnings (airlab.alarms), falling back to all of them when none is open.
function toolNeed(pm, open = false) {
  const ts = open && pm.tools.some((t) => t.open) ? pm.tools.filter((t) => t.open) : pm.tools;
  return { P: Math.max(...ts.map((t) => t.P_required)), word: pm.tools.length > 1 ? "tools up to" : "tool" };
}

// the switch band, tool minimum and relief marked beside the last receiver, on the scale of its window
function pressureY(s, P) {
  const v = s.d.v, w = s.g.tank.win;
  return w.y + w.h * (1 - clamp((P - v.room.P) / (v.tank.P_relief - v.room.P), 0, 1));
}
function bandNow(s) {
  if (s.drag) return { P_low: s.drag.P_low, P_high: s.drag.P_high };
  if (s.dragHold && performance.now() < s.dragHold.until) return s.dragHold;
  return s.d.v.switch;
}
const GAUGE_LABEL_GAP = 25;      // world units between gauge label baselines (18-unit type plus a clear gap)
const GAUGE_LABEL_W = 150;       // world units: the widest gauge label ("cut-out 1000") with room to spare

// Labels at their marks' heights, pushed apart to GAUGE_LABEL_GAP, kept below the HUD's last line (minY) and
// above the tank's outlet pipe (maxY); a label moved off its mark gets a short leader line.
function spreadLabels(labels, maxY, minY = -Infinity) {
  labels.sort((a, b) => a.y - b.y);
  labels.forEach((l) => { l.at = l.y; });
  if (labels.length) labels[0].y = Math.max(labels[0].y, minY);
  for (let i = 1; i < labels.length; i++) labels[i].y = Math.max(labels[i].y, labels[i - 1].y + GAUGE_LABEL_GAP);
  const n = labels.length;
  if (n && labels[n - 1].y > maxY) {
    labels[n - 1].y = maxY;
    for (let i = n - 2; i >= 0; i--) labels[i].y = Math.min(labels[i].y, labels[i + 1].y - GAUGE_LABEL_GAP);
  }
  return labels;
}
function drawGauge(s) {
  const $ = (id) => s.root.getElementById(id);
  const v = s.d.v, g = s.g, x0 = g.gauge.x;
  const band = bandNow(s);
  const yH = pressureY(s, band.P_high), yL = pressureY(s, band.P_low);
  const need = toolNeed(s.pm), yT = pressureY(s, need.P), yR = pressureY(s, v.tank.P_relief);
  const y0 = pressureY(s, v.room.P);
  const canDrag = v.unlocked.includes("switch") && (v.phase === "build" || v.phase === "running");
  [["high", yH], ["low", yL]].forEach(([w, y]) => {
    for (const id of ["h-" + w, "hit-" + w]) { const el = $(id); el.setAttribute("cx", x0 + 26); el.setAttribute("cy", y); }
    $("hit-" + w).classList.toggle("off", !canDrag);
    $("h-" + w).setAttribute("r", canDrag ? 9 : 0);
  });
  // The scale is the last receiver's level window (room pressure at its foot, the relief setting at its top),
  // so the receivers are placed low enough that the relief mark always sits below the HUD (compose keeps the
  // tallest receiver's top under the readout, which stays under the clock and money). The labels stay above
  // the outlet pipe and below the HUD's last line in case a window is very short.
  const hud = worldBox(s, s.root.querySelector(".hud-right"));
  const minY = hud.x < x0 + 52 + GAUGE_LABEL_W ? hud.y + hud.h + 14 : -Infinity;
  const labels = spreadLabels([
    { y: yR, text: `relief ${Math.round(v.tank.P_relief)}` },
    { y: yH, text: `cut-out ${Math.round(band.P_high)}` },
    { y: yL, text: `cut-in ${Math.round(band.P_low)}` },
    { y: yT, text: `${need.word} ${Math.round(need.P)}` },
  ], g.outY - (g.reg ? 104 : 34), minY);
  let leaders = "";
  for (const l of labels) if (Math.abs(l.y - l.at) > 3) leaders += `M${x0 + 36} ${r1(l.at)}L${x0 + 44} ${r1(l.y)}`;
  $("gauge-rail").setAttribute("d", `M${x0 + 4} ${r1(yR)}V${r1(y0)}`);
  $("gauge-lines").setAttribute("d",
    `M${x0} ${r1(yH)}h26M${x0} ${r1(yL)}h26M${x0 + 26} ${r1(yH)}V${r1(yL)}M${x0} ${r1(yT)}h16M${x0} ${r1(yR)}h16`);
  $("gauge-leaders").setAttribute("d", leaders);
  const html = labels.map((l) => `<text x="${x0 + 52}" y="${r1(l.y + 6)}">${l.text}</text>`).join("");
  const box = $("gauge-labels");
  if (box.innerHTML !== html) box.innerHTML = html;
}
function dragTo(s, which, y) {
  const v = s.d.v, L = v.limits, w = s.g.tank.win;
  const P = v.room.P + (w.y + w.h - y) / w.h * (v.tank.P_relief - v.room.P);
  const r = (x) => Math.round(x / 10) * 10;
  if (which === "high") s.drag.P_high = clamp(r(P), Math.max(s.drag.P_low + L.band_min, L.P_low_min + L.band_min), L.P_high_max);
  else s.drag.P_low = clamp(r(P), L.P_low_min, s.drag.P_high - L.band_min);
  drawGauge(s);
}

// tank pressure trace on the floor (single series: the label names it, no legend). The switch band is the
// raised strip and the tool's pressure the thin line, named at the right end. During the Predict the Sag
// playback the trace stops at the playback's time, so it never runs ahead of the tank.
const TRACE_W = 330, TRACE_H = 50;
function drawTrace(s, tUntil = Infinity) {
  const $ = (id) => s.root.getElementById(id);
  const d = s.d, v = d.v, tr = d.trace, W = TRACE_W, H = TRACE_H;
  const tMax = Math.max(v.mission.time_limit, tr.t.length ? tr.t[tr.t.length - 1] : 0, 1);
  const tAxis = d.free ? Math.max(300, (tr.t[tr.t.length - 1] || 0) * 1.1) : tMax;
  const y = (P) => H - H * clamp((P - v.room.P) / (v.tank.P_relief - v.room.P), 0, 1);
  const band = bandNow(s);
  const b = $("trace-band");
  b.setAttribute("y", y(band.P_high)); b.setAttribute("height", Math.max(2, y(band.P_low) - y(band.P_high)));
  const need = toolNeed(s.pm), Ptool = need.P;
  $("trace-tool").setAttribute("d", `M0 ${y(Ptool)}H${W}`);
  const toolLab = $("trace-tool-label");
  toolLab.setAttribute("y", y(Ptool) + 5);
  setText(toolLab, `${need.word} ${Math.round(Ptool)}`);
  const n = tr.t.findIndex((t) => t > tUntil + 1e-9);
  const ts = n < 0 ? tr.t : tr.t.slice(0, n), Ps = n < 0 ? tr.P : tr.P.slice(0, n);
  const now = $("trace-now"), dot = $("trace-dot");
  if (!ts.length) {
    $("trace-line").setAttribute("d", `M0 ${H}H${W}`); $("trace-line").classList.add("empty");
    dot.setAttribute("r", 0); setText(now, "");
    return;
  }
  $("trace-line").classList.remove("empty");
  const pts = ts.map((t, i) => [W * Math.min(t / tAxis, 1), y(Ps[i])]);
  $("trace-line").setAttribute("d", "M" + pts.map(([px, py]) => `${px.toFixed(1)} ${py.toFixed(1)}`).join("L"));
  const [lx, ly] = pts[pts.length - 1];
  dot.setAttribute("cx", lx); dot.setAttribute("cy", ly); dot.setAttribute("r", 6);
  // the value sits beside the end of the line: right of its dot while there is room, else just above the dot
  // (the line comes in from the left, below or level with it), so it never drifts away from its curve
  setText(now, fmt.kpa(Ps[Ps.length - 1]));
  // (past the trace's right end it shares that end with the tools' label, so it keeps clear of it vertically)
  const wNow = now.getComputedTextLength() || 70, yT = y(Ptool);
  now.setAttribute("text-anchor", "start");
  if (lx + 12 + wNow <= W) {
    now.setAttribute("x", r1(lx + 12));
    // beside its dot, unless the tools' line would run through the figures: then just above or below it
    now.setAttribute("y", r1(Math.abs(ly + 1.5 - yT) > 9 ? ly + 6 : ly <= yT ? yT - 6 : yT + 19));
  } else {
    now.setAttribute("x", r1(lx + 12));
    now.setAttribute("y", r1(Math.abs(ly - yT) >= 22 ? ly + 6 : ly <= yT ? yT - 16 : yT + 28));
  }
}

// =========================================================================================== HUD
function drawHud(s) {
  const $ = (id) => s.root.getElementById(id);
  const v = s.d.v, m = v.mission, money = v.money;
  setText($("m-title"), m.title);
  setText($("m-brief"), m.brief);
  // the brief is read in the build phase; once the run starts the HUD keeps the title and the objectives,
  // so a long mission's text stays a few small items at the edge of the plant
  $("m-brief").hidden = v.phase !== "build";
  const objs = v.objectives.map((o) =>
    `<li class="${o.status}">${ICONS[o.status] || ICONS.pending}<span>${esc(symbols(o.label))}` +
    `<b>${o.value == null || v.phase === "build" ? `<span class="hold">${esc(holdValue(o))}</span>`
      : valueWord(o, v.phase) + esc(quantity(o.value, o.unit))}</b></span></li>`).join("");
  if (s.sigs.obj !== objs) { s.sigs.obj = objs; $("m-objectives").innerHTML = objs; }

  setText($("clock-of"), v.clock.t > v.clock.time_limit + 1e-6 ? "the cooling was fast-forwarded"
    : `of ${fmt.clock(v.clock.time_limit)}, ×${s.d.speed} speed`);
  const right = s.root.querySelector(".hud-right");
  right.classList.toggle("over", !!money.over_budget);
  if (money.budget == null) {
    setText($("money"), fmt.money(money.build_price));
    setText($("money-of"), "equipment, no budget limit");
  } else if (Object.keys(s.d.shop).length && m.locked_slots.length === Object.keys(s.d.shop).length) {
    // nothing is bought (the spend is $0); the plant's price is what its yearly cost is reckoned on
    setText($("money"), fmt.money(money.build_price));
    setText($("money-of"), "equipment, fixed by the mission");
  } else {
    setText($("money"), fmt.money(money.spend));
    const repair = m.starting_build ? " repair budget" : " budget";
    const of = $("money-of");
    const html = money.over_budget ? `${ICONS.limit}<span>Over budget by ${fmt.money(money.spend - money.budget)}</span>`
      : esc(`of ${fmt.money(money.budget)}${repair}`);
    if (of.innerHTML !== html) of.innerHTML = html;
  }
  setText($("money-run"), v.phase === "build" ? "" : money.run_electricity < 0.005 ? "under 1 cent of electricity so far"
    : `${fmt.cents(money.run_electricity)} of electricity so far`);
}

// Before an objective has a number its place is held by an invisible stand-in as wide as a four-digit value
// in the objective's unit, so the list wraps the same way before and during the run and the plant, laid out
// in the build phase, stays clear of it.
function holdValue(o) {
  return valueWord(o, "running") + quantity(o.unit === "K" ? 1273.15 : 8888, o.unit).replace(/\d/g, "8");
}

// What an objective's number is: the stand-in shown before the objective can be judged ("now"), the run's
// extreme so far ("peak"), or a running total ("so far"), by the RunStats quantity it reads.
const PEAKS = new Set(["T2_max", "T_max", "peak_start_rate"]);
const TOTALS = new Set(["W_c", "t_starved", "m_relief"]);
function valueWord(o, phase) {
  if (o.live) return "now ";
  if (PEAKS.has(o.metric)) return "peak ";
  return TOTALS.has(o.metric) && phase === "running" ? "so far " : "";
}

function drawTransport(s) {
  const $ = (id) => s.root.getElementById(id);
  const d = s.d, v = d.v, ph = v.phase;
  const tr = s.root.querySelector(".transport");
  tr.classList.toggle("over", ph === "build" && !!v.money.over_budget);
  tr.classList.toggle("ready", ph === "build" && !v.money.over_budget);     // a ring pulses round Start
  const showPlay = ph !== "running" || d.paused;
  $("icon-play").toggleAttribute("hidden", !showPlay);
  $("icon-pause").toggleAttribute("hidden", showPlay);
  const main = $("btn-main");
  main.disabled = !(ph === "build" || ph === "running");
  const label = ph === "build" ? "Start" : ph === "running" ? (d.paused ? "Resume" : "Pause") : "Done";
  main.setAttribute("aria-label", ph === "build" && v.money.over_budget ? "Start (over budget: cannot start)" : label);
  setText($("cap-main"), label);
  $("btn-reset").disabled = ph === "build";
  if (s.speedAsked === d.speed && !s.outbox.some((e) => e.kind === "speed")) s.speedAsked = null;   // caught up
  setText($("cap-speed"), `×${s.speedAsked != null ? s.speedAsked : d.speed}`);
  $("btn-end").hidden = !(ph === "running");
  setText($("btn-end"), d.free ? "End run" : "Give up");
  // one status line above the buttons, never on the captions' baseline
  const nShop = Object.keys(d.shop).length, fixed = nShop > 0 && v.mission.locked_slots.length === nShop;
  const hint = $("hint");
  hint.classList.toggle("over", ph === "build" && !!v.money.over_budget);
  setText(hint, ph === "build" ? (v.money.over_budget ? "Over budget: drop or downgrade a part to start."
      : d.buildmode ? "Click a part to change it, or a dashed outline to add one."
      : fixed ? "Equipment is fixed. Click the tank to set the switch."
      : !nShop ? "Click a part to see it. Press Start when the plant is ready."
      : "Click a part to choose it. Press Start when the plant is ready.")
    : ph === "awaiting_prediction" ? "Waiting for your prediction." : "");
}

// The first-time tip: in the build phase, until the player first opens a part (memory.tipDone), a callout on
// the part to click says that the parts open their controls. It points at the compressor when equipment can
// be bought, else at the tank when the switch can be set; with nothing to change it is not shown. It goes in
// the first place above the part, slid sideways or raised in steps, where it and its tail cover no text (the
// HUD's lines, every live value and caption) and no other part; its tail points down at the part.
const TIP_DX = [0, 60, -60, 120, -120, 180, 240, 300];      // world units the tip may slide, tried in order
const TIP_TAIL = 20;
function drawTip(s) {
  const el = s.root.getElementById("tip"), v = s.d.v, g = s.g;
  const buyable = v.mission.locked_slots.length < Object.keys(s.d.shop).length || !!s.d.buildmode;
  const target = memory.tipDone || v.phase !== "build" || !g ? null
    : buyable ? "compressor" : v.unlocked.includes("switch") ? "tank" : null;
  if (!target) { el.hidden = true; return; }
  const text = target === "compressor" ? "Click a part to change it" : "Click the tank to set the switch";
  if (el.textContent !== text) el.textContent = text;
  el.hidden = false;
  el.className = "tip tail-down";
  const w = el.offsetWidth, h = el.offsetHeight;
  const rects = partRects(g);
  // each line of the mission text counts whole (a paragraph or an objective as one box), so the tip never
  // sits in the gap after a short line
  const whole = (el) => { const rg = document.createRange(); rg.selectNodeContents(el); return toWorld(s, rg.getBoundingClientRect()); };
  const avoid = [s.root.getElementById("m-title"), s.root.getElementById("m-brief"), ...s.root.querySelectorAll("#m-objectives li")]
    .filter((e) => e.textContent.trim()).map(whole);
  s.root.querySelectorAll(".hud-right > *").forEach((e) => avoid.push(...lineBoxes(s, e)));
  s.root.querySelectorAll("#states text, #labels text, .tank-read text, #gauge-labels text").forEach((e) => {
    if (e.textContent.trim()) avoid.push(worldBox(s, e));
  });
  // the parts it may point at, in order of preference: the compressor (or the tank, for the switch), then
  // the aftercooler and the tank when the compressor has no clear floor above it
  const parts = target === "compressor" ? ["compressor", "aftercooler", "tank"] : ["tank"];
  let best = null;
  parts.forEach((part, rank) => {
    const mine = rects[part];
    const cx = part === "compressor" ? g.comp.cyls[0].head[0] : part === "tank" ? g.tank.cx : g.cooler.cx;
    const others = Object.entries(rects).filter(([k]) => k !== part).map(([, [x, y, rw, rh]]) => ({ x, y, w: rw, h: rh }));
    for (let bottom = mine[1] - 6; bottom - h > 10; bottom -= 34) {
      for (const dx of TIP_DX) {
        const left = clamp(cx - w / 2 + dx, 12, WORLD_W - w - 12);
        if (cx < left + 26 || cx > left + w - 26) continue;        // the tail must still reach the part
        const box = { x: left, y: bottom - h, w, h: h + TIP_TAIL };
        const covered = [...avoid, ...others].reduce((sum, b) => sum + overlap(box, b), 0);
        const cost = covered * 100 + (mine[1] - bottom) + rank * 400;
        if (!best || cost < best.cost) best = { cost, left, bottom, part, cx };
      }
    }
  });
  if (!best) { el.hidden = true; return; }           // no room above any of them (a tall plant): no tip
  el.dataset.target = best.part;
  const left = best.left, top = best.bottom - h, cx = best.cx;
  if (el.style.left !== left + "px") el.style.left = left + "px";
  if (el.style.top !== top + "px") el.style.top = top + "px";
  el.style.setProperty("--tail", clamp(cx - left, 26, w - 26) + "px");     // over the part
}

function drawMenu(s) {
  const b = s.root.getElementById("btn-menu"), asking = !!(s.menuAsk && performance.now() < s.menuAsk);
  b.classList.toggle("ink", asking);
  setText(b, asking ? "Leave this run? Click again" : "Menu");
}

function drawToast(s) {
  const t = s.root.getElementById("toast"), msg = s.d.msg;
  if (!msg || msg.id === s.toastId) return;
  s.toastId = msg.id;
  t.innerHTML = `<span>${esc(msg.text)}</span>`;
  t.classList.add("on");
  clearTimeout(s.toastTimer);
  s.toastTimer = setTimeout(() => t.classList.remove("on"), 5000);
}

function badgeFact(a, v, pm) {
  // The hot-discharge alarms' value is the hottest discharge of their stage over the last step. The state
  // label shows the newest snapshot, so the badge shows that same snapshot while it is itself over the limit,
  // and otherwise says that its number is the step's peak (the compressor may have stopped, or cooled, since).
  const Tof = (role) => { const p = pm.at(role); return p ? p.T : null; };
  const hot = (T) => (pm.running && T > a.limit ? `${fmt.c(T)}, limit ${fmt.c(a.limit)}` : `peak ${fmt.c(a.value)}, limit ${fmt.c(a.limit)}`);
  // the level the engine measures the reserve against (airlab.alarms.open_demand): the open tools' highest
  // minimum, or the regulator's set pressure when that is lower
  const Pneed = toolNeed(pm, true).P, regLow = pm.reg && pm.reg.P_set != null && pm.reg.P_set < Pneed;
  const levelP = regLow ? pm.reg.P_set : Pneed, level = `${regLow ? "the regulator's" : "the tool's"} ${fmt.kpa(levelP)}`;
  switch (a.id) {
    case "short_cycle": return `${Math.round(a.value)} starts per hour, limit ${Math.round(a.limit)}`;
    case "hot_discharge": return hot(Tof(pm.two ? "stage_1_out" : "compressor_out"));
    case "hot_discharge_2": return hot(Tof("stage_2_out"));
    case "tool_starved": return `${fmt.kpa(a.value)}, the tool needs ${fmt.kpa(a.limit)}`;
    case "tool_starved_2": case "tool_starved_3": return `${fmt.kpa(a.value)}, it needs ${fmt.kpa(a.limit)}`;
    case "tools_starved": return `${fmt.kpa(a.value)} at the tools`;
    case "relief_open": return `venting at ${fmt.kpa(a.value)}, set at ${fmt.kpa(a.limit)}`;
    case "reserve_low": return `down to ${level} in ${fmt.left(a.value)}`;
    case "cannot_keep_up": return a.value > 0 ? `stored air lasts ${fmt.left(a.value)}`
      : `tank already under ${fmt.kpa(levelP)}`;
    default: return "";
  }
}
// Two or three starved tools make one warning on the stack of tools ("Tools 1 and 3 starved"): the tools are
// fed from the same point, so they share the pressure the badge shows, and one badge leaves the floor
// readable in the largest plant. Its opened sentence is each tool's own sentence; the results list each alarm.
function mergeStarved(alarms) {
  const starved = alarms.filter((a) => /^tool_starved/.test(a.id));
  if (starved.length < 2) return alarms;
  const n = starved.map((a) => Number(a.id.split("_")[2]) || 1).sort();
  const names = n.length === 2 ? `${n[0]} and ${n[1]}` : `${n.slice(0, -1).join(", ")} and ${n[n.length - 1]}`;
  const merged = { id: "tools_starved", level: "limit", part: "tool", value: starved[0].value,
    title: `Tools ${names} starved`, message: starved.map((a) => a.message).join(" ") };
  return [...alarms.filter((a) => !/^tool_starved/.test(a.id)), merged];
}
// Each column of warnings belongs to a part: the compressor's (its discharges included), the relief valve's
// on the tank, the tools'. A column is placed next to its part where it covers the least (badgeSpot): no live
// value, caption, HUD line or button, and as little of any machine as possible. When it cannot sit against
// its part, a leader in the warning's colour runs from the part's point (the ringed discharge state, the
// compressor's alert disc, the relief valve, the tool) to the column.
function badgeAnchors(s) {
  const g = s.g, pm = s.pm, v = s.d.v, ids = new Set(v.alarms.map((a) => a.id));
  const st = (role) => g.states.find((p) => p.role === role);
  const hot2 = ids.has("hot_discharge_2") && pm.two ? st("stage_2_out") : null;
  const hot1 = ids.has("hot_discharge") ? st(pm.two ? "stage_1_out" : "compressor_out") : null;
  const ring = hot1 || hot2;
  const tools = g.tools.map((t) => [t.x, t.y, t.w, t.branchY + 80 - t.y]);
  const tb = tools.reduce((b, r) => [Math.min(b[0], r[0]), Math.min(b[1], r[1]), Math.max(b[2], r[0] + r[2]), Math.max(b[3], r[1] + r[3])],
    [Infinity, Infinity, -Infinity, -Infinity]);
  return {
    // a hot discharge's leader starts at its ringed state point; the other compressor warnings' at the
    // compressor's own outline, nearest the column
    comp: { box: [g.comp.x, g.comp.y, g.comp.w, g.comp.h],
      point: ring ? [ring.x, ring.y] : g.comp.alert },
    relief: { box: [g.tank.x, g.tank.y - 40, g.tank.w, g.tank.h + 40], point: [s.relief.x, s.relief.y] },
    // the tools' warnings belong to the stack of tools as a whole (each badge names its tool), so a column
    // set against the stack needs no leader, and one that cannot be draws it from the stack's outline
    tool: { box: [tb[0], tb[1], tb[2] - tb[0], tb[3] - tb[1]], point: null },
  };
}
const BADGE_GAP = 18;            // world units between a column and its part
const BADGE_REACH = 160;         // world units a column may sit from its part before the distance weighs heavily
// The two ends of a column's leader: the anchor's point (or the nearest point of the anchor's outline when it
// has none) and the nearest point of the column's box.
function leaderEnds(anchor, box) {
  const [ax, ay, aw, ah] = anchor.box;
  const cx = box.x + box.w / 2, cy = box.y + box.h / 2;
  const [px, py] = anchor.point || [clamp(cx, ax, ax + aw), clamp(cy, ay, ay + ah)];
  return [px, py, clamp(px, box.x, box.x + box.w), clamp(py, box.y, box.y + box.h)];
}
function badgeSpot(s, col, anchor, placed) {
  const w = col.offsetWidth, h = col.offsetHeight, [ax, ay, aw, ah] = anchor.box;
  const avoid = [];
  // every live value and caption is a hard keep-out: a warning on another part's caption reads as that
  // part's warning, so covering one costs far more than any reach (see the distance terms below)
  for (const gr of coverGroups(s)) for (const b of gr.boxes) avoid.push({ ...b, cost: gr.cost >= 40 ? 5000 : 100, text: true });
  avoid.push({ x: 600, y: TRANSPORT_TOP, w: 380, h: 900 - TRANSPORT_TOP, cost: 100 });
  avoid.push({ ...worldBox(s, s.root.querySelector(".hud-right")), cost: 100 });
  for (const [, [x, y, rw, rh]] of Object.entries(partRects(s.g))) avoid.push({ x, y, w: rw, h: rh, cost: 30 });
  for (const p of placed) avoid.push({ ...p, cost: 200 });
  // the column stands beside its part, never on it (its leader may cross it)
  avoid.push({ x: ax - 10, y: ay - 10, w: aw + 20, h: ah + 20, cost: 100, own: true });
  const lefts = [ax + aw + BADGE_GAP, ax - BADGE_GAP - w, ax + aw / 2 - w / 2, ax, ax + aw - w];
  for (let x = 12; x < WORLD_W - w; x += 40) lefts.push(x);
  const tops = [ay - BADGE_GAP - h, ay + ah + BADGE_GAP, FLOOR_Y + 8];
  for (let y = ay - h; y < ay + ah; y += 24) tops.push(y);
  for (let y = ay - BADGE_GAP - h - 24; y > 12; y -= 24) tops.push(y);      // higher above it, over captions
  let best = null;
  for (const l of lefts) for (const t of tops) {
    // a column stays above the transport row, like every pop-out
    const left = clamp(l, 12, WORLD_W - w - 12), top = clamp(t, 12, Math.max(12, TRANSPORT_TOP - 6 - h));
    const box = { x: left, y: top, w, h };
    const dx = Math.max(0, ax - (left + w), left - (ax + aw)), dy = Math.max(0, ay - (top + h), top - (ay + ah));
    // a leader must not cross a text or another warning, and should not cross a machine
    const [px, py, qx, qy] = leaderEnds(anchor, box);
    let cross = 0;
    if (Math.hypot(qx - px, qy - py) > 30) {
      // the part the leader starts on, and the column's own part, do not count as crossed
      const start = { x: px - 1, y: py - 1, w: 2, h: 2 }, crossable = avoid.filter((a) => !a.own && !overlap(start, a));
      for (let k = 1; k < 16; k++) {
        const pt = { x: lerp(px, qx, k / 16) - 2, y: lerp(py, qy, k / 16) - 2, w: 4, h: 4 };
        cross += crossable.reduce((sum, a) => sum + (overlap(pt, a) > 0 ? (a.cost >= 100 || a.text ? 60000 : 2000) : 0), 0);
      }
    }
    // a column belongs beside its part: past BADGE_REACH every unit of distance costs as much as covering a
    // machine, so a long leader across the plant is the last resort
    const dist = Math.hypot(dx, dy);
    const cost = avoid.reduce((sum, a) => sum + a.cost * overlap(box, a), 0) + 40 * dist
      + 400 * Math.max(0, dist - BADGE_REACH) + cross;
    if (!best || cost < best.cost) best = { cost, ...box };
  }
  return best;
}
function drawBadges(s) {
  const v = s.d.v, pm = s.pm, cols = {};
  // after the run the scorecard lists every warning; the finished scene keeps the plant readable instead
  const shown = v.phase === "finished" ? [] : mergeStarved(v.alarms.filter((a) => BADGE_PLACE[a.id]));
  if (s.badgeOpen && !shown.some((a) => a.id === s.badgeOpen)) s.badgeOpen = null;
  for (const a of shown) {
    const open = s.badgeOpen === a.id, title = shortTitle(a, pm);
    (cols[BADGE_PLACE[a.id]] = cols[BADGE_PLACE[a.id]] || []).push(
      `<button type="button" class="badge ${a.level}${open ? " open" : ""}" data-alarm="${esc(a.id)}" ` +
      `data-part="${esc(a.part)}" role="alert" aria-expanded="${open}" aria-label="${esc(a.title)}: ${esc(badgeFact(a, v, pm))}">` +
      `${a.level === "limit" ? ICONS.limit : ICONS.forecast}<span class="txt"><b>${esc(title)}</b>` +
      `<span class="fact">${esc(badgeFact(a, v, pm))}</span></span></button>`);
  }
  // three or more warnings in one column drop their second line (it is in the opened sentence)
  const html = Object.keys(cols).sort().map((c) =>
    `<div class="badge-col ${c}${cols[c].length > 2 ? " tight" : ""}" data-col="${c}">${cols[c].join("")}</div>`).join("");
  const box = s.root.getElementById("badges"), sig = html + s.geomKey;
  if (s.sigs.badges !== sig) {
    s.sigs.badges = sig;
    box.innerHTML = html;
    // place each column, the compressor's first, then draw the leaders of those that sit away from their part
    const anchors = badgeAnchors(s), placed = [];
    let leaders = "";
    for (const col of box.querySelectorAll(".badge-col")) {
      const an = anchors[col.dataset.col], spot = badgeSpot(s, col, an, placed);
      col.style.left = spot.x + "px"; col.style.top = spot.y + "px";
      placed.push(spot);
      const [px, py, qx, qy] = leaderEnds(an, spot);
      if (Math.hypot(qx - px, qy - py) > 30) {
        const limit = col.querySelector(".badge.limit") ? "limit" : "forecast";
        leaders += `<path class="badge-leader ${limit}" d="M${r1(px)} ${r1(py)}L${r1(qx)} ${r1(qy)}"/>` +
          `<circle class="badge-leader-dot ${limit}" cx="${r1(px)}" cy="${r1(py)}" r="5"/>`;
      }
    }
    s.root.getElementById("badge-leaders").innerHTML = leaders;
  }
  // the parts' own markers: a ring on each discharge that is too hot, an alert disc on the compressor
  const ids = new Set(shown.map((a) => a.id));
  const ringAt = (el, role, on) => {
    const p = s.g.states.find((q) => q.role === role);
    el.toggleAttribute("hidden", !(on && p));
    if (on && p) { el.setAttribute("cx", p.x); el.setAttribute("cy", p.y); }
  };
  ringAt(s.root.getElementById("alert-s2"), pm.two ? "stage_1_out" : "compressor_out", ids.has("hot_discharge"));
  ringAt(s.root.getElementById("alert-hot-2"), "stage_2_out", ids.has("hot_discharge_2"));
  const compOther = shown.find((a) => a.id === "short_cycle" || a.id === "cannot_keep_up");
  const disc = s.root.getElementById("alert-comp");
  disc.toggleAttribute("hidden", !compOther);
  if (compOther) {
    const [ax, ay] = s.g.comp.alert;
    disc.setAttribute("transform", `translate(${r1(ax)} ${r1(ay)})`);
    disc.dataset.level = compOther.level;
  }
  drawBadgeMore(s, shown.find((a) => a.id === s.badgeOpen));
}

// The opened warning: its full sentence in a small pop-out beside its badge, placed by placeNear so it covers
// no live reading.
function drawBadgeMore(s, a) {
  const el = s.root.getElementById("badge-more");
  if (!a) { el.hidden = true; s.sigs.badgeMore = null; uncover(s, "badge"); return; }
  const html = `<div class="body"><header><h2>${esc(a.title)}</h2><button class="close" type="button" ` +
    `data-badge="close" aria-label="Close">${ICONS.close}</button></header><p>${esc(a.message)}</p></div>`;
  const b = s.root.querySelector(`.badge[data-alarm="${a.id}"]`);
  if (!b) return;
  const key = html + b.offsetTop + b.parentElement.offsetTop;
  if (s.sigs.badgeMore === key && !el.hidden) return;
  s.sigs.badgeMore = key;
  el.innerHTML = html;
  el.hidden = false;
  const col = b.parentElement;
  const P = { x: col.offsetLeft + b.offsetLeft, y: col.offsetTop + b.offsetTop, w: b.offsetWidth, h: b.offsetHeight };
  placeNear(s, el, P, keepOut(s, null, true), "badge", [{ left: 516, top: 12 }, { left: 1040, top: 250 }]);
}

// =========================================================================================== pop-outs
function optionButtons(s, slot) {
  const sh = s.d.shop[slot], v = s.d.v;
  const editable = v.phase === "build" && !sh.locked;
  return sh.options.map((o) => {
    const [n, sub] = splitName(o.name);
    const chosen = o.key === sh.current;
    const price = sh.locked && chosen ? "Fixed" : o.owned ? "Owned" : fmt.money(o.cost);
    return `<button class="opt" type="button" data-slot="${slot}" data-key="${esc(o.key)}" aria-pressed="${chosen}" ` +
      `${editable ? "" : "disabled"} title="${esc(o.note)}"><span class="n">${esc(n)}</span>` +
      `<span class="s">${sub.split(", ").map(esc).join("<br>")}</span><span class="p">${price}</span></button>`;
  }).join("");
}
function slotSection(s, slot) {
  const sh = s.d.shop[slot];
  if (!sh) return "";                                 // Build mode: the plant was chosen on the Build screen
  if (s.d.v.phase !== "build" && !sh.locked) {
    // during the run the equipment cannot change: one line instead of a row of disabled tiles
    const chosen = sh.options.find((o) => o.key === sh.current);
    const [n, sub] = splitName(chosen ? chosen.name : sh.current);
    return `<p class="locked"><b>${esc(sh.name)}</b> ${esc(n)}${sub ? `, ${esc(sub)}` : ""}: locked while it runs</p>`;
  }
  const cols = sh.options.length === 4 ? "opts four" : sh.options.length === 3 ? "opts three" : "opts";
  const why = sh.locked ? "fixed by this mission" : "";
  return `<h3>${esc(sh.name)}<em>${why}</em></h3><div class="${cols}">${optionButtons(s, slot)}</div>`;
}
function seg(control, current, choices) {
  return `<div class="seg">${choices.map(([val, label]) =>
    `<button type="button" data-control="${control}" data-value="${val}" aria-pressed="${String(current) === String(val)}">${label}</button>`).join("")}</div>`;
}
function range(control, label, value, min, max, step, unit, scale = 1) {
  const pct = ((value - min) / (max - min)) * 100;
  return `<h3>${label}<em data-out="${control}">${(value * scale).toFixed(step * scale < 1 ? 1 : 0)} ${unit}</em></h3>` +
    `<input type="range" data-control="${control}" data-scale="${scale}" data-unit="${unit}" min="${min}" max="${max}" ` +
    `step="${step}" value="${value}" style="--fill:${pct}%" aria-label="${label}">`;
}
const read = (label, value) => `<div class="read"><span>${label}</span><b>${value}</b></div>`;
// the catalog price of the chosen option in a slot (what the part is worth, owned or not)
function priceOf(s, slot) {
  const sh = s.d.shop[slot], o = sh && sh.options.find((x) => x.key === sh.current);
  return o ? o.price : null;
}

// ---- Build mode: the parts on sale, from data.build (ui/build_parts.py: every price and the plant's price if
// chosen come from airlab.catalog). An option whose plant would go over the budget shows its price in the
// danger colour; it can still be chosen (Start then refuses and says why).
const plan = (change) => esc(JSON.stringify(change));
function planOptions(s, options, current, change, cols = 2, sub = null, close = false) {
  const b = s.d.build, budget = b.budget;
  const grid = cols === 4 ? "opts four" : cols === 3 ? "opts three" : cols === 1 ? "opts one" : "opts";
  return `<div class="${grid}">${options.map((o) => {
    const [n, sub0] = splitName(o.name);
    const detail = sub ? sub(o) : sub0;
    const over = budget != null && o.price_if > budget + 1e-9;
    return `<button class="opt${over ? " over" : ""}" type="button" data-plan="${plan(change(o))}"${close ? ' data-close="1"' : ""} ` +
      `aria-pressed="${o.key === current}" title="${esc(o.note || "")}"><span class="n">${esc(n)}</span>` +
      `<span class="s">${detail.split(", ").map(esc).join("<br>")}</span><span class="p">${fmt.money(o.price)}</span></button>`;
  }).join("")}</div>`;
}
function planTotal(s) {
  const b = s.d.build;
  return read(b.budget == null ? "Plant price, no budget limit" : `Plant price, budget ${fmt.money(b.budget)}`,
    `<span class="${b.over ? "over" : ""}">${fmt.money(b.price)}</span>`);
}
const removeButton = (label, change) => `<button class="pill remove" type="button" data-plan="${plan(change)}" data-close="1">${label}</button>`;
const toolSub = (o) => `${fmt.gps(o.demand)} at ${fmt.kpa(o.P_min)}`;
function buildSection(s, part) {
  const d = s.d, b = d.build;
  if (!d.buildmode || d.v.phase !== "build" || !b || !b.plan) return "";
  const pl = b.plan;
  const [kind, idx] = part.split(":"), i = Number(idx || 0);
  if (kind === "compressor") {
    return `<h3>Delivery</h3>` + planOptions(s, b.size, pl.size, (o) => ({ action: "set", part: "size", key: o.key }), 4) +
      `<h3>Grade</h3>` + planOptions(s, b.grade, pl.grade, (o) => ({ action: "set", part: "grade", key: o.key }), 4) +
      `<h3>Stages<em>equal pressure ratios, a design rule</em></h3>` +
      planOptions(s, [{ key: 1, name: "One stage", price: 0, price_if: b.second_stage.one_stage_price_if, note: "" },
        { key: 2, name: "Two stages, with an intercooler", price: b.second_stage.price,
          price_if: pl.stages === 2 ? b.price : b.intercooler[0].price_if, note: b.second_stage.note }],
      pl.stages, (o) => ({ action: "stages", n: o.key })) + planTotal(s);
  }
  if (kind === "intercooler") {
    return `<h3>Intercooler</h3>` + planOptions(s, b.intercooler, pl.intercooler, (o) => ({ action: "set", part: "intercooler", key: o.key }), 3) + planTotal(s);
  }
  if (kind === "aftercooler") {
    return `<h3>Aftercooler</h3>` + planOptions(s, b.aftercooler, pl.aftercooler, (o) => ({ action: "set", part: "aftercooler", key: o.key }), 3) + planTotal(s);
  }
  if (kind === "tank") {
    const t = b.tanks[i];
    if (!t) return "";
    return `<h3>Size</h3>` + planOptions(s, t.tank, pl.tanks[i][0], (o) => ({ action: "tank", index: i, tank: o.key }), 4) +
      `<h3>Wall</h3>` + planOptions(s, t.wall, pl.tanks[i][1], (o) => ({ action: "tank", index: i, wall: o.key }), 3) +
      planTotal(s) + (t.removable ? removeButton("Remove this tank", { action: "remove_tank", index: i }) : "");
  }
  if (kind === "regulator") {
    return planTotal(s) + removeButton("Remove the regulator", { action: "regulator", fitted: false });
  }
  if (kind === "tool") {
    const t = b.tools[i];
    if (!t) return "";
    return `<h3>Tool</h3>` + planOptions(s, t.options, pl.tools[i], (o) => ({ action: "tool", index: i, key: o.key }), 3, toolSub) +
      planTotal(s) + (t.removable ? removeButton("Remove this tool", { action: "remove_tool", index: i }) : "");
  }
  return "";
}
// The pop-out of an add point: what can go in that place, each with its price.
function addContent(s, kind, head) {
  const b = s.d.build;
  if (!b || !b.plan) return head("Not available", "");
  if (kind === "add-stage") {
    return head("Second stage", "steady flow") +
      `<p>A second compression stage on the same delivery. The pressure ratio is split equally between the stages ` +
      `(a design rule), and an intercooler between them can cool the air before the second stage.</p>` +
      `<h3>Second stage with<em>${fmt.money(b.second_stage.price)} + intercooler</em></h3>` +
      planOptions(s, b.intercooler.map((o) => ({ ...o, price: o.price + b.second_stage.price })), null,
        (o) => ({ action: "stages", n: 2, intercooler: o.key }), 3, (o) => (o.key === "none" ? "no intercooler" : splitName(o.name)[1]), true) +
      planTotal(s);
  }
  if (kind === "add-tank") {
    return head("Second tank", "transient") +
      `<p>Joined to the first by a short, wide pipe, so the two act as one volume at one pressure and temperature ` +
      `(a modelling assumption). It starts with a bare steel wall.</p>` +
      planOptions(s, b.add_tank, null, (o) => ({ action: "add_tank", tank: o.key }), 4, null, true) + planTotal(s);
  }
  if (kind === "add-regulator") {
    const r = b.regulator;
    return head("Pressure regulator", "steady flow") +
      `<p>Holds the supply to the tools at a set pressure. It throttles the air: its enthalpy, and so its ` +
      `temperature, does not change.</p>` +
      planOptions(s, [{ key: "fit", name: "Fit a regulator", price: r.price, price_if: r.price_if, note: "" }],
        null, () => ({ action: "regulator", fitted: true }), 1, () => "with its own gauge", true) + planTotal(s);
  }
  return head("Another tool", "") + `<p>Each tool has its own trigger, air demand and minimum pressure (game rules).</p>` +
    planOptions(s, b.add_tool, null, (o) => ({ action: "add_tool", key: o.key }), 2, toolSub, true) + planTotal(s);
}

function bubbleContent(s, part) {
  const d = s.d, v = d.v, pm = s.pm, live = v.phase !== "build";
  const ul = (g) => v.unlocked.includes(g) && v.phase !== "finished" && v.phase !== "awaiting_prediction";
  const head = (title, kind) => `<header><h2>${title}</h2><span class="kind">${kind}</span>` +
    `<button class="close" type="button" aria-label="Close">${ICONS.close}</button></header>`;
  let h = "";
  if (part === "compressor") {
    h += head(pm.two ? "Two-stage compressor" : "Compressor", "steady flow");
    for (const slot of d.part_slots.compressor) h += slotSection(s, slot);
    h += buildSection(s, part);
    if (ul("mode")) h += `<h3>Run mode</h3>` + seg("mode", v.operator.mode, [["auto", "Auto"], ["on", "On"], ["off", "Off"]]) +
      `<p class="note">Auto lets the pressure switch start and stop it.</p>`;
    const rc = pm.rated.compressor;
    // the rating is on the chosen tiles while equipment can be chosen; otherwise it is read out here
    const tiles = !live && (d.buildmode || d.part_slots.compressor.some((sl) => d.shop[sl] && !d.shop[sl].locked));
    if (!tiles) {
      const price = rc.price ?? (priceOf(s, "size") ?? 0) + (priceOf(s, "grade") ?? 0);
      h += read(pm.two ? "Rated delivery, isentropic efficiency of each stage" : "Rated delivery, isentropic efficiency",
        `${fmt.gps(rc.mdot ?? v.build.mdot_c)}, η ${(rc.eta ?? v.build.eta_c).toFixed(2)}`) + read("Catalog price", fmt.money(price));
    }
    if (live) h += read("Compressor starts so far", v.compressor.starts);
  } else if (part === "intercooler") {
    h += head("Intercooler", "steady flow") + buildSection(s, part);
    const out = pm.at("intercooler_out");
    if (pm.ic.fitted && v.operator.intercooler && (v.phase === "build" || v.phase === "running")) {
      h += `<h3>Cooling</h3>` + seg("intercooler", v.operator.intercooler, [["on", "On"], ["bypass", "Bypass"]]);
    }
    h += pm.ic.fitted ? `<p>Cools the air between the two stages, so the second stage takes in cooler air.</p>` +
      read(`Exit setting`, fmt.c(pm.ic.T_set)) + (out ? read(`Air out now (state ${out.id})`, fmt.c(out.T)) : "") +
      read("Heat removed now", fmt.kw(pm.ic.Q || 0))
      : `<p>No intercooler is fitted: the first stage discharges straight into the second.</p>`;
  } else if (part === "aftercooler") {
    h += head("Aftercooler", "steady flow");
    for (const slot of d.part_slots.aftercooler) h += slotSection(s, slot);
    h += buildSection(s, part);
    if (ul("aftercooler") && pm.ac.fitted) h += `<h3>Cooling</h3>` + seg("aftercooler", v.operator.aftercooler, [["on", "On"], ["bypass", "Bypass"]]);
    if (pm.ac.fitted) h += `<p class="note">${pm.ac.on
      ? `Cools the air to ${fmt.c(pm.ac.T_set)} (fixed by the cooler chosen).`
      : "Bypassed: the discharge air goes straight to the tank, uncooled."}</p>`;
  } else if (part === "tank" || part.startsWith("tank:")) {
    const ti = part === "tank" ? 0 : Number(part.split(":")[1]);
    h += head(s.g.tanks.length > 1 ? `Receiver ${ti + 1}` : "Tank", "transient");
    for (const slot of d.part_slots.tank) h += slotSection(s, slot);
    h += buildSection(s, part);
    if (ti > 0) {        // the pressure switch is set on the first receiver
      h += `<p class="note">The two receivers are one volume at one pressure and temperature. The pressure switch is set on receiver 1.</p>`;
    } else if (ul("switch")) {
      const L = v.limits, sw = v.operator;
      h += range("P_low", "Compressor starts at", sw.P_low, L.P_low_min, L.P_high_max - L.band_min, 10, "kPa") +
           range("P_high", "Compressor stops at", sw.P_high, L.P_low_min + L.band_min, L.P_high_max, 10, "kPa") +
           `<p class="note">You can also drag the marks beside the tank. They stay at least ${L.band_min} kPa apart.</p>`;
    }
    // the wall's heat loss is a modelling assumption (UA = U x area, airlab.catalog): this receiver's own
    // wall, and with two receivers also the pair's total, the UA of their one control volume
    const own = pm.rated.tanks && pm.rated.tanks[ti], wUA = (UA) => `${(UA * 1000).toFixed(1)} W/K`;
    if (s.g.tanks.length > 1 && own) {
      h += read("This receiver's wall UA (assumed)", wUA(own.UA)) + read("Both receivers, one volume", wUA(v.tank.UA));
    } else h += read("Wall UA to the room (assumed)", wUA(v.tank.UA));
  } else if (part === "regulator") {
    h += head("Regulator", "steady flow") + buildSection(s, part);
    h += `<p>Holds the supply to the tools at its set pressure. The air is throttled: its enthalpy, and so its temperature, does not change.</p>`;
    const regRange = v.limits.P_reg_range;
    if (v.operator.P_reg != null && regRange && (v.phase === "build" || v.phase === "running")) {
      h += range("P_reg", "Set pressure", v.operator.P_reg, regRange[0], regRange[1], 10, "kPa");
    } else if (pm.reg.P_set != null) h += read("Set pressure", fmt.kpa(pm.reg.P_set));
    if (pm.reg.P_out != null) h += read("Outlet pressure now", fmt.kpa(pm.reg.P_out));
  } else if (part === "tool" || part.startsWith("tool:")) {
    const i = part === "tool" ? 0 : Number(part.split(":")[1]), t = pm.tools[i] || pm.tools[0];
    h += head(pm.tools.length > 1 ? `Tool ${i + 1}: ${t.name}` : t.name, "") + buildSection(s, part);
    const triggers = v.operator.tools_open;
    if (Array.isArray(triggers)) {                       // Build mode: each tool has its own trigger
      if (ul("tool")) h += `<h3>Trigger</h3><div class="seg">${[[true, "Open"], [false, "Closed"]].map(([val, label]) =>
        `<button type="button" data-control="tools_open" data-index="${i}" data-value="${val}" aria-pressed="${!!triggers[i] === val}">${label}</button>`).join("")}</div>`;
      h += read("Air it uses when open", fmt.gps(t.demand || 0)) + read("Pressure it needs", fmt.kpa(t.P_required));
    } else if (i === 0 && ul("tool")) {
      h += `<h3>Valve</h3>` + seg("tool_open", v.operator.tool_open, [[true, "Open"], [false, "Closed"]]) +
        range("tool_demand", "Air it uses", v.operator.tool_demand, 0, v.limits.tool_demand_max, 0.0005, "g/s", 1000);
    } else if (i === 0 && v.tool && v.tool.scheduled) {
      h += `<p>This mission works the tool on a schedule: ${fmt.gps(v.mission.average_tool_demand)} on average, ` +
        `${fmt.gps(v.tool.demand)} right now. It needs ${fmt.kpa(v.tool.P_required)} in the tank.</p>`;
    } else if (i === 0) {
      h += `<p>The tool is not used in this mission.</p>`;
    } else {
      h += read("Air it uses when open", fmt.gps(t.demand || 0)) + read("Pressure it needs", fmt.kpa(t.P_required));
    }
    if (i === 0 && ul("tool_pressure")) {
      const [lo, hi] = v.limits.tool_P_range;
      h += range("P_tool", "Pressure it needs", v.operator.P_tool, lo, hi, 10, "kPa");
    }
  } else if (part === "conditions") {
    // free play and Build mode, before the run: the room the compressor draws from and the tank loses heat
    // to, the tank's starting pressure and the run length (all applied by ui/play.py's start_conditions)
    const st = d.start || {};
    const pick = (key, values, now, label, second = false) => `<div class="seg${second ? " second" : ""}">${(values || []).map((x) =>
      `<button type="button" data-start="${key}" data-value="${x}" aria-pressed="${Math.abs(x - now) < 1e-6}">${label(x)}</button>`).join("")}</div>`;
    h += head("Conditions", "before the run") +
      `<h3>Room air</h3>` + pick("T_room", st.room_temps, st.T_room, fmt.c) +
      pick("P_room", st.room_pressures, st.P_room, (P) => `${P.toFixed(P % 1 ? 1 : 0)} kPa`, true) +
      `<p class="note">The compressor draws in room air, and the tank exchanges heat with the same room. Pressures are absolute.</p>` +
      `<h3>Tank starts at</h3>` + pick("initial_P", st.pressures, st.initial_P, (P) => (P === v.room.P ? "Empty" : fmt.kpa(P))) +
      `<p class="note">Empty is room pressure, ${fmt.kpa(v.room.P)}. The air starts at the room's ${fmt.c(v.room.T)}.</p>` +
      `<h3>Run length</h3>` + pick("time_limit", st.lengths, st.time_limit, (L) => `${L / 60} min`);
  } else if (part.startsWith("add-")) {
    h += addContent(s, part.split(":")[0], head);
  } else if (part === "predict") {
    const p = v.prediction;
    h += `<header><h2>Predict the sag</h2></header>` +
      `<p>The compressor cut out at <b>${fmt.kpa(p.P_cut)}</b> with the tank air at <b>${fmt.c(p.T_cut)}</b>. ` +
      `The tank is now sealed. What will it read once the air has cooled to the ${fmt.c(v.room.T)} room?</p>` +
      `<div class="answer"><input id="predict-input" type="text" inputmode="decimal" autocomplete="off" ` +
      `aria-label="Predicted settled pressure in kPa" aria-describedby="predict-why" placeholder="?"><span>kPa</span>` +
      `<button class="pill ink" id="predict-go" type="button">Lock it in</button></div>` +
      `<p class="why" id="predict-why" aria-live="polite"></p>`;
  }
  return h;
}

// What the bubble shows, minus the values that move every tick: rebuilt only when this changes.
function bubbleSig(s, part) {
  const v = s.d.v;
  return JSON.stringify([part, v.phase, v.build, v.operator, v.unlocked, s.geomKey, part === "conditions" && s.d.start,
    s.d.build && s.d.build.price, v.money.budget,
    part.startsWith("tool") && v.tool && v.tool.demand, part === "compressor" && v.compressor.starts,
    part === "predict" && v.prediction && v.prediction.P_cut]);
}

function renderBubble(s) {
  const el = s.root.getElementById("bubble");
  const part = s.open;
  if (!part || !s.d) { el.hidden = true; s.sigs.bubble = null; uncover(s, "bubble"); return; }
  if (s.interacting || (part === "predict" && s.root.activeElement && s.root.activeElement.id === "predict-input")) return;
  const sig = bubbleSig(s, part);
  if (sig === s.sigs.bubble && !el.hidden) return;
  s.sigs.bubble = sig;
  el.innerHTML = `<div class="body">${bubbleContent(s, part)}</div>`;
  el.hidden = false;
  el.dataset.part = part.split(":")[0];
  placeBubble(s, el, part);
  if (part === "predict") { const inp = s.root.getElementById("predict-input"); if (inp) inp.focus(); }
}

// What a pop-out may cover. The scene's text comes in groups that are shown or hidden as a whole: a part's
// captions, the gauge (labels, ticks and handles), the floor trace, the mission's brief, its objectives.
// A state point's number disc and its two values are one group. A pop-out that cannot avoid a group hides
// all of it, so no orphaned caption, gap in a list or clipped word is left at its edge. Each group: what it
// hides, what is measured for it when that differs, and its cost per unit of area covered when a pop-out is
// placed.
const COVER_GROUPS = [
  ...[1, 2, 3, 4, 5, 6, 7].map((i) => ({ state: i, hide: [`#s${i}-T`, `#s${i}-P`, `#pt-${i}`, ...(i === 2 ? ["#alert-s2"] : [])], cost: 100 })),
  { hide: ["#comp-name", "#comp-flow", "#comp-power"], cost: 40 },
  { hide: ["#ac-name", "#ac-flow", "#ac-heat"], cost: 40 },
  { hide: ["#ic-name", "#ic-heat"], cost: 40 },
  // the tank's readout is the reading that matters most (and at the end of a run, the result): a pop-out or
  // the end banner goes almost anywhere else first. Its state number goes with it (see coverGroups).
  { tank: true, hide: [".tank-read", "#tank-name", "#tank-settled", "#tank-store", "#tank-loss"], measure: ".tank-read text, #tank-name, #tank-settled, #tank-store, #tank-loss", cost: 400 },
  { hide: ["#tank-kind"], cost: 20 },
  { hide: ["#reg-name", "#reg-kind"], cost: 40 },
  ...["", "-2", "-3"].map((x) => ({ hide: [`#tool-name${x}`, `#tool-need${x}`, `#tool-flow${x}`], cost: 40 })),
  { hide: ["#gauge"], measure: "#gauge-labels text, #gauge-lines", cost: 40 },
  { hide: ["#trace"], measure: "#trace text, #trace-line, #trace-band", cost: 10 },
  { hide: ["#m-brief"], lines: true, cost: 12 },
  { hide: ["#m-objectives"], lines: true, cost: 12 },
  { hide: ["#hint"], lines: true, cost: 12 },
  { hide: [".below-hint"], lines: true, cost: 12 },
];
// The parts as world rectangles. A part that a pop-out covers for the most part (PART_HIDE of its area or
// more) is hidden whole, with its captions, so no sliver of it shows beside the pop-out.
const PART_HIDE = 0.5;
function partRects(g) {
  const tb = g.tanks.reduce((b, t) => [Math.min(b[0], t.x - 10), Math.min(b[1], t.y - 10), Math.max(b[2], t.right + 10)],
    [Infinity, Infinity, -Infinity]);
  const out = { compressor: [g.comp.x, g.comp.y, g.comp.w, g.comp.h],
    // a fitted cooler stands on legs down to the floor
    aftercooler: [g.cooler.x, g.cooler.y, g.cooler.w, g.cooler.kind === "none" ? g.cooler.h : FLOOR_Y - g.cooler.y],
    tank: [tb[0], tb[1], tb[2] - tb[0], FLOOR_Y - tb[1]] };
  g.tools.forEach((t, i) => { out[i ? `tool-${i + 1}` : "tool"] = [t.x, t.y, t.w, t.h]; });
  if (g.reg && !g.reg.ghost) out.regulator = [g.reg.cx - 40, g.outY - 84, 100, 112];
  if (g.addsShown) Object.assign(out, g.adds || {});          // Build mode's add points, in the build phase
  return out;
}
// what goes with each part when it is hidden, besides its drawing
const PART_EXTRAS = {
  compressor: ["#alert-comp", "#comp-name", "#comp-flow", "#comp-power"],
  aftercooler: ["#ac-name", "#ac-flow", "#ac-heat"],
  // the tank's readout and its captions stand above the receivers and are hidden only when a pop-out lies on
  // them (their own cover group, with the tank's state number): a pop-out over the receivers leaves them in view
  tank: ["#relief-puff", "#gauge"],
  tool: ["#tool-name", "#tool-need", "#tool-flow"],
  "tool-2": ["#tool-name-2", "#tool-need-2", "#tool-flow-2"],
  "tool-3": ["#tool-name-3", "#tool-need-3", "#tool-flow-3"],
  regulator: ["#reg-name", "#reg-kind"],
};

// A screen rectangle in world units (the HTML layer and the SVG share them, see fit).
function toWorld(s, r) {
  const st = s.stage.getBoundingClientRect(), k = s.k || 1;
  return { x: (r.left - st.left - s.ox) / k, y: (r.top - st.top - s.oy) / k, w: r.width / k, h: r.height / k };
}
function worldBox(s, el) { return toWorld(s, el.getBoundingClientRect()); }
// HTML text measured line by line (a Range's client rects), not by its block box, which spans the whole HUD
// column: a pop-out beside a short line does not count as covering it.
// Only the text nodes are measured: a range over a whole list would also return each item's full-width box.
function lineBoxes(s, el) {
  const out = [], walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    if (!n.textContent.trim()) continue;
    const rg = document.createRange();
    rg.selectNodeContents(n);
    out.push(...[...rg.getClientRects()].filter((r) => r.width > 1 && r.height > 1).map((r) => toWorld(s, r)));
  }
  return out;
}

// COVER_GROUPS with their elements and rectangles (only what shows text or lines now). The tank's state
// number sits beside its readout and belongs to the readout's group, not to a group of its own.
function coverGroups(s) {
  const all = (sel) => [...s.root.querySelectorAll(sel)];
  const out = [], tp = s.tankPoint ? `#pt-${s.tankPoint}` : null;
  for (const gd of COVER_GROUPS) {
    if (gd.state && tp && String(gd.state) === String(s.tankPoint)) continue;
    const hide = gd.tank && tp ? [...gd.hide, tp] : gd.hide, measure = gd.tank && tp ? `${gd.measure}, ${tp}` : gd.measure;
    const els = hide.flatMap(all);
    const measured = measure ? all(measure) : els;
    const boxes = measured.filter((el) => el.tagName.toLowerCase() !== "text" || el.textContent.trim())
      .flatMap((el) => (gd.lines ? lineBoxes(s, el) : [worldBox(s, el)])).filter((r) => r.w > 0 && r.h > 0);
    if (boxes.length) out.push({ els, boxes, cost: gd.cost });
  }
  return out;
}

// Rectangles (world units) that a pop-out should not cover, with how much covering each one costs: the text
// groups (most), the transport buttons and the HUD's clock and money (never hidden), the parts and the
// warning badges.
function keepOut(s, part, forBadge = false) {
  const rects = [];
  const add = (r, cost) => { if (r.w > 0 && r.h > 0) rects.push({ ...r, cost }); };
  for (const gr of coverGroups(s)) for (const b of gr.boxes) add(b, gr.cost);
  add({ x: 600, y: TRANSPORT_TOP, w: 380, h: 900 - TRANSPORT_TOP }, 400);
  add(worldBox(s, s.root.querySelector(".hud-right")), 400);
  for (const [k, [x, y, w, h]] of Object.entries(partRects(s.g))) add({ x, y, w, h }, k === part ? 10 : k === "tank" ? 4 : 3);
  s.root.querySelectorAll(".badge").forEach((el) => add(worldBox(s, el), forBadge ? 30 : 6));
  if (forBadge) { const b = s.root.getElementById("bubble"); if (!b.hidden) add(worldBox(s, b), 30); }
  return rects;
}
const overlap = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) *
  Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));

// Hide, for `owner` (a pop-out or the banner), every group the rectangle r overlaps, every part other than
// `part` that r covers for the most part, and every warning badge it touches (except the opened one, whose
// sentence this may be); uncover(s, owner) shows them again.
function cover(s, owner, r, part = null) {
  uncover(s, owner);
  const hide = (el) => { if (el) { el.classList.add("covered"); el.dataset.coveredBy = owner; } };
  for (const gr of coverGroups(s)) if (gr.boxes.some((b) => overlap(r, b) > 0)) gr.els.forEach(hide);
  for (const [k, [x, y, w, h]] of Object.entries(partRects(s.g))) {
    if (k === part || overlap(r, { x, y, w, h }) < PART_HIDE * w * h) continue;
    hide(s.root.getElementById("part-" + k));
    (PART_EXTRAS[k] || []).forEach((sel) => hide(s.root.querySelector(sel)));
  }
  s.root.querySelectorAll(".badge:not(.open)").forEach((el) => { if (overlap(r, worldBox(s, el)) > 0) hide(el); });
}

// Put a pop-out (`el`, with a scrolling .body inside) beside the rectangle P where it covers least: positions
// on all four sides of P, slid along that side, kept inside the world and above the transport row, each
// with a tail that reaches P. What it still covers is hidden whole (see cover). `spots` are extra places in
// open floor (world {left, top}), used without a tail only when every place beside P would cover more.
// `part` is the part the pop-out belongs to (never hidden).
function placeNear(s, el, P, avoid, owner, spots = [], part = null) {
  const body = el.querySelector(".body");
  if (body) body.style.maxHeight = "";
  el.className = el.className.replace(/ ?tail-\w+/g, "");
  let w = el.offsetWidth, h = el.offsetHeight;
  const room = TRANSPORT_TOP - 12 - 12;
  if (h > room && body) { body.style.maxHeight = room + "px"; h = el.offsetHeight; }
  // a body that still scrolls shows its scroll bar (scene.css), so the rows below are never a secret
  el.classList.toggle("scrolls", !!body && body.scrollHeight > body.clientHeight + 1);
  const cx = P.x + P.w / 2, cy = P.y + P.h / 2, GAP = 34;
  const cands = [];
  for (const f of [0, 0.15, 0.3, 0.5, 0.7, 0.85, 1]) {
    cands.push({ side: "left", left: P.x + P.w + GAP, top: cy - 30 - (h - 60) * f });   // to the right, tail left
    cands.push({ side: "right", left: P.x - GAP - w, top: cy - 30 - (h - 60) * f });    // to the left, tail right
    cands.push({ side: "up", left: cx - 30 - (w - 60) * f, top: P.y + P.h + GAP });     // below, tail up
    cands.push({ side: "down", left: cx - 30 - (w - 60) * f, top: P.y - GAP - h });     // above, tail down
  }
  let best = null;
  for (const c of cands) {
    const left = clamp(c.left, 12, WORLD_W - w - 12), top = clamp(c.top, 12, TRANSPORT_TOP - 12 - h);
    // the tail must still reach P: the bubble edge facing it has to span P's centre line
    const vertical = c.side === "left" || c.side === "right";
    const reach = vertical ? cy >= top + 30 && cy <= top + h - 30 : cx >= left + 30 && cx <= left + w - 30;
    const gap = vertical ? (c.side === "left" ? left - (P.x + P.w) : P.x - (left + w))
      : (c.side === "up" ? top - (P.y + P.h) : P.y - (top + h));
    if (!reach || gap < 10 || gap > GAP + 2) continue;
    const cost = avoid.reduce((sum, a) => sum + a.cost * overlap(withTail({ x: left, y: top, w, h }, c.side), a), 0);
    if (!best || cost < best.cost) best = { cost, left, top, side: c.side };
  }
  for (const sp of spots) {
    const left = clamp(sp.left, 12, WORLD_W - w - 12), top = clamp(sp.top, 12, TRANSPORT_TOP - 12 - h);
    const cost = avoid.reduce((sum, a) => sum + a.cost * overlap({ x: left, y: top, w, h }, a), 0);
    if (!best || cost < best.cost) best = { cost, left, top, side: "" };
  }
  if (!best) best = { left: clamp(cx - w / 2, 12, WORLD_W - w - 12), top: 12, side: "" };
  el.style.left = best.left + "px"; el.style.top = best.top + "px";
  if (best.side) el.classList.add(`tail-${best.side}`);
  const tail = best.side === "left" || best.side === "right" ? cy - best.top : cx - best.left;
  el.style.setProperty("--tail", tail + "px");
  cover(s, owner, withTail({ x: best.left, y: best.top, w, h }, best.side), part);
}
// a pop-out's box grown by its tail (34 world units on the side facing its part)
function withTail(r, side) {
  const T = 34;
  return side === "left" ? { ...r, x: r.x - T, w: r.w + T } : side === "right" ? { ...r, w: r.w + T }
    : side === "up" ? { ...r, y: r.y - T, h: r.h + T } : side === "down" ? { ...r, h: r.h + T } : r;
}
function uncover(s, owner) {
  s.root.querySelectorAll(`.covered[data-covered-by="${owner}"]`).forEach((el) => { el.classList.remove("covered"); delete el.dataset.coveredBy; });
}

function placeBubble(s, el, part) {
  const rects = partRects(s.g);
  const [kind, idx] = part.split(":"), i = Number(idx || 0);
  const key = kind === "intercooler" ? null : kind === "tool" ? (i ? `tool-${i + 1}` : "tool")
    : kind === "add-tool" ? `add-tool-${i + 1}` : kind === "tank" || kind === "predict" ? "tank" : part;
  const ic = s.g.comp.ic, tk = s.g.tanks[i] || s.g.tanks[0];
  if (kind === "conditions") {
    const b = worldBox(s, s.root.getElementById("btn-cond"));
    placeNear(s, el, b, keepOut(s, null), "bubble", [], null);
    return;
  }
  const [x, y, w, h] = kind === "intercooler" ? [ic.x, ic.y, ic.w, ic.h]
    : kind === "tank" && s.g.tanks.length > 1 ? [tk.x - 10, tk.y - 10, tk.w + 20, FLOOR_Y - tk.y + 10]
      : rects[key] || rects.compressor;
  el.classList.toggle("live", s.d.v.phase !== "build");
  placeNear(s, el, { x, y, w, h }, keepOut(s, key), "bubble", [], key);
}

function rangeMoved(s, input, final) {
  const scale = Number(input.dataset.scale), unit = input.dataset.unit, step = Number(input.step);
  let value = Number(input.value);
  const L = s.d.v.limits, other = (name) => s.root.querySelector(`input[data-control="${name}"]`);
  // keep the switch band valid while dragging: the moved end pushes against the other one
  if (input.dataset.control === "P_low" && other("P_high")) value = Math.min(value, Number(other("P_high").value) - L.band_min);
  if (input.dataset.control === "P_high" && other("P_low")) value = Math.max(value, Number(other("P_low").value) + L.band_min);
  input.value = value;
  input.style.setProperty("--fill", ((value - input.min) / (input.max - input.min)) * 100 + "%");
  const out = s.root.querySelector(`[data-out="${input.dataset.control}"]`);
  if (out) out.textContent = `${(value * scale).toFixed(step * scale < 1 ? 1 : 0)} ${unit}`;
  if (final) s.emit("controls", { [input.dataset.control]: value });
}

// The prediction is checked before it is locked in: it must be a plain number between the room pressure and
// the pressure the compressor cut out at (a sealed tank that cools can only fall towards the room's
// pressure, never below it, and never rise). A refused answer gets a one-line reason in the bubble.
function submitPrediction(s) {
  const inp = s.root.getElementById("predict-input"), why = s.root.getElementById("predict-why");
  if (!inp) return;
  const v = s.d.v, raw = inp.value.trim(), val = Number(raw);
  const lo = v.room.P, hi = v.prediction.P_cut;
  let reason = "";
  if (!/^\d+(\.\d+)?$/.test(raw) || !isFinite(val)) reason = "Type the pressure in kPa as a plain number, for example 400.";
  else if (val <= lo || val > Math.ceil(hi)) reason = `A sealed tank that cools ends between the room's ${fmt.kpa(lo)} and the ${fmt.kpa(hi)} it holds now.`;
  if (reason) { if (why) why.textContent = reason; inp.focus(); return; }
  inp.blur();
  s.emit("predict", val);
}

// The end of the run, in the open floor at the top centre (between the objectives and the clock). The title
// says whether the run did the job (every objective passed), the sentence says why it ended (view "end");
// neither comes from the mission type alone, so a failed run never reads as a win.
function endSentence(v) {
  const e = v.end, n = v.objectives.length, met = v.objectives.filter((o) => o.status === "passed").length;
  const tally = n ? ` ${met} of ${n} objectives met.` : "";
  const missed = n > 0 && met < n;
  let title, text;
  if (e.reason === "time" && (e.goal === "pressure" || e.goal === "mass")) {
    title = "Time up";
    text = `The clock ran out with the tank at ${e.goal === "pressure" ? `${fmt.kpa(e.value)} of the ${fmt.kpa(e.target)}`
      : `${e.value.toFixed(2)} kg of the ${e.target.toFixed(1)} kg`} goal.`;
  } else if (e.reason === "time") {
    title = missed ? "Objectives missed" : n ? "Shift complete" : "Time up";
    text = `The run lasted the full ${fmt.clock(v.clock.time_limit)}.`;
  } else if (e.reason === "pressure" || e.reason === "mass") {
    title = missed ? "Objectives missed" : "Goal reached";
    text = e.reason === "pressure" ? `The tank reached ${fmt.kpa(e.target)}.` : `The tank stored ${e.target.toFixed(1)} kg.`;
  } else {
    title = missed ? "Objectives missed" : "Run over";
    text = "";
  }
  return [title, (text + tally).trim()];
}
function drawBanner(s, now) {
  const el = s.root.getElementById("banner"), v = s.d.v;
  if (v.phase !== "finished") { el.hidden = true; s.sigs.banner = null; uncover(s, "banner"); return; }
  const go = `<button class="pill ink" id="banner-go" type="button">See results</button>`;
  let html;
  if (s.replay) {
    const done = now - s.replayStart >= REPLAY_MS;
    const p = v.prediction, r = s.replay, last = r[r.length - 1];
    const cooled = (p.P_cut - last.P) / (p.P_cut - p.actual);
    // the verdict is the mission's own prediction objective (error as a % of the sag, against its target)
    const o = v.objectives.find((x) => x.metric === "prediction_error_pct");
    const verdict = !o || o.value == null ? "" : o.status === "passed" ? `Within ${Math.round(o.target)} %: `
      : `Missed by ${Math.round(o.value)} %: `;
    html = done
      ? `<div><h2>${verdict}settles at ${fmt.kpa(p.actual)}</h2><p>You predicted ${fmt.kpa(p.predicted)}. ` +
        `Played back: ${fmt.clock(last.t - r[0].t)} of cooling, ${Math.floor(cooled * 1000) / 10} % of the way ` +
        `down.</p></div>${go}`
      : `<div><h2>Cooling down</h2><p>The sealed tank loses its heat to the room, fast-forwarded.</p></div>`;
    if (!done) setTimeout(() => drawBanner(s, performance.now()), REPLAY_MS - (now - s.replayStart) + 30);
  } else {
    const [title, text] = endSentence(v);
    html = `<div><h2>${title}</h2><p>${esc(text)}</p></div>${go}`;
  }
  if (s.sigs.banner !== html) {
    s.sigs.banner = html; el.innerHTML = html; el.hidden = false;
    // The banner goes where it covers least: the open floor at the top centre, or under the mission's title
    // (the objectives' final marks are on the scorecard too) when the top centre would cover the tank's
    // readout, which holds the run's result. What it still lies over is hidden while it shows, group by
    // group, as under a pop-out.
    uncover(s, "banner");
    const w = el.offsetWidth, h = el.offsetHeight, avoid = keepOut(s, null);
    const title = worldBox(s, s.root.getElementById("m-title"));
    const spots = [{ x: 516, y: 22 }, { x: 48, y: title.y + title.h + 14 }];
    let best = null;
    for (const sp of spots) {
      const box = { x: sp.x, y: sp.y, w, h };
      const cost = avoid.reduce((sum, a) => sum + a.cost * overlap(box, a), 0);
      if (!best || cost < best.cost - 1e-6) best = { cost, box };
    }
    el.style.left = best.box.x + "px"; el.style.top = best.box.y + "px";
    cover(s, "banner", best.box);
  }
  el.hidden = false;
}

// =========================================================================================== entry
export default function (component) {
  const { data, parentElement, setStateValue, setTriggerValue } = component;
  let s = instances.get(parentElement);
  if (!s) {
    s = mount(parentElement);
    instances.set(parentElement, s);
  }
  s.setState = setStateValue;
  s.send = setTriggerValue;
  if (data) apply(s, data);
}
