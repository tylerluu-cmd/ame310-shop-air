"""Quantitative validation: the simulator against closed-form answers and against itself.

Run:  python -m airlab.validation      (from AME-310/project/app)
Each check returns (name, expected, simulated, relative error, tolerance, passed). The app's Validation
page and the report table are built from `all_checks()`, the checks of the original plant. The Build-mode
parts (two stages with an intercooler, two tanks, the regulator, several tools) have their own checks in
`build_mode_checks()` (hand calculations, plus set-up checks that hold by construction, labelled as such);
`every_check()` is both lists, the original ones first, and is what this module prints.
"""
import math
from dataclasses import replace

from scipy.integrate import solve_ivp

from . import catalog
from .compressor import compressor
from .plant import Controls, _rhs, advance, balances, compression, initial_state, run, snapshot
from .properties import CP, CV, K, R, mass, pressure
from .tank import tank_rates

BASE = Controls()          # 200 L, 3 g/s, eta 0.75, aftercooler to 30 C, cut-out 900 kPa, room 20 C


def _check(name, expected, got, tol):
    err = abs(got - expected) / abs(expected)
    return dict(name=name, expected=expected, got=got, rel_err=err, tol=tol, ok=err <= tol)


def _fill(c):
    """Fill from room conditions until the switch first stops the compressor."""
    s, _ = run(c, 3600.0, dt=5.0, until=lambda s, q: s.starts >= 1 and not s.comp_on)
    return s


def insulated_fill():
    """Insulated tank fed at constant T3: m2 = m1 + cv*V*(P2 - P1)/(R*cp*T3), T2 = P2*V/(m2*R).

    The aftercooler is set to room temperature so that T3 is constant for the whole fill. (With a 30 C
    setting the first seconds deliver air cooler than 30 C, because the discharge is still below 30 C at a
    low pressure ratio, and the closed form no longer applies exactly.)"""
    c = replace(BASE, UA=0.0, T3_set=BASE.T_amb)
    s = _fill(c)
    m1 = mass(c.P_amb, c.T_amb, c.V)
    m2 = m1 + CV * c.V * (c.P_high - c.P_amb) / (R * CP * c.T3_set)
    T2 = c.P_high * c.V / (m2 * R)
    t = s.switch_log[-1][0]
    head = f"Insulated fill, inlet at {c.T3_set - 273.15:.0f} °C"
    return [_check(f"{head}: mass at cut-out (kg)", m2, s.m, 1e-5),
            _check(f"{head}: tank temperature at cut-out (K)", T2, s.T, 1e-5),
            _check(f"{head}: time to cut-out (s)", (m2 - m1) / c.mdot_c, t, 1e-5),
            _check(f"{head}: pressure after cooling to room (kPa)", m2 * R * c.T_amb / c.V,
                   pressure(s.m, c.T_amb, c.V), 1e-5)]


def isothermal_fill():
    """Tank held at room temperature: P rises linearly, dP/dt = mdot*R*T_room/V."""
    c = replace(BASE, UA=math.inf)
    s = _fill(c)
    t_exact = (c.P_high - c.P_amb) * c.V / (c.mdot_c * R * c.T_amb)
    return [_check("Isothermal fill: time to cut-out (s)", t_exact, s.switch_log[-1][0], 1e-5)]


def large_UA_limit():
    """A finite but large UA must approach the isothermal answer (stiff, so an implicit solver is used)."""
    c = replace(BASE, UA=5.0)
    s, _ = run(c, 3600.0, dt=5.0, until=lambda s, q: s.starts >= 1 and not s.comp_on, method="Radau")
    t_exact = (c.P_high - c.P_amb) * c.V / (c.mdot_c * R * c.T_amb)
    return [_check("UA = 5 kW/K approaches the isothermal fill time (s)", t_exact, s.switch_log[-1][0], 2e-3)]


def evacuated_tank():
    """Evacuated insulated tank filled from a line at T_line ends at k*T_line, whatever the fill rate."""
    c = replace(BASE, UA=0.0, cooler_on=True, T3_set=300.0, T_amb=300.0, auto=False)
    s = initial_state(c, P0=1e-6, T0=300.0)
    s = advance(s, c, 300.0)
    return [_check("Evacuated insulated tank: T2 = k·T_in (K)", K * 300.0, s.T, 1e-4)]


