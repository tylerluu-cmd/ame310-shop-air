"""How it works: the plant model, its equations and assumptions, the solver, the score and the warnings.

This is section 4 of the project prompt (state the modelling assumptions) written for a classmate. Every
equation that is course theory carries its place in the course book, Borgnakke & Sonntag, Fundamentals of
Thermodynamics, 10th edition (2019): section, equation number and printed page, each checked against the
page itself. Things that are not course theory (the tank's heat loss to the room and its wall coefficients,
the tool's flow rule, the relief valve, prices, the score) are labelled as modelling assumptions or game rules.
The heat-loss rate keeps one pointer to the place the book prints its form (Sec. 3.6, Eq. 3.24, p. 76), as a
pointer only: the course did not teach it, and the page never calls it theory.

The physical values and limits on this screen (property values, settings, limits, weights, references and
the worked score examples) are read from airlab when the page is drawn, so they cannot disagree with the code.
A few display facts are written here by hand and must be kept in step with the code they describe: the
relief valve's 5 % opening range (airlab.plant.relief_flow) and the 25°C of Table A.5. The temperature colour
key is drawn from theme.TEMP_SCALE, the scale the instruments use.
"""
import inspect
import re
from pathlib import Path

import streamlit as st

from airlab import alarms, catalog, costs, game, missions, plant, scoring
from airlab.properties import CP, CV, K, P_ATM, R

from .. import play, theme
from ..theme import BG, BG_RAISED, DANGER, RULE, SURFACE, TEXT, TEXT_DIM, WARN, esc

BOOK = "Borgnakke & Sonntag, 10th ed."

# Where each piece of course theory is printed in the book: (section, what, printed page). Each entry was
# checked by rendering the page of the course PDF.
REF = dict(
    ideal_gas=("Sec. 2.8", "Eq. 2.9, PV = mRT", "p. 47"),
    table_a5=("Appendix A", "Table A.5, air", "p. A-9"),
    u_h=("Sec. 3.11", "Eqs. 3.35 and 3.37, internal energy and enthalpy of an ideal gas", "p. 91"),
    cp_cv=("Sec. 3.11", "Eqs. 3.42 and 3.44, the specific-heat relation and constant specific heat", "p. 93"),
    mass=("Sec. 4.1", "Eq. 4.1, continuity", "p. 111"),
    cm_rate=("Sec. 4.2", "Eq. 4.4, rate form for a control mass", "p. 114"),
    energy_cv=("Sec. 4.2", "Eq. 4.7, energy equation for a control volume", "p. 116"),
    steady=("Sec. 4.3", "Eqs. 4.9 to 4.13, steady-state process", "p. 117"),
    heat_exchanger=("Sec. 4.4", "Heat Exchanger: no work, pressure drop typically neglected", "pp. 118-119"),
    compressor=("Sec. 4.4", "Compressor and Pump: adiabatic, KE and PE neglected", "p. 124"),
    transient=("Sec. 4.6", "transient flow process, its assumptions and Eqs. 4.20, 4.21", "pp. 131-132"),
    isentropic=("Sec. 6.6", "Eqs. 6.22 and 6.23, isentropic ideal gas with constant specific heats", "p. 187"),
    efficiency=("Sec. 7.5", "Eq. 7.28, compressor efficiency", "p. 228"),
    example_air=("Sec. 4.1", "Example 4.1, air with R from Table A.5", "p. 113"),
    throttle=("Sec. 4.4", "Throttle: a steady-state throttling process is a pressure drop at constant enthalpy",
              "p. 123"),
)
# Places the book prints a form the model uses as an assumption, not as course theory: pointers only.
HEAT_LOSS_POINTER = "The textbook gives this form in Sec. 3.6 (Eq. 3.24, p. 76)."
DECAY_POINTER = ("The book works the same exponential decay for a mass lowered into a water bath in Sec. 3.13 "
                 "(Eqs. 3.51, 3.54 and 3.55, p. 99).")

CRITERION_NAME = dict(fill="fill time", energy="energy", stability="stability", cost="cost",
                      prediction="prediction")

_HERE = Path(__file__).resolve().parents[1]
_ROOM = plant.Controls()

def _diagram_html() -> str:
    """model_diagram.html with its placeholders filled: numbers from the engine, colours from ui/theme.py
    ({pal:name}, {metal:name}, and {temp:K} for the air at K on the temperature scale)."""
    colours = {"pal": theme.PALETTE, "metal": theme.METAL}
    html = re.sub(r"\{(pal|metal):(\w+)\}", lambda m: colours[m.group(1)][m.group(2)],
                  (_HERE / "model_diagram.html").read_text(encoding="utf-8"))
    html = re.sub(r"\{temp:([\d.]+)\}", lambda m: theme.temp_colour(float(m.group(1))), html)
    return (html.replace("{P_ATM}", f"{P_ATM:.1f}").replace("{T_ROOM_C}", f"{_ROOM.T_amb - 273.15:.0f}")
            .replace("{P_RELIEF}", f"{_ROOM.P_relief:.0f}"))

DIAGRAM = st.components.v2.component(
    "shop_air_model_diagram",
    html=_diagram_html(),
    css=":host{display:block} svg.dia{display:block;width:100%;height:auto;overflow:visible;"
        f"font-family:Archivo,'Arial Narrow',Arial,sans-serif;fill:{TEXT}}}",
    isolate_styles=True,
)

