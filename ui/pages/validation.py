"""Validation screen: the simulator against hand calculations and against itself (section 6 of the prompt).

The checks are airlab.validation's: each returns name, expected (the hand calculation), got (the simulator),
relative error, tolerance and pass. They run on demand (a few seconds) and the result is kept in
st.session_state for this browser session. They are airlab.validation.every_check(): the plant's own checks
(all_checks) first, then the checks of the parts Build mode adds (build_mode_checks), shown under their own
heading. They are run one validation function at a time, in that order, so the progress bar is real and each
function's checks form one group on the screen with one plain sentence on what it proves.

Three plots make the agreement visible. The two fill plots re-run the engine cases the checks use
(airlab.plant.run with airlab.validation.BASE and the same changes, read-only) and take every hand-calculated
end point from the checks' own "expected" values, so no formula is retyped here. The step-size plot runs
fixed-step Euler against a tight-tolerance RK45 over the first 300 s of the insulated fill, where no switch
event occurs. The screen also shows the mass and energy
residuals of the player's most recent run (from its scorecard).

Theory references are to Borgnakke & Sonntag, Fundamentals of Thermodynamics, 10th ed., checked against the
printed pages: Sec. 2.8 Eq. 2.9 (PV = mRT), Sec. 3.11 Eq. 3.44 (h2 - h1 = Cp0 (T2 - T1)), Sec. 4.3 Eqs. 4.12
and 4.13 (steady-state single flow), Sec. 4.6 Eqs. 4.20 and 4.21 (transient process), Sec. 6.6 Eqs. 6.23
and 6.24 (isentropic, constant specific heat), Sec. 7.5 Eq. 7.28 (compressor efficiency), and for the conservation
check Sec. 4.2 Eq. 4.7 (the energy equation as a rate, p. 116) integrated over the run. The tank's heat loss
to the room (a rate proportional to the temperature difference, with an assumed overall coefficient UA) is a
modelling assumption and is described as one, not as course theory.
"""
import math
import re
import time
from dataclasses import replace

import plotly.graph_objects as go
import streamlit as st

from airlab import plant, validation
from airlab.properties import pressure

from .. import state, theme
from ..theme import BG, COOL, DANGER, HOT, OK, RULE, SURFACE, TEXT, TEXT_DIM, esc

RESULT = "val_result"          # session_state: dict(groups=[(title, text, checks)], seconds=float)

# What the two numbers of a check are called on screen: a hand calculation from the course equations against
# the simulator, or (solver independence) the tight-tolerance reference run against the setting checked.
HAND = ("hand", "simulated")
REFERENCE = ("reference", "this run")
SETUP = ("the rule", "engine")      # a check that the engine is set up as stated: it holds by construction

