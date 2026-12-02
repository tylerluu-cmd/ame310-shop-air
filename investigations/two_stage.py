"""Investigation 6: one compression stage against two stages with an intercooler (Build mode).

The compressor's mass flow and isentropic efficiency are fixed (the standard plan's 3.0 g/s, eta 0.80) and
the delivery pressure is swept. Four arrangements are compared: one stage, and two stages with no
intercooler, the standard intercooler (exit 50 C) and the high-performance one (exit 25 C). Each stage is the
same steady-flow adiabatic compressor (isentropic ideal-gas relation with constant specific heats, then the
isentropic efficiency); the intercooler is the same steady-flow heat exchanger as the aftercooler. Splitting
the overall pressure ratio equally between the stages, P_i = sqrt(P_room*P_out), is a design rule of this
game (airlab.plant.compression), not a result of the course.

Per stage, with x = (P_out/P_in)^((k-1)/k):  T_out = T_in*(1 + (x - 1)/eta),  w = cp*(T_out - T_in)
= cp*T_in*(x - 1)/eta. The work of a stage is proportional to its inlet temperature, which is what the
intercooler lowers.

The yearly cost uses airlab.costs (game rules and modelling assumptions): the plan's price over the service
life plus the electricity of the stated yearly air duty, with the effectiveness measured on one fill of the
plan from room conditions to the free-play cut-out, as the baseline and investigation 2 do.
"""
import math

import numpy as np
from scipy.optimize import brentq

from airlab import alarms, costs, game
from airlab.catalog import INTERCOOLER_OPTIONS, STANDARD_PLAN
from airlab.plant import compression
from airlab.properties import CP, K

from .common import GREY, HOT, INK, TEAL, WARM, C, base_controls, describe, end_label, figure, fill, rel, save

P_SWEEP = tuple(float(p) for p in np.arange(200.0, 1500.0 + 1.0, 50.0))   # kPa abs, delivery pressure
P_REPORT = 800.0                     # kPa abs, the free-play cut-out, for the headline numbers
CHECK_RUN_S = 900.0                  # s, length of the game-layer run used as a transient cross-check
ARRANGEMENTS = (("one", "One stage", None), ("two_none", "Two stages, no intercooler", "none"),
                ("two_std", "Two stages, standard intercooler", "std"),
                ("two_hp", "Two stages, high-performance intercooler", "hp"))


def plan_for(intercooler):
    """The standard plan with one stage (intercooler None) or two stages and the given intercooler."""
    if intercooler is None:
        return STANDARD_PLAN
    return STANDARD_PLAN.with_option("stages", 2).with_option("intercooler", intercooler)


def hand_stages(P_out, c) -> tuple:
    """The isentropic relation and the isentropic efficiency applied stage by stage, written out here
    independently of airlab: [(P_in, T_in, P_out, T_out, w kJ/kg)] per stage, and the intercooler heat."""
    a = (K - 1.0) / K
    if c.stages == 1:
        x = (P_out / c.P_amb) ** a
        T2 = c.T_amb * (1.0 + (x - 1.0) / c.eta_c)
        return [(c.P_amb, c.T_amb, P_out, T2, CP * (T2 - c.T_amb))], 0.0
    P_i = math.sqrt(c.P_amb * P_out)
    x = (P_i / c.P_amb) ** a                       # equal ratios, so the same x for both stages
    Ta = c.T_amb * (1.0 + (x - 1.0) / c.eta_c)
    T_ic = min(Ta, c.T_ic_set) if c.intercooler_on else Ta   # the intercooler can only cool
    Tb = T_ic * (1.0 + (x - 1.0) / c.eta_c)
    return ([(c.P_amb, c.T_amb, P_i, Ta, CP * (Ta - c.T_amb)), (P_i, T_ic, P_out, Tb, CP * (Tb - T_ic))],
            CP * (Ta - T_ic))