_CSS = """<style>
.mdl-h { font-weight:900; font-stretch:90%; font-size:44px; line-height:1; margin:48px 0 10px; }
.mdl-h.first { margin-top:0; }      /* straight under the page's own lead */
.mdl-lead { font-size:19px; font-weight:500; line-height:1.45; max-width:68ch; margin:0 0 22px; color:{TEXT_DIM}; }
.mdl-p { font-size:17px; font-weight:500; line-height:1.5; max-width:70ch; margin:0 0 10px; }
.mdl-p b { font-weight:800; }
.mdl-cite { font-size:15px; font-weight:700; line-height:1.45; margin:6px 0 0; max-width:70ch; color:{TEXT_DIM}; }
.mdl-cite span { font-weight:500; }
.mdl-dev { font-weight:900; font-stretch:90%; font-size:34px; line-height:1; display:block; }
.mdl-kind { font-weight:700; font-size:17px; display:block; margin-top:8px; color:{TEXT_DIM}; }
.mdl-list { list-style:none; padding:0; margin:0; max-width:78ch; }
.mdl-list li { font-size:17px; line-height:1.5; font-weight:500; margin:0 0 18px; }
.mdl-list li b { font-weight:800; }
.mdl-tag { display:inline-block; font-size:13px; font-weight:800; border-radius:999px; padding:2px 10px;
  margin-right:8px; vertical-align:2px; }
.tag-book { background:{TEXT}; color:{BG}; }
.tag-model { background:{TEXT_DIM}; color:{BG}; }
.tag-rule { background:{RULE}; color:{TEXT}; }
.mdl-mark { margin-right:10px; vertical-align:-5px; }
.mdl-p.mdl-colours { margin-top:22px; }
.mdl-key { display:flex; flex-wrap:wrap; gap:10px 26px; margin:4px 0 0; max-width:78ch; }
.mdl-chip { display:inline-flex; align-items:center; gap:10px; font-size:16px; font-weight:600; }
.mdl-chip i { width:26px; height:26px; border-radius:8px; display:inline-block; }
.mdl-chip { color:{TEXT_DIM}; }
.mdl-w { margin:0 0 22px; max-width:1100px; }
.mdl-w-name { font-size:18px; font-weight:800; margin:0 0 6px; }
.mdl-w-name span { font-weight:500; font-size:15px; margin-left:10px; color:{TEXT_DIM}; }
.mdl-bar { display:flex; gap:3px; height:40px; }
.mdl-bar div { border-radius:8px; display:flex; align-items:center; padding:0 12px; font-size:14px;
  font-weight:800; white-space:nowrap; overflow:hidden; background:{RULE}; color:{TEXT}; }
.mdl-crit { display:grid; grid-template-columns:minmax(220px,300px) 1fr; gap:6px 32px; max-width:1180px;
  margin:0 0 26px; align-items:baseline; }
.mdl-crit-name { font-size:21px; font-weight:850; }
.mdl-crit p { margin:0; font-size:17px; line-height:1.5; font-weight:500; color:{TEXT_DIM}; }
/* KaTeX display maths in the page's text colour and type family, a little larger than its default */
/* the right padding holds the last glyph's italic overhang, which KaTeX leaves a pixel or two outside its box */
[data-testid="stMarkdownContainer"] .katex-display { margin:.6em 0 .8em; padding-right:4px; }
.katex { font-size:1.32em !important; color:{TEXT}; }
.katex .mathnormal, .katex .mord, .katex .mrel, .katex .mbin, .katex .mpunct, .katex .mop, .katex .text {
  font-family:Archivo, KaTeX_Main, "Times New Roman", serif; font-weight:600; }
.mdl-crit code { font-family:inherit; font-weight:800; background:{SURFACE}; border-radius:8px; padding:1px 8px;
  color:{TEXT}; font-size:16px; }
.mdl-p.mdl-pointer { color:{TEXT_DIM}; font-size:15px; }
</style>"""
for _name, _value in dict(TEXT=TEXT, TEXT_DIM=TEXT_DIM, BG=BG, RULE=RULE, SURFACE=SURFACE).items():
    _CSS = _CSS.replace("{" + _name + "}", _value)


# --------------------------------------------------------------------------- small builders
def _cite(*keys) -> str:
    """'Borgnakke & Sonntag, 10th ed.: Sec. 4.3, Eqs. 4.9 to 4.13, p. 117; ...' for the REF entries named."""
    parts = "; ".join(f"{s}, {w}, {p}" for s, w, p in (REF[k] for k in keys))
    return f'<p class="mdl-cite">{esc(BOOK)} <span>{esc(parts)}</span></p>'


def _p(markup: str) -> str:
    return f'<p class="mdl-p">{markup}</p>'


def _heading(title: str, lead: str = None, first: bool = False) -> None:
    lead_html = f'<p class="mdl-lead">{esc(lead)}</p>' if lead else ""
    st.html(f'<h2 class="mdl-h{" first" if first else ""}">{esc(title)}</h2>{lead_html}')


def _device(name: str, kind: str, body) -> None:
    """One part of the plant: its name on a quiet block on the left, its explanation and equations on the
    right. `body` is a list of HTML strings and ("latex", source) pairs drawn in order."""
    left, right = st.columns([1, 2.6], gap="large")
    with left:
        st.html(theme.block(f'<span class="mdl-dev">{esc(name)}</span><span class="mdl-kind">{esc(kind)}</span>',
                            fill=BG_RAISED))
    with right:
        for item in body:
            if isinstance(item, tuple):
                st.latex(item[1])
            else:
                st.html(item)


def _list(items) -> str:
    """'a, b or c' from an iterable of strings."""
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1]


def _assumption(tag: str, title: str, text: str) -> str:
    """One list entry. tag: 'book' (course theory), 'model' (modelling assumption) or 'rule' (game rule)."""
    label = dict(book="Course theory", model="Modelling assumption", rule="Game rule")[tag]
    return f'<li><span class="mdl-tag tag-{tag}">{label}</span><b>{esc(title)}</b> {text}</li>'


