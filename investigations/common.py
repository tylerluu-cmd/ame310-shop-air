"""Shared pieces of the investigations: the base plant, the fill helper, closed-form bounds, output helpers.

Base plant. Every investigation starts from the game's free-play plant (game.FREE_PLAY_BUILD with the
free-play switch setting from missions.free_play()) and changes one thing at a time. It is read from the
game layer at run time, so the investigations always describe the plant the player starts with.

A "fill" starts with the tank at room pressure and temperature and ends at the first cut-out (the pressure
switch stops the compressor at P_high). The state at the cut-out instant is found by re-integrating from
the start to the cut-out time the event detection located, so it does not depend on an output interval.
"""
import math
from dataclasses import replace
from pathlib import Path

import matplotlib

matplotlib.use("Agg")                     # files only, no window; the same output on every machine
import matplotlib.pyplot as plt           # noqa: E402  (the backend must be chosen before pyplot loads)

from airlab import game, missions                                     # noqa: E402
from airlab.compressor import compressor                              # noqa: E402
from airlab.plant import Controls, advance, initial_state, run        # noqa: E402
from airlab.properties import CP, CV, R, mass, pressure               # noqa: E402
from airlab.stats import RunStats, settled_pressure                   # noqa: E402

HERE = Path(__file__).resolve().parent
FIGURES = HERE / "figures"

BASE_BUILD = game.FREE_PLAY_BUILD
BASE_SWITCH = dict(P_low=missions.free_play().operator["P_low"], P_high=missions.free_play().operator["P_high"])
FILL_LIMIT = 7200.0       # s, longest fill allowed before a case is reported as never reaching cut-out
FILL_DT = 10.0            # s, output interval of a fill; the cut-out itself is found by event detection
STIFF_UA = 1.0            # kW/K: at and above this wall conductance the implicit Radau method is used


def base_controls(**changes) -> Controls:
    """Engine controls of the base plant, with `changes` applied (any Controls field)."""
    c = replace(BASE_BUILD.controls(), **BASE_SWITCH)
    return replace(c, **changes)


def solver_for(c: Controls) -> str:
    """RK45 for ordinary cases; Radau when a large UA makes the tank temperature equation stiff (the tank's
    thermal time constant m*cv/UA is then about a second or less), as airlab.validation does for its large-UA
    check."""
    return "Radau" if (not math.isinf(c.UA) and c.UA >= STIFF_UA) else "RK45"


def fill(c: Controls) -> dict:
    """Fill from room conditions to the first cut-out; every quantity at the cut-out instant.

    Units: s, kPa, K, kg, kJ, kW. Energy totals are since the start of the fill.
    """
    method = solver_for(c)
    s0 = initial_state(c)
    s, _ = run(c, FILL_LIMIT, dt=FILL_DT, until=lambda s, q: s.starts >= 1 and not s.comp_on, method=method)
    offs = [t for t, e in s.switch_log if e == "off"]
    if not offs:
        raise RuntimeError(f"No cut-out within {FILL_LIMIT} s for {c}")
    t_cut = offs[0]
    cut = advance(s0, c, t_cut, method=method)          # state at the cut-out instant
    st = RunStats.start(s0, c)
    st.update(s0, cut, c)                               # isentropic benchmark, as the game's scorecard uses
    T2s, T2, W_dot = compressor(c.P_amb, c.T_amb, c.P_high, c.mdot_c, c.eta_c)
    return dict(
        t_fill_s=t_cut, P_cut_kPa=pressure(cut.m, cut.T, c.V), T_cut_K=cut.T, m_cut_kg=cut.m,
        stored_kg=cut.m - s0.m, P_settled_kPa=settled_pressure(cut.m, c),
        W_c_kJ=cut.W_c, Q_ac_kJ=cut.Q_ac, Q_loss_kJ=cut.Q_loss, m_in_kg=cut.m_in,
        work_per_kg_kJ_per_kg=cut.W_c / cut.m_in, effectiveness=st.effectiveness,
        T2_cut_K=T2, T2s_cut_K=T2s, W_dot_cut_kW=W_dot, method=method)


# --------------------------------------------------------------------------- closed-form fill bounds
def isothermal_fill_time(c: Controls) -> float:
    """Tank held at room temperature: P rises linearly, t = (P_high - P_amb)*V/(mdot*R*T_room). s."""
    return (c.P_high - c.P_amb) * c.V / (c.mdot_c * R * c.T_amb)


