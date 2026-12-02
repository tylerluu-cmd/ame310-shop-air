"""Compare screen: two runs side by side (comparison mode, section 3 of the project prompt).

Two ways to get the two cases:
    Quick compare   pick a mission and two builds (equipment plus pressure-switch band) on this screen and
                    both are run headless with airlab.game.simulate (well under a second each). A few
                    one-click presets each isolate one design choice.
    Saved runs      any two runs the player saved from a scorecard or kept from the Build results (ui.state.saved_runs()).
                    A Build run has no mission and no score; when both runs are Build runs, the screen also shows
                    what the two plants differ in and every Build measure (airlab.game.compare_builds).

What is shown for the pair: a head-to-head poster (score, stars, objectives, build), a few big head-to-head
numbers with the better one in its run's colour, the tank pressure, tank temperature, air in the tank and
compressor power overlaid against time, and, on request ("All numbers"), every metric of
airlab.game.compare(run_a, run_b) that differs, with B - A and the better value marked where "better" has
one meaning. Run A is always TEXT (the light warm white) and run B always TEXT_DIM (grey, and dashed
where it is a line), on every element of the screen.

Nothing physical is computed here: every number is read from the RunSummary dicts and from compare(). The
only arithmetic on this screen is the sag (final pressure minus settled pressure, both from the engine) and
the formatting. Which direction counts as "better" for a metric is a presentation rule of this screen
(BETTER below), not part of the model.
"""
import plotly.graph_objects as go
import streamlit as st

from airlab import catalog, game, missions
from airlab.catalog import Build

from .. import build, state, theme
from ..theme import BG, COOL, DANGER, RULE, SURFACE, TEXT, TEXT_DIM, esc

# --------------------------------------------------------------------------- run colours (A light, B grey)
SIDES = ("A", "B")
FILL = dict(A=TEXT, B=TEXT_DIM)        # block and line colour of each run
ON_FILL = dict(A=BG, B=BG)             # text on that colour (AA against both)
DASH = dict(A="solid", B="dash")      # B's line is also dashed, so the runs differ by more than tone

# Missions offered in quick compare: those where the player chooses all the equipment (Predict the Sag fixes
# it and needs a prediction, so it is left out).
QUICK_MISSIONS = [k for k, m in missions.MISSIONS.items() if not m.locked_slots]

# One-click comparisons. Each changes one design choice (or one pair of choices) and says what to look at;
# the sentence under the result is written from the two runs' own numbers (see _lesson).
PRESETS = {
    "wall": dict(title="Insulated or finned tank", mission="shop_ready",
                 A=(Build("s45", "g80", "std", "t200", "insulated"), (700.0, 850.0)),
                 B=(Build("s45", "g80", "std", "t200", "finned"), (700.0, 850.0))),
    "grade": dict(title="η 0.60 or η 0.88", mission="cheapest_air",
                  A=(Build("s3", "g60", "std", "t300", "bare"), (700.0, 800.0)),
                  B=(Build("s3", "g88", "std", "t300", "bare"), (700.0, 800.0))),
    "cooler": dict(title="No aftercooler or high-performance", mission="shop_ready",
                   A=(Build("s45", "g80", "none", "t200", "bare"), (700.0, 850.0)),
                   B=(Build("s45", "g80", "hp", "t200", "bare"), (700.0, 850.0))),
    "cycling": dict(title="Small tank, narrow band or big tank, wide band", mission="keep_running",
                    A=(Build("s45", "g80", "std", "t100", "bare"), (700.0, 760.0)),
                    B=(Build("s45", "g80", "std", "t300", "bare"), (660.0, 860.0))),
}
OWN = "own"

# Metric groups for the difference list (keys of airlab.game.COMPARE_METRICS, plus "sag" computed here).
GROUPS = (
    ("Pressure", ("P_final", "P_settled", "sag", "swing", "P_min_tool")),
    ("Temperature", ("T_final", "T_max", "T2_max")),
    ("Mass and volume", ("V", "m_final", "m_in", "m_tool")),
    ("Work and heat", ("W_c", "energy_per_kg", "effectiveness", "Q_ac", "Q_loss")),
    ("Running", ("t_fill", "t_service", "starts", "t_starved")),
    ("Money and score", ("electricity", "build_price", "annual_cost", "score", "stars")),
)
# Presentation rule: the direction that counts as better, for metrics where it has one meaning. Metrics not
# listed (final pressure, temperature and mass, air delivered and used, heat removed or lost) depend on what
# the run was asked to do, so neither value is marked.
# Totals that grow with the amount of air moved (compressor work, run electricity) are not marked either:
# a run that delivered less air uses less work; work per kg and effectiveness carry that comparison. The
# score is marked only when both runs have one (a run that failed an objective has none).
BETTER = dict(P_settled="high", sag="low", swing="low", P_min_tool="high", T2_max="low",
              energy_per_kg="low", effectiveness="high", t_fill="low", starts="low", t_starved="low",
              build_price="low", annual_cost="low", score="high", stars="high")