# One group per validation function, in the order every_check() runs them (all_checks, then build_mode_checks),
# with what it proves and the names of its two columns.
GROUPS = (
    (validation.insulated_fill, "Insulated fill",
     "With no heat loss and air entering at one fixed temperature, the transient-process equations (Sec. 4.6, "
     "Eqs. 4.20 and 4.21) with the ideal-gas law (Sec. 2.8, Eq. 2.9) and constant specific heats (Sec. 3.11, "
     "Eq. 3.44) give the mass, temperature and time at cut-out by hand, and the pressure once the tank cools. "
     "The simulator's tank energy balance matches all four.", HAND),
    (validation.isothermal_fill, "Isothermal fill",
     "With the tank held at room temperature, the ideal-gas law (Eq. 2.9) makes the pressure rise in a straight "
     "line at mass flow × RT/V. The simulator reaches the cut-out at the same moment.", HAND),
    (validation.large_UA_limit, "Large heat loss",
     "The tank's heat loss is a modelling assumption: the tank loses heat to the room at a rate proportional "
     "to the temperature difference, with an assumed overall coefficient UA. With a very large UA the tank "
     "stays at room temperature, so the fill must approach the isothermal answer. It does, so the heat-loss "
     "term behaves correctly at its limit.", HAND),
    (validation.evacuated_tank, "Evacuated tank",
     "Filling an empty insulated tank from a line ends at k times the line temperature whatever the fill rate "
     "(Eqs. 4.20 and 4.21 with no starting mass and constant specific heats). The simulator ends there too.",
     HAND),
    (validation.midterm2_sample1, "Exam II sample problem 1",
     "The tank equations alone, with a heater instead of a compressor, against the hand answer with constant "
     "specific heats.", HAND),
    (validation.compressor_point, "Compressor at the cut-out",
     "The isentropic exit temperature (Sec. 6.6, Eq. 6.23), the compressor efficiency (Sec. 7.5, Eq. 7.28) and "
     "the steady-flow energy equation (Sec. 4.3, Eqs. 4.12 and 4.13) with constant specific heats give the "
     "discharge temperature and the shaft power by hand. The compressor model gives the same.", HAND),
    (validation.conservation, "Conservation",
     "Over 30 minutes with the tool cycling, the mass stored equals mass in minus mass out (Eq. 4.20), and the "
     "change in stored energy equals work and enthalpy in minus heat and enthalpy out: the energy equation as "
     "a rate (Sec. 4.2, Eq. 4.7) added up over the run. Eq. 4.21 does not apply here, because the states of the "
     "air entering and leaving change during the run (assumption 3, p. 132). The residual is what is left "
     "over, as a fraction of what moved. The limit of 10⁻³ is loose; the residuals reached are shown beside "
     "it.", HAND),
    (validation.solver_independence, "Solver independence",
     "A numerical check, not a hand calculation: the same 30-minute run with a much tighter solver tolerance "
     "and with fixed-step Euler integration gives the same final pressure and compressor work. The run is "
     "advanced in 2 s slices and the solver never steps past a slice end, so the tighter tolerance alone "
     "changes little; the Euler runs change the step itself.", REFERENCE),
)
TWO_RUNS = ("one tank", "two tanks")
# The parts Build mode adds, in the order build_mode_checks() runs them.
BUILD_GROUPS = (
    (validation.two_stage_point, "Two compression stages",
     "Each stage is the same adiabatic compressor: the isentropic relation (Sec. 6.6, Eq. 6.23) and the "
     "compressor efficiency (Sec. 7.5, Eq. 7.28) give its discharge temperature, and the steady-flow energy "
     "equation (Sec. 4.3, Eq. 4.13) its work. The pressure ratio is split equally between the stages, which is a "
     "design rule of this game, not book theory. The intercooler is the same heat exchanger as the aftercooler "
     "(Sec. 4.4). The hand values for both stages, the total work and the intercooler's heat match the engine.",
     HAND),
    (validation.two_stage_equal_work, "Intercooled to the intake temperature",
     "With equal pressure ratios and the air cooled back to the intake temperature between the stages, both "
     "stages start at the same temperature and pressure ratio, so by hand they do the same work. They do.",
     HAND),
    (validation.two_tanks, "Two tanks as one volume",
     "Two receivers joined by a short, wide pipe are modelled as one control volume with the summed volume and "
     "the summed wall UA (a modelling assumption). This compares two simulations, a 300 L tank with that UA and "
     "the 200 L + 100 L pair, so it checks that the plant is set up that way; it holds by construction and is "
     "not a hand calculation.", TWO_RUNS),
    (validation.regulator, "Regulator set-up",
     "The regulator is a throttle: a steady-flow pressure drop at constant enthalpy (Sec. 4.4, p. 123), so with "
     "h = cp T the air leaves at the tank's temperature. The tool sees the set pressure, or the tank's pressure "
     "when that is lower; below a tool's minimum pressure its flow follows the tool flow rule, a game rule. "
     "These five values restate the engine's own lines at one instant, so they hold by construction and are "
     "not hand calculations. The next group is the hand check.", SETUP),
    (validation.regulated_discharge, "Regulated discharge",
     "The insulated tank, compressor off, feeds a spray gun through the regulator for 60 s. The tank stays "
     "above the set pressure, so the gun draws its full demand. If the regulator passes the air on at the "
     "tank's enthalpy, the tank's energy equation (Sec. 4.2, Eq. 4.7) with constant specific heats makes the "
     "air left in the tank expand isentropically (Sec. 6.6, Eq. 6.24 with v = V/m): T2/T1 = (m2/m1)^(k−1). The simulated "
     "tank matches the hand values, so the regulator's exit stream carries the right energy.", HAND),
    (validation.build_conservation, "Conservation, Build-mode plant",
     "Thirty minutes of a two-stage plant with an intercooler, two tanks, a regulator and three tools opening "
     "on different periods: the mass and energy balances close, with the intercooler's heat counted among the "
     "heat that leaves. The limit here is 10⁻⁹. Fixed-step Euler with a 0.5 s step misses it by more than "
     "four orders of magnitude, so the check can tell a careless integrator from the one used.", HAND),
)