def crossing_hand(c) -> float:
    """Delivery pressure (kPa) at which the hottest stage discharge reaches the model's limit, closed form.

    One stage: T_lim = T1*(1 + (x - 1)/eta) gives x. Two stages without cooling: T_lim = T1*(1 + (x - 1)/eta)^2.
    Two stages with the intercooler: the second stage starts at T_ic (once stage 1 is hotter than T_ic), so
    T_lim = T_ic*(1 + (x - 1)/eta); stage 1 starts cooler (T1 < T_ic here), so stage 2 reaches the limit first.
    The pressure follows from x = r^((k-1)/k), with r the ratio per stage.
    """
    T_lim, a = alarms.DISCHARGE_T_LIMIT, (K - 1.0) / K
    if c.stages == 1:
        x = 1.0 + c.eta_c * (T_lim / c.T_amb - 1.0)
        return c.P_amb * x ** (1.0 / a)
    if not c.intercooler_on:
        x = 1.0 + c.eta_c * (math.sqrt(T_lim / c.T_amb) - 1.0)
    else:
        x = 1.0 + c.eta_c * (T_lim / c.T_ic_set - 1.0)
    return c.P_amb * x ** (2.0 / a)                # P_out = P_room * r^2 with two equal ratios


def crossing_engine(c) -> float:
    """The same pressure from airlab.plant.compression by Brent's method (kPa)."""
    def gap(P):
        return max(st["T_out"] for st in compression(P, c.mdot_c, c)["stages"]) - alarms.DISCHARGE_T_LIMIT
    return brentq(gap, 1.01 * c.P_amb, 1.0e5, xtol=1e-9)


def _sweep(c) -> dict:
    rows = []
    for P in P_SWEEP:
        r = compression(P, c.mdot_c, c)
        st = r["stages"]
        rows.append(dict(P_out_kPa=P, T_stage_K=[s["T_out"] for s in st], P_stage_out_kPa=[s["P_out"] for s in st],
                         T_stage_in_K=[s["T_in"] for s in st], work_per_kg_kJ_per_kg=r["W"] / c.mdot_c,
                         stage_work_per_kg_kJ_per_kg=[s["W"] / c.mdot_c for s in st],
                         intercooler_heat_per_kg_kJ_per_kg=r["Q_ic"] / c.mdot_c,
                         hottest_discharge_K=max(s["T_out"] for s in st)))
    return rows