SAG = dict(key="sag", label="Sag once it cools (final minus settled pressure)", unit="kPa")
# The head-to-head numbers shown big, in this order, when both runs have a value (keys of _rows()).
HEADLINE = (("t_fill", "Fill time"), ("P_settled", "Settles at"), ("energy_per_kg", "Work per kg delivered"),
            ("T2_max", "Hottest discharge"), ("starts", "Compressor starts"), ("annual_cost", "Cost per year"))
ALL_NUMBERS = "cp-all"          # session_state: the full metric list is open

_CSS = """<style>
.cp-h { font-size:30px; font-weight:900; font-stretch:90%; margin:48px 0 14px; }
.cp-sub { font-size:18px; font-weight:500; line-height:1.4; max-width:70ch; margin:0 0 18px; color:%(dim)s; }
.cp-lesson { font-size:22px; font-weight:600; line-height:1.4; max-width:62ch; margin:34px 0 0; }
.cp-vs { display:grid; grid-template-columns:1fr auto 1fr; gap:28px; align-items:stretch; margin:8px 0 0; }
.cp-vs .mid { align-self:center; font-weight:900; font-stretch:85%; font-size:44px; }
.cp-run { display:flex; gap:22px; align-items:flex-start; }
.cp-run .tag { flex:none; font-weight:900; font-stretch:85%; font-size:84px; line-height:.85; }
.cp-run p, .cp-run span { color:inherit !important; }
.cp-run .who { font-size:17px; font-weight:600; line-height:1.35; margin:6px 0 0; }
.cp-run .score { font-weight:900; font-stretch:85%; font-size:72px; line-height:.9; }
.cp-run .score.none { display:block; font-size:44px; padding-top:14px; }
.cp-run .score small { font-size:.34em; font-weight:700; font-stretch:100%; margin-left:.12em; }
.cp-run .verdict { font-size:19px; font-weight:800; margin:6px 0 4px; }
.cp-key { display:flex; gap:28px; align-items:center; font-size:17px; font-weight:600; margin:0 0 6px; }
.cp-key span { display:inline-flex; align-items:center; gap:10px; }
.cp-chip { display:inline-flex; align-items:center; justify-content:center; width:34px; height:34px;
  border-radius:10px; font-weight:900; font-size:20px; }
.cp-plot-t { font-size:21px; font-weight:800; margin:18px 0 0; }
.cp-plot-s { font-size:15px; font-weight:500; margin:2px 0 0; color:%(dim)s; }
.cp-table { display:grid; grid-template-columns:minmax(260px,2.1fr) 1fr 1fr 1fr; column-gap:22px;
  align-items:center; font-size:18px; }
.cp-table .g { grid-column:1 / -1; font-size:24px; font-weight:900; font-stretch:90%; margin:30px 0 8px; }
.cp-table .hd { font-size:15px; font-weight:700; padding-bottom:4px; color:%(dim)s; }
.cp-table .lab { font-weight:600; padding:9px 0; line-height:1.25; }
.cp-table .v { font-weight:800; justify-self:start; padding:6px 12px; border-radius:12px; white-space:nowrap; }
.cp-table .d { font-weight:600; white-space:nowrap; }
.cp-table .d small { font-size:inherit; font-weight:500; margin-left:10px; color:%(dim)s; }
.cp-note { font-size:15px; line-height:1.45; font-weight:500; max-width:80ch; margin:22px 0 0; color:%(dim)s; }
.cp-pairs { display:grid; grid-template-columns:repeat(auto-fill,minmax(380px,1fr)); gap:30px 48px; margin:40px 0 0; }
.cp-pair h4 { margin:0 0 10px !important; padding:0 !important; font-size:20px !important; font-weight:800 !important; }
.cp-pair .row { display:flex; gap:14px; align-items:stretch; }
.cp-pair .n { flex:1 1 0; border-radius:20px; padding:12px 16px 14px; font-weight:900; font-stretch:85%;
  font-size:40px; line-height:1; }
.cp-pair .n small { display:block; font-size:15px; font-weight:700; font-stretch:100%; margin-top:6px; }
.cp-pair .n.plain { color:%(text)s; padding-left:4px; }
.cp-pair .n.plain small { color:%(dim)s; }
div[class*="st-key-cp-pick-"] { position:relative; width:180px !important; flex:0 0 180px; }
/* the pick button covers its whole tile: stretch its keyed element container, which is position:relative */
div[class*="st-key-cp-pick-"] div[class*="st-key-cp-pickbtn-"] { position:absolute; inset:0; z-index:3; width:auto; }
div[class*="st-key-cp-pick-"] [data-testid="stButton"] { position:absolute; inset:0; }
div[class*="st-key-cp-pick-"] [data-testid="stButton"] button { position:absolute; inset:0; width:100%; height:100%;
  opacity:0; cursor:pointer; }
div[class*="st-key-cp-pick-"]:hover .cp-tile { transform:translateY(-3px); }
div[class*="st-key-cp-pick-"]:has(button:focus-visible) .cp-tile { outline:3px solid %(cool)s; outline-offset:4px; }
/* saved runs: numbered flat blocks set along a pipe, like the mission select */
/* a fixed height keeps the tiles in line; nothing inside may shrink (a squeezed line cuts its descenders) */
.cp-tile { border-radius:22px; padding:12px 16px 14px; height:164px; box-sizing:border-box; display:flex;
  flex-direction:column; transition:transform .1s ease; }
.cp-tile > * { flex-shrink:0; }
.cp-tile .k { font-weight:900; font-stretch:85%; font-size:64px; line-height:.9; }
.cp-tile .sc { font-size:18px; font-weight:800; white-space:nowrap; margin-top:4px; }
.cp-tile p { margin:auto 0 0; font-size:16px; font-weight:600; line-height:1.35;
  color:inherit !important; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.cp-tile p + p { margin-top:0; }
div[class*="st-key-cp-picks-"] { flex-wrap:wrap; gap:22px; margin-bottom:26px; position:relative; }
div[class*="st-key-cp-picks-"]::before { content:""; position:absolute; left:-56px; right:-56px; top:70px; height:24px;
  background:%(rule)s; border-radius:12px; }
/* the switch band slider: a thick RULE track and big TEXT handles */
div[class*="st-key-cp-buildcols"] [data-testid="stSlider"] [role="group"] > div > div:first-child {
  height:12px !important; border-radius:6px; background-color:%(rule)s !important; }
div[class*="st-key-cp-buildcols"] [data-testid="stSlider"] [role="group"] > div > div:not(:first-child):not([data-testid]) {
  width:26px !important; height:26px !important; border-radius:50% !important; background:%(text)s !important;
  border:none !important; box-shadow:none !important; }
div[class*="st-key-cp-buildcols"] [data-testid="stSliderThumbValue"],
div[class*="st-key-cp-buildcols"] [data-testid="stSliderTickBarMin"],
div[class*="st-key-cp-buildcols"] [data-testid="stSliderTickBarMax"] { font-family:Archivo, sans-serif !important;
  font-weight:800 !important; font-size:17px !important; color:%(text)s !important; }
.cp-saved { list-style:none; padding:0; margin:0; }
.cp-saved li { font-size:18px; font-weight:600; margin:0 0 10px; }
.cp-err { font-size:19px; font-weight:700; color:%(danger)s; margin:14px 0; }
div[class*="st-key-cp-buildcols"] [data-testid="stHorizontalBlock"] { gap:56px; flex-wrap:nowrap; }
div[class*="st-key-cp-buildcols"] [data-testid="stColumn"] { min-width:0; flex:1 1 0 !important; }
div[class*="st-key-cp-buildcols"] [data-testid="stButtonGroup"] { flex-wrap:wrap; row-gap:8px; }
</style>"""
for _name, _value in dict(text=TEXT, dim=TEXT_DIM, rule=RULE, danger=DANGER, cool=COOL).items():
    _CSS = _CSS.replace(f"%({_name})s", _value)


