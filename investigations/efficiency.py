"""Investigation 2: compressor isentropic efficiency against discharge temperature, work per kg and yearly cost.

Only the isentropic efficiency changes. At a given pressure ratio the isentropic exit temperature T2s is
fixed, and the actual exit is T2 = T1 + (T2s - T1)/eta, so a less efficient compressor discharges hotter and
needs more work per kg, W = mdot*cp*(T2 - T1). The aftercooler then removes the extra heat before the tank,
so the tank and the fill time barely change: the work per kg times eta is almost constant.

The yearly cost of each catalog grade is a game rule (airlab.costs, not course material): electricity for a
stated yearly air demand, plus the build price spread over a stated service life. It shows the designer's
trade-off between purchase price and electricity.
"""
from dataclasses import replace

from airlab import alarms, catalog, costs

from .common import (GREY, HOT, INK, TEAL, BASE_BUILD, C, base_controls, describe, end_label, figure, fill,
                     rel, save)

EXTRA_ETAS = (0.55, 0.65, 0.75, 0.85, 0.92, 0.96, 1.00)   # added between and beyond the catalog grades


def grades():
    return [dict(key=o.key, name=o.name, price_usd=o.price, eta=dict(o.params)["eta_c"])
            for o in catalog.CATALOG["grade"]]


def study() -> dict:
    gr = grades()
    etas = sorted({g["eta"] for g in gr} | set(EXTRA_ETAS))
    base = base_controls()
    rows = []
    for eta in etas:
        f = fill(replace(base, eta_c=eta))
        rows.append(dict(eta_c=eta, **f, work_times_eta_kJ_per_kg=f["work_per_kg_kJ_per_kg"] * eta))

    # The catalog grades on the base build: price, measured effectiveness and the yearly cost (game rule)
    for g in gr:
        build = BASE_BUILD.with_option("grade", g["key"])
        f = fill(build.controls(base))
        a = costs.annual_cost(build.price(), f["effectiveness"])
        g.update(build_price_usd=build.price(), effectiveness=f["effectiveness"],
                 annual_electricity_usd_per_yr=a["electricity"], annual_capital_usd_per_yr=a["capital"],
                 annual_total_usd_per_yr=a["total"], T2_cut_K=f["T2_cut_K"])
    best = min(gr, key=lambda g: g["annual_total_usd_per_yr"])

    # Hand values at the cut-out pressure ratio
    T1, T2s = base.T_amb, rows[0]["T2s_cut_K"]
    T_lim = alarms.DISCHARGE_T_LIMIT
    eta_min = (T2s - T1) / (T_lim - T1)             # lowest eta that keeps the discharge under the limit
    hand_T2 = [dict(eta_c=r["eta_c"], hand_K=T1 + (T2s - T1) / r["eta_c"], simulated_K=r["T2_cut_K"],
                    rel_diff=rel(T1 + (T2s - T1) / r["eta_c"], r["T2_cut_K"])) for r in rows]
    we = [r["work_times_eta_kJ_per_kg"] for r in rows]
    isen = next(r for r in rows if r["eta_c"] == 1.0)

    return dict(
        title="Compressor efficiency against discharge temperature, work per kg and yearly cost",
        question=("How does the compressor's isentropic efficiency change the discharge temperature at cut-out, "
                  "the shaft work per kg of air delivered, and the yearly cost of each catalog grade?"),
        varied="isentropic efficiency eta_c",
        fixed=dict(base=describe(base), build=BASE_BUILD.as_dict(), start="tank at room pressure and temperature",
                   end="first cut-out at P_high"),
        swept_values=etas,
        series=rows,
        catalog_grades=gr,
        cost_assumptions=dict(costs.ASSUMPTIONS, note="game rules and modelling assumptions, not course theory"),
        headline=dict(
            T2s_cut_K=T2s, T2s_cut_C=C(T2s), discharge_limit_K=T_lim, discharge_limit_C=C(T_lim),
            eta_min_for_discharge_limit=eta_min,
            T2_cut_economy_grade_C=C(rows[etas.index(min(g["eta"] for g in gr))]["T2_cut_K"]),
            work_per_kg_eta_060_kJ_per_kg=next(r for r in rows if r["eta_c"] == 0.60)["work_per_kg_kJ_per_kg"],
            work_per_kg_eta_088_kJ_per_kg=next(r for r in rows if r["eta_c"] == 0.88)["work_per_kg_kJ_per_kg"],
            work_per_kg_isentropic_kJ_per_kg=isen["work_per_kg_kJ_per_kg"],
            fill_time_range_s=[min(r["t_fill_s"] for r in rows), max(r["t_fill_s"] for r in rows)],
            cheapest_grade_per_year=best["name"], cheapest_grade_total_usd_per_yr=best["annual_total_usd_per_yr"],
            annual_total_by_grade_usd_per_yr={g["key"]: g["annual_total_usd_per_yr"] for g in gr}),
        trade_off=("A better grade costs more to buy but less to run. Over a year of the stated duty the total "
                   "has a minimum at an intermediate grade, and only grades with eta above eta_min keep the "
                   "discharge under the model's discharge limit at this cut-out pressure."),
        cross_check=dict(
            discharge_temperature=hand_T2,
            hand_argument=("T2s = T1*(P2/P1)^((k-1)/k) is fixed by the pressure ratio; T2 = T1 + (T2s - T1)/eta. "
                           "With the aftercooler on, the tank history hardly depends on eta, so the mean of "
                           "cp*(T2 - T1) over the fill scales as 1/eta: work per kg times eta should be nearly "
                           "constant. eta_min = (T2s - T1)/(T_limit - T1)."),
            work_times_eta_kJ_per_kg=dict(min=min(we), max=max(we), spread_rel=(max(we) - min(we)) / min(we)),
            eta_min_hand=eta_min),
        caveat=(f"Work times eta is not exactly constant: early in the fill the discharge is cooler than the "
                f"{C(base.T3_set):.0f} C "
                "aftercooler setting, so the tank inlet temperature, and with it the tank history, depends "
                f"slightly on eta. The {C(T_lim):.0f} C discharge limit is a model limit of this game "
                "(alarms.py), not a "
                "property from the textbook. The yearly cost uses the effectiveness measured on one fill."),
    )