def insulated_fill(c: Controls, T_in: float) -> dict:
    """Insulated tank fed at a constant inlet temperature T_in (K), from room conditions to P_high.

    Mass: m2 - m1 = m_in. Energy (no work, no heat, no outflow): m2*cv*T2 - m1*cv*T1 = m_in*cp*T_in.
    With m*cv*T = cv*P*V/R this gives m2 = m1 + cv*V*(P2 - P1)/(R*cp*T_in) and T2 = P2*V/(m2*R).
    """
    m1 = mass(c.P_amb, c.T_amb, c.V)
    m2 = m1 + CV * c.V * (c.P_high - c.P_amb) / (R * CP * T_in)
    return dict(m_cut_kg=m2, T_cut_K=c.P_high * c.V / (m2 * R), t_fill_s=(m2 - m1) / c.mdot_c,
                P_settled_kPa=m2 * R * c.T_amb / c.V, stored_kg=m2 - m1)


# --------------------------------------------------------------------------- output helpers
def describe(c: Controls) -> dict:
    """The fixed conditions of a case, for results.json (UA written as a string when it is infinite)."""
    return dict(mdot_c_kg_per_s=c.mdot_c, eta_c=c.eta_c, aftercooler_on=c.cooler_on, T3_set_K=c.T3_set,
                V_m3=c.V, UA_kW_per_K=_ua(c.UA), P_low_kPa=c.P_low, P_high_kPa=c.P_high,
                P_relief_kPa=c.P_relief, T_room_K=c.T_amb, P_room_kPa=c.P_amb, P_tool_kPa=c.P_tool)


def base_description() -> dict:
    """The base plant: catalog choices and the engine values they set."""
    return dict(build=BASE_BUILD.as_dict(), build_names=game.build_names(BASE_BUILD),
                build_price_usd=BASE_BUILD.price(), **describe(base_controls()))


def _ua(UA):
    return "inf" if math.isinf(UA) else UA


def clean(x):
    """Convert numpy arrays, numpy scalars and tuples so json.dumps writes plain, reproducible values."""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if hasattr(x, "tolist") and getattr(x, "ndim", 0) > 0:
        x = x.tolist()                     # numpy array -> list
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        x = x.item()                       # numpy scalar -> Python scalar
    if isinstance(x, float) and math.isinf(x):
        return "inf" if x > 0 else "-inf"
    return x


def rel(a, b):
    """Relative difference (b - a)/|a|."""
    return (b - a) / abs(a)


def C(T):
    """Kelvin to degrees Celsius."""
    return T - 273.15


# --------------------------------------------------------------------------- figure style
# Print palette for a white page. Temperature colours carry meaning (cool air blue, hot air red), as in the game's
# temperature scale (COOL #5CC8F5, WARM #FFB84A, HOT #FF5A3C) darkened so thick lines stay visible on white
# paper and in grey; INK is the main line.
INK = "#2E3038"
COOL = "#3FA7D6"
WARM = "#E0A21A"
HOT = "#EE5340"
TEAL = "#2F7F86"
GREY = "#8A8C94"
# ordinal ramp for tank sizes (small to large), one hue light to dark; markers differ as well for grey print
TANK_RAMP = ("#8CCBD6", "#4FA3B0", "#2F7F86", "#1C4D52")
TANK_MARKERS = ("o", "s", "^", "D")
WIDTH_IN = 6.5


def style():
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 8.5, "axes.titlesize": 9.5, "axes.titleweight": "bold",
        "axes.titlelocation": "left", "axes.labelsize": 8.5, "axes.edgecolor": INK, "axes.labelcolor": INK,
        "axes.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
        "grid.color": "#E4E4E4", "grid.linewidth": 0.6, "xtick.color": INK, "ytick.color": INK,
        "lines.linewidth": 2.2, "lines.markersize": 5.5, "legend.frameon": False, "savefig.dpi": 300,
        "figure.dpi": 100, "svg.hashsalt": "airlab", "axes.axisbelow": True})


def figure(height_in, nrows=1, ncols=1, **kw):
    style()
    return plt.subplots(nrows, ncols, figsize=(WIDTH_IN, height_in), layout="constrained", **kw)


def save(fig, name) -> str:
    """Save at 300 dpi with a fixed size (no tight bounding box, so every figure is exactly 6.5 in wide)."""
    FIGURES.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIGURES / name, dpi=300, metadata={"Software": None})
    plt.close(fig)
    return f"figures/{name}"


def log_ticks(axis, values):
    """Label a log axis with plain numbers at the given values only (no powers of ten, no minor labels)."""
    from matplotlib.ticker import FixedLocator, NullFormatter, NullLocator
    axis.set_major_locator(FixedLocator(list(values)))
    axis.set_major_formatter(lambda v, _: f"{v:g}")
    axis.set_minor_locator(NullLocator())
    axis.set_minor_formatter(NullFormatter())


def end_label(ax, x, y, text, color=INK, dx=4, dy=0, ha="left", va="center", **kw):
    """Direct label next to the end of a line, offset in points."""
    ax.annotate(text, (x, y), xytext=(dx, dy), textcoords="offset points", color=color, ha=ha, va=va,
                fontsize=8, **kw)