def midterm2_sample1():
    """Exam II sample #1, tank module alone: evacuated insulated 0.5 m3 tank, line at 100 kPa and 21 C,
    100 W heater for 500 s, final pressure 100 kPa. Constant specific heats give
    T2 = cp*T_line/(cv - Q*R/(P*V)) = 687 K (Table A.7.1 gives 665 K; the gap is the constant-cp error)."""
    V, P2, Tl, Qdot, tf = 0.5, 100.0, 294.15, 0.100, 500.0
    T2 = CP * Tl / (CV - Qdot * tf * R / (P2 * V))
    mdot = mass(P2, T2, V) / tf
    # the bare tank equations, integrated on their own (stiff at the start, when the tank is nearly empty)
    f = lambda t, y: tank_rates(y[0], y[1], mdot, Tl, 0.0, Qdot)
    sol = solve_ivp(f, (0.0, tf), [1e-9, Tl], method="Radau", rtol=1e-9, atol=1e-12)
    m, T = sol.y[:, -1]
    return [_check("Exam II sample 1: final temperature (K)", T2, T, 1e-3),
            _check("Exam II sample 1: final pressure (kPa)", P2, pressure(m, T, V), 1e-3)]


def compressor_point():
    """Compressor alone at the cut-out pressure ratio, against a hand calculation."""
    c = BASE
    T2s = c.T_amb * (c.P_high / c.P_amb) ** ((K - 1) / K)
    T2 = c.T_amb + (T2s - c.T_amb) / c.eta_c
    _, T2_sim, W_sim = compressor(c.P_amb, c.T_amb, c.P_high, c.mdot_c, c.eta_c)
    return [_check("Compressor discharge temperature at cut-out (K)", T2, T2_sim, 2e-4),
            _check("Compressor power at cut-out (kW)", c.mdot_c * CP * (T2 - c.T_amb), W_sim, 2e-4)]