def plot(res) -> str:
    rows = res["series"]
    eta = [r["eta_c"] for r in rows]
    fig, (a, b) = figure(3.5, 2, 1)

    a.axhline(res["headline"]["discharge_limit_C"], color=HOT, ls="--", lw=1.6)
    a.axvline(res["headline"]["eta_min_for_discharge_limit"], color=GREY, ls=":", lw=1.4)
    a.plot(eta, [C(r["T2_cut_K"]) for r in rows], color=INK, marker="o")
    a.axhline(res["headline"]["T2s_cut_C"], color=TEAL, ls="--", lw=1.6)
    end_label(a, 1.0, res["headline"]["discharge_limit_C"],
              f"{res['headline']['discharge_limit_C']:.0f} °C model limit", ha="right", va="bottom", dx=0,
              dy=3)
    end_label(a, eta[0], res["headline"]["T2s_cut_C"], "isentropic exit temperature T2s", va="bottom", dx=0, dy=3)
    end_label(a, res["headline"]["eta_min_for_discharge_limit"], C(rows[0]["T2_cut_K"]),
              f"η = {res['headline']['eta_min_for_discharge_limit']:.3f}", dx=4)
    a.set_ylabel("Discharge temperature\nat cut-out (°C)")
    a.set_xlabel("Isentropic efficiency η")
    a.set_title(f"Discharge temperature at the {res['fixed']['base']['P_high_kPa']:.0f} kPa cut-out")

    b.plot(eta, [r["work_per_kg_kJ_per_kg"] for r in rows], color=INK, marker="o")
    b.set_ylabel("Shaft work per kg\ndelivered (kJ/kg)")
    b.set_xlabel("Isentropic efficiency η")
    b.set_title("Work per kg over the fill falls as 1/η")
    return save(fig, "inv2_efficiency.png")
