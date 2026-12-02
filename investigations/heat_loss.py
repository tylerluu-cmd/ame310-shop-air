"""Investigation 4: tank heat loss, from an insulated tank to one held at room temperature.

Only the tank's overall conductance to the room, UA (kW/K), changes. The tank loses heat to the room at a
rate proportional to the temperature difference, Q_loss = UA*(T - T_room), with an assumed overall coefficient
(a modelling assumption; as a pointer only, the textbook gives this form in Sec. 3.6, Eq. 3.24, p. 76). The U
values of the catalog walls are modelling assumptions too (airlab.catalog). The two ends have closed forms:
UA = 0 is the insulated fill, UA -> infinity holds the tank at room temperature. In between, the wall matters when the tank's thermal time constant
m*cv/UA is comparable with the fill time.
"""
import math
from dataclasses import replace

import numpy as np
from scipy.optimize import brentq

from airlab import catalog
from airlab.properties import CV

from .common import (COOL, GREY, HOT, INK, TEAL, BASE_BUILD, C, base_controls, describe, end_label, figure, fill,
                     insulated_fill, isothermal_fill_time, log_ticks, rel, save, STIFF_UA)

UA_SWEEP = tuple(float(v) for v in np.logspace(-4, 1, 11))   # kW/K, 0.1 W/K to 10 kW/K, half-decade steps


def walls(base):
    """Catalog walls on the base tank: key, name, price and the UA they give (kW/K)."""
    out = []
    for o in catalog.CATALOG["wall"]:
        c = BASE_BUILD.with_option("wall", o.key).controls(base)
        out.append(dict(key=o.key, name=o.name, price_usd=o.price, U_kW_per_m2K=dict(o.params)["U"],
                        UA_kW_per_K=c.UA, area_m2=catalog.tank_area(c.V)))
    return out


def study() -> dict:
    base = base_controls()
    wl = walls(base)
    values = sorted(set(UA_SWEEP) | {w["UA_kW_per_K"] for w in wl})
    rows = [dict(UA_kW_per_K=UA, **fill(replace(base, UA=UA))) for UA in values]
    ins, iso = fill(replace(base, UA=0.0)), fill(replace(base, UA=math.inf))
    for w in wl:
        r = next(r for r in rows if r["UA_kW_per_K"] == w["UA_kW_per_K"])
        w.update(t_fill_s=r["t_fill_s"], P_settled_kPa=r["P_settled_kPa"], T_cut_K=r["T_cut_K"],
                 m_cut_kg=r["m_cut_kg"])

    hand_ins = insulated_fill(base, base.T3_set)
    t_iso = isothermal_fill_time(base)
    # Order-of-magnitude hand estimate of where the wall starts to matter: the tank's thermal time constant
    # m*cv/UA equal to the fill time, with m the mean mass during the fill and t the isothermal fill time.
    m_mean = 0.5 * (ins["m_cut_kg"] - ins["stored_kg"] + iso["m_cut_kg"])
    UA_star = m_mean * CV / t_iso
    # Simulated: the UA at which the settled pressure is halfway between the bounds. The sweep brackets it;
    # Brent's method on log10(UA) then solves fill(UA) = half with a full engine run at every trial value.
    half = 0.5 * (ins["P_settled_kPa"] + iso["P_settled_kPa"])
    UA_half = None
    for a, b in zip(rows, rows[1:]):
        if a["P_settled_kPa"] <= half <= b["P_settled_kPa"]:
            def gap(log_ua):
                return fill(replace(base, UA=10 ** log_ua))["P_settled_kPa"] - half
            UA_half = 10 ** brentq(gap, math.log10(a["UA_kW_per_K"]), math.log10(b["UA_kW_per_K"]),
                                   xtol=1e-6)
            break
    named = {w["key"]: w for w in wl}

    return dict(
        title="Tank heat loss from insulated to isothermal",
        question=("How do the fill time, the tank temperature at cut-out and the settled pressure change as the "
                  "tank's heat loss to the room goes from none (insulated) to complete (held at room temperature)?"),
        varied="overall tank-to-room conductance UA (kW/K), with UA = 0 and UA = inf as the two bounds",
        fixed=dict(base=describe(base), build=BASE_BUILD.as_dict(), start="tank at room pressure and temperature",
                   end="first cut-out at P_high"),
        swept_values_kW_per_K=values,
        series=rows,
        insulated=ins,
        isothermal=iso,
        catalog_walls=wl,
        solver=dict(rule=f"RK45 below UA = {STIFF_UA} kW/K, Radau at and above it (stiff tank temperature)"),
        headline=dict(
            t_fill_insulated_s=ins["t_fill_s"], t_fill_isothermal_s=iso["t_fill_s"],
            P_settled_insulated_kPa=ins["P_settled_kPa"], P_settled_isothermal_kPa=iso["P_settled_kPa"],
            T_cut_insulated_C=C(ins["T_cut_K"]),
            walls={k: dict(UA_W_per_K=1000 * w["UA_kW_per_K"], t_fill_s=w["t_fill_s"],
                           P_settled_kPa=w["P_settled_kPa"], T_cut_C=C(w["T_cut_K"]), price_usd=w["price_usd"])
                   for k, w in named.items()},
            UA_half_settled_W_per_K=None if UA_half is None else 1000 * UA_half),
        trade_off=("Less heat loss reaches the cut-out pressure sooner, but the air is hotter and the tank holds "
                   "less of it, so it settles lower: fill time against stored air. The insulated composite tank "
                   "costs more and stores the least."),
        cross_check=dict(
            insulated_bound=dict(hand_t_fill_s=hand_ins["t_fill_s"], simulated_t_fill_s=ins["t_fill_s"],
                                 rel_diff=rel(hand_ins["t_fill_s"], ins["t_fill_s"]),
                                 hand_P_settled_kPa=hand_ins["P_settled_kPa"],
                                 simulated_P_settled_kPa=ins["P_settled_kPa"]),
            isothermal_bound=dict(hand_t_fill_s=t_iso, simulated_t_fill_s=iso["t_fill_s"],
                                  rel_diff=rel(t_iso, iso["t_fill_s"])),
            largest_finite_UA_vs_isothermal=dict(UA_kW_per_K=rows[-1]["UA_kW_per_K"],
                                                 t_fill_s=rows[-1]["t_fill_s"],
                                                 rel_diff=rel(iso["t_fill_s"], rows[-1]["t_fill_s"])),
            transition=dict(hand_UA_W_per_K=1000 * UA_star,
                            simulated_UA_half_settled_W_per_K=None if UA_half is None else 1000 * UA_half,
                            ratio=None if UA_half is None else UA_half / UA_star,
                            hand_argument="order of magnitude: m*cv/UA equal to the fill time"),
            monotonic=all(a["t_fill_s"] <= b["t_fill_s"] and a["P_settled_kPa"] <= b["P_settled_kPa"]
                          for a, b in zip(rows, rows[1:]))),
        caveat=("Lumped model: the tank wall's own heat capacity is neglected for every wall (catalog.py). The "
                "model cannot represent a steel shell's heat capacity, which may be large next to the air's, so "
                "it cannot say how much that would change any wall's results. The insulated bound uses the "
                f"constant-inlet closed form at the {C(base.T3_set):.0f} C aftercooler setting, which ignores the "
                "first seconds when the discharge "
                "is cooler than that."),
    )