# --------------------------------------------------------------------------- formatting
def _num(x, unit: str) -> str:
    """A metric value in its engine unit (None gives a dash)."""
    if x is None:
        return "-"
    if unit == "K":
        return f"{x - 273.15:,.0f}°C"            # temperatures are shown to the player in Celsius
    if unit == "kg":
        return f"{x:,.3f} kg"
    if unit == "kJ":
        return f"{x:,.1f} kJ"
    if unit == "-":
        return f"{x:.3f}"
    if unit == "":
        return f"{x:,.0f}"
    if unit == "/100":
        return f"{x:.1f}"
    if unit == "$":
        return theme.fmt_money(x, cents=abs(x) < 100)
    if unit == "L":
        return f"{x:,.0f} L"
    return theme.fmt_quantity(x, unit)


def _diff(row: dict) -> str:
    """B - A with its sign, and the relative change when compare() gives one (it gives none for
    temperatures, whose kelvin ratio would read wrong next to Celsius values). One minus glyph throughout."""
    d = row["diff"]
    if d is None:
        return "-"
    unit = row["unit"]
    if _num(row["a"], unit) == _num(row["b"], unit):
        return "same"
    sign = "+" if d > 0 else "−"
    if unit == "K":
        body = f"{abs(d):,.1f}°C"                 # a temperature difference is the same in K and °C
    elif unit == "$" and abs(d) < 0.005:
        body = "under 1 cent"                     # two different cent values whose difference rounds to $0.00
    else:
        body = _num(abs(d), unit)
    rel = row.get("rel")
    rel_html = ""
    if rel is not None and abs(rel) >= 0.005:
        rel_html = f'<small>{"+" if rel > 0 else "−"}{abs(rel) * 100:.0f} %</small>'
    return f"{sign}{esc(body)}{rel_html}"


def _chip(side: str, size: int = 34) -> str:
    """The flat A or B tag in the run's colours."""
    return (f'<span class="cp-chip" style="background:{FILL[side]};color:{ON_FILL[side]};width:{size}px;'
            f'height:{size}px">{side}</span>')