def study() -> dict:
    base = base_controls()
    arr = []
    for key, name, ic in ARRANGEMENTS:
        plan = plan_for(ic)
        c = plan.controls(base)
        rows = _sweep(c)
        # hand cross-check at every swept pressure, stage by stage
        diffs = []
        for r in rows:
            stages, q_ic = hand_stages(r["P_out_kPa"], c)
            diffs += [abs(rel(h[3], T)) for h, T in zip(stages, r["T_stage_K"])]
            diffs += [abs(rel(sum(h[4] for h in stages), r["work_per_kg_kJ_per_kg"]))]
            if q_ic:
                diffs.append(abs(rel(q_ic, r["intercooler_heat_per_kg_kJ_per_kg"])))
        at = next(r for r in rows if r["P_out_kPa"] == P_REPORT)
        hand_at, q_at = hand_stages(P_REPORT, c)
        # one fill to the free-play cut-out: the effectiveness the yearly cost uses (fill() reads only totals and
        # the tank state here; its single-stage discharge fields are not used for two stages)
        f = fill(c)
        a = costs.annual_cost(plan.price(), f["effectiveness"])
        # transient cross-check: the game layer's hottest discharge per stage over a run with no tool open must
        # equal the steady-flow value at the cut-out pressure (the discharge is hottest at cut-out)
        g = game.simulate_build(plan, time_limit=CHECK_RUN_S).measures
        steady_cut = compression(base.P_high, c.mdot_c, c)["stages"]
        icx = next((o for o in INTERCOOLER_OPTIONS if o.key == ic), None)
        arr.append(dict(
            key=key, name=name, plan=plan.as_dict(), plan_price_usd=plan.price(),
            intercooler=None if icx is None else dict(key=icx.key, name=icx.name, price_usd=icx.price,
                                                      T_ic_set_K=c.T_ic_set if c.intercooler_on else None),
            series=rows,
            at_800_kPa=dict(T_stage_C=[C(T) for T in at["T_stage_K"]], work_per_kg_kJ_per_kg=at[
                "work_per_kg_kJ_per_kg"], intercooler_heat_per_kg_kJ_per_kg=at["intercooler_heat_per_kg_kJ_per_kg"],
                P_intermediate_kPa=at["P_stage_out_kPa"][0] if c.stages == 2 else None,
                hand_T_stage_C=[C(h[3]) for h in hand_at], hand_work_per_kg_kJ_per_kg=sum(h[4] for h in hand_at),
                hand_intercooler_heat_per_kg_kJ_per_kg=q_at),
            limit_crossing=dict(hand_kPa=crossing_hand(c), engine_kPa=crossing_engine(c),
                                rel_diff=rel(crossing_hand(c), crossing_engine(c))),
            hand_check_max_rel_diff=max(diffs),
            fill=dict(t_fill_s=f["t_fill_s"], W_c_kJ=f["W_c_kJ"], work_per_kg_kJ_per_kg=f["work_per_kg_kJ_per_kg"],
                      effectiveness=f["effectiveness"], Q_ac_kJ=f["Q_ac_kJ"], m_cut_kg=f["m_cut_kg"]),
            annual=dict(equipment_usd_per_yr=a["capital"], electricity_usd_per_yr=a["electricity"],
                        total_usd_per_yr=a["total"], kWh_per_yr=a["kWh"]),
            steady_duty_effectiveness=costs.isentropic_work_per_kg(costs.SERVICE_PRESSURE) / (
                compression(costs.SERVICE_PRESSURE, c.mdot_c, c)["W"] / c.mdot_c),
            transient_check=dict(run_s=CHECK_RUN_S, game_T2_max_stages_K=g["T2_max_stages"],
                                 steady_at_cutout_K=[s["T_out"] for s in steady_cut],
                                 max_abs_diff_K=max(abs(x - s["T_out"]) for x, s in zip(g["T2_max_stages"],
                                                                                         steady_cut)),
                                 t_first_cutout_s=g["t_first_cutout"])))
    by = {a["key"]: a for a in arr}
    one = by["one"]
    f_base = fill(base)                 # the baseline fill of the investigations (run.baseline)
    same = {k: one["fill"][k] == f_base[k] for k in ("t_fill_s", "W_c_kJ", "effectiveness")}
    w1 = one["at_800_kPa"]["work_per_kg_kJ_per_kg"]
    T_lim = alarms.DISCHARGE_T_LIMIT
    hottest = {k: max(a["at_800_kPa"]["T_stage_C"]) for k, a in by.items()}
    return dict(
        title="One compression stage against two stages with an intercooler",
        question=("At a fixed mass flow and isentropic efficiency, how do the discharge temperature of each stage, "
                  "the shaft work per kg and the intercooler heat per kg depend on the delivery pressure for one "
                  "stage and for two stages with no, the standard or the high-performance intercooler; where does "
                  "a single stage pass the model's discharge limit; and what does a second stage do to the yearly "
                  "cost?"),
        varied="delivery pressure P_out (kPa abs); arrangement of the compression (four Build-mode choices)",
        fixed=dict(base=describe(base), mdot_c_kg_per_s=base.mdot_c, eta_c=STANDARD_PLAN.controls().eta_c,
                   intake=dict(T_K=base.T_amb, P_kPa=base.P_amb),
                   split_rule="P_i = sqrt(P_room*P_out): equal pressure ratios (design rule, airlab.plant)",
                   discharge_limit_K=T_lim, discharge_limit_C=C(T_lim),
                   game_P_high_max_kPa=game.P_HIGH_MAX,
                   cost_duty=dict(costs.ASSUMPTIONS, note="game rules and modelling assumptions, not course theory"),
                   plans="the standard plan (3.0 g/s, eta 0.80, standard aftercooler, 200 L bare tank, one impact "
                         "wrench); its $150 tool is in every price and cancels in every difference"),
        swept_values_kPa=list(P_SWEEP),
        arrangements=arr,
        headline=dict(
            P_report_kPa=P_REPORT,
            hottest_discharge_at_800_kPa_C=hottest,
            work_per_kg_at_800_kPa_kJ_per_kg={k: a["at_800_kPa"]["work_per_kg_kJ_per_kg"] for k, a in by.items()},
            work_saving_vs_one_stage_at_800_kPa_rel={k: 1.0 - a["at_800_kPa"]["work_per_kg_kJ_per_kg"] / w1
                                                     for k, a in by.items() if k != "one"},
            intercooler_heat_per_kg_at_800_kPa_kJ_per_kg={k: a["at_800_kPa"]["intercooler_heat_per_kg_kJ_per_kg"]
                                                          for k, a in by.items() if k != "one"},
            P_intermediate_at_800_kPa=by["two_std"]["at_800_kPa"]["P_intermediate_kPa"],
            limit_crossing_kPa={k: a["limit_crossing"]["engine_kPa"] for k, a in by.items()},
            annual_total_usd_per_yr={k: a["annual"]["total_usd_per_yr"] for k, a in by.items()},
            annual_electricity_usd_per_yr={k: a["annual"]["electricity_usd_per_yr"] for k, a in by.items()},
            annual_equipment_usd_per_yr={k: a["annual"]["equipment_usd_per_yr"] for k, a in by.items()},
            plan_price_usd={k: a["plan_price_usd"] for k, a in by.items()}),
        trade_off=("An intercooled second stage keeps the discharge far below the limit and needs less work per "
                   "kg, but at the free-play cut-out of 800 kPa its electricity saving is smaller than the extra "
                   "price spread over the service life, so the yearly total rises. Two stages without an "
                   "intercooler cost more and run hotter than one stage."),
        cross_check=dict(
            stage_by_stage_hand_values="hand_stages(): the isentropic relation T_s = T_in*(P_out/P_in)^((k-1)/k) "
                                       "and eta = (T_s - T_in)/(T_out - T_in) per stage, w = cp*(T_out - T_in)",
            max_rel_diff_over_sweep={k: a["hand_check_max_rel_diff"] for k, a in by.items()},
            limit_crossing={k: a["limit_crossing"] for k, a in by.items()},
            transient_max_abs_diff_K={k: a["transient_check"]["max_abs_diff_K"] for k, a in by.items()},
            one_stage_fill_equals_baseline=same,
            hand_argument=("Two equal stages with x = r^((k-1)/k) per stage and no cooling: w = cp*T1*(x - 1)/eta*"
                           "(2 + (x - 1)/eta). One stage over the same overall ratio (x^2): w = cp*T1*(x^2 - 1)/eta "
                           "= cp*T1*(x - 1)/eta*(2 + (x - 1)). Since eta < 1, (x - 1)/eta > x - 1, so the "
                           "uncooled pair needs more work and discharges hotter; the two are equal only at eta = "
                           "1. With the intercooler the second stage starts at T_ic instead of the hot stage-1 "
                           "exit, and its work falls in proportion to its inlet temperature.")),
        caveat=("The model keeps the delivered mass flow and the isentropic efficiency constant at every "
                "pressure and for both stages, and it splits the pressure ratio equally (a design rule). The "
                "crossing pressures of the intercooled arrangements lie far beyond the game's highest cut-out "
                f"({game.P_HIGH_MAX:.0f} kPa) and are extrapolations of this model, not ratings. The "
                f"{C(T_lim):.0f} C discharge limit is a model limit of this game (alarms.py). The yearly cost "
                "rests on the assumed prices, electricity price and duty of airlab.costs."),
    )