_CSS = """<style>
.va-head { display:flex; align-items:flex-end; gap:22px; margin:8px 0 6px; }
.va-head .n { font-weight:900; font-stretch:85%; font-size:clamp(110px,13vw,180px); line-height:.85; }
.va-head .w { font-weight:800; font-size:30px; line-height:1.1; margin-bottom:12px; }
.va-time { font-size:16px; font-weight:500; margin:6px 0 0; color:%(dim)s; }
.va-h { font-size:30px; font-weight:900; font-stretch:90%; margin:54px 0 10px; }
.va-g { margin:40px 0 0; }
.va-g h3 { font-size:24px !important; font-weight:900 !important; font-stretch:90%; margin:0 0 6px !important;
  padding:0 !important; }
.va-g > p { font-size:17px; font-weight:500; line-height:1.45; max-width:78ch; margin:0 0 14px; color:%(dim)s; }
.va-row { display:grid; grid-template-columns:30px minmax(240px,1.2fr) minmax(330px,max-content) minmax(240px,1fr);
  gap:8px 32px; align-items:center; padding:10px 0; }
.va-row .name { font-size:18px; font-weight:700; line-height:1.25; }
.va-row .vals { font-size:17px; font-weight:500; line-height:1.35; white-space:nowrap; color:%(dim)s; }
.va-row .vals b { color:%(text)s; }
.va-row .vals b { font-weight:800; font-size:20px; }
.va-row .err { font-size:16px; font-weight:600; line-height:1.3; color:%(dim)s; }
.va-row .err .gauge { display:block; margin-bottom:4px; }
.va-row.fail .name, .va-row.fail .err { color:%(danger)s; }
.va-cap { font-size:21px; font-weight:800; margin:24px 0 0; }
.va-cap + p { font-size:16px; font-weight:500; margin:2px 0 0; line-height:1.4; color:%(dim)s; }
.va-cols { display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:20px 64px; }
.va-note { font-size:15px; line-height:1.45; font-weight:500; max-width:78ch; margin:14px 0 0; color:%(dim)s; }
div[class*="st-key-va-progress"] [data-testid="stProgress"] p { font-weight:700; font-size:17px; }
</style>"""
for _name, _value in dict(text=TEXT, dim=TEXT_DIM, danger=DANGER).items():
    _CSS = _CSS.replace(f"%({_name})s", _value)


# --------------------------------------------------------------------------- running the checks
def _run_checks() -> None:
    """Run every validation function with a progress bar and store the grouped results."""
    groups, t0 = [], time.perf_counter()
    with st.container(key="va-progress"):
        slot = st.empty()
        bar = slot.progress(0.0, text="Starting")
        every = [(g, False) for g in GROUPS] + [(g, True) for g in BUILD_GROUPS]
        for i, ((fn, title, text, names), build_part) in enumerate(every):
            bar.progress(i / len(every), text=f"Running: {title}")
            groups.append((title, text, names, fn(), build_part))
        slot.empty()
    st.session_state[RESULT] = dict(groups=groups, seconds=time.perf_counter() - t0)


