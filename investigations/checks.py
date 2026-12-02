"""Validation: the airlab.validation table, a closed-form comparison figure and the conservation residuals.

The table is airlab.validation.all_checks() unchanged. The figure shows two fills whose pressure has a
closed form that is linear in time:
    tank held at room temperature:          dP/dt = mdot*R*T_room/V
    insulated tank, constant inlet T_in:    dP/dt = k*mdot*R*T_in/V
(the second from d(m*cv*T)/dt = mdot*cp*T_in with m*cv*T = cv*P*V/R). The residual figure follows the mass
and energy balances slice by slice through the same cycling run that airlab.validation checks at its end.
"""
import math
from dataclasses import replace

import numpy as np

from airlab import validation
from airlab.plant import advance, balances, initial_state, run
from airlab.properties import K, R

from .common import COOL, GREY, HOT, INK, TEAL, WIDTH_IN, describe, end_label, figure, plt, save, style

RESIDUAL_DT = 2.0          # s per slice, the output interval airlab.validation uses for the same run
RESIDUAL_T = 1800.0        # s
FLOOR = 1e-17              # plotted in place of an exact zero on the log axes


def _rows(checks) -> list:
    return [dict(name=r["name"], expected=float(r["expected"]), got=float(r["got"]), rel_err=float(r["rel_err"]),
                 tol=float(r["tol"]), passed=bool(r["ok"])) for r in checks]


def table() -> list:
    """airlab.validation.all_checks(): the checks of the original plant."""
    return _rows(validation.all_checks())


def build_table() -> list:
    """airlab.validation.build_mode_checks(): the checks of the Build-mode parts."""
    return _rows(validation.build_mode_checks())


def cycling_tool_periods() -> list:
    """The open periods of the tool in the validation's cycling run, read from its schedule at the start of each
    slice (the schedule is applied once per slice): [start s, end s] for each period."""
    c, sched = validation._cycling_case()
    periods, t, prev = [], 0.0, False
    while t < RESIDUAL_T - 1e-9:
        now = sched(t, c).tool_open
        if now and not prev:
            periods.append([t, None])
        elif prev and not now:
            periods[-1][1] = t
        prev, t = now, t + RESIDUAL_DT
    if prev:
        periods[-1][1] = RESIDUAL_T
    return periods


def euler_step_ratios(rows) -> dict:
    """How much the explicit-Euler errors fall for the 4 times smaller step (a first-order method gives about 4
    on a smooth problem). Read from the validation table, so it uses the same runs."""
    def err(quantity, h):
        return next(r["rel_err"] for r in rows if r["name"].startswith(f"{quantity}, Euler h = {h}"))
    p = err("Final pressure", "0.08") / err("Final pressure", "0.02")
    w = err("Compressor work", "0.08") / err("Compressor work", "0.02")
    return dict(
        final_pressure=p, compressor_work=w, step_ratio=4.0,
        note=(f"For a 4 times smaller step the compressor-work error falls {w:.1f} times and the final-pressure "
              f"error {p:.0f} times. A first-order method on a smooth problem would cut the error about 4 times; "
              "the cycling run crosses pressure-switch events, so these errors are not a clean first-order trend "
              "(airlab.validation.solver_independence). The fall shows that the Euler runs approach the RK45 "
              "answer, not the order of the method."))


def linear_fills() -> dict:
    """The two closed-form fills of the validation, sampled every 10 s, against their straight lines."""
    base = validation.BASE
    cases = {}
    for key, c, slope in (
            ("isothermal", replace(base, UA=math.inf), base.mdot_c * R * base.T_amb / base.V),
            ("insulated", replace(base, UA=0.0, T3_set=base.T_amb), K * base.mdot_c * R * base.T_amb / base.V)):
        s, h = run(c, 3600.0, dt=10.0, until=lambda s, q: s.starts >= 1 and not s.comp_on)
        on = h["comp_on"] > 0
        t, P = h["t"][on], h["P"][on]
        P_line = c.P_amb + slope * t
        cases[key] = dict(conditions=describe(c), slope_kPa_per_s=slope, t_s=t, P_sim_kPa=P,
                          P_closed_form_kPa=P_line,
                          max_rel_diff=float(np.max(np.abs(P - P_line) / P_line)))
    return cases