STYLE = dict(one=(INK, "-", "o"), two_none=(HOT, "--", "s"), two_std=(WARM, "-", "^"), two_hp=(TEAL, "-", "D"))
SHORT = dict(one="one stage", two_none="two stages, no intercooler", two_std="two stages, standard intercooler",
             two_hp="two stages, high-performance intercooler")


def plot(res) -> list:
    arr, fx = res["arrangements"], res["fixed"]
    fig, (a, b) = figure(3.9, 2, 1, sharex=True)
    for ar in arr:
        col, ls, mk = STYLE[ar["key"]]
        P = [r["P_out_kPa"] for r in ar["series"]]
        T_last = [C(r["T_stage_K"][-1]) for r in ar["series"]]
        a.plot(P, T_last, color=col, ls=ls, marker=mk, ms=3.5, markevery=4)
        b.plot(P, [r["work_per_kg_kJ_per_kg"] for r in ar["series"]], color=col, ls=ls, marker=mk, ms=3.5,
               markevery=4)
        # vertical offsets (points) that keep neighbouring end labels apart
        end_label(a, P[-1], T_last[-1], SHORT[ar["key"]] + (" (stage 2)" if ar["key"] != "one" else ""),
                  dy=dict(one=-8, two_none=8, two_std=7, two_hp=-1)[ar["key"]])
        end_label(b, P[-1], ar["series"][-1]["work_per_kg_kJ_per_kg"], SHORT[ar["key"]],
                  dy=dict(one=2, two_none=9, two_std=2, two_hp=-8)[ar["key"]])
    stage1 = next(ar for ar in arr if ar["key"] == "two_std")["series"]
    a.plot([r["P_out_kPa"] for r in stage1], [C(r["T_stage_K"][0]) for r in stage1], color=GREY, lw=1.6, ls=":")
    end_label(a, stage1[-1]["P_out_kPa"], C(stage1[-1]["T_stage_K"][0]), "stage 1 of every two-stage choice",
              color=INK, dy=-15)
    a.axhline(fx["discharge_limit_C"], color=HOT, lw=1.0, ls="-.")
    # the limit's label in the label column right of the curves, just above its line
    end_label(a, P_SWEEP[-1], fx["discharge_limit_C"], f"{fx['discharge_limit_C']:.0f} °C model limit", dy=2,
              va="bottom", color=HOT)
    one = next(ar for ar in arr if ar["key"] == "one")
    pc = one["limit_crossing"]["engine_kPa"]
    a.plot([pc], [fx["discharge_limit_C"]], marker="o", ms=7, color=INK, mfc="white", mew=1.6, ls="none", zorder=4)
    # above and left of the crossing, where no curve runs
    end_label(a, pc, fx["discharge_limit_C"], f"one stage reaches it\nat {pc:.0f} kPa", dx=-10, dy=10, ha="right",
              va="bottom")
    for ax in (a, b):
        ax.axvline(fx["game_P_high_max_kPa"], color=GREY, lw=1.0, ls=":")
        lo, hi = ax.get_ylim()            # headroom, so the top line label stays clear of the next title
        ax.set_ylim(lo, hi + 0.10 * (hi - lo))
    lo, _ = b.get_ylim()
    end_label(b, fx["game_P_high_max_kPa"], lo,
              f"highest cut-out the\ngame allows ({fx['game_P_high_max_kPa']:.0f} kPa)", dx=-4, dy=4, ha="right",
              va="bottom", color=INK)
    a.set_ylabel("Hottest stage\ndischarge (°C)")
    a.set_title(f"Discharge temperature (compressor {1000 * fx['mdot_c_kg_per_s']:.1f} g/s, η {fx['eta_c']:.2f}, "
                f"intake {C(fx['intake']['T_K']):.0f} °C)")
    b.set_ylabel("Shaft work per kg,\nall stages (kJ/kg)")
    b.set_title("Shaft work per kg: the intercooled pairs need less, the uncooled pair more")
    b.set_xlabel("Delivery pressure (kPa abs); stages split the pressure ratio equally (design rule)")
    b.set_xlim(P_SWEEP[0], P_SWEEP[-1] * 1.55)                      # room for the longest end label
    b.set_xticks([250.0, 500.0, 750.0, 1000.0, 1250.0, 1500.0])      # no ticks under the line labels
    return [save(fig, "inv6_two_stage.png"), plot_cost(res)]


