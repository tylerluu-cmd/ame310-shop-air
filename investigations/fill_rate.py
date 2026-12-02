"""Investigation 1: compressor mass flow against fill time, tank temperature at cut-out and settled pressure.

Only the compressor's delivered mass flow changes. A faster fill gives the bare tank less time to lose the
compression heat to the room, so it reaches the cut-out pressure hotter, holding less air, and settles lower
once it cools. The two closed-form limits bracket every case: an insulated tank (no heat lost, the fill time
falls exactly as 1/mdot and the cut-out state does not depend on mdot) and a tank held at room temperature
(the same 1/mdot fill time with a larger constant, and no sag).
"""
from dataclasses import replace

from airlab import catalog

from .common import (COOL, HOT, INK, BASE_BUILD, base_controls, describe, end_label, figure, fill,
                     insulated_fill, isothermal_fill_time, log_ticks, rel, save, C)

EXTRA_FLOWS = (0.0010, 0.0015, 0.0080)     # kg/s, added around the catalog sizes to show the trend's ends


def sizes():
    """Catalog compressor sizes: key, name, price ($), mass flow (kg/s)."""
    return [dict(key=o.key, name=o.name, price_usd=o.price, mdot_kg_per_s=dict(o.params)["mdot_c"])
            for o in catalog.CATALOG["size"]]


def study() -> dict:
    flows = sorted({s["mdot_kg_per_s"] for s in sizes()} | set(EXTRA_FLOWS))
    base = base_controls()
    rows = []
    for mdot in flows:
        c = replace(base, mdot_c=mdot)
        bare = fill(c)
        ins_sim = fill(replace(c, UA=0.0))
        iso_sim = fill(replace(c, UA=float("inf")))
        ins_hand = insulated_fill(c, c.T3_set)
        rows.append(dict(mdot_kg_per_s=mdot, mdot_g_per_s=1000 * mdot, bare=bare, insulated=ins_sim,
                         isothermal=iso_sim, insulated_closed_form=ins_hand,
                         isothermal_closed_form_t_fill_s=isothermal_fill_time(c)))

    by = {r["mdot_kg_per_s"]: r for r in rows}
    sz = sizes()
    for s in sz:                          # what each catalog size buys, from the sweep above
        r = by[s["mdot_kg_per_s"]]["bare"]
        s.update(t_fill_s=r["t_fill_s"], P_settled_kPa=r["P_settled_kPa"], T_cut_K=r["T_cut_K"])
    slow, fast = sz[0], sz[-1]

    # Cross-check 1: isothermal fill time from the closed form (exact)
    iso = [dict(mdot_kg_per_s=r["mdot_kg_per_s"], hand_s=r["isothermal_closed_form_t_fill_s"],
                simulated_s=r["isothermal"]["t_fill_s"],
                rel_diff=rel(r["isothermal_closed_form_t_fill_s"], r["isothermal"]["t_fill_s"])) for r in rows]
    # Cross-check 2: insulated fill with the inlet held at the aftercooler setting. Inexact only in the first
    # seconds, while the discharge is still cooler than the setting, so the inlet is below it.
    ins = [dict(mdot_kg_per_s=r["mdot_kg_per_s"], hand_t_fill_s=r["insulated_closed_form"]["t_fill_s"],
                simulated_t_fill_s=r["insulated"]["t_fill_s"],
                rel_diff_t_fill=rel(r["insulated_closed_form"]["t_fill_s"], r["insulated"]["t_fill_s"]),
                hand_P_settled_kPa=r["insulated_closed_form"]["P_settled_kPa"],
                simulated_P_settled_kPa=r["insulated"]["P_settled_kPa"]) for r in rows]
    # Cross-check 3: the bare tank lies between the bounds, and t*mdot (the mass delivered) moves from the
    # insulated value towards the isothermal value as the fill slows
    between = all(r["insulated"]["t_fill_s"] <= r["bare"]["t_fill_s"] <= r["isothermal"]["t_fill_s"]
                  for r in rows)

    return dict(
        title="Fill rate against fill time, tank temperature and settled pressure",
        question=("How does the compressor's delivered mass flow change the time to reach cut-out, the tank "
                  "temperature at cut-out and the pressure the tank settles to once it cools?"),
        varied="compressor mass flow mdot_c (kg/s); also run with the tank insulated (UA = 0) and held at room "
               "temperature (UA = inf) as the two bounds",
        fixed=dict(base=describe(base), build=BASE_BUILD.as_dict(), start="tank at room pressure and temperature",
                   end="first cut-out at P_high"),
        swept_values_kg_per_s=flows,
        series=rows,
        catalog_sizes=sz,
        headline=dict(
            slow_size=slow["name"], fast_size=fast["name"],
            t_fill_slow_s=slow["t_fill_s"], t_fill_fast_s=fast["t_fill_s"],
            P_settled_slow_kPa=slow["P_settled_kPa"], P_settled_fast_kPa=fast["P_settled_kPa"],
            T_cut_slow_C=C(slow["T_cut_K"]), T_cut_fast_C=C(fast["T_cut_K"]),
            price_difference_usd=fast["price_usd"] - slow["price_usd"],
            P_settled_isothermal_kPa=base.P_high,
            P_settled_insulated_kPa=rows[0]["insulated"]["P_settled_kPa"],
            work_per_kg_range_kJ_per_kg=[min(r["bare"]["work_per_kg_kJ_per_kg"] for r in rows),
                                         max(r["bare"]["work_per_kg_kJ_per_kg"] for r in rows)]),
        trade_off=("A bigger compressor fills faster but costs more and leaves less air in the tank at the same "
                   "cut-out pressure: the fill time and the settled pressure pull against each other."),
        cross_check=dict(
            isothermal_fill_time=iso,
            insulated_fill_constant_inlet=ins,
            bare_tank_between_bounds_for_every_flow=between,
            hand_argument=("Tank held at room temperature: dP/dt = mdot*R*T_room/V, so t = (P_high - P_room)*V/"
                           "(mdot*R*T_room), proportional to 1/mdot. Insulated tank with a constant inlet "
                           "temperature T_in: m2 = m1 + cv*V*(P2 - P1)/(R*cp*T_in), independent of mdot, so "
                           "t = (m2 - m1)/mdot. A real wall sits between the two.")),
        caveat=(f"The insulated closed form assumes a {C(base.T3_set):.0f} C inlet for the whole fill. In the "
                f"first seconds the discharge is cooler than {C(base.T3_set):.0f} C (low pressure ratio), so the "
                "aftercooler passes it unchanged and "
                "the simulated insulated tank is slightly cooler than the closed form; the difference is listed "
                "in cross_check.insulated_fill_constant_inlet."),
    )


