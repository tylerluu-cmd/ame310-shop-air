"""Histories of the base plant: tank temperature, mass and the running energy balance over one run.

The run is the Part F run of steady_transient (the base plant filled from room conditions, then a steady
2.0 g/s tool from 600 s, for 30 min), stepped the same way (plant.advance over 1 s steps with the same tool
schedule), so its states are the same numbers. This module also keeps the running totals the engine
integrates, which the Part F block does not store:
    mass:    m - m0 = m_in - m_tool - m_relief
    energy:  W_c + m_in*h1 = (U - U0) + Q_ac + Q_loss + E_out
with h = cp*T and u = cv*T for the ideal gas with constant specific heats (enthalpy and internal energy
measured from 0 K, the engine's convention), and Q_loss the tank's heat loss to the room (a modelling
assumption: proportional to T - T_room with an assumed overall coefficient UA).
"""
import numpy as np
from matplotlib.patches import Patch

from airlab.plant import advance, balances, initial_state, snapshot

from . import steady_transient as partf
from .common import COOL, GREY, HOT, INK, TEAL, WARM, C, base_controls, describe, end_label, figure, save

RECORD_EVERY = 5         # keep every 5th 1 s step in results.json (the figures need no finer sampling)


def study() -> dict:
    c0 = base_controls(mdot_tool=partf.TOOL_DEMAND)
    c = c0
    s = initial_state(c0)
    rows = []

    def record(s, c):
        q = snapshot(s, c)
        b = balances(s, c)
        rows.append(dict(t_s=s.t, P_kPa=q["P"], T_K=s.T, T2_K=q["T2"], T3_K=q["T3"], comp_on=float(s.comp_on),
                         m_kg=s.m, m_in_kg=s.m_in, m_tool_kg=s.m_tool, m_relief_kg=s.m_relief, W_c_kJ=s.W_c,
                         Q_ac_kJ=s.Q_ac, Q_loss_kJ=s.Q_loss, E_out_kJ=s.E_out, dU_kJ=b["dU"], E_in_kJ=b["E_in"],
                         energy_residual_kJ=b["energy_res"], mass_residual_kg=b["mass_res"],
                         energy_residual_rel=b["energy_rel"], mass_residual_rel=b["mass_rel"]))

    step = 0
    record(s, c)
    while s.t < partf.DURATION - 1e-9:                 # the stepping of plant.run, as the Part F run uses it
        c = partf.schedule(s.t, c)
        s = advance(s, c, min(partf.DT, partf.DURATION - s.t))
        step += 1
        if step % RECORD_EVERY == 0:
            record(s, c)
    series = {k: [r[k] for r in rows] for k in rows[0]}
    U0 = s.U0
    b = balances(s, c)
    return dict(
        title="Base plant over one run: tank temperature, mass and the running energy balance",
        question="How do the temperatures, the stored mass and the energy terms of the base plant evolve over "
                 "one fill and the cycling that follows once the tool opens?",
        fixed=dict(base=describe(c0), duration_s=partf.DURATION, tool_open_from_s=partf.TOOL_OPEN_AT,
                   tool_demand_kg_per_s=partf.TOOL_DEMAND, step_s=partf.DT, recorded_every_s=RECORD_EVERY * partf.DT,
                   same_run_as="steady_vs_transient"),
        series=series,
        headline=dict(
            T_tank_max_C=C(max(series["T_K"])), T2_max_running_sampled_C=C(max(T2 for T2, on in zip(series["T2_K"], series["comp_on"]) if on)),
            m_start_kg=series["m_kg"][0], m_end_kg=s.m, m_in_kg=s.m_in, m_tool_kg=s.m_tool, m_relief_kg=s.m_relief,
            W_c_kJ=s.W_c, intake_enthalpy_kJ=b["E_in"] - s.W_c, Q_ac_kJ=s.Q_ac, Q_loss_kJ=s.Q_loss,
            E_out_kJ=s.E_out, dU_kJ=b["dU"], U0_kJ=U0, starts=s.starts,
            max_mass_residual_rel=max(series["mass_residual_rel"]),
            max_energy_residual_rel=max(series["energy_residual_rel"])),
        reference=("Energy terms are totals since the start of the run. h1 = cp*T_room is the enthalpy of the "
                   "intake air and u = cv*T the tank air's internal energy, both measured from 0 K; the energy "
                   "balance holds for any common reference because the mass balance holds."),
    )


def check_same_run(res, part_f) -> dict:
    """The recorded states must equal the Part F run's states at the same times (same stepping)."""
    sr = part_f["series"]
    idx = [int(round(t / partf.DT)) for t in res["series"]["t_s"]]
    dP = max(abs(p - sr["P_kPa"][i]) for p, i in zip(res["series"]["P_kPa"], idx))
    dT = max(abs(T - sr["T_K"][i]) for T, i in zip(res["series"]["T_K"], idx))
    dm = max(abs(m - sr["m_kg"][i]) for m, i in zip(res["series"]["m_kg"], idx))
    return dict(max_abs_diff_P_kPa=dP, max_abs_diff_T_K=dT, max_abs_diff_m_kg=dm, identical=dP == dT == dm == 0.0)


def _minutes(res):
    return np.asarray(res["series"]["t_s"]) / 60.0


def _tool_line(ax, res):
    ax.axvline(res["fixed"]["tool_open_from_s"] / 60.0, color=GREY, ls=":", lw=1.2, zorder=1)


