"""The plant: compressor + aftercooler (steady flow) feeding the tank (transient), with a tool and controls.

The steady-flow devices are re-solved at every instant against the current tank pressure (quasi-steady), and
their exit stream is the tank's inflow. `advance` moves the plant forward by one time slice with the controls
held fixed, so the interface can change any control between slices, pause, or resume. Batch studies call the
same function through `run`.

Build mode adds parts, each made from the devices above (the Controls defaults are the original plant):
    two compression stages   each stage is the adiabatic compressor of compressor.py with the same isentropic
                             efficiency; between them an intercooler, the heat exchanger of aftercooler.py.
                             The overall pressure ratio is split equally, P_i = sqrt(P_1*P_2) (a DESIGN RULE
                             of this game, not a result taken from the course).
    two receiver tanks       joined by a short pipe of large bore, so they hold one pressure and temperature:
                             one control volume with the summed volume and the summed wall UA (an assumption).
                             The engine sees only V and UA; catalog.Plan does the summing.
    a pressure regulator     a throttling process ahead of the tools: constant enthalpy, so for this ideal gas
                             with h = cp*T the air leaves at the tank temperature (Borgnakke & Sonntag 10e Sec. 4.4,
                             p. 123; Sec. 3.11 Eq. 3.44). It supplies the tools at min(P_tank, P_set): the set
                             pressure while the tank is above it, the tank pressure once the tank falls below.
    up to three tools        each follows the tool flow rule (tool_flow) against the pressure supplied to it.
The tank's right-hand side stays continuous in the state with these parts: the second stage's discharge
varies as sqrt(P), the regulator and tool rules are continuous in P (kinks only), so no new solver events are
needed. The only steps are in the starved-time counters (one per tool, as for the original tool), which
count time and do not feed back into the tank.
"""
import math
from dataclasses import dataclass, field, replace

import numpy as np
from scipy.integrate import BDF, DOP853, LSODA, RK23, RK45, Radau
from scipy.optimize import brentq

from .aftercooler import aftercooler
from .compressor import compressor
from .properties import CP, CV, P_ATM, mass, pressure
from .tank import tank_rates


@dataclass(frozen=True)
class Controls:
    """Everything the user can set. Frozen: make a changed copy with dataclasses.replace."""
    # compressor
    run: bool = True              # power to the compressor (auto) or run command (manual)
    auto: bool = True             # True: the pressure switch starts and stops the compressor
    mdot_c: float = 0.003         # kg/s delivered while running (positive displacement)
    eta_c: float = 0.75           # isentropic efficiency
    # aftercooler
    cooler_on: bool = True
    T3_set: float = 303.15        # K, aftercooler exit temperature
    # pressure switch
    P_low: float = 700.0          # kPa abs, compressor starts
    P_high: float = 900.0         # kPa abs, compressor stops
    # tank
    V: float = 0.200              # m3
    UA: float = 0.0               # kW/K to the room; 0 = insulated, math.inf = held at room temperature
    P_relief: float = 1100.0      # kPa abs, relief valve opens
    relief_capacity: float = 0.05  # kg/s when 5 % above P_relief
    # tool
    tool_open: bool = False
    mdot_tool: float = 0.002      # kg/s the tool uses when supplied properly
    P_tool: float = 620.0         # kPa abs the tool needs (about 75 psig)
    # surroundings
    T_amb: float = 293.15         # K, intake and room
    P_amb: float = P_ATM          # kPa
    # Build-mode parts (the defaults are the plant above: one stage, no regulator, one tool)
    stages: int = 1               # compression stages, 1 or 2
    intercooler_on: bool = False  # two stages: the intercooler cools the air between them
    T_ic_set: float = 303.15      # K, intercooler exit temperature
    P_reg: float = math.inf       # kPa abs, regulator set pressure ahead of the tools; inf = no regulator
    extra_tools: tuple = ()       # tools 2 and 3: (open, demand kg/s, minimum pressure kPa abs) each