def plot(res) -> str:
    rows = res["series"]
    g = [r["mdot_g_per_s"] for r in rows]
    fig, (a, b) = figure(3.6, 2, 1, sharex=True)

    a.plot(g, [r["isothermal"]["t_fill_s"] for r in rows], color=COOL, ls="--", lw=1.8)
    a.plot(g, [r["insulated"]["t_fill_s"] for r in rows], color=HOT, ls="--", lw=1.8)
    a.plot(g, [r["bare"]["t_fill_s"] for r in rows], color=INK, marker="o")
    end_label(a, g[-1], rows[-1]["isothermal"]["t_fill_s"], "held at room temperature", dy=3)
    end_label(a, g[-1], rows[-1]["bare"]["t_fill_s"], "bare steel")
    end_label(a, g[-1], rows[-1]["insulated"]["t_fill_s"], "insulated", dy=-3)
    a.set_xscale("log")
    a.set_yscale("log")
    log_ticks(a.yaxis, (150, 200, 300, 500, 1000, 1500))
    a.set_ylabel("Time to cut-out\n(s, log scale)")
    a.set_title("The bounds fall exactly as 1/flow; the bare tank lies between them")
    a.set_xlim(g[0] * 0.92, g[-1] * 2.3)
    t_all = [r[k]["t_fill_s"] for r in rows for k in ("bare", "insulated", "isothermal")]
    a.set_ylim(min(t_all) * 0.72, max(t_all) * 1.15)      # room for the end labels inside the panel

    b.axhline(res["headline"]["P_settled_isothermal_kPa"], color=COOL, ls="--", lw=1.8)
    b.axhline(res["headline"]["P_settled_insulated_kPa"], color=HOT, ls="--", lw=1.8)
    b.plot(g, [r["bare"]["P_settled_kPa"] for r in rows], color=INK, marker="o")
    end_label(b, g[-1], res["headline"]["P_settled_isothermal_kPa"], "held at room temperature", va="bottom",
              dy=2)
    end_label(b, g[-1], rows[-1]["bare"]["P_settled_kPa"], "bare steel")
    end_label(b, g[-1], res["headline"]["P_settled_insulated_kPa"], "insulated", va="bottom", dy=2)
    # each catalog size's price, under its bare-tank point, in the clear space above the insulated line
    for s in res["catalog_sizes"]:
        b.annotate(f"${s['price_usd']:,.0f}", (1000 * s["mdot_kg_per_s"], s["P_settled_kPa"]), xytext=(0, -9),
                   textcoords="offset points", ha="center", va="top", fontsize=7.5, color=INK)
    b.set_ylabel(f"Settled pressure at\n{C(res['fixed']['base']['T_room_K']):.0f} °C (kPa abs)")
    b.set_xlabel("Compressor mass flow (g/s, log scale); labels in the lower panel give each catalog size's price")
    b.set_title("A faster fill settles lower: less time to shed the compression heat")
    b.set_ylim(res["headline"]["P_settled_insulated_kPa"] - 30, res["headline"]["P_settled_isothermal_kPa"] + 30)
    log_ticks(b.xaxis, g)
    fig.align_ylabels((a, b))
    return save(fig, "inv1_fill_rate.png")