@st.cache_data(show_spinner=False)
def _worked_examples() -> dict:
    """Scorecards of three missions' reference solutions (airlab.missions.REFERENCE_SOLUTIONS) run through
    game.simulate, so the score section shows the scoring code's own formulas and real numbers. Between them
    they use every criterion. About half a second, once per server."""
    out = {}
    for key in ("shop_ready", "keep_running", "predict_sag"):
        ref = missions.REFERENCE_SOLUTIONS[key]
        run = game.simulate(ref["build"], key, ref.get("operator"), prediction=ref.get("prediction"))
        out[key] = run.as_dict()
    return out


# --------------------------------------------------------------------------- sections
def _system() -> None:
    _heading("The system", "Room air (state 1) goes through the compressor (state 2) and the aftercooler "
             "(state 3) into the receiver tank (state 4), which feeds the tool. The compressor and the aftercooler "
             "are steady-flow control volumes; the tank is a transient control volume. The game screen numbers "
             "the states the same way, along the air's path, and a Build plant numbers its extra parts in "
             "order (below).", first=True)
    with st.container(key="mdl-diagram"):
        DIAGRAM(key="model-diagram")
    st.html(_p("<b>Steady flow</b> means nothing inside the device changes with time: the mass flow out equals the "
               "mass flow in and no energy piles up, so dm/dt = 0 and dE/dt = 0 for the device. The game "
               "re-solves both devices at every instant against the tank's current pressure. <b>Transient</b> "
               "means the tank's mass, temperature and pressure change as it fills, cools and supplies the tool; "
               "it is the only part of the plant that stores anything.")
            + _cite("steady", "transient") + _colour_key()
            + _p("<b>The moving machines are illustrations.</b> On the game screen the compressor's crank, the "
                 "tools and the air in the pipes move at a speed set by the mass flow through them (and the game "
                 "speed). The fans turn at a fixed rate: a high-performance cooler's fan while the compressor runs "
                 "with that cooler on, the finned tank's fan while the plant runs. The heat marks move faster "
                 "as the heat rate grows. The colours are the model's temperatures, and the "
                 "compressor's discharge valve opens at a point of the stroke set by the stage's pressure ratio. "
                 "The drawings show no quantity the model does not compute: no speed in rpm, bore, stroke, fan "
                 "speed or fin count.")
            + _p(f"<b>Pressures are absolute.</b> Every pressure in the game is an absolute pressure in kPa "
                 f"(kPa abs), as the ideal-gas law needs. An empty tank in the missions' room reads "
                 f"{game.DEFAULT_ROOM_P:.1f} kPa, not zero; a gauge on a real tank would read about "
                 f"{game.DEFAULT_ROOM_P:.0f} kPa less."))


def _colour_key() -> str:
    """The key to the air and tank colours (a display convention, not physics), drawn from theme.TEMP_SCALE."""
    (T_cool, _), (T_warm, _), (T_hot, _) = theme.TEMP_SCALE
    key_temps = (T_cool, (T_cool + T_warm) / 2, T_warm, (T_warm + T_hot) / 2, T_hot)   # anchors and midpoints
    words = {T_cool: f"{T_cool - 273.15:.0f}°C and below", T_hot: f"{T_hot - 273.15:.0f}°C and above"}
    chips = "".join(f'<span class="mdl-chip"><i style="background:{theme.temp_colour(T)}"></i>'
                    f'{esc(words.get(T, f"{T - 273.15:.0f}°C"))}</span>' for T in key_temps)
    return ('<p class="mdl-p mdl-colours"><b>Colours of the air.</b> On the game screen and the instruments the '
            f'air and the tank contents are coloured by temperature on one continuous scale, from blue at '
            f'{T_cool - 273.15:.0f}°C through amber at {T_warm - 273.15:.0f}°C to red at '
            f'{T_hot - 273.15:.0f}°C; the air dots move faster when more mass flows.</p>'
            f'<p class="mdl-key">{chips}</p>')