@dataclass
class State:
    """Tank contents, switch state and running totals since the last reset."""
    t: float = 0.0
    m: float = 0.0                # kg in the tank
    T: float = 293.15             # K
    comp_on: bool = False
    starts: int = 0               # compressor starts
    W_c: float = 0.0              # kJ of shaft work in
    Q_ac: float = 0.0             # kJ removed by the aftercooler
    Q_loss: float = 0.0           # kJ lost from the tank to the room
    m_in: float = 0.0             # kg delivered by the compressor
    m_tool: float = 0.0           # kg used by the tool
    m_relief: float = 0.0         # kg vented by the relief valve
    E_out: float = 0.0            # kJ of enthalpy carried out (tool + relief)
    t_starved: float = 0.0        # s the open tool spent below its required pressure
    Q_ic: float = 0.0             # kJ removed by the intercooler (two stages)
    m_tool_2: float = 0.0         # kg used by tool 2 (m_tool is the total of all tools)
    m_tool_3: float = 0.0         # kg used by tool 3
    t_starved_2: float = 0.0      # s tool 2 spent open below its minimum pressure
    t_starved_3: float = 0.0      # s tool 3 spent open below its minimum pressure
    m0: float = 0.0               # kg at reset, for the conservation checks
    U0: float = 0.0               # kJ at reset
    switch_log: list = field(default_factory=list)   # (time, "on" | "off")


def initial_state(c: Controls, P0=None, T0=None) -> State:
    """Tank at pressure P0 and temperature T0 (default: room conditions), compressor off."""
    P0 = c.P_amb if P0 is None else P0
    T0 = c.T_amb if T0 is None else T0
    m = mass(P0, T0, c.V)
    return State(m=m, T=T0, m0=m, U0=m * CV * T0)


# --------------------------------------------------------------------------- instantaneous flows
def tool_rule(P, open_, demand, P_min, P_amb):
    """The tool flow rule (a modelling assumption): full demand at or above the tool's minimum pressure; below
    it the tool is starved and the flow falls linearly to zero at ambient pressure. P is the pressure supplied."""
    if not open_ or demand <= 0.0:
        return 0.0
    if P >= P_min:
        return demand
    return demand * max(0.0, (P - P_amb) / (P_min - P_amb))


def tool_flow(P, c: Controls):
    """Mass flow of tool 1 (kg/s) at supply pressure P (kPa)."""
    return tool_rule(P, c.tool_open, c.mdot_tool, c.P_tool, c.P_amb)


def tools(c: Controls) -> list:
    """Every tool as (open, demand kg/s, minimum pressure kPa): tool 1 from the original fields, then the rest."""
    return [(c.tool_open, c.mdot_tool, c.P_tool)] + [tuple(t) for t in c.extra_tools]


def supply_pressure(P, c: Controls):
    """Pressure at the tools (kPa): the regulator's set pressure, or the tank pressure when the tank is below it
    (or when no regulator is fitted, P_reg = inf)."""
    return min(P, c.P_reg)


def relief_flow(P, c: Controls):
    """Relief valve: closed below P_relief, opening linearly to full capacity at 5 % overpressure."""
    return c.relief_capacity * min(1.0, max(0.0, (P - c.P_relief) / (0.05 * c.P_relief)))


def compression(P_out, mdot, c: Controls) -> dict:
    """The compression stages from the intake (state 1) to the discharge pressure P_out (kPa), at mass flow mdot.

    One stage: the compressor of compressor.py from (P_amb, T_amb) to P_out. Two stages: the same compressor
    twice with the same isentropic efficiency, P_amb -> P_i and P_i -> P_out with P_i = sqrt(P_amb*P_out)
    (equal pressure ratios, a design rule), and the intercooler (aftercooler.py) between them.
    Returns T2s and T2 (isentropic and actual exit of the last stage, K), W (total shaft power, kW), Q_ic
    (intercooler heat out, kW) and `stages`, one dict per stage: P_in, T_in, P_out, T_s, T_out (kPa, K), W (kW).
    """
    if c.stages == 1:
        T2s, T2, W = compressor(c.P_amb, c.T_amb, P_out, mdot, c.eta_c)
        return dict(T2s=T2s, T2=T2, W=W, Q_ic=0.0, T_ic=None,
                    stages=[dict(P_in=c.P_amb, T_in=c.T_amb, P_out=P_out, T_s=T2s, T_out=T2, W=W)])
    P_i = math.sqrt(c.P_amb * P_out)
    Ta_s, Ta, Wa = compressor(c.P_amb, c.T_amb, P_i, mdot, c.eta_c)
    T_ic, Q_ic = aftercooler(Ta, mdot, c.intercooler_on, c.T_ic_set)
    T2s, T2, Wb = compressor(P_i, T_ic, P_out, mdot, c.eta_c)
    return dict(T2s=T2s, T2=T2, W=Wa + Wb, Q_ic=Q_ic, T_ic=T_ic,
                stages=[dict(P_in=c.P_amb, T_in=c.T_amb, P_out=P_i, T_s=Ta_s, T_out=Ta, W=Wa),
                        dict(P_in=P_i, T_in=T_ic, P_out=P_out, T_s=T2s, T_out=T2, W=Wb)])