# --------------------------------------------------------------------------- one check as a row
def _icon(ok: bool) -> str:
    """A pass (OK disc with a tick) or a fail (DANGER disc with a cross), marks in BG for contrast."""
    fill = OK if ok else DANGER
    mark = (f'<path d="M5 9.5l3 3l5-6" fill="none" stroke="{BG}" stroke-width="2.4" stroke-linecap="round" '
            'stroke-linejoin="round"/>' if ok else
            f'<path d="M6 6l6 6M12 6l-6 6" stroke="{BG}" stroke-width="2.4" stroke-linecap="round"/>')
    return theme.svg_image(f'<svg viewBox="0 0 18 18"><circle cx="9" cy="9" r="9" fill="{fill}"/>{mark}</svg>',
                           26, 26, alt="pass" if ok else "fail")


def _gauge(err: float, tol: float) -> str:
    """One dot on a hairline log scale from 1e-15 to the tolerance (the tick at the right end): the dot sits
    where the error is. OK while the error is under the tolerance, DANGER once it reaches it."""
    lo = -15.0
    hi = math.log10(tol)
    x = 1.0 if err >= tol else (0.0 if err <= 10 ** lo else (math.log10(err) - lo) / (hi - lo))
    fill = OK if err < tol else DANGER
    svg = (f'<svg width="200" height="18" viewBox="0 0 200 18"><rect x="2" y="8.5" width="190" height="1" '
           f'fill="{RULE}"/><rect x="191" y="3" width="2" height="12" fill="{TEXT_DIM}"/>'
           f'<circle cx="{7 + 180 * x:.1f}" cy="9" r="5" fill="{fill}"/></svg>')
    return theme.svg_image(svg, 200, 18, alt="")


def _fmt(x: float) -> str:
    """Six significant figures, without exponent noise for ordinary magnitudes."""
    if x == 0:
        return "0"
    return f"{x:.6g}" if 1e-3 <= abs(x) < 1e7 else f"{x:.3e}"


def _check_name(name: str) -> str:
    """A check's name as HTML, with solver tolerances such as "rtol 1e-6" written as "tolerance 10^-6" and
    the inlet temperature T_in written with a subscript."""
    html = esc(name).replace("rtol ", "tolerance ").replace("T_in", "T<sub>in</sub>")
    return re.sub(r"\b1e-(\d+)\b", lambda m: f"10<sup>−{m.group(1)}</sup>", html)


def _row(c: dict, names) -> str:
    ok = c["ok"]
    tol = theme.fmt_sci(c["tol"], 0)
    if c["expected"] == 0:        # a residual: there is nothing to divide by, the residual itself is judged
        vals = f'residual <b>{theme.fmt_sci(c["got"])}</b>'
        err = f'{theme.fmt_sci(c["rel_err"])} against a limit of {tol}'
    else:
        vals = f'{names[0]} <b>{_fmt(c["expected"])}</b> &nbsp;·&nbsp; {names[1]} <b>{_fmt(c["got"])}</b>'
        err = f'error {theme.fmt_sci(c["rel_err"])} of a {tol} tolerance'
    return (f'<div class="va-row{"" if ok else " fail"}">{_icon(ok)}<span class="name">{_check_name(c["name"])}</span>'
            f'<span class="vals">{vals}</span><span class="err">'
            f'<span class="gauge">{_gauge(c["rel_err"], c["tol"])}</span>{err}</span></div>')


def _headline(result: dict) -> str:
    checks = [c for _, _, _, cs, _ in result["groups"] for c in cs]
    n_ok = sum(c["ok"] for c in checks)
    return (f'<div class="va-head"><span class="n">{n_ok} of {len(checks)}</span>'
            f'<span class="w">checks pass</span></div>'
            f'<p class="va-time">The checks took {result["seconds"]:.1f} s. Each dot marks the error on a log '
            f'scale from 10<sup>−15</sup> up to the check\'s tolerance, the tick at its right end.</p>')