def _equations() -> None:
    _heading("The equations", "Each part of the plant, the equations the engine solves for it, and where they are "
             "in the book. Kinetic and potential energy are neglected everywhere.")
    P_tool = _ROOM.P_tool
    _device("Air", "the working fluid", [
        _p(f"Ideal gas with constant specific heats, all from Table A.5 at 25°C: R = {R:.3f} kJ/kg-K, "
           f"c<sub>p</sub> = {CP:.3f} kJ/kg-K, c<sub>v</sub> = c<sub>p</sub> − R = {CV:.3f} kJ/kg-K, "
           f"k = c<sub>p</sub>/c<sub>v</sub> = {K:.3f}."),
        ("latex", r"PV = mRT \qquad u = c_v T \qquad h = c_p T = u + RT"),
        _p("Energies are counted from u = 0 at 0 K, the same reference for every stream and for the tank. The "
           "size of a single term (the enthalpy of the air drawn in, or ΔU) depends on that choice, but the "
           "reference cancels out of the energy balance because the mass balance closes, so no result "
           "depends on it."),
        _cite("ideal_gas", "table_a5", "u_h", "cp_cv"),
    ])
    _device("Compressor", "steady flow, states 1 to 2", [
        _p("Adiabatic, with its exit at the tank's pressure. The isentropic exit temperature comes from the "
           "ideal-gas isentropic relation; the actual exit temperature from the isentropic efficiency of the "
           "chosen grade; the shaft power from the energy equation for one stream with no heat transfer."),
        ("latex", r"T_{2s} = T_1\left(\frac{P_2}{P_1}\right)^{(k-1)/k} \qquad "
                  r"\eta_c = \frac{h_{2s}-h_1}{h_2-h_1} \;\Rightarrow\; T_2 = T_1 + \frac{T_{2s}-T_1}{\eta_c}"),
        ("latex", r"\dot W_{in} = \dot m\,(h_2-h_1) = \dot m\,c_p\,(T_2-T_1) \qquad "
                  r"P_1 = P_{atm},\; T_1 = T_{room},\; P_2 = P_{tank}"),
        _cite("isentropic", "efficiency", "steady", "compressor", "cp_cv"),
    ])
    _device("Aftercooler", "steady flow, states 2 to 3", [
        _p("A heat exchanger with no work and no pressure drop. It cools the air to its set exit temperature "
           "(it can only cool, so a discharge already below the setting passes unchanged); bypassed or not "
           "fitted, state 3 is state 2."),
        ("latex", r"T_3 = \min(T_2,\, T_{set}) \qquad \dot Q_{ac} = \dot m\,(h_2-h_3) = \dot m\,c_p\,(T_2-T_3) "
                  r"\qquad P_3 = P_2"),
        _cite("heat_exchanger", "steady", "cp_cv"),
    ])
    _device("Receiver tank", "transient control volume", [
        _p("Rigid, with one uniform pressure and temperature inside, so the air leaving for the tool and the "
           "relief valve leaves at the tank's state. Continuity and the energy equation in rate form, with no "
           "work and the heat lost through the wall:"),
        ("latex", r"\frac{dm}{dt} = \dot m_3 - \dot m_{tool} - \dot m_{relief} \qquad "
                  r"\frac{d(mu)}{dt} = \dot m_3 h_3 - (\dot m_{tool}+\dot m_{relief})\,h - \dot Q_{loss}"),
        _p("With u = c<sub>v</sub>T and h = c<sub>p</sub>T the energy equation gives the temperature rate the "
           "engine integrates, and the ideal-gas law gives the pressure:"),
        ("latex", r"\frac{dT}{dt} = \frac{\dot m_3 c_p T_3 - (\dot m_{tool}+\dot m_{relief})\,c_p T - "
                  r"\dot Q_{loss} - c_v T\,\dfrac{dm}{dt}}{m\,c_v} \qquad P = \frac{mRT}{V}"),
        _p("<b>Heat loss: a modelling assumption, not course theory.</b> The tank loses heat to the room at a "
           "rate proportional to the temperature difference, with an assumed overall coefficient U for the whole "
           "wall (values under Assumptions) and A the outside area of the tank:"),
        ("latex", r"\dot Q_{loss} = UA\,(T - T_{room})"),
        f'<p class="mdl-p mdl-pointer">{esc(HEAT_LOSS_POINTER)}</p>',
        _p("The book's integrated energy equation for the transient process (Eq. 4.21) assumes the states "
           "crossing the boundary stay constant in time (assumption 3, p. 132), which is not true here (the "
           "discharge changes temperature as the tank fills), so the engine integrates the two equations above "
           "in time instead. The integrated continuity equation (Eq. 4.20) needs no such assumption and holds "
           "over any run."),
        _cite("mass", "energy_cv", "transient", "ideal_gas"),
    ])
    _device("The whole plant", "the balance the instruments check", [
        _p("Integrating the three parts over the run, with the plant from the compressor inlet to the tank as "
           "the control volume, every kilojoule is accounted for:"),
        ("latex", r"W_c + m_{in}h_1 = \Delta U + Q_{ac} + Q_{ic} + Q_{loss} + E_{out} \qquad "
                  r"m_{in} = \Delta m + m_{tool} + m_{relief}"),
        _p("W<sub>c</sub>, Q<sub>ac</sub>, Q<sub>ic</sub> (the intercooler of a two-stage Build plant; zero "
           "otherwise), Q<sub>loss</sub>, the masses and E<sub>out</sub> (the enthalpy "
           "carried out with the tool and relief air) are integrated alongside the tank's state, and "
           "ΔU = m c<sub>v</sub> T − m<sub>0</sub> c<sub>v</sub> T<sub>0</sub>. The instruments under the game "
           "show both balances live; their residuals are round-off."),
        _cite("energy_cv", "mass"),
    ])
    _device("Cooling after a fill", "Predict the Sag", [
        _p("With the compressor off and the tool closed, the tank is a closed, rigid mass of air. With the "
           "assumed heat-loss rate above, its energy equation (no work) makes the temperature difference to the "
           "room decay exponentially, and since m and V are fixed, P/T stays constant:"),
        ("latex", r"m c_v \frac{dT}{dt} = -UA\,(T - T_{room}) \qquad \tau = \frac{m c_v}{UA} \qquad "
                  r"T - T_{room} = (T_0 - T_{room})\,e^{-t/\tau}"),
        ("latex", r"P_{settled} = P_{cut}\,\frac{T_{room}}{T_{cut}}"),
        _p(f"The game fast-forwards the cooling by integrating the same plant equations for "
           f"{game.COOLING_TIME_CONSTANTS:g} time constants (e<sup>−{game.COOLING_TIME_CONSTANTS:g}</sup> of the "
           f"temperature difference is left)."),
        f'<p class="mdl-p mdl-pointer">{esc(DECAY_POINTER)} Here the decay rests on the assumed heat-loss '
        'rate.</p>',
        _cite("cm_rate", "ideal_gas"),
    ])
    _device("Tool and relief valve", "game rules", [
        _p(f"Not thermodynamic theory: simple rules for how much air leaves the tank. The tool takes its full "
           f"demand at or above the pressure it needs (normally {P_tool:.0f} kPa) and less in proportion below "
           f"it, down to zero at atmospheric pressure. The relief valve stays shut below its setting "
           f"({_ROOM.P_relief:.0f} kPa) and opens linearly to its full capacity "
           f"({_ROOM.relief_capacity * 1000:.0f} g/s) at 5 % above it."),
        ("latex", r"\dot m_{tool} = \dot m_{demand}\cdot\mathrm{clamp}\!\left(\frac{P - P_{atm}}{P_{tool} - P_{atm}},\,0,\,1\right)"),
        ("latex", r"\dot m_{relief} = \dot m_{cap}\cdot\mathrm{clamp}\!\left(\frac{P - P_{set}}{0.05\,P_{set}},\,0,\,1\right)"),
    ])