def _cycling_case():
    """A hard case for the solver: lossy tank, tool cycling on and off, several switch events."""
    c = replace(BASE, UA=0.004, mdot_tool=0.005)
    sched = lambda t, c: replace(c, tool_open=(t > 500 and (t // 120) % 2 == 0))
    return c, sched


def conservation():
    """Mass and energy residuals over a 30 min cycling run, relative to the amounts that moved."""
    c, sched = _cycling_case()
    s, _ = run(c, 1800.0, dt=2.0, schedule=sched)
    b = balances(s, c)
    return [dict(name="Cycling run: mass residual / mass delivered", expected=0.0, got=b["mass_rel"],
                 rel_err=b["mass_rel"], tol=1e-3, ok=b["mass_rel"] <= 1e-3),
            dict(name="Cycling run: energy residual / energy in", expected=0.0, got=b["energy_rel"],
                 rel_err=b["energy_rel"], tol=1e-3, ok=b["energy_rel"] <= 1e-3)]


def solver_independence():
    """The answer must not depend on the solver: a tolerance 10^4 times tighter (rtol 1e-6 against 1e-10), and
    fixed-step Euler. Across switch events the Euler error is not a clean first-order trend, because the final
    state depends on where the run ends in the switch cycle; the compressor work is the steadier measure."""
    c, sched = _cycling_case()
    ref, _ = run(c, 1800.0, dt=2.0, schedule=sched, rtol=1e-10, atol=1e-12)
    loose, _ = run(c, 1800.0, dt=2.0, schedule=sched, rtol=1e-6, atol=1e-8)
    Pref = pressure(ref.m, ref.T, c.V)
    out = [_check("Final pressure, rtol 1e-6 vs 1e-10 (kPa)", Pref, pressure(loose.m, loose.T, c.V), 1e-3)]
    for h, tol in ((0.08, 4e-3), (0.02, 1e-3)):      # first-order method: the error falls with h
        e, _ = run(c, 1800.0, dt=2.0, schedule=sched, euler_h=h)
        out.append(_check(f"Final pressure, Euler h = {h} s vs RK45 (kPa)", Pref, pressure(e.m, e.T, c.V), tol))
        out.append(_check(f"Compressor work, Euler h = {h} s vs RK45 (kJ)", ref.W_c, e.W_c, tol))
    return out


def all_checks():
    out = []
    for f in (insulated_fill, isothermal_fill, large_UA_limit, evacuated_tank, midterm2_sample1,
              compressor_point, conservation, solver_independence):
        out += f()
    return out


# --------------------------------------------------------------------------- Build-mode parts
BUILD_BALANCE_TOL = 1e-9    # relative mass and energy residual of the Build-mode conservation run
TWO_STAGE = replace(BASE, stages=2, eta_c=0.80, intercooler_on=True, T_ic_set=303.15)   # intercooler to 30 C


def two_stage_point():
    """Two stages at the cut-out pressure, by hand: the isentropic relation T_s/T_in = (P_out/P_in)^((k-1)/k)
    and the efficiency T_out = T_in + (T_s - T_in)/eta applied to each stage, with P_i = sqrt(P_1*P_2) (equal
    pressure ratios, a design rule) and the intercooler bringing the air to min(T_a, 30 C) between them. The
    work per kg is the sum of cp*(T_out - T_in) over the stages."""
    c, a = TWO_STAGE, (K - 1.0) / K
    P1, P2, T1 = c.P_amb, c.P_high, c.T_amb
    P_i = math.sqrt(P1 * P2)
    T_a = T1 + T1 * ((P_i / P1) ** a - 1.0) / c.eta_c
    T_b = min(T_a, c.T_ic_set)
    T_2 = T_b + T_b * ((P2 / P_i) ** a - 1.0) / c.eta_c
    w = CP * (T_a - T1) + CP * (T_2 - T_b)
    got = compression(P2, c.mdot_c, c)
    head = "Two stages at 900 kPa, intercooler to 30 °C"
    return [_check(f"{head}: stage 1 discharge temperature (K)", T_a, got["stages"][0]["T_out"], 1e-12),
            _check(f"{head}: stage 2 discharge temperature (K)", T_2, got["T2"], 1e-12),
            _check(f"{head}: total work per kg (kJ/kg)", w, got["W"] / c.mdot_c, 1e-12),
            _check(f"{head}: intercooler heat per kg (kJ/kg)", CP * (T_a - T_b), got["Q_ic"] / c.mdot_c, 1e-12)]


def two_stage_equal_work():
    """Equal pressure ratios with intercooling back to the intake temperature: both stages start at T_1 and
    have the same ratio sqrt(P2/P1), so each does w = cp*T1*((P2/P1)^((k-1)/(2k)) - 1)/eta."""
    c = replace(TWO_STAGE, T_ic_set=TWO_STAGE.T_amb)
    w = CP * c.T_amb * ((c.P_high / c.P_amb) ** ((K - 1.0) / (2.0 * K)) - 1.0) / c.eta_c
    st = compression(c.P_high, c.mdot_c, c)["stages"]
    head = "Two stages, intercooled to the intake temperature"
    return [_check(f"{head}: stage 1 work per kg (kJ/kg)", w, st[0]["W"] / c.mdot_c, 1e-12),
            _check(f"{head}: stage 2 work per kg (kJ/kg)", w, st[1]["W"] / c.mdot_c, 1e-12)]


def two_tanks():
    """Two tanks joined by a short pipe of large bore are one control volume: 200 L bare + 100 L finned must
    fill exactly like one 300 L tank whose UA is the sum of the two walls' U*A (a check of the plan-to-engine
    mapping, which sums them; it holds by construction)."""
    plan = catalog.Plan(tanks=(("t200", "bare"), ("t100", "finned")))
    two = plan.controls(BASE)
    UA = (catalog.U_WALL["bare"] * catalog.tank_area(0.200) + catalog.U_WALL["finned"] * catalog.tank_area(0.100))
    one = replace(two, V=0.300, UA=UA)
    a, b = _fill(one), _fill(two)
    head = "Two tanks (200 L bare + 100 L finned) against one 300 L tank"
    return [_check(f"{head}: time to cut-out (s)", a.switch_log[-1][0], b.switch_log[-1][0], 1e-12),
            _check(f"{head}: tank temperature at cut-out (K)", a.T, b.T, 1e-12)]


def regulator():
    """The regulator is a throttle: constant enthalpy, so the air leaves at the tank temperature (h = cp*T), and
    the tool sees min(P_tank, P_set). Below its minimum pressure a tool follows the tool flow rule:
    mdot = demand*(P - P_room)/(P_min - P_room). Spray gun (3.0 g/s, 400 kPa), tank at 800 kPa and 320 K."""
    gun = catalog.tool_type("spray_gun")
    plan = catalog.Plan(regulator=True, tools=("spray_gun",))
    c = replace(plan.controls(BASE, tools_open=[True]), P_reg=500.0)
    s = initial_state(c, P0=800.0, T0=320.0)
    q = snapshot(s, c)
    # rates of [m, T, W_c, Q_ac, Q_loss, m_in, m_tool, m_relief, E_out, t_starved] with the compressor off
    rates = _rhs(c, False)(0.0, [s.m, s.T] + [0.0] * 8)
    T_exit = rates[8] / (rates[6] + rates[7]) / CP           # enthalpy carried out per kg, as a temperature
    low = replace(c, P_reg=350.0)
    q_low = snapshot(s, low)
    q_tank = snapshot(initial_state(c, P0=300.0, T0=320.0), c)
    head = "Regulator set to 500 kPa, tank at 800 kPa"
    return [_check(f"{head}: pressure at the tool (kPa)", 500.0, q["P_supply"], 1e-12),
            _check(f"{head}: exit temperature = tank temperature (K)", 320.0, T_exit, 1e-12),
            _check(f"{head}: tool flow = its demand (kg/s)", gun.demand, q["mdot_tool"], 1e-12),
            _check("Regulator set to 350 kPa, below the tool's 400 kPa: tool flow (kg/s)",
                   gun.demand * (350.0 - c.P_amb) / (gun.P_min - c.P_amb), q_low["mdot_tool"], 1e-12),
            _check("Regulator set to 500 kPa, tank at 300 kPa: pressure at the tool (kPa)", 300.0,
                   q_tank["P_supply"], 1e-12)]


def regulated_discharge():
    """A real check of the regulator's exit stream: the insulated 200 L tank, compressor off, at 800 kPa and
    320 K, feeds the spray gun (3.0 g/s, 400 kPa) through the regulator set to 500 kPa for 60 s. The tank stays
    above the set pressure, so the gun draws its full demand and m2 = m1 - mdot*t. If the regulator passes the
    air on at the tank's enthalpy (a throttle, h = cp*T_tank), the tank's energy equation (Sec. 4.2, Eq. 4.7)
    with only that exit flow and constant specific heats is m*cv*dT = R*T*dm, so T2/T1 = (m2/m1)^(k-1): the air
    left in the tank expands isentropically (Sec. 6.6, Eq. 6.24, the volume form at fixed V). Any other exit enthalpy moves T2 off it."""
    gun = catalog.tool_type("spray_gun")
    plan = catalog.Plan(regulator=True, tools=("spray_gun",))
    c = replace(plan.controls(replace(BASE, run=False), tools_open=[True]), P_reg=500.0, UA=0.0)
    t, T1 = 60.0, 320.0
    m1 = mass(800.0, T1, c.V)
    m2 = m1 - gun.demand * t
    T2 = T1 * (m2 / m1) ** (K - 1.0)
    s = advance(initial_state(c, P0=800.0, T0=T1), c, t)
    head = "Regulated discharge, 60 s at 3.0 g/s from 800 kPa"
    return [_check(f"{head}: tank temperature (K)", T2, s.T, 1e-9),
            _check(f"{head}: tank pressure (kPa)", m2 * R * T2 / c.V, pressure(s.m, s.T, c.V), 1e-9)]


def build_conservation(**solver):
    """Mass and energy residuals over 30 min of a Build-mode plant: two stages with the standard intercooler,
    200 L bare + 100 L finned tanks, a regulator at 500 kPa and three tools cycling on different periods.

    The tolerance BUILD_BALANCE_TOL is tight enough to tell methods apart: RK45 leaves residuals near 1e-15,
    while fixed-step Euler (solver=dict(euler_h=0.5)) leaves an energy residual far above it (pinned by
    tests/test_build_mode.py). `solver` is passed to plant.run for that negative control."""
    plan = catalog.Plan(stages=2, intercooler="std", tanks=(("t200", "bare"), ("t100", "finned")), regulator=True,
                        tools=("impact_wrench", "spray_gun", "die_grinder"))
    c = replace(plan.controls(replace(BASE, P_low=650.0, P_high=850.0)), P_reg=500.0)

    def sched(t, c):
        opened = [t > 120 and (t // 90) % 2 == 0, t > 300 and (t // 150) % 2 == 1, t > 600 and (t // 60) % 3 == 0]
        return plan.controls(c, tools_open=opened)
    s, _ = run(c, 1800.0, dt=2.0, schedule=sched, **solver)
    b = balances(s, c)
    return [dict(name="Build-mode cycling run, three tools: mass residual / mass delivered", expected=0.0,
                 got=b["mass_rel"], rel_err=b["mass_rel"], tol=BUILD_BALANCE_TOL,
                 ok=b["mass_rel"] <= BUILD_BALANCE_TOL),
            dict(name="Build-mode cycling run, three tools: energy residual / energy in", expected=0.0,
                 got=b["energy_rel"], rel_err=b["energy_rel"], tol=BUILD_BALANCE_TOL,
                 ok=b["energy_rel"] <= BUILD_BALANCE_TOL)]


def build_mode_checks():
    out = []
    for f in (two_stage_point, two_stage_equal_work, two_tanks, regulator, regulated_discharge,
              build_conservation):
        out += f()
    return out


def every_check():
    """all_checks() followed by build_mode_checks()."""
    return all_checks() + build_mode_checks()


if __name__ == "__main__":
    checks = every_check()
    for r in checks:
        print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['name']:<58s} expected {r['expected']:<12.6g} "
              f"got {r['got']:<12.6g} err {r['rel_err']:.2e} (tol {r['tol']:.0e})")
    print(f"\n{sum(r['ok'] for r in checks)} of {len(checks)} checks passed")
    raise SystemExit(0 if all(r["ok"] for r in checks) else 1)