def plot_temperature(res) -> str:
    sr, t = res["series"], _minutes(res)
    on = np.asarray(sr["comp_on"]) > 0
    T2 = np.where(on, C(np.asarray(sr["T2_K"])), np.nan)       # discharge drawn only while the compressor runs
    T3 = np.where(on, C(np.asarray(sr["T3_K"])), np.nan)
    T = C(np.asarray(sr["T_K"]))
    Tr = C(res["fixed"]["base"]["T_room_K"])
    fig, a = figure(2.5)
    a.plot(t, T2, color=HOT, lw=2.0)
    a.plot(t, T3, color=WARM, lw=2.0, ls="--")
    a.plot(t, T, color=INK, lw=2.4)
    a.axhline(Tr, color=COOL, lw=1.4, ls="--")
    _tool_line(a, res)
    i2 = int(np.nanargmax(T2))
    end_label(a, t[i2], T2[i2], "compressor discharge T2 (gaps: compressor off)", dx=-4, dy=6, ha="right",
              va="bottom")
    end_label(a, t[-1], np.nanmax(T3), "aftercooler exit T3", dx=-2, dy=5, ha="right", va="bottom")
    iT = int(np.argmax(T))
    i = int(np.searchsorted(t, 0.4 * t[iT]))
    a.annotate("tank air T", (t[i], T[i]), xytext=(t[i], T[i] + 50), ha="center", fontsize=8, color=INK,
               arrowprops=dict(arrowstyle="-", color=INK, lw=0.8))
    end_label(a, t[i], Tr, f"room, {Tr:.0f} °C", dx=0, dy=-3, ha="center", va="top")   # below the tank line
    end_label(a, res["fixed"]["tool_open_from_s"] / 60.0, 0.55 * np.nanmax(T2), "tool opens", dx=4)
    a.set_ylim(-28, np.nanmax(T2) * 1.15)            # room below 0 for the room label
    a.set_xlim(0, t[-1])
    a.set_xlabel("Time (min)")
    a.set_ylabel("Temperature (°C)")
    a.set_title("Base plant temperatures: fill, then the tool from 10 min (the Part F run)")
    return save(fig, "base_temperature.png")


def plot_mass(res) -> str:
    sr, t = res["series"], _minutes(res)
    fig, a = figure(2.5)
    a.plot(t, sr["m_in_kg"], color=TEAL, lw=2.0, ls="--")
    a.plot(t, sr["m_tool_kg"], color=COOL, lw=2.0, ls=(0, (1, 1.2)))
    a.plot(t, sr["m_kg"], color=INK, lw=2.4)
    _tool_line(a, res)
    end_label(a, t[-1], sr["m_in_kg"][-1], "delivered by the compressor (total)", dx=-2, dy=6, ha="right",
              va="bottom")
    end_label(a, t[-1], sr["m_tool_kg"][-1], "used by the tool (total)", dx=-4, dy=-2, ha="right", va="bottom")
    i = len(t) // 7
    end_label(a, t[i], sr["m_kg"][i], "in the tank", dx=-6, dy=6, ha="right", va="bottom")
    end_label(a, res["fixed"]["tool_open_from_s"] / 60.0, 0.2 * max(sr["m_in_kg"]), "tool opens", dx=4)
    a.set_xlim(0, t[-1])
    a.set_ylim(0, max(sr["m_in_kg"]) * 1.12)
    a.set_xlabel("Time (min)")
    a.set_ylabel("Mass (kg)")
    a.set_title("Mass: tank contents = start + delivered - used (no air vented)")
    return save(fig, "base_mass.png")


def plot_energy(res) -> str:
    sr, t = res["series"], _minutes(res)
    fig, (a, b) = figure(3.5, 2, 1, sharex=True, gridspec_kw=dict(height_ratios=(2.2, 1)))
    parts = (("dU_kJ", "change in tank internal energy", INK),
             ("Q_ac_kJ", "heat out of the aftercooler", WARM),
             ("Q_loss_kJ", "heat lost by the tank (assumed UA)", TEAL),
             ("E_out_kJ", "enthalpy carried out to the tool", COOL))
    a.stackplot(t, *[sr[k] for k, _, _ in parts], colors=[col for _, _, col in parts], alpha=0.85,
                edgecolor="white", linewidth=0.8)
    a.plot(t, sr["E_in_kJ"], color=HOT, lw=2.2, ls="--")
    end_label(a, t[-1], sr["E_in_kJ"][-1], "in: shaft work + enthalpy of the intake air", dx=-2, dy=6, ha="right",
              va="bottom")
    # The bands slope and some are thin, so a label inside one would cross its edges; a key in the empty
    # upper left names them instead, top band first, in the stacking order.
    a.legend(handles=[Patch(color=col, alpha=0.85, label=name) for _, name, col in reversed(parts)],
             loc="upper left", fontsize=8, handlelength=1.4, frameon=True, facecolor="white", edgecolor="none",
             framealpha=1.0)
    _tool_line(a, res)
    a.set_ylabel("Energy since the start (kJ)")
    a.set_title("Energy balance: what went in (red dashed) and where it went (stacked)")
    a.set_ylim(0, max(sr["E_in_kJ"]) * 1.12)

    floor = 1e-17
    for key, color, ls, label, dy in (("mass_residual_rel", INK, "-", "mass", 5),
                                      ("energy_residual_rel", HOT, "--", "energy", -5)):
        y = np.maximum(np.asarray(sr[key]), floor)
        b.plot(t[1:], y[1:], color=color, ls=ls, lw=1.4)
        end_label(b, t[-1], y[-1], label, dy=dy)
    b.set_yscale("log")
    b.set_ylim(floor / 3, 1e-12)
    b.set_xlim(0, t[-1] * 1.08)
    b.set_ylabel("|residual| /\namount moved")
    b.set_xlabel(f"Time (min); exact zeros drawn at {floor:g}")
    b.set_title("Residual of each balance (relative)")
    return save(fig, "base_energy_balance.png")


def plot(res) -> list:
    return [plot_temperature(res), plot_mass(res), plot_energy(res)]