# --------------------------------------------------------------------------- plots computed from the engine
def _fill_history(c):
    """A fill from room conditions to the first cut-out (as in the checks), trimmed at the cut-out time."""
    s, h = plant.run(c, 3600.0, dt=2.0, until=lambda s, q: s.starts >= 1 and not s.comp_on)
    t_cut = s.switch_log[-1][0]
    keep = [i for i, t in enumerate(h["t"]) if t <= t_cut]
    return t_cut, {k: [float(h[k][i]) for i in keep] for k in ("t", "P", "T")}


@st.cache_data(show_spinner=False)
def _fill_data() -> dict:
    """Simulated insulated and isothermal fills with the hand-calculated end points taken from the checks."""
    base = validation.BASE
    ins_checks = {c["name"]: c for c in validation.insulated_fill()}
    iso_check = validation.isothermal_fill()[0]
    t_ins, ins = _fill_history(replace(base, UA=0.0, T3_set=base.T_amb))
    t_iso, iso = _fill_history(replace(base, UA=math.inf))
    T_cut = next(c for name, c in ins_checks.items() if "temperature at cut-out" in name)["expected"]
    t_hand = next(c for name, c in ins_checks.items() if "time to cut-out" in name)["expected"]
    return dict(P_amb=base.P_amb, P_high=base.P_high, T_amb=base.T_amb, ins=ins, iso=iso,
                t_ins_hand=t_hand, T_ins_hand=T_cut, t_iso_hand=iso_check["expected"],
                t_ins=t_ins, t_iso=t_iso)


EULER_STEPS = (0.64, 0.32, 0.16, 0.08, 0.04, 0.02)      # s
EULER_SPAN = 300.0                                     # s of the insulated fill, before its cut-out


@st.cache_data(show_spinner=False)
def _euler_data() -> dict:
    """Pressure error of fixed-step Euler against a tight-tolerance RK45 run after the first EULER_SPAN s of
    the insulated fill (no switch event inside, so the error is a pure step-size effect), and the slope of
    log(error) against log(h) fitted by least squares."""
    base = validation.BASE
    c = replace(base, UA=0.0, T3_set=base.T_amb)
    ref, _ = plant.run(c, EULER_SPAN, dt=2.0, rtol=1e-10, atol=1e-12)
    P_ref = pressure(ref.m, ref.T, c.V)
    errs = []
    for h in EULER_STEPS:
        e, _ = plant.run(c, EULER_SPAN, dt=2.0, euler_h=h)
        errs.append(abs(pressure(e.m, e.T, c.V) - P_ref) / P_ref)
    x = [math.log(h) for h in EULER_STEPS]
    y = [math.log(err) for err in errs]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    slope = sum((a - mx) * (b - my) for a, b in zip(x, y)) / sum((a - mx) ** 2 for a in x)
    return dict(h=list(EULER_STEPS), err=errs, P_ref=P_ref, slope=slope, span=EULER_SPAN)


def _label(fig, x, y, text, fill=SURFACE, color=TEXT, xanchor="left", xshift=10, yshift=0):
    fig.add_annotation(x=x, y=y, text=f"<b>{esc(text)}</b>", showarrow=False, xanchor=xanchor, xshift=xshift,
                       yshift=yshift, font=dict(size=14, color=color), bgcolor=fill, borderpad=4)