def _build_parts() -> None:
    """The parts Build mode adds, each with its physics (course theory, cited) and its design or game rules."""
    _heading("The parts Build mode adds", "In Build mode the player assembles a plant from a fixed set of parts "
             "along one air path: the compressor, an optional second stage with an intercooler, an aftercooler, one "
             "or two tanks, an optional pressure regulator and one to three tools. The parts keep that order; they "
             "cannot be moved or set in parallel. Each new part is a device from the same chapters; what is a design "
             "choice rather than theory is labelled as such.")
    ic = ", ".join(f"{o.name.split(',')[0].lower()} {dict(o.params)['T_ic_set'] - 273.15:.0f}°C"
                   for o in catalog.INTERCOOLER_OPTIONS if dict(o.params).get("intercooler_on"))
    _device("Two-stage compression", "steady flow, two stages and an intercooler", [
        _p("Each stage is the same adiabatic compressor as above, with the grade's isentropic efficiency, and both "
           "carry the same mass flow. The first stage compresses room air to an intermediate pressure; the "
           "intercooler, a heat exchanger like the aftercooler, cools it at that pressure; the second stage "
           "compresses it to the tank's pressure. The shaft power is the sum of the two stages."),
        ("latex", r"P_i = \sqrt{P_1\,P_{tank}} \qquad \frac{P_i}{P_1} = \frac{P_{tank}}{P_i}"),
        _p("<b>Design rule, not theory:</b> the game splits the pressure ratio equally between the stages, as "
           "above. The two stages and the intercooler are then solved with the equations already given:"),
        ("latex", r"T_{s,j} = T_{in,j}\left(\frac{P_{out,j}}{P_{in,j}}\right)^{(k-1)/k} \qquad "
                  r"T_{out,j} = T_{in,j} + \frac{T_{s,j} - T_{in,j}}{\eta_c}"),
        ("latex", r"\dot W = \sum_j \dot m\,c_p\,(T_{out,j} - T_{in,j}) \qquad T_{in,2} = \min(T_{out,1},\,T_{ic})"),
        ("latex", r"\dot Q_{ic} = \dot m\,c_p\,(T_{out,1} - T_{in,2})"),
        _p(f"The intercoolers on sale hold the air at {ic}; with none fitted, or bypassed, the second stage takes "
           "the first stage's discharge unchanged. On the game screen, with an intercooler fitted, the points run "
           "1 (room air), 2 (first stage out), 3 (intercooler out), 4 (second stage out), then the aftercooler's "
           "exit and the tank; with none, the second stage's outlet is 3."),
        _cite("isentropic", "efficiency", "steady", "compressor", "heat_exchanger", "cp_cv"),
    ])
    _device("Two tanks", "one transient control volume", [
        _p("A second receiver is joined to the first by a short, large pipe, so the game treats the two as one "
           "control volume with one uniform pressure and temperature: the volumes add, and so do the walls' "
           "heat-loss coefficients. That the two tanks share one state is a <b>modelling assumption</b>; the "
           "heat-loss term is the modelling assumption stated above."),
        ("latex", r"V = V_a + V_b \qquad UA = U_a A_a + U_b A_b"),
        _cite("transient", "mass", "energy_cv", "ideal_gas"),
    ])
    lo, hi = game.REGULATOR_P_RANGE
    _device("Pressure regulator", "steady flow, a throttle", [
        _p("Ahead of the tools, the regulator holds the supply at its set pressure (adjustable from "
           f"{lo:.0f} to {hi:.0f} kPa) whenever the tank is above it, and passes the tank's pressure when the tank "
           "is below it. It is a throttling process: no work, no heat transfer and negligible kinetic and "
           "potential energy, so the enthalpy does not change; with h = c<sub>p</sub>T the air leaves at the "
           "tank's temperature."),
        ("latex", r"P_{supply} = \min(P_{tank},\,P_{set}) \qquad h_{out} = h_{in} \;\Rightarrow\; T_{out} = T_{tank}"),
        _p("That the outlet holds exactly its set pressure, with no droop, is a <b>modelling assumption</b>."),
        _cite("throttle", "cp_cv"),
    ])
    rows = "".join(f"<li><b>{esc(t.name)}</b> {t.demand * 1000:.1f} g/s at {t.P_min:.0f} kPa or more, "
                   f"{theme.fmt_money(t.price)}</li>" for t in catalog.TOOLS)
    _device("Several tools", "game rules", [
        _p(f"Up to {catalog.MAX_TOOLS} tools, each with its own trigger, its own demand and its own minimum "
           "pressure, all fed from the tank (through the regulator when one is fitted). Each takes air by the "
           "tool rule above, judged on the pressure it is supplied with; the tank's outflow is the sum. The "
           "tools' demands, pressures and prices are <b>game rules</b>, not data for real tools:"),
        f'<ul class="mdl-list">{rows}</ul>',
    ])
    st.html(_p("<b>Prices.</b> Every part's price, the budgets and the yearly cost are game rules, not market "
               "data."))