def _band(run: dict) -> str:
    """The pressure-switch band a run used, from its summary (blank when the run did not record one)."""
    op = run.get("operator")
    return "" if not op else f", switch {op['P_low']:.0f} to {op['P_high']:.0f} kPa"


def _build_line(build: dict) -> str:
    b = Build.from_dict(build)
    o = {slot: theme.nice_name(opt.name) for slot, opt in b.options().items()}
    cooler = f"{o['cooler']} aftercooler" if b.has_cooler else "no aftercooler"
    return f"{o['size']} compressor, {o['grade']}, {cooler}, {o['tank']} tank, {o['wall'].lower()} wall"


# --------------------------------------------------------------------------- running quick compares
@st.cache_data(max_entries=128, show_spinner=False)
def _simulate(mission_key: str, build: tuple, P_low: float, P_high: float) -> dict:
    """One headless run (airlab.game.simulate) of `build` on a mission with the given switch band, in auto
    mode, with the aftercooler on when one is fitted. Returns RunSummary.as_dict() plus the operator settings
    used. Cached: the engine is deterministic."""
    b = Build(*build)
    mission = missions.MISSIONS[mission_key]
    op = dict(P_low=float(P_low), P_high=float(P_high))
    if "mode" in mission.unlocked:
        op["mode"] = "auto"
    if "aftercooler" in mission.unlocked and b.has_cooler:
        op["aftercooler"] = "on"
    run = game.simulate(b, mission_key, op).as_dict()
    run["operator"] = op
    return run


def _run_pair(mission_key: str, pair: dict):
    """Simulate both sides. Returns (runs dict, error message or None)."""
    runs = {}
    for side in SIDES:
        build, (lo, hi) = pair[side]
        try:
            runs[side] = _simulate(mission_key, tuple(build.as_dict()[s] for s in catalog.SLOTS), lo, hi)
        except game.GameError as e:
            return None, f"Run {side}: {e}"
    return runs, None


# --------------------------------------------------------------------------- the result
UNRANKED = ("free_play", "build")      # mission keys whose runs have no objectives and no stars


def _verdict(run: dict) -> str:
    card = run["scorecard"]
    if run["mission"]["key"] == "free_play":
        return "Free play"
    if run["mission"]["key"] == "build":
        return "Build mode"
    if not card["completed"]:
        return "Abandoned"
    return "Objectives passed" if card["passed"] else "Objectives missed"


def _versus(runs: dict, labels: dict) -> str:
    """The head-to-head poster: one flat block per run with its score, stars and build."""
    cells = []
    for side in SIDES:
        r = runs[side]
        card = r["scorecard"]
        stars = theme.stars_svg(card["stars"], 30, ON_FILL[side]) if r["mission"]["key"] not in UNRANKED else ""
        if r["mission"]["key"] == "build":      # Build mode has no mission, so no score
            score = '<span class="score none">no score</span>'
        elif card["overall"] is None:
            score = '<span class="score none">not ranked</span>'
        else:
            score = f'<span class="score">{card["overall"]:.0f}<small>/100</small></span>'
        inner = (f'<div class="cp-run"><span class="tag">{side}</span><div>{score}'
                 f'<p class="verdict">{esc(_verdict(r))}</p>{stars}'
                 f'<p class="who">{esc(labels[side])}</p></div></div>')
        cells.append(theme.block(inner, fill=FILL[side], text=ON_FILL[side]))
    return f'<div class="cp-vs">{cells[0]}<span class="mid">vs</span>{cells[1]}</div>'


def _figure(runs: dict, key: str, y_title: str, scale: float = 1.0, offset: float = 0.0):
    """One quantity of both runs' histories against time, A solid TEXT and B dashed TEXT_DIM, each labelled
    at its end."""
    fig = go.Figure()
    for side in SIDES:
        h = runs[side]["history"]
        t = [x / 60.0 for x in h["t"]]
        y = [None if v is None else v * scale + offset for v in h[key]]
        fig.add_trace(go.Scatter(x=t, y=y, mode="lines", name=f"Run {side}",
                                 line=dict(color=FILL[side], width=4, dash=DASH[side]),
                                 hovertemplate=f"Run {side}: %{{y:,.4g}}<extra></extra>"))
        last = next(((tx, v) for tx, v in zip(reversed(t), reversed(y)) if v is not None), None)
        if last:
            fig.add_annotation(x=last[0], y=last[1], text=f"<b>{side}</b>", showarrow=False, xanchor="left",
                               xshift=10, font=dict(size=16, color=ON_FILL[side]), bgcolor=FILL[side],
                               borderpad=4)
    theme.style_figure(fig, "time (min)", y_title, height=300, hovermode="x unified",
                       margin=dict(l=70, r=48, t=12, b=56))
    for side, tr in zip(SIDES, fig.data):          # style_figure resets the line style: put B's dash back
        tr.line.dash = DASH[side]
    return fig