def _pressure_fig(d: dict):
    fig = go.Figure()
    ins, iso = d["ins"], d["iso"]
    fig.add_trace(go.Scatter(x=iso["t"], y=iso["P"], mode="lines", line=dict(color=COOL, width=10),
                             hovertemplate="isothermal, simulated: %{y:.1f} kPa<extra></extra>"))
    fig.add_trace(go.Scatter(x=[0.0, d["t_iso_hand"]], y=[d["P_amb"], d["P_high"]], mode="lines",
                             line=dict(color=TEXT, width=3, dash="dash"),
                             hovertemplate="isothermal, hand line: %{y:.1f} kPa<extra></extra>"))
    fig.add_trace(go.Scatter(x=ins["t"], y=ins["P"], mode="lines", line=dict(color=HOT, width=5),
                             hovertemplate="insulated, simulated: %{y:.1f} kPa<extra></extra>"))
    fig.add_trace(go.Scatter(x=[d["t_ins_hand"]], y=[d["P_high"]], mode="markers",
                             marker=dict(size=18, color=BG, line=dict(color=TEXT, width=4)),
                             hovertemplate="insulated, hand: cut-out at %{x:.1f} s<extra></extra>"))
    theme.style_figure(fig, "time (s)", "tank pressure (kPa)", height=330, margin=dict(l=70, r=30, t=12, b=56))
    fig.data[1].line.update(width=3, dash="dash")
    fig.data[0].line.width = 10
    _label(fig, d["t_iso_hand"], d["P_high"], "isothermal", fill=COOL, color=BG, xanchor="right", xshift=-14,
           yshift=-26)
    _label(fig, d["t_ins_hand"], d["P_high"], "insulated", fill=HOT, color=BG, xanchor="right", xshift=-16)
    return fig


def _temperature_fig(d: dict):
    fig = go.Figure()
    ins = d["ins"]
    fig.add_trace(go.Scatter(x=ins["t"], y=[T - 273.15 for T in ins["T"]], mode="lines",
                             line=dict(color=HOT, width=5),
                             hovertemplate="simulated: %{y:.2f}°C<extra></extra>"))
    fig.add_trace(go.Scatter(x=[d["t_ins_hand"]], y=[d["T_ins_hand"] - 273.15], mode="markers",
                             marker=dict(size=18, color=BG, line=dict(color=TEXT, width=4)),
                             hovertemplate="hand: %{y:.2f}°C at %{x:.1f} s<extra></extra>"))
    theme.style_figure(fig, "time (s)", "tank temperature (°C)", height=330, margin=dict(l=70, r=30, t=12, b=56))
    # under the ring: the curve runs into the ring from the left, so a tag left of it would sit on the curve
    _label(fig, d["t_ins_hand"], d["T_ins_hand"] - 273.15, "hand calculation", xanchor="center", xshift=0,
           yshift=-32)
    return fig


def _euler_fig(d: dict):
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=d["h"], y=d["err"], mode="lines+markers", line=dict(color=TEXT, width=4),
                             marker=dict(size=14, color=TEXT),
                             hovertemplate="h = %{x} s: error %{y:.2e}<extra></extra>"))
    theme.style_figure(fig, "Euler step h (s)", "relative pressure error", height=330,
                       margin=dict(l=96, r=30, t=24, b=56))
    fig.update_xaxes(type="log", tickvals=d["h"], ticktext=[f"{h:g}" for h in d["h"]])
    fig.update_yaxes(type="log", exponentformat="power", dtick=1, minor=dict(showgrid=False, ticks=""))
    fig.data[0].mode = "lines+markers"
    return fig


