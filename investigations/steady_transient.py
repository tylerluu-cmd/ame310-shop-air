"""Part F comparison: the steady-flow devices against the transient tank, over one run of the base plant.

The compressor and the aftercooler are steady-state, steady-flow control volumes: at every instant the mass
flow in equals the mass flow out and the energy rates balance with nothing stored,
    W_c + mdot*h1 = mdot*h3 + Q_ac.
Their operating point still drifts, because the pressure they discharge into is the tank's. The tank is a
transient control volume: its mass and internal energy change,
    dm/dt = mdot_in - mdot_out,   dU/dt = mdot_in*h3 - mdot_out*h - Q_loss.
The run fills the tank from room conditions, then opens the tool at a steady demand, so the compressor cycles.
"""
from dataclasses import replace

import numpy as np

from airlab.plant import balances, run
from airlab.properties import CP, CV

from .common import (COOL, HOT, INK, TEAL, WARM, GREY, base_controls, describe, figure, save)

DURATION = 1800.0        # s
TOOL_OPEN_AT = 600.0     # s, after the first cut-out of the base plant
TOOL_DEMAND = 0.0020     # kg/s, steady; below the compressor's 3 g/s so the compressor cycles
DT = 1.0                 # s between recorded samples


def schedule(t, c):
    """The tool is closed until TOOL_OPEN_AT and open from then on."""
    return replace(c, tool_open=t >= TOOL_OPEN_AT - 1e-9)


def study() -> dict:
    c0 = base_controls(mdot_tool=TOOL_DEMAND)
    s, h = run(c0, DURATION, dt=DT, schedule=schedule)
    c_end = schedule(s.t, c0)
    T1 = c0.T_amb
    mdot = h["mdot_c"]
    # steady-flow devices, at each sample: energy in minus energy out (nothing may be stored)
    device_res = h["W_c"] + mdot * CP * T1 - mdot * CP * h["T3"] - h["Q_ac"]
    # transient tank, at each sample
    dm_dt = mdot - h["mdot_tool"]
    dU_dt = mdot * CP * h["T3"] - h["mdot_tool"] * CP * h["T"] - h["Q_loss"]
    U = h["m"] * CV * h["T"]
    dU_integral = float(np.trapezoid(dU_dt, h["t"]))
    bal = balances(s, c_end)
    on = mdot > 0
    return dict(
        title="Steady-flow devices against the transient tank",
        question=("Over one run, how do the compressor and aftercooler (steady flow) and the tank (transient) "
                  "differ in what they store, and how does the steady devices' operating point follow the tank?"),
        fixed=dict(base=describe(c0), duration_s=DURATION, tool_open_from_s=TOOL_OPEN_AT,
                   tool_demand_kg_per_s=TOOL_DEMAND, sample_interval_s=DT),
        series=dict(t_s=h["t"], P_kPa=h["P"], T_K=h["T"], m_kg=h["m"], comp_on=h["comp_on"],
                    mdot_c_kg_per_s=mdot, mdot_tool_kg_per_s=h["mdot_tool"], W_c_kW=h["W_c"], T2_K=h["T2"],
                    T3_K=h["T3"], Q_ac_kW=h["Q_ac"], Q_loss_kW=h["Q_loss"], device_energy_residual_kW=device_res,
                    tank_dm_dt_kg_per_s=dm_dt, tank_dU_dt_kW=dU_dt),
        headline=dict(
            device_energy_residual_max_abs_kW=float(np.max(np.abs(device_res))),
            tank_dm_dt_range_g_per_s=[1000 * float(dm_dt.min()), 1000 * float(dm_dt.max())],
            tank_dU_dt_range_kW=[float(dU_dt.min()), float(dU_dt.max())],
            W_c_running_range_kW=[float(h["W_c"][on].min()), float(h["W_c"][on].max())],
            T2_running_range_C=[float(h["T2"][on].min()) - 273.15, float(h["T2"][on].max()) - 273.15],
            starts=s.starts,
            totals_kJ=dict(W_c=s.W_c, Q_ac=s.Q_ac, Q_loss=s.Q_loss, E_out_tool=s.E_out, dU_tank=bal["dU"],
                           E_in_with_intake_air=bal["E_in"]),
            totals_kg=dict(m_in=s.m_in, m_tool=s.m_tool, dm_tank=s.m - s.m0),
            mass_residual_rel=bal["mass_rel"], energy_residual_rel=bal["energy_rel"]),
        cross_check=dict(
            tank_storage_rate_integrated_kJ=dU_integral, tank_U_change_kJ=float(U[-1] - U[0]),
            rel_diff=(dU_integral - float(U[-1] - U[0])) / abs(float(U[-1] - U[0])),
            hand_argument=("Integrating the tank's dU/dt over the run (trapezoidal rule on the 1 s samples) must "
                           "give the change in m*cv*T between the first and last sample; the small difference is "
                           "the quadrature error at the switch instants.")),
    )