PLOTS = (    # (history key, title, caption, y title, scale, offset)
    ("P", "Tank pressure", "The tank is the transient control volume: it stores mass and energy, so its "
     "pressure changes with time.",
     "kPa", 1.0, 0.0),
    ("T", "Tank temperature", "Air arrives from the compressor side; heat leaves through the tank wall to the "
     "room.", "°C", 1.0, -273.15),
    ("m", "Air in the tank", "The air already there plus what the compressor delivered, minus what the tool "
     "used and the relief valve vented.", "kg", 1.0, 0.0),
    ("W_c", "Compressor shaft power", "The compressor is a steady-flow device: its power at each moment is set "
     "by the pressure it delivers against; zero while it is off.", "kW", 1.0, 0.0),
)


def _plots(runs: dict) -> None:
    st.html('<h2 class="cp-h">Over time</h2>'
            f'<p class="cp-key"><span>{_chip("A", 28)} Run A</span><span>{_chip("B", 28)} Run B</span></p>')
    for i in (0, 2):
        cols = st.columns(2, gap="large")
        for col, (key, title, cap, unit, scale, offset) in zip(cols, PLOTS[i:i + 2]):
            with col:
                st.html(f'<p class="cp-plot-t">{esc(title)}</p><p class="cp-plot-s">{esc(cap)}</p>')
                st.plotly_chart(_figure(runs, key, unit, scale, offset), config=theme.PLOTLY_CONFIG,
                                key=f"cp-plot-{key}")


def _rows(runs: dict) -> dict:
    """compare() rows by key, plus the sag computed from two engine values of each run."""
    rows = {r["key"]: r for r in game.compare(runs["A"], runs["B"])}
    if any(runs[side]["mission"]["key"] == "build" for side in SIDES):
        rows.pop("score", None)              # a Build run is not scored (no mission): no score or stars to compare
        rows.pop("stars", None)
    sag = {}
    for side in SIDES:
        f = runs[side]["final"]
        sag[side] = None if f["P_settled"] is None else f["P"] - f["P_settled"]
    d = None if None in sag.values() else sag["B"] - sag["A"]
    rel = None if d is None or not sag["A"] else d / abs(sag["A"])
    rows["sag"] = dict(SAG, a=sag["A"], b=sag["B"], diff=d, rel=rel)
    # a fill time of None reads as the scorecard reads it: never reached when the run was judged on it
    fill = rows.get("t_fill")
    if fill is not None:
        fill["none"] = {side: _fill_none(runs[side]) for side in SIDES}
    return rows


def _fill_none(run: dict) -> str:
    """What a missing fill time means for one run: 'never reached' when its scorecard judged a fill that
    never happened, a dash when the run had no fill to judge."""
    crit = next((c for c in run["scorecard"]["criteria"] if c["key"] == "fill"), None)
    return "never reached" if crit is not None and crit["score"] is not None else "-"


def _pairs(rows: dict) -> str:
    """The head-to-head numbers shown big (HEADLINE): each pair side by side, the better one in its run's
    colour block, the other plain on the floor."""
    out = []
    for key, title in HEADLINE:
        row = rows.get(key)
        if row is None or row["a"] is None or row["b"] is None:
            continue
        win = _better(row)
        cells = []
        for side in SIDES:
            text = esc(_num(row["a"] if side == "A" else row["b"], row["unit"]))
            if win == side:
                cells.append(f'<span class="n" style="background:{FILL[side]};color:{ON_FILL[side]}">'
                             f'{text}<small>Run {side}</small></span>')
            else:
                cells.append(f'<span class="n plain">{text}<small>Run {side}</small></span>')
        out.append(f'<div class="cp-pair"><h4>{esc(title)}</h4><div class="row">{"".join(cells)}</div></div>')
    return f'<div class="cp-pairs">{"".join(out)}</div>'


def _better(row: dict):
    """'A', 'B' or None (no direction, equal as displayed, or a missing value)."""
    sense = BETTER.get(row["key"])
    a, b = row["a"], row["b"]
    if sense is None or a is None or b is None or _num(a, row["unit"]) == _num(b, row["unit"]):
        return None
    return ("B" if b > a else "A") if sense == "high" else ("B" if b < a else "A")


def _value_html(row: dict, side: str, win) -> str:
    v = row["a"] if side == "A" else row["b"]
    text = _num(v, row["unit"])
    if v is None and "none" in row:
        text = row["none"][side]
    if row["key"] == "stars" and v is not None:
        text = f"{v:.0f} of 3"
    if win == side:
        return f'<span class="v" style="background:{FILL[side]};color:{ON_FILL[side]}">{esc(text)}</span>'
    return f'<span class="v">{esc(text)}</span>'