def _plots() -> None:
    d = _fill_data()
    e = _euler_data()
    st.html('<h2 class="va-h">See the agreement</h2>')
    cols = st.columns(2, gap="large")
    with cols[0]:
        st.html('<p class="va-cap">Fill pressure against the hand answers</p>'
                f'<p>Thick blue: the simulated isothermal fill; dashed white: the hand straight line from '
                f'{d["P_amb"]:.3f} kPa to the {d["P_high"]:.0f} kPa cut-out at {d["t_iso_hand"]:.1f} s. Red: '
                f'the simulated insulated fill; the ring is the hand cut-out time, '
                f'{d["t_ins_hand"]:.1f} s.</p>')
        st.plotly_chart(_pressure_fig(d), config=theme.PLOTLY_CONFIG, key="va-p")
    with cols[1]:
        st.html('<p class="va-cap">Insulated fill: tank temperature</p>'
                f'<p>The simulated tank air heats as it fills; the ring is the hand temperature at cut-out, '
                f'{d["T_ins_hand"]:.2f} K ({d["T_ins_hand"] - 273.15:.2f}°C).</p>')
        st.plotly_chart(_temperature_fig(d), config=theme.PLOTLY_CONFIG, key="va-t")
    cols = st.columns(2, gap="large")
    with cols[0]:
        st.html('<p class="va-cap">Euler step size against RK45</p>'
                f'<p>Tank pressure after the first {e["span"]:.0f} s of the insulated fill, before any switching. '
                f'The fitted slope on these log axes is {e["slope"]:.2f}: halving the step multiplies the '
                f'error by {0.5 ** e["slope"]:.2f}. Across switch events (the cycling run of the check above) '
                f'the Euler error is less regular, so that check asks only that it stays within tolerance.</p>')
        st.plotly_chart(_euler_fig(e), config=theme.PLOTLY_CONFIG, key="va-e")
    with cols[1]:
        st.html('<h2 class="va-cap">Your last run</h2>' + _last_run())


def _last_run() -> str:
    """Mass and energy residuals of the most recent finished run, from its scorecard."""
    summary = st.session_state.get(state.SUMMARY)
    if summary is None:
        return ('<p>Play a mission, free play or a Build run to the end and its mass and energy residuals appear '
                'here, computed the same way as the conservation checks above.</p>')
    summary = summary.as_dict()
    b, title = summary["scorecard"]["balances"], summary["mission"]["title"]

    def line(rel):
        return "balances exactly" if rel == 0 else f"balances to {theme.fmt_sci(rel)} of what moved"
    return (f'<p>{esc(title)}: what is left over after the mass and energy balances of the whole run.</p>'
            '<div style="display:flex;gap:48px;flex-wrap:wrap;margin-top:18px"><div>'
            + theme.big_number("Mass", "", line(b["mass_rel"]), size=44, label_html=True)
            + f'<p class="va-note">Residual {theme.fmt_sci(b["mass_res"])} kg.</p></div><div>'
            + theme.big_number("Energy", "", line(b["energy_rel"]), size=44, label_html=True)
            + f'<p class="va-note">Residual {theme.fmt_sci(b["energy_res"])} kJ.</p></div></div>')


# --------------------------------------------------------------------------- screen
def render() -> None:
    """Draw the Validation screen."""
    st.html(_CSS)
    theme.back_to_menu("validation-back")
    theme.page_header("Validation", "The simulator checked against hand calculations from the course and "
                      "against itself.")
    result = st.session_state.get(RESULT)
    label = "Run the checks again" if result else "Run the checks"
    if theme.button(label, key="va-run", tone="ink"):
        _run_checks()
        st.rerun()                # so the button and everything below are drawn from the new result
    if not result:
        st.html('<p class="va-note">Every check runs the real engine; it takes a few seconds.</p>')
        st.html('<h2 class="va-h">Your last run</h2>' + _last_run())
        return
    st.html(_headline(result))
    shown_build_head = False
    for title, text, names, checks, build_part in result["groups"]:
        if build_part and not shown_build_head:
            shown_build_head = True
            st.html('<h2 class="va-h">The parts Build mode adds</h2><p class="va-note" style="margin-top:0">A second '
                    'compression stage with its intercooler, a second tank, a regulator and more tools: the same '
                    'kind of checks, on the new parts.</p>')
        st.html(f'<div class="va-g"><h3>{esc(title)}</h3><p>{esc(text)}</p>'
                + "".join(_row(c, names) for c in checks) + "</div>")
    _plots()
    st.html('<div style="height:24px"></div>')
    theme.back_to_menu("validation-back-foot")        # the way back again at the foot of a long page