def plot(res) -> str:
    sr = res["series"]
    t = np.asarray(sr["t_s"]) / 60.0
    fig, (a, b, c) = figure(7.2, 3, 1, sharex=True)

    a.plot(t, 1000 * np.asarray(sr["tank_dm_dt_kg_per_s"]), color=HOT, lw=1.4, zorder=2)
    a.plot(t, 1000 * np.asarray(sr["mdot_tool_kg_per_s"]), color=COOL, lw=2.0, ls="--", zorder=3)
    a.plot(t, 1000 * np.asarray(sr["mdot_c_kg_per_s"]), color=INK, lw=2.4, ls=(0, (1, 1.2)), zorder=4)
    a.axhline(0, color=GREY, lw=0.8)
    a.annotate("through compressor and aftercooler (in = out, steady)", (t[0], 3.0), xytext=(2, 4),
               textcoords="offset points", va="bottom", fontsize=8, color=INK)
    a.annotate("tank dm/dt while filling", (t[60], 1.5), xytext=(0, 0), textcoords="offset points", va="center",
               fontsize=8, color=INK)
    a.annotate("tool", (t[660], 2.0), xytext=(2, 3), textcoords="offset points", va="bottom", fontsize=8,
               color=INK)
    a.annotate("tank dm/dt (transient)", (t[-1], -2.6), ha="right", fontsize=8, color=INK)
    a.set_ylabel("Mass flow (g/s)")
    a.set_ylim(-3.2, 4.2)
    a.set_title("Mass: the devices pass it through; the tank stores it")

    b.plot(t, sr["W_c_kW"], color=INK, lw=2.0)
    b.plot(t, sr["Q_ac_kW"], color=WARM, lw=1.8, ls="--")
    b.plot(t, sr["tank_dU_dt_kW"], color=HOT, lw=1.6)
    b.plot(t, sr["Q_loss_kW"], color=TEAL, lw=1.6, ls=":")
    b.axhline(0, color=GREY, lw=0.8)
    b.set_ylim(-0.85, 1.1)
    for key, i, text, dy in (("W_c_kW", 1700, "compressor work", 5), ("Q_ac_kW", 1700, "aftercooler heat out", -5),
                             ("tank_dU_dt_kW", 60, "tank dU/dt", 6), ("Q_loss_kW", 180, "tank heat loss", -4)):
        b.annotate(text, (t[i], sr[key][i]), xytext=(0, dy), textcoords="offset points", fontsize=8, color=INK,
                   va="bottom" if dy > 0 else "top")
    b.set_ylabel("Energy rate (kW)")
    b.set_title("Energy: the devices store none; the tank's internal energy rises and falls")

    c.plot(t, sr["P_kPa"], color=INK, lw=2.0)
    for p in (res["fixed"]["base"]["P_low_kPa"], res["fixed"]["base"]["P_high_kPa"]):
        c.axhline(p, color=GREY, ls="--", lw=1.0)
    c.axvline(res["fixed"]["tool_open_from_s"] / 60.0, color=COOL, ls=":", lw=1.2)
    c.annotate("tool opens", (res["fixed"]["tool_open_from_s"] / 60.0, 300), xytext=(4, 0),
               textcoords="offset points", fontsize=8, color=INK)
    c.set_ylabel("Tank pressure\n(kPa abs)")
    c.set_xlabel("Time (min)")
    c.set_title("The tank's pressure sets the devices' operating point (switch band dashed)")
    return save(fig, "partF_steady_vs_transient.png")