def stage_discharge_temperatures(P_out, c: Controls) -> list:
    """Actual exit temperature (K) of each stage when discharging at P_out (kPa) with the compressor running."""
    return [st["T_out"] for st in compression(P_out, c.mdot_c, c)["stages"]]


def snapshot(s: State, c: Controls) -> dict:
    """Every instantaneous quantity the interface shows: states 1-3, device rates, tank state.

    mdot_tool is the total flow to the tools and tool_starved refers to tool 1 (the only tool of the original
    plant); mdot_tools and starved_tools give each tool. P_supply is the pressure at the tools."""
    P = pressure(s.m, s.T, c.V)
    mdot_c = c.mdot_c if s.comp_on else 0.0
    comp = compression(max(P, c.P_amb), mdot_c, c)
    T2s, T2, W = comp["T2s"], comp["T2"], comp["W"]
    T3, Q_ac = aftercooler(T2, mdot_c, c.cooler_on, c.T3_set)
    P_sup = supply_pressure(P, c)
    mt, mr = tool_flow(P_sup, c), relief_flow(P, c)
    flows, starved = [mt], [c.tool_open and c.mdot_tool > 0 and P_sup < c.P_tool]
    for open_, demand, P_min in c.extra_tools:
        flows.append(tool_rule(P_sup, open_, demand, P_min, c.P_amb))
        starved.append(open_ and demand > 0 and P_sup < P_min)
    if c.extra_tools:
        mt = sum(flows)
    if math.isinf(c.UA):          # tank held at room temperature: the loss is whatever keeps dT/dt = 0
        Q_loss = mdot_c * CP * T3 - (mt + mr) * CP * s.T - CV * s.T * (mdot_c - mt - mr)
    else:
        Q_loss = c.UA * (s.T - c.T_amb)
    return dict(P=P, T=s.T, m=s.m, comp_on=s.comp_on, mdot_c=mdot_c, T2s=T2s, T2=T2, T3=T3, W_c=W, Q_ac=Q_ac,
                Q_loss=Q_loss, mdot_tool=mt, mdot_relief=mr, tool_starved=starved[0],
                Q_ic=comp["Q_ic"], T_ic=comp["T_ic"], stages=comp["stages"], P_supply=P_sup,
                mdot_tools=flows, starved_tools=starved)


# --------------------------------------------------------------------------- time stepping
_Y = ("m", "T", "W_c", "Q_ac", "Q_loss", "m_in", "m_tool", "m_relief", "E_out", "t_starved")


def state_keys(c: Controls) -> tuple:
    """The integrated variables for this plant: _Y, then the totals of the Build-mode parts it has. The
    original plant integrates exactly _Y (an extra component, even a constant one, would change the solver's
    error norm and so its steps)."""
    keys = _Y + (("Q_ic",) if c.stages == 2 else ())
    for i in range(len(c.extra_tools)):
        keys += (f"m_tool_{i + 2}", f"t_starved_{i + 2}")
    return keys


def _rhs(c: Controls, comp_on: bool):
    """Right-hand side for [m, T, running totals...] with the compressor state fixed."""
    def f(t, y):
        s = State(m=y[0], T=y[1], comp_on=comp_on)
        q = snapshot(s, c)
        out = q["mdot_tool"] + q["mdot_relief"]
        dm, dT = tank_rates(y[0], y[1], q["mdot_c"], q["T3"], out, -q["Q_loss"])
        if math.isinf(c.UA):
            dT = 0.0
        rates = [dm, dT, q["W_c"], q["Q_ac"], q["Q_loss"], q["mdot_c"], q["mdot_tool"], q["mdot_relief"],
                 out * CP * y[1], 1.0 if q["tool_starved"] else 0.0]
        if c.stages == 2:
            rates.append(q["Q_ic"])
        for flow, starved in zip(q["mdot_tools"][1:], q["starved_tools"][1:]):
            rates += [flow, 1.0 if starved else 0.0]
        return rates
    return f