def residual_history() -> dict:
    """Mass and energy residuals after every slice of the validation's cycling run (lossy tank, tool cycling)."""
    c, sched = validation._cycling_case()       # the exact case airlab.validation.conservation() checks
    s = initial_state(c)
    t, mass_rel, energy_rel, mass_abs, energy_abs = [], [], [], [], []
    while s.t < RESIDUAL_T - 1e-9:
        ci = sched(s.t, c)
        s = advance(s, ci, RESIDUAL_DT)
        b = balances(s, ci)
        t.append(s.t)
        mass_rel.append(b["mass_rel"])
        energy_rel.append(b["energy_rel"])
        mass_abs.append(b["mass_res"])
        energy_abs.append(b["energy_res"])
    return dict(conditions=describe(c), slice_s=RESIDUAL_DT, duration_s=RESIDUAL_T, starts=s.starts, t_s=t,
                mass_residual_rel=mass_rel, energy_residual_rel=energy_rel, mass_residual_kg=mass_abs,
                energy_residual_kJ=energy_abs,
                max_mass_residual_rel=max(mass_rel), max_energy_residual_rel=max(energy_rel),
                final=dict(m_in_kg=s.m_in, m_tool_kg=s.m_tool, m_relief_kg=s.m_relief, W_c_kJ=s.W_c,
                           Q_ac_kJ=s.Q_ac, Q_loss_kJ=s.Q_loss, E_out_kJ=s.E_out,
                           **{k: v for k, v in balances(s, sched(s.t, c)).items()}),
                tolerance_rel=next(r["tol"] for r in validation.conservation()))


def plot_validation(rows, fills) -> str:
    style()
    fig = plt.figure(figsize=(WIDTH_IN, 7.4), layout="constrained")
    top, bottom = fig.subfigures(2, 1, height_ratios=(1, 1.35))   # separate margins: long labels below only
    a, b = top.subplots(), bottom.subplots()
    T_in = fills["insulated"]["conditions"]["T3_set_K"] - 273.15
    for key, color, marker, label, ha, dx in (("isothermal", COOL, "o", "held at room temperature", "left", 8),
                                              ("insulated", HOT, "s", f"insulated, inlet at {T_in:.0f} °C", "right",
                                               -8)):
        f = fills[key]
        a.plot(f["t_s"], f["P_closed_form_kPa"], color=GREY, lw=1.4, zorder=1)
        a.plot(f["t_s"][::3], f["P_sim_kPa"][::3], color=color, marker=marker, ls="none", ms=4.5, zorder=2)
        end_label(a, f["t_s"][-1], f["P_sim_kPa"][-1], label, dx=dx, ha=ha)
    a.set_xlim(0, max(fills["isothermal"]["t_s"]) * 1.5)
    a.set_xlabel("Time (s)")
    a.set_ylabel("Tank pressure (kPa abs)")
    a.set_title("Simulated fills (markers) on the closed-form lines (grey)")

    _check_dots(b, rows, f"The {len(rows)} checks of the original plant (all_checks): "
                         f"{sum(r['passed'] for r in rows)} pass")
    return save(fig, "validation_closed_form.png")


def _check_dots(ax, rows, title):
    """One row per check: relative error (dot) against its tolerance (bar), on a log axis."""
    y = np.arange(len(rows))[::-1]
    errs = [max(r["rel_err"], FLOOR) for r in rows]
    ax.scatter(errs, y, color=[TEAL if r["passed"] else HOT for r in rows], s=22, zorder=3)
    ax.scatter([r["tol"] for r in rows], y, marker="|", color=INK, s=90, zorder=2)
    for yi, r, e in zip(y, rows, errs):
        ax.plot([e, r["tol"]], [yi, yi], color="#D5D5D5", lw=1.0, zorder=1)
    ax.set_xscale("log")
    ax.set_xlim(FLOOR / 3, 1)
    ax.set_yticks(y, [r["name"] for r in rows], fontsize=8)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel(f"Relative error (dot) and tolerance (bar)\nexact zeros drawn at {FLOOR:g}")
    ax.set_title(title, loc="right")


def plot_validation_build(rows) -> str:
    """The Build-mode checks (airlab.validation.build_mode_checks) in the same form."""
    fig, a = figure(0.42 * len(rows) + 1.4)
    wrapped = [dict(r, name=r["name"].replace(": ", ":\n", 1)) for r in rows]   # long names on two lines
    _check_dots(a, wrapped, f"The {len(rows)} Build-mode checks (build_mode_checks): "
                            f"{sum(r['passed'] for r in rows)} pass")
    return save(fig, "validation_build.png")


def plot_residuals(res) -> str:
    fig, a = figure(3.4)
    t = np.asarray(res["t_s"]) / 60.0
    for key, color, ls, label, dy in (("mass_residual_rel", INK, "-", "mass", 5),
                                      ("energy_residual_rel", HOT, "--", "energy", -5)):
        y = np.maximum(np.asarray(res[key]), FLOOR)
        a.plot(t, y, color=color, ls=ls, lw=1.4)
        end_label(a, t[-1], y[-1], label, dy=dy)
    a.axhline(res["tolerance_rel"], color=GREY, ls=":", lw=1.4)
    end_label(a, t[0], res["tolerance_rel"], f"tolerance {100 * res['tolerance_rel']:g} %", dx=0, dy=3, va="bottom")
    a.set_yscale("log")
    a.set_ylim(FLOOR / 3, 1e-1)
    a.set_xlim(0, t[-1] * 1.12)
    a.set_xlabel(f"Time (min); exact zeros drawn at {FLOOR:g}")
    a.set_ylabel("|residual| / amount moved")
    a.set_title(f"Conservation residuals after every {res['slice_s']:g} s slice of the cycling run")
    return save(fig, "validation_residuals.png")