def _assumptions() -> None:
    _heading("Assumptions", "What the model takes as given, and why. Each one is either theory from the course, a "
             "modelling choice, or a rule of the game.")
    etas = ", ".join(f"{dict(o.params)['eta_c']:.2f}" for o in catalog.CATALOG["grade"])
    fitted = [(o.name.split(",")[0].lower(), dict(o.params)["T3_set"] - 273.15) for o in catalog.CATALOG["cooler"]
              if dict(o.params)["cooler_on"]]
    coolers = f"The {fitted[0][0]} cooler holds the air at {fitted[0][1]:.0f}°C" + "".join(
        f" and the {name} one at {T:.0f}°C" for name, T in fitted[1:])
    walls = ", ".join(f"{name} {catalog.U_WALL[key] * 1000:.2f} W/m²-K" for key, name in
                      (("bare", "bare"), ("insulated", "insulated"), ("finned", "finned")))
    items = [
        _assumption("book", "Air is an ideal gas.",
                    "At the pressures here (up to about the relief setting, "
                    f"{_ROOM.P_relief:.0f} kPa) and at room temperature or above, Pv = RT describes air well; "
                    f"the book treats air the same way in its worked examples ({REF['example_air'][1]}, "
                    f"{REF['example_air'][2]})."),
        _assumption("book", "Constant specific heats from Table A.5.",
                    "The book calls a constant specific heat a reasonable approximation that is less accurate "
                    "than the ideal-gas tables, except for monatomic gases and gases below room temperature "
                    "(Sec. 3.11, p. 93). The error grows the further the air is from 25°C, so the hot "
                    "compressor discharge carries the largest error."),
        _assumption("model", "Kinetic and potential energy are neglected.",
                    "The game tracks no velocities or heights. The book makes the same simplification for "
                    "compressors: changes in potential energy are usually negligible, as is the inlet kinetic "
                    "energy, and the exit kinetic energy is often neglected (Sec. 4.4, p. 124)."),
        _assumption("model", "The compressor is adiabatic.",
                    "The book assumes compressors are adiabatic unless otherwise noted, but also says that in a "
                    "piston/cylinder compressor with fins or a water jacket the heat transfer is significant "
                    "and is not neglected (Sec. 4.4, p. 124). The game's compressor is a piston machine treated "
                    "as adiabatic anyway, so its discharge temperature is an estimate on the high side, and the "
                    "discharge limit is a limit on this model's prediction."),
        _assumption("model", "The compressor is quasi-steady.",
                    "At each instant the compressor is treated as a steady-flow device discharging at the "
                    "tank's current pressure, which changes slowly compared with one pass of air through the "
                    "machine. A reciprocating compressor pulses, and the book treats such machines as steady "
                    "flow averaged over whole cycles (Sec. 4.3, p. 118)."),
        _assumption("book", "Isentropic efficiency sets the real discharge.",
                    f"The grades on sale have η = {etas}. The book quotes typical compressor efficiencies of "
                    "0.70 to 0.88 (Sec. 7.5, p. 228); the cheapest grade is a deliberately poor machine below "
                    "that range."),
        _assumption("model", "Positive displacement: constant mass flow.",
                    "While it runs, the compressor delivers its rated mass flow whatever the tank pressure. The "
                    "model has no relation between flow and pressure ratio; this is a simplification."),
        _assumption("model", "Aftercooler: fixed exit temperature, no pressure drop.",
                    f"{coolers} (never below the room). No pressure drop "
                    "follows the book's treatment of heat exchangers (Sec. 4.4, pp. 118-119); a fixed exit "
                    "temperature is a simplification: a real cooler's exit depends on the flow through it."),
        _assumption("book", "The tank is rigid with one uniform state inside.",
                    "The uniform-state assumption of the book's transient flow process (Sec. 4.6, p. 131). The "
                    "air leaving for the tool leaves at the tank's pressure and temperature."),
        _assumption("model", "The tank loses heat to the room at a rate proportional to the temperature "
                    "difference, with an assumed overall coefficient.",
                    f"Q<sub>loss</sub> = UA (T − T<sub>room</sub>). U is chosen per wall, not derived: {walls}; A is "
                    f"the outside area of a closed cylinder {catalog.TANK_ASPECT:g} times as long as it is wide. "
                    f"{esc(HEAT_LOSS_POINTER)}"),
        _assumption("model", "The tank wall stores no heat.",
                    "The gas loses heat straight to the room; the wall itself is not heated. The insulated tank is "
                    "the result most exposed to this simplification, because its air is the hottest; the model "
                    "cannot say by how much."),
        _assumption("model", f"Room air at {P_ATM:.3f} kPa and {_ROOM.T_amb - 273.15:.0f}°C, dry.",
                    "Every mission uses this room. Free play and Build mode also offer a room at "
                    f"{_list(f'{T - 273.15:.0f}°C' for T in play.ROOM_TEMPS)} and "
                    f"{_list(f'{P:g} kPa' for P in play.ROOM_PRESSURES)} (Part F's inlet conditions). The intake "
                    "and the room are the same air, so an air-cooled aftercooler cannot cool the air below it: "
                    "in a room warmer than a cooler's setting, the air leaves the cooler at room temperature. "
                    "Moisture is ignored: a real aftercooler also condenses water out of the air."),
        _assumption("rule", "Pressure switch.",
                    "In auto mode the compressor starts when the tank falls to the cut-in pressure and stops "
                    "when it reaches the cut-out pressure, instantly."),
        _assumption("rule", "Tool and relief valve flow rules.",
                    "As stated with the equations above."),
        _assumption("rule", "Equal pressure ratios in a two-stage compressor.",
                    "A Build plant with two stages splits the pressure ratio equally between them (above). It is "
                    "a choice of the game, not a result from the course."),
        _assumption("model", "Two tanks share one state; the regulator holds its setting exactly.",
                    "As stated with the Build parts above."),
    ]
    st.html(f'<ul class="mdl-list">{"".join(items)}</ul>')