def _table(runs: dict) -> str:
    """Every metric that differs between the two runs (as displayed), grouped, with B - A."""
    rows = {k: r for k, r in _rows(runs).items() if _num(r["a"], r["unit"]) != _num(r["b"], r["unit"])}
    if not rows:
        return '<p class="cp-sub"><b>The two runs gave identical results:</b> every number is the same.</p>'
    listed = {k for _, keys in GROUPS for k in keys}
    groups = list(GROUPS) + [("Other", tuple(k for k in rows if k not in listed))]
    out = [f'<div class="cp-table"><span></span><span class="hd">{_chip("A", 28)}</span>'
           f'<span class="hd">{_chip("B", 28)}</span><span class="hd">B − A</span>']
    for title, keys in groups:
        keys = [k for k in keys if k in rows]
        if not keys:
            continue
        out.append(f'<div class="g">{esc(title)}</div>')
        for k in keys:
            row = rows[k]
            win = _better(row)
            out.append(f'<span class="lab">{esc(row["label"])}</span>{_value_html(row, "A", win)}'
                       f'{_value_html(row, "B", win)}<span class="d">{_diff(row)}</span>')
    out.append("</div>")
    return "".join(out)


def _lesson(key: str, runs: dict) -> str:
    """One sentence per preset, written from the two runs' own numbers."""
    a, b = runs["A"], runs["B"]
    sa, sb = a["stats"], b["stats"]
    fa, fb = a["final"], b["final"]

    def passes(r):
        return "passes" if r["scorecard"]["passed"] else "misses"

    if key == "wall":
        return (f"Only the tank wall differs. A reaches {fa['P']:.0f} kPa in {sa['t_target']:.0f} s and B in "
                f"{sb['t_target']:.0f} s, but once the air cools to the room A settles at "
                f"{fa['P_settled']:.0f} kPa and B at {fb['P_settled']:.0f} kPa. A {passes(a)} the objectives "
                f"and B {passes(b)} them.")
    if key == "grade":
        return (f"Only the compressor's isentropic efficiency differs. A stores {sa['stored_mass']:.3f} kg and "
                f"B {sb['stored_mass']:.3f} kg, but A needs {sa['energy_per_kg']:.1f} kJ per kg delivered against "
                f"{sb['energy_per_kg']:.1f} kJ/kg for B, and its discharge peaks at "
                f"{sa['T2_max'] - 273.15:.0f}°C against {sb['T2_max'] - 273.15:.0f}°C.")
    if key == "cooler":
        t3a = max(x for x in a["history"]["T3"] if x is not None)
        t3b = max(x for x in b["history"]["T3"] if x is not None)
        return (f"Both stop at {fa['P']:.0f} kPa. A's air enters the tank at up to {t3a - 273.15:.0f}°C and "
                f"B's at up to {t3b - 273.15:.0f}°C, so at the same pressure A holds {fa['m']:.3f} kg and B "
                f"{fb['m']:.3f} kg; once it cools A settles at {fa['P_settled']:.0f} kPa and B at "
                f"{fb['P_settled']:.0f} kPa.")
    if key == "cycling":
        def starts(st_):
            n = st_["starts"]
            if n < 2:       # the engine reports a peak start rate only from the second start on
                return "once" if n == 1 else "never"
            return f"{n} times (fastest cycling {st_['peak_start_rate']:.0f} starts per hour)"
        return (f"The same compressor feeds the same tool bursts. The compressor starts {starts(sa)} with A "
                f"and {starts(sb)} with B. A {passes(a)} the objectives and B {passes(b)} them.")
    return ""


def _toggle_all() -> None:
    st.session_state[ALL_NUMBERS] = not st.session_state.get(ALL_NUMBERS, False)


def _result(runs: dict, labels: dict, lesson: str = "") -> None:
    st.html(_versus(runs, labels) + (f'<p class="cp-lesson">{esc(lesson)}</p>' if lesson else "")
            + _pairs(_rows(runs)))
    if all("plan" in runs[side] for side in SIDES):          # two Build runs: their plants and Build measures
        st.html(build.CHANGES_CSS + '<h2 class="cp-h">What the two plants differ in</h2>'
                + build.changes_html(game.compare_builds(runs["A"], runs["B"]), "run A", "run B"))
    _plots(runs)
    st.html('<h2 class="cp-h">Every number</h2><p class="cp-sub">Each metric that differs between the two '
            'runs, with B minus A.</p>')
    shown = st.session_state.get(ALL_NUMBERS, False)
    theme.button("Hide all numbers" if shown else "All numbers", key="cp-all-toggle", tone="cream",
                 on_click=_toggle_all)
    if not shown:
        return
    notes = []
    if runs["A"]["mission"]["key"] != runs["B"]["mission"]["key"]:
        notes.append("These runs come from different missions, so their scores use different weights and "
                     "references; compare the physical values rather than the scores.")
    notes.append("The marked value is the better one where better has a single meaning: lower work per kg, "
                 "sag, swing, discharge temperature, fill time, starts, starved time, price and operating cost; "
                 "higher settled pressure, lowest tool pressure, effectiveness and stars, and the higher score "
                 "when both runs have one. Totals such as compressor work grow with the air moved and are not "
                 "marked. A run that missed an objective has no overall score.")
    st.html(_table(runs)
            + "".join(f'<p class="cp-note">{esc(n)}</p>' for n in notes))