def _switch(s: State, c: Controls, tripped=False):
    """Apply the pressure switch (or the manual command) at the current instant.

    `tripped` means the integrator stopped exactly on a switch point; the root is only located to solver
    tolerance, so the flip is forced rather than re-tested against the pressure.
    """
    P = pressure(s.m, s.T, c.V)
    if not c.run:
        want = False
    elif not c.auto:
        want = True
    elif tripped:
        want = not s.comp_on
    elif s.comp_on:
        want = P < c.P_high
    else:
        want = P <= c.P_low
    if want != s.comp_on:
        s.comp_on = want
        s.starts += int(want)
        s.switch_log.append((s.t, "on" if want else "off"))


_SOLVERS = dict(RK23=RK23, RK45=RK45, DOP853=DOP853, Radau=Radau, BDF=BDF, LSODA=LSODA)
_ROUNDOFF_KPA = 1e-6     # kPa: far above the 1e-13 kPa (1 ulp) disagreement seen, far below any switch setting


def _integrate(f, t0, y0, t_end, event, direction, method, rtol, atol, max_step):
    """Integrate y' = f(t, y) from t0 towards t_end, stopping at the first crossing of event(t, y) = 0 in
    `direction` (+1 rising, -1 falling; event None: no stop). Returns (t, y, hit).

    This is scipy's solve_ivp with one terminal event, driven step by step through the same solver class
    so that ordinary crossings are found exactly as solve_ivp finds them: a crossing is detected from the
    event's values at the solver's step points, then located by Brent's method on the step's dense-output
    interpolant. It exists for the one case solve_ivp cannot handle. The interpolant at a step end is not
    bit-identical to the step point itself, so when the crossing sits on a step end (to roundoff) the step
    points can show the crossing while the interpolant does not bracket it; solve_ivp then raises
    "f(a) and f(b) must have different signs". That case is routine here: stats.probe_states and
    game.Session._locate_end re-integrate a slice up to a logged switch time, so the last step ends
    exactly on the switch point (seen with the step point at P - P_low = 0.0 and the interpolant at +1 ulp).
    The crossing is then at that step end, to roundoff, and is reported there (see _locate_crossing).
    """
    solver = _SOLVERS[method](f, t0, y0, t_end, rtol=rtol, atol=atol, max_step=max_step)
    message = None
    if event is None:
        while solver.status == "running":
            message = solver.step()
    else:
        g_old = event(t0, solver.y)
        while solver.status == "running":
            t_old, y_old = solver.t, solver.y.copy()
            message = solver.step()
            if solver.status == "failed":
                break
            g_new = event(solver.t, solver.y)
            # the same test as solve_ivp: a zero at either end counts as reaching the level
            if (direction > 0 and g_old <= 0.0 <= g_new) or (direction < 0 and g_old >= 0.0 >= g_new):
                t_hit, y_hit = _locate_crossing(event, direction, solver.dense_output(), t_old, y_old,
                                                solver.t, solver.y)
                return t_hit, y_hit, True
            g_old = g_new
    if solver.status == "failed":
        raise RuntimeError(f"Integration failed at t = {solver.t!r} s: {message}")
    return solver.t, solver.y, False


def _locate_crossing(event, direction, sol, t_old, y_old, t_new, y_new):
    """Time and state of a crossing that the step points show between t_old and t_new.

    Normal case: the interpolant brackets the root, which Brent's method finds to 4 machine epsilons in
    time (solve_ivp's own settings). Otherwise the interpolant and the step points disagree about which side
    of the level one step end is on, and only roundoff separates them there, so the root is that step end:
    t_new if the interpolant has not yet crossed at t_new, else t_old (where it has already crossed). The
    step point is returned at that end: it is the value the crossing was detected on, and it is the next
    step's starting point, so the run continues from exactly the state the solver produced.
    """
    g = lambda t: event(t, sol(t))
    g_a, g_b = g(t_old), g(t_new)
    if g_a * g_b <= 0.0:
        eps = np.finfo(float).eps
        t = brentq(g, t_old, t_new, xtol=4 * eps, rtol=4 * eps)
        return t, sol(t)
    if direction * g_b < 0.0:           # the interpolant has not crossed yet at t_new
        t, y, g_interp = t_new, y_new, g_b
    else:                               # the interpolant had already crossed at t_old
        t, y, g_interp = t_old, y_old, g_a
    gap = abs(g_interp - event(t, y))   # interpolant vs step point at that end: the root lies between them
    if gap > _ROUNDOFF_KPA:             # a real disagreement, not roundoff: never hide it
        raise RuntimeError(f"Switch crossing between t = {t_old!r} and {t_new!r} s is not bracketed by the "
                           f"interpolant (interpolant and step point differ by {gap:.3g} kPa)")
    return t, y