def _solver() -> None:
    _heading("How the computer solves it")
    defaults = inspect.signature(plant.advance).parameters
    rtol, atol = defaults["rtol"].default, defaults["atol"].default
    st.html(_p(
        "The unknowns are the tank's mass m and temperature T, integrated together with the running totals "
        "(work, heats, masses, enthalpy out) so that the balances are exact to the solver's accuracy. The "
        f"integrator is SciPy's RK45 solver (an explicit Runge-Kutta method of order 5(4) with adaptive steps; rtol "
        f"{rtol:g}, atol {atol:g}), stepped by the engine itself. When the tank pressure crosses the cut-out (or "
        "the cut-in, when the compressor is off) within a step, the crossing time is found by Brent's method on "
        "the step's interpolant; the compressor is switched there and the integration restarts, so a switch "
        "never waits for the next time step.")
        + _p("The game moves the plant forward in slices: the wall-clock time since the last screen update times "
             "the speed setting. The controls are held fixed within a slice, and a slice is also cut at every "
             "change of the tool schedule. The same engine runs headless for the scoring checks.")
        + _p("As an independent check the engine can also step with fixed-step explicit Euler; its answer "
             "approaches the RK45 answer as the step shrinks. The Validation screen shows the first-order trend "
             "on a fill with no switch event, and the closed-form checks."))


@st.cache_data(show_spinner=False)
def _two_stage_example() -> str:
    """A measured case where the energy ratio exceeds the grade's η: the premium grade with two stages and the
    high-performance intercooler, run in Build mode for 30 minutes on its pressure switch (game.simulate_build,
    about a third of a second, once per server)."""
    plan = catalog.Plan(grade="g88", stages=2, intercooler="hp")
    m = game.simulate_build(plan, time_limit=1800.0).measures
    eta = dict(catalog.option("grade", plan.grade).params)["eta_c"]
    return (f"For example, the premium grade (η {eta:.2f}) with two stages and the high-performance intercooler "
            f"measures {m['effectiveness']:.3f} over a 30-minute Build run")


def _score() -> None:
    _heading("How the score works", "Game rules, not thermodynamics: each criterion turns one physical result of "
             "the run into a sub-score from 0 to 100, and their weighted mean is the overall score. Only a run that "
             "passes every objective gets an overall score: a run that misses one, or is abandoned, gets none "
             "and no stars, so a plant that breaks the mission's limits never ranks above one that meets them. "
             "The formulas below are the scoring code's own, with numbers from the reference solutions.")
    runs = _worked_examples()
    crit = {}
    for key, run in runs.items():
        for c in run["scorecard"]["criteria"]:
            if c["score"] is not None and c["key"] not in crit:
                crit[c["key"]] = (c, run["mission"]["title"])
    explain = dict(
        fill="the time to reach the mission's end point (free play: to "
             f"{costs.SERVICE_PRESSURE:.0f} kPa), against the mission's target time.",
        energy="shaft work per kg delivered, against an isentropic compressor with perfect aftercooling "
               "delivering the same air to the pressure it is stored at. This ratio is a game rule, analogous "
               "to the compressor efficiency of Eq. 7.28 over the whole run. With one stage it cannot exceed "
               "the grade's η, because the benchmark pressure is never above the tank pressure the compressor "
               "works against, and a hot tank lowers it. With two stages and an intercooler it can: the "
               "benchmark is one adiabatic stage, and cooling the air between the stages lowers the work. "
               + _two_stage_example() + ".",
        stability="the tool's supply: the fraction of tool-open time at or above its pressure, and the swing of "
                  "the tank pressure while the tool is open, against the window between the tool's pressure and "
                  f"the highest cut-out ({missions.P_HIGH_MAX:.0f} kPa).",
        cost="the yearly operating cost (below), against the mission's reference cost.",
        prediction="Predict the Sag only: the error of the predicted settled pressure, against the sag itself.",
    )
    rows = []
    for key in ("fill", "energy", "stability", "cost", "prediction"):
        c, title = crit[key]
        example = (f"{title} reference run: {theme.fmt_quantity(c['value'], c['unit'])} against "
                   f"{theme.fmt_quantity(c['reference'], c['unit'].replace(' swing', ''))}, sub-score "
                   f"{c['score']:.1f}.")
        rows.append(f'<div class="mdl-crit-name">{esc(c["label"])}</div>'
                    f'<div><p>{esc(explain[key])}</p><p><code>{esc(c["formula"])}</code> '
                    f'{esc(example)}</p></div>')
    st.html(f'<div class="mdl-crit">{"".join(rows)}</div>')

    t1, t2 = scoring.STAR_THRESHOLDS
    st.html(_p(f"<b>Stars.</b> None if any objective failed or the run was abandoned. Otherwise one star, a "
               f"second at an overall score of {t1:g} and a third at {t2:g}.")
            + _p("<b>Weights per mission.</b> Criteria that do not apply to a run (no tool use, no fill target) "
                 "drop out, and the remaining weights are scaled to add up to one."))
    bars = []
    for m in list(missions.MISSIONS.values()) + [missions.free_play()]:
        refs = []
        if m.fill_target is not None:
            refs.append(f"target time {m.fill_target:.0f} s")
        refs.append(f"reference cost ${m.cost_reference:,.0f}/yr")
        total = sum(m.weights.values())
        segs = "".join(f'<div style="flex:{w}">{esc(CRITERION_NAME[k])} {w / total * 100:.0f} %</div>'
                       for k, w in m.weights.items() if w > 0)
        bars.append(f'<div class="mdl-w"><p class="mdl-w-name">{esc(m.title)}<span>{esc(", ".join(refs))}</span>'
                    f'</p><div class="mdl-bar">{segs}</div></div>')
    st.html("".join(bars))

    a = costs.ASSUMPTIONS
    st.html(_p(
        f"<b>Yearly operating cost.</b> A run uses only cents of electricity, so the game scales the run's "
        f"measured compression performance up to an assumed year: the plant supplies "
        f"{a['shop_air_demand'] * 1000:.1f} g/s of air at {a['service_pressure']:.0f} kPa for "
        f"{a['annual_hours']:,.0f} hours, through a motor of efficiency {a['motor_efficiency']:.2f}, with "
        f"electricity at ${a['electricity_price']:.2f}/kWh, and the equipment price is spread evenly over "
        f"{a['service_life']:g} years. All of these are assumed numbers."))
    st.latex(r"C = \frac{M_{year}\, w_s(P_{service})}{\varepsilon\; 3600\; \eta_{motor}}\, p_{kWh} + "
             r"\frac{\mathrm{price}}{\mathrm{life}} \qquad w_s(P) = c_p T_1\left[\left(\frac{P}{P_1}\right)^{(k-1)/k} - 1\right]")
    st.html(_p("Here ε is the run's measured effectiveness (the energy criterion's ratio) and w<sub>s</sub> is the "
               "isentropic work per kg from the same compressor equations as above.")
            + _cite("isentropic", "steady", "cp_cv"))