# --------------------------------------------------------------------------- quick compare
def _short(slot: str, key: str) -> str:
    """Short option names for the build pickers, derived from the catalog."""
    o = catalog.option(slot, key)
    p = dict(o.params)
    if slot == "size":
        return f"{p['mdot_c'] * 1000:g} g/s"
    if slot == "grade":
        return f"η {p['eta_c']:.2f}"
    if slot in ("cooler", "wall"):
        return o.name.split(",")[0].split(" ")[0]
    return o.name


def _own_editor(mission_key: str) -> dict:
    """Build pickers for A and B (they start from the last preset chosen). Returns {side: (Build, (P_low, P_high))}."""
    mission = missions.MISSIONS[mission_key]
    seed = st.session_state["cp-seed"]
    pair = {}
    with st.container(key="cp-buildcols"):
        cols = st.columns(2)
    for side, col in zip(SIDES, cols):
        with col:
            st.html(f'<p class="cp-key"><span>{_chip(side)} Run {side}</span></p>')
            picks = {}
            for slot in catalog.SLOTS:
                k = f"cp-{side}-{slot}"
                options = [o.key for o in catalog.CATALOG[slot]]
                st.session_state.setdefault(k, getattr(seed[side][0], slot))
                picks[slot] = theme.choice(catalog.SLOT_NAMES[slot], options, key=k,
                                           format_func=lambda key, s=slot: _short(s, key)) \
                    or st.session_state.get(k) or options[0]
            st.session_state.setdefault(f"cp-{side}-band", tuple(int(x) for x in seed[side][1]))
            band = st.slider("Pressure switch: the compressor starts at the left handle and stops at the "
                             "right one (kPa)", min_value=int(game.P_LOW_MIN), max_value=int(game.P_HIGH_MAX),
                             step=10, key=f"cp-{side}-band")
            build = Build(**picks)
            spend = catalog.spend(build, mission.starting_build)
            over = mission.budget is not None and spend > mission.budget
            word = "Repair spend" if mission.starting_build else "Equipment"
            st.html(f'<p class="cp-sub" style="font-weight:700;{f"color:{DANGER}" if over else ""}">{word} '
                    f'{theme.fmt_money(spend)} of the {theme.fmt_money(mission.budget)} budget</p>')
            pair[side] = (build, (float(band[0]), float(band[1])))
    return pair


def _load_preset() -> None:
    """Remember the chosen preset as the starting point of "Your own builds" (on_change of the preset
    picker). The pickers' own keys are cleared so that they start from it the next time they are drawn."""
    ss = st.session_state
    p = PRESETS.get(ss.get("cp-preset"))
    if p is None:
        return
    ss["cp-seed"] = dict(mission=p["mission"], **{s: p[s] for s in SIDES})
    for k in [k for k in ss if str(k).startswith(("cp-A-", "cp-B-")) or k == "cp-mission"]:
        del ss[k]


def _keep(runs: dict, labels: dict, key) -> None:
    """Store both quick-compare runs in the saved-runs list (on_click)."""
    for side in SIDES:
        n = len(state.saved_runs()) + 1
        state.save_run(dict(runs[side]), f"Run {n}: {labels[side]}")
    st.session_state["cp-kept"] = key


def _quick() -> None:
    ss = st.session_state
    if "cp-preset" not in ss:
        ss["cp-preset"] = "wall"
        _load_preset()
    st.html('<p class="cp-sub">Each preset changes one design choice. Pick "Your own builds" to set both '
            'plants yourself. Both runs are simulated start to finish with the compressor on its pressure '
            'switch (auto) and the aftercooler on when one is fitted.</p>')
    names = dict({k: p["title"] for k, p in PRESETS.items()}, **{OWN: "Your own builds"})
    # theme.choice has no on_change, so the preset picker is the same restyled segmented control called
    # directly, to load the preset's builds into the pickers when it changes
    preset = st.segmented_control("Comparison", list(names), key="cp-preset", format_func=names.get,
                                  selection_mode="single", label_visibility="collapsed",
                                  on_change=_load_preset) or OWN
    if preset == OWN:
        titles = {k: missions.MISSIONS[k].title for k in QUICK_MISSIONS}
        ss.setdefault("cp-mission", ss["cp-seed"]["mission"])
        mission_key = theme.choice("Mission", QUICK_MISSIONS, key="cp-mission", format_func=titles.get) \
            or QUICK_MISSIONS[0]
        pair = _own_editor(mission_key)
        go_key = (mission_key, tuple(tuple(b.as_dict()[s] for s in catalog.SLOTS) for b, _ in pair.values()),
                  tuple(band for _, band in pair.values()))
        narrow = [s for s in SIDES if pair[s][1][1] - pair[s][1][0] < game.BAND_MIN]
        if narrow:
            st.html(f'<p class="cp-err">Run {" and ".join(narrow)}: the compressor must stop at least '
                    f'{game.BAND_MIN:.0f} kPa above where it starts. Pull the two handles apart.</p>')
            return
        if theme.button("Run both", key="cp-run", tone="ink"):
            ss["cp-own"] = go_key
        if ss.get("cp-own") != go_key:
            st.html('<p class="cp-sub">Press Run both to simulate the two plants on this mission.</p>')
            return
        lesson_key = None
    else:
        p = PRESETS[preset]
        mission_key, pair, lesson_key = p["mission"], {s: p[s] for s in SIDES}, preset
        go_key = preset

    runs, err = _run_pair(mission_key, pair)
    if err:
        st.html(f'<p class="cp-err">{esc(err)}</p>')
        return
    title = missions.MISSIONS[mission_key].title
    labels = {s: f"{title}: {_build_line(runs[s]['build'])}{_band(runs[s])}" for s in SIDES}
    _result(runs, labels, _lesson(lesson_key, runs) if lesson_key else "")
    kept = ss.get("cp-kept") == go_key
    theme.button("Kept in saved runs" if kept else "Keep both in saved runs", key="cp-keep", tone="cream",
                 on_click=_keep, args=(runs, labels, go_key), disabled=kept)