def plot_cost(res) -> str:
    arr = res["arrangements"]
    fig, a = figure(2.9)
    y = np.arange(len(arr))[::-1]
    eq = [ar["annual"]["equipment_usd_per_yr"] for ar in arr]
    el = [ar["annual"]["electricity_usd_per_yr"] for ar in arr]
    a.barh(y, eq, color="#BFC3CB", height=0.6, edgecolor="white", linewidth=1.5)
    a.barh(y, el, left=eq, color=INK, height=0.6, edgecolor="white", linewidth=1.5)
    for yi, e, l, ar in zip(y, eq, el, arr):
        a.annotate(f"${e:.0f}", (e / 2, yi), ha="center", va="center", fontsize=8, color=INK)
        a.annotate(f"${l:.0f}", (e + l / 2, yi), ha="center", va="center", fontsize=8, color="white")
        # "\$" keeps Matplotlib from reading a pair of dollar signs as mathematics
        a.annotate(f"\\${e + l:.0f}/yr, price \\${ar['plan_price_usd']:,.0f}", (e + l, yi), xytext=(5, 0),
                   textcoords="offset points", va="center", fontsize=8, color=INK)
    a.set_yticks(y, [SHORT[ar["key"]].replace(" intercooler", "\nintercooler") for ar in arr], fontsize=8)
    a.grid(axis="y", visible=False)
    top = max(e + l for e, l in zip(eq, el))
    a.set_xlim(0, top * 1.45)
    a.set_xlabel("Yearly cost ($/yr, game rules)\ngrey: price over the service life; dark: electricity")
    a.set_title("Yearly cost on the standard plan (airlab.costs duty, cut-out 800 kPa)", loc="right")
    return save(fig, "inv6_two_stage_cost.png")