def advance(s: State, c: Controls, dt: float, rtol=1e-8, atol=1e-10, method="RK45", euler_h=None) -> State:
    """Return the state dt seconds later with the controls held fixed.

    The switch points are located with event detection (_integrate), so the compressor stops at P_high and
    restarts at P_low at the exact crossing instead of at the next output time. `euler_h` switches to
    fixed-step explicit Euler (used only as an independent check on the solver).
    """
    s = replace(s, switch_log=list(s.switch_log))
    if math.isinf(c.UA):
        s.T = c.T_amb
    t_end = s.t + dt
    tripped = False
    while s.t < t_end - 1e-12:
        _switch(s, c, tripped)
        tripped = False
        f = _rhs(c, s.comp_on)
        keys = state_keys(c)
        y0 = [getattr(s, k) for k in keys]
        if euler_h:
            h = min(euler_h, t_end - s.t)
            y = np.asarray(y0) + h * np.asarray(f(s.t, y0))
            t_new = s.t + h
            if t_end - t_new < 1e-9:          # land exactly on the slice end; repeated adds drift
                t_new = t_end
        else:
            event, direction = None, 0
            if c.run and c.auto:        # the switch point the compressor is heading for
                level, direction = (c.P_high, 1) if s.comp_on else (c.P_low, -1)
                event = lambda t, y, level=level: pressure(y[0], y[1], c.V) - level
            t_new, y, tripped = _integrate(f, s.t, y0, t_end, event, direction, method, rtol, atol,
                                           max_step=max(dt, 1e-6))
        for k, v in zip(keys, y):
            setattr(s, k, float(v))
        s.t = float(t_new)
    _switch(s, c, tripped)
    return s


def run(c: Controls, t_end, dt=1.0, state=None, schedule=None, until=None, **solver):
    """Simulate from `state` (default: tank at room conditions) and return (final state, history).

    schedule(t, controls) -> controls lets a script operate the plant (open the tool at 60 s, ...).
    until(state, snapshot) -> True stops the run early. History is a dict of NumPy arrays.
    """
    s = initial_state(c) if state is None else state
    keys = ("t", "P", "T", "m", "comp_on", "W_c", "T2", "T3", "Q_ac", "Q_loss", "mdot_c", "mdot_tool")
    rows = []

    def record():
        q = snapshot(s, c)
        rows.append([s.t] + [float(q[k]) for k in keys[1:]])
        return q

    record()
    while s.t < t_end - 1e-9:
        if schedule:
            c = schedule(s.t, c)
        s = advance(s, c, min(dt, t_end - s.t), **solver)
        if until and until(s, record()):
            break
        elif not until:
            record()
    return s, {k: np.array(col) for k, col in zip(keys, zip(*rows))}


# --------------------------------------------------------------------------- conservation checks
def balances(s: State, c: Controls) -> dict:
    """Mass and energy residuals since reset, absolute and relative to the amounts that moved.

    Energy: W_c + m_in*h1 = (U - U0) + Q_ac + Q_ic + Q_loss + E_out   (Q_ic = 0 with one stage)
    """
    dm = s.m - s.m0
    mass_res = dm - (s.m_in - s.m_tool - s.m_relief)
    E_in = s.W_c + s.m_in * CP * c.T_amb
    dU = s.m * CV * s.T - s.U0
    energy_res = E_in - (dU + s.Q_ac + s.Q_loss + s.E_out + s.Q_ic)
    return dict(mass_res=mass_res, energy_res=energy_res, E_in=E_in, dU=dU,
                mass_rel=abs(mass_res) / max(s.m_in, s.m_tool + s.m_relief, 1e-12),
                energy_rel=abs(energy_res) / max(abs(E_in), abs(dU), 1e-12))