# The two warning marks: a DANGER "!" for a limit broken now, a WARN clock for a forecast.
_LIMIT_MARK = theme.svg_image(
    f'<svg width="24" height="24" viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" fill="{DANGER}"/>'
    f'<rect x="10.4" y="5" width="3.2" height="9" rx="1.6" fill="{BG}"/>'
    f'<circle cx="12" cy="18" r="1.9" fill="{BG}"/></svg>', 24, 24, cls="mdl-mark")
_FORECAST_MARK = theme.svg_image(
    f'<svg width="24" height="24" viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" fill="{WARN}"/>'
    f'<path d="M12 6v6.5l4 2.5" fill="none" stroke="{BG}" stroke-width="2.6" stroke-linecap="round" '
    f'stroke-linejoin="round"/></svg>', 24, 24, cls="mdl-mark")


def _warnings() -> None:
    _heading("Warnings", "Pinned on the part in trouble the moment they happen. The limits are game rules. "
             "“Forecast” warnings predict a shortfall from the present trend; the others mean a limit is "
             "being broken now.")
    T_lim = alarms.DISCHARGE_T_LIMIT
    rows = [
        ("short_cycle", "Short-cycling.",
         f"The compressor restarts less than {alarms.SHORT_CYCLE_MIN_INTERVAL:.0f} s after its previous start, more "
         f"than {alarms.SHORT_CYCLE_MAX_RATE:.0f} starts per hour."),
        ("hot_discharge", "Discharge too hot.",
         f"The compressor discharge T<sub>2</sub> goes above {T_lim:.2f} K ({T_lim - 273.15:.0f}°C). This is the "
         "adiabatic model's T<sub>2</sub>, so the limit is on the model's prediction. With two stages, this is "
         "the first stage's discharge."),
        ("hot_discharge_2", "Second stage too hot.",
         f"With two stages, the second stage's discharge goes above the same {T_lim - 273.15:.0f}°C."),
        ("tool_starved", "Tool starved.", "The tool (in Build mode, tool 1) is open and the pressure it is "
         "supplied with (the tank's, or the regulator's outlet when one is fitted) is below the pressure it "
         "needs."),
        ("tool_starved_2", "Tool 2 starved.", "The same for the second tool of a Build plant, against its own "
         "minimum pressure."),
        ("tool_starved_3", "Tool 3 starved.", "The same for the third tool."),
        ("relief_open", "Relief valve open.", f"The tank vents through the relief valve at {_ROOM.P_relief:.0f} kPa."),
        ("over_budget", "Over budget.", "The equipment chosen costs more than the mission's budget, or than the "
         "budget chosen in Build mode."),
        ("cannot_keep_up", "Compressor cannot keep up.",
         "The open tools draw more on average than the compressor delivers; the warning gives how long the "
         "air stored above the tools' highest minimum pressure lasts at that deficit. With a regulator the tools "
         "draw what the tool rule gives at its set pressure, and the reserve is counted above the set pressure "
         "when that is lower."),
        ("reserve_low", "Air reserve running low.",
         f"The compressor runs flat out and the tank still falls fast enough to reach the tool's pressure within "
         f"{alarms.RESERVE_HORIZON:.0f} s, before the current burst of tool use ends."),
    ]
    items = []
    assert {r[0] for r in rows} == set(alarms.ALARM_IDS), "every alarm id is described once"
    for alarm_id, title, text in rows:
        forecast = alarm_id in alarms.FORECASTS
        mark = _FORECAST_MARK if forecast else _LIMIT_MARK
        kind = " A forecast." if forecast else ""
        items.append(f"<li>{mark}<b>{esc(title)}</b> {text}{kind}</li>")
    st.html(f'<ul class="mdl-list">{"".join(items)}</ul>')


def _limits() -> None:
    _heading("What the model leaves out")
    items = [
        "Pressure drops in the pipes, the aftercooler and the valves: every state downstream of the compressor, up to "
        "the regulator, is at the tank's pressure.",
        "The compressor's own heat loss and the drop in its delivery at high pressure.",
        "Specific heats that change with temperature, which matter most for the hottest discharge.",
        "Temperature differences inside the tank, and the heat stored in its wall.",
        "Moisture in the air and the water an aftercooler condenses.",
        "The motor and its starting current: electricity is the shaft work divided by an assumed motor "
        "efficiency.",
        "How a real tool responds to low pressure: the tool's flow rule is a game rule.",
    ]
    st.html('<ul class="mdl-list">' + "".join(f"<li>{esc(t)}</li>" for t in items) + "</ul>")


def render() -> None:
    """Draw the How it works screen."""
    st.html(_CSS)
    theme.back_to_menu("model-back")
    theme.page_header("How it works", "The model behind every number in the game, with where to find each "
                      "equation in the course book, Borgnakke & Sonntag, Fundamentals of Thermodynamics, 10th "
                      "edition.")
    with st.container(key="mdl-page"):
        _system()
        _equations()
        _build_parts()
        _assumptions()
        _solver()
        _score()
        _warnings()
        _limits()
    st.html('<div style="height:24px"></div>')
    theme.back_to_menu("model-back-foot")             # the way back again at the foot of a long page
