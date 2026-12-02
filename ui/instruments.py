"""Instruments under the live game screen: the plots and balances that the scene above only summarises.

render(session) is called about once a second in its own fragment under the live scene (ui/play.py) and once
under the scorecard (ui/result.py). It draws, from session.history and session.view():

    * steady flow against transient, right now: the intake, the compressor's discharge and the aftercooler's
      exit (in = out, nothing stored, numbered as on the scene) next to the tank, whose mass and internal
      energy change at the rates shown; for a two-stage compressor each stage's power and the intercooler
    * the histories: tank pressure with the switch band and the tool's pressure, the tank, discharge (T2) and
      aftercooler exit (T3) temperatures, the mass in the tank, the compressor power, the two mass flows
    * the energy balance since the start, W_c + m_in*h1 = dU + Q_ac + Q_ic + Q_loss + E_out (Q_ic, the heat the
      intercooler of a two-stage Build plant removes, is zero otherwise), as two bars of equal length, with its
      residual, and the mass balance the same way

Like the scene, the panel is one st.components.v2 component (ui/instruments.html, .css, .js) with a fixed
key, so its DOM survives every refresh: the plots are redrawn in place as SVG (no Plotly, so nothing flickers,
no zoom is reset and the 5 Hz scene above is not held up). Python only collects numbers; every physical value
comes from airlab, and the JavaScript only scales, formats and draws them.
"""
import bisect
import math
from pathlib import Path

import streamlit as st

from . import state, theme

HISTORY_POINTS = 320       # samples per plotted series (the engine keeps up to airlab.game.MAX_HISTORY)
PLOTTED = ("t", "P", "T", "m", "comp_on", "W_c", "T2", "T3", "mdot_c", "mdot_tool", "P_settled")

_HERE = Path(__file__).parent
# The palette, the material tones and the temperature scale have one source, ui/theme.py: they are written
# into the JavaScript (three placeholders) and into the stylesheet (custom properties) when the panel loads.
_JS = theme.palette_js((_HERE / "instruments.js").read_text(encoding="utf-8"))
_CSS = (f":host {{ --sa-text:{theme.TEXT}; --sa-dim:{theme.TEXT_DIM}; --steel:{theme.METAL['steel']}; "
        f"--iron-dark:{theme.METAL['iron_dark']}; }}\n" + (_HERE / "instruments.css").read_text(encoding="utf-8"))
PANEL = st.components.v2.component(
    "shop_air_instruments",
    html=(_HERE / "instruments.html").read_text(encoding="utf-8"),
    css=_CSS,
    js=_JS,
    isolate_styles=True,
)


def _thin_indices(n: int, k: int, keep=()) -> list:
    """Indices of every s-th sample so that at most about k remain, always keeping the newest one and the
    indices in `keep`."""
    stride = max(1, math.ceil(n / k))
    idx = set(range(0, n, stride)) | {i for i in keep if 0 <= i < n}
    if n:
        idx.add(n - 1)
    return sorted(idx)


STOP_MATCH = 1e-3          # s: a history row this close to a compressor stop is the stop instant itself


def _stop_rows(session) -> list:
    """Indices of history rows taken at the instant the compressor stopped (from the engine's switch log).

    Such a row exists when a run ends at a cut-out (Predict the Sag): the engine records the state at the
    switch instant with the compressor already off, so its T2 and T3 are the discharge and cooler-exit
    temperatures of the last air delivered. The temperature plot draws them as the end of the discharge
    lines, so the plotted peak equals the objective's peak."""
    if session.state is None:
        return []
    t, rows = session.history["t"], []
    for ts in (t_ for t_, e in session.state.switch_log if e == "off"):
        i = bisect.bisect_left(t, ts - STOP_MATCH)          # the history is in time order
        if i < len(t) and abs(t[i] - ts) < STOP_MATCH:
            rows.append(i)
    return rows


def _history(session) -> dict:
    """The plotted columns of session.history, thinned to HISTORY_POINTS, with `stop` = 1.0 on the rows taken
    at a compressor stop (see _stop_rows). P_settled is None while the mission hides it (Predict the Sag before
    the prediction)."""
    h = session.history
    stops = set(_stop_rows(session))
    idx = _thin_indices(len(h["t"]), HISTORY_POINTS, stops)
    out = {k: [h[k][i] for i in idx] for k in PLOTTED}
    out["stop"] = [1.0 if i in stops else 0.0 for i in idx]
    if any(v is None for v in out["P_settled"]):
        out["P_settled"] = None
    return out


def _plant(v) -> dict:
    """The plant as the scene numbers it (Session.view() "layout", "rated" and "live"): the id of each state
    point the panel labels, each compression stage's live power and discharge, the intercooler, and the
    highest minimum pressure among the tools (with how many tools there are)."""
    ids = {p["role"]: p["id"] for p in v["layout"]["points"]}
    dev = v["live"]["devices"]
    stages = [dict(W=dev[k]["W"], T_out=dev[k]["T_out"]) for k in ("stage_1", "stage_2") if k in dev]
    ic = dev.get("intercooler")
    tools = v["rated"]["tools"]
    return dict(intake=ids["intake"], discharge=ids.get("stage_2_out", ids.get("compressor_out")),
                stage_1=ids.get("stage_1_out"), cooled=ids.get("aftercooler_out"), tank=ids["tank"],
                stages=stages, ic=None if v["layout"]["stages"] == 1 else dict(fitted=ic is not None,
                                                                              **(ic or {})),
                tool_need=max(t["P_min"] for t in tools), n_tools=len(tools))


def _payload(session) -> dict:
    v = session.view()
    totals = v["totals"]
    return dict(
        phase=v["phase"],
        paused=bool(st.session_state.get(state.PAUSED, False)) and v["phase"] == "running",
        t=v["clock"]["t"],
        time_limit=v["clock"]["time_limit"],
        free=session.mission.free,          # free play and Build mode: the time axis follows the run
        hist=_history(session),
        room=v["room"],
        states=v["states"],
        compressor=v["compressor"],
        aftercooler=v["aftercooler"],
        tank=v["tank"],
        tool=v["tool"],
        switch=v["switch"],
        flows=v["flows"],
        rates=v["rates"],
        # the left side's enthalpy term m_in*h1 is E_in - W_c (both from the engine's balances), and the mass
        # stored since the start is the tank's mass now minus its mass at the start of the run
        # and the intercooler's heat is the engine's own running total (airlab.plant.State.Q_ic)
        totals=dict(totals, H_in=totals["E_in"] - totals["W_c"],
                    dm=v["tank"]["m"] - session.state.m0 if session.state is not None else 0.0,
                    Q_ic=session.state.Q_ic if session.state is not None else 0.0),
        plant=_plant(v),
        balances=v["balances"],
    )


def render(session) -> None:
    """Draw the instruments for `session` (an airlab.game.Session)."""
    PANEL(key="instruments", data=_payload(session))