# --------------------------------------------------------------------------- saved runs
def _saved() -> None:
    runs = state.saved_runs()
    n = len(runs)
    if n < 2:
        listed = "".join(f"<li>{esc(r['label'])}</li>" for r in runs)
        more = ("Save one more from a scorecard or from Build results, or keep a quick compare, to compare two."
                if n == 1 else "Finish a run and press Save for comparison on its scorecard or "
                "its Build results, or keep a quick compare, to add one.")
        st.html(f'<p class="cp-sub"><b>{n} run{"" if n == 1 else "s"} saved.</b> {esc(more)}</p>'
                f'<ul class="cp-saved">{listed}</ul>')
        return
    by_id = {r["saved_id"]: r for r in runs}
    ids = list(by_id)
    ss = st.session_state
    if ss.get("cp-saved-A") not in by_id:
        ss["cp-saved-A"] = ids[-2]
    if ss.get("cp-saved-B") not in by_id:
        ss["cp-saved-B"] = ids[-1]
    st.html(f'<p class="cp-sub">{n} runs saved. Tap one run for A and another for B.</p>')
    for side in SIDES:
        st.html(f'<p class="cp-key"><span>{_chip(side)} Run {side}</span></p>')
        with st.container(key=f"cp-picks-{side}", horizontal=True):
            for rid in ids:
                _pick_tile(by_id[rid], side, ss[f"cp-saved-{side}"] == rid)
    if ss["cp-saved-A"] == ss["cp-saved-B"]:
        st.html('<p class="cp-err">Pick two different runs.</p>')
        return
    chosen = {s: by_id[ss[f"cp-saved-{s}"]] for s in SIDES}
    _result(chosen, {s: chosen[s]["label"] for s in SIDES})


def _set_saved(side: str, rid: int) -> None:
    st.session_state[f"cp-saved-{side}"] = rid


def _pick_tile(run: dict, side: str, on: bool) -> None:
    """One saved run as a flat block on the pipe: its number big, its score, the mission and the switch band
    it ended with (the full label is the block's tooltip). The tile chosen for a side wears that side's colour; tapping another chooses it."""
    card = run["scorecard"]
    fill, text = (FILL[side], ON_FILL[side]) if on else (SURFACE, TEXT)
    band = run.get("operator")
    facts = [run["mission"]["title"], f"{band['P_low']:.0f}–{band['P_high']:.0f} kPa" if band else ""]
    score = ("no score" if run["mission"]["key"] == "build" else "not ranked" if card["overall"] is None
             else f"{card['overall']:.0f}/100")
    with st.container(key=f"cp-pick-{side}-{run['saved_id']}"):
        st.html(f'<div class="cp-tile" style="background:{fill};color:{text}" '
                f'title="{esc(run["label"])}"><span class="k">{run["saved_id"]}</span>'
                f'<span class="sc">{score}</span>'
                + "".join(f"<p>{esc(f)}</p>" for f in facts if f) + "</div>")
        st.button(f"Use run {run['saved_id']} as {side}", key=f"cp-pickbtn-{side}-{run['saved_id']}",
                  on_click=_set_saved, args=(side, run["saved_id"]))


# --------------------------------------------------------------------------- screen
def render() -> None:
    """Draw the Compare screen."""
    st.html(_CSS)
    theme.back_to_menu("compare-back")
    theme.page_header("Compare runs", "Two plants, the same job: see what one design choice changes.")
    n = len(state.saved_runs())
    modes = dict(quick="Quick compare", saved=f"Saved runs ({n})")
    ss = st.session_state
    if ss.get("cp-mode") not in modes:
        ss["cp-mode"] = "saved" if n >= 1 else "quick"
    mode = theme.choice("Where the runs come from", list(modes), key="cp-mode", format_func=modes.get,
                        label_visibility="collapsed") or "quick"
    if mode == "quick":
        _quick()
    else:
        _saved()
    st.html('<div style="height:24px"></div>')
    theme.back_to_menu("compare-back-foot")           # the way back again at the foot of a long page