def plot(res) -> str:
    rows, h = res["series"], res["headline"]
    x = [1000 * r["UA_kW_per_K"] for r in rows]          # W/K
    fig, (a, b) = figure(3.6, 2, 1, sharex=True)
    for ax, key, lo, hi in ((a, "t_fill_s", "t_fill_insulated_s", "t_fill_isothermal_s"),
                            (b, "P_settled_kPa", "P_settled_insulated_kPa", "P_settled_isothermal_kPa")):
        ax.axhline(h[lo], color=HOT, ls="--", lw=1.6)
        ax.axhline(h[hi], color=COOL, ls="--", lw=1.6)
        ax.plot(x, [r[key] for r in rows], color=INK, marker="o", ms=4)
        end_label(ax, x[-1], h[lo], "insulated, UA = 0", dx=0, dy=-3, va="top", ha="right")
        end_label(ax, x[0], h[hi], "held at room temperature, UA → ∞", dx=0, dy=3, va="bottom")
        span = h[hi] - h[lo]
        ax.set_ylim(h[lo] - 0.12 * span, h[hi] + 0.12 * span)
        for w in res["catalog_walls"]:
            ax.plot(1000 * w["UA_kW_per_K"], w[key], marker="D", color=TEAL, ms=7, ls="none", zorder=3)
    for w in res["catalog_walls"]:
        # left of the dotted half-way line: label above and to the left, clear of the line and the curve
        left = w["UA_kW_per_K"] < (h["UA_half_settled_W_per_K"] or 0) / 1000
        b.annotate(w["name"].split(",")[0].replace("Insulated composite", "insulated\ncomposite").lower(),
                   (1000 * w["UA_kW_per_K"], w["P_settled_kPa"]), xytext=(-8, 8) if left else (8, -2),
                   textcoords="offset points", fontsize=8, color=INK, va="bottom" if left else "top",
                   ha="right" if left else "left")
    if h["UA_half_settled_W_per_K"]:
        for ax in (a, b):
            ax.axvline(h["UA_half_settled_W_per_K"], color=GREY, ls=":", lw=1.2)
    a.set_xscale("log")
    log_ticks(a.xaxis, (0.1, 1, 10, 100, 1000, 10000))
    a.set_ylabel("Time to cut-out (s)")
    a.set_title("More heat loss: a slower fill ...")
    b.set_ylabel(f"Settled pressure\nat {C(res['fixed']['base']['T_room_K']):.0f} °C (kPa abs)")
    b.set_title("... but more air stored. Diamonds: the catalog walls on the 200 L tank")
    b.set_xlabel("Tank-to-room conductance UA (W/K, log scale). Dotted: settled pressure halfway between bounds")
    return save(fig, "inv4_heat_loss.png")
