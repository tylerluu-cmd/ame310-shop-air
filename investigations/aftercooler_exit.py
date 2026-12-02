"""Investigation 3: aftercooler exit temperature against the mass stored at the same cut-out pressure.

Only the aftercooler's exit setting changes (and, as a last case, the aftercooler is bypassed). The tank is
filled to the same cut-out pressure every time, so by the ideal-gas law the mass it then holds is set by its
temperature: cooler inlet air leaves a cooler tank, more mass, and a higher pressure once it cools to the
room. Two walls are run: the insulated tank, where a closed form gives the answer, and the base plant's bare
steel tank.
"""
from dataclasses import replace

from airlab import catalog

from .common import (COOL, HOT, INK, GREY, BASE_BUILD, C, base_controls, describe, end_label, figure, fill,
                     insulated_fill, rel, save)

SETTINGS_C = (20.0, 25.0, 30.0, 40.0, 50.0, 60.0, 80.0, 100.0)   # aftercooler exit settings, deg C


def coolers():
    return [dict(key=o.key, name=o.name, price_usd=o.price, cooler_on=dict(o.params)["cooler_on"],
                 T3_set_K=dict(o.params)["T3_set"]) for o in catalog.CATALOG["cooler"]]


def _case(c):
    return dict(bare=fill(c), insulated=fill(replace(c, UA=0.0)))


def _grams_per_dollar(a, b):
    """Extra air at cut-out (g) per extra dollar of aftercooler price, going from option a to option b."""
    return 1000 * (b["m_cut_kg"] - a["m_cut_kg"]) / (b["price_usd"] - a["price_usd"])


def study() -> dict:
    base = base_controls()
    rows = []
    for TC in SETTINGS_C:
        c = replace(base, cooler_on=True, T3_set=TC + 273.15)
        r = _case(c)
        hand = insulated_fill(c, c.T3_set)
        rows.append(dict(T3_set_C=TC, T3_set_K=c.T3_set, insulated_closed_form=hand, **r))
    off = _case(replace(base, cooler_on=False))

    cats = coolers()
    for k in cats:                         # what each catalog aftercooler gives on the base build
        build = BASE_BUILD.with_option("cooler", k["key"])
        f = fill(build.controls(base))
        k.update(m_cut_kg=f["m_cut_kg"], P_settled_kPa=f["P_settled_kPa"], t_fill_s=f["t_fill_s"],
                 Q_ac_kJ=f["Q_ac_kJ"])
    none, std, hp = (next(k for k in cats if k["key"] == key) for key in ("none", "std", "hp"))

    hand = [dict(T3_set_C=r["T3_set_C"], hand_m_cut_kg=r["insulated_closed_form"]["m_cut_kg"],
                 simulated_m_cut_kg=r["insulated"]["m_cut_kg"],
                 rel_diff=rel(r["insulated_closed_form"]["m_cut_kg"], r["insulated"]["m_cut_kg"]))
            for r in rows]
    exact = hand[0]                 # coolest setting = room temperature: the inlet is exactly constant

    return dict(
        title="Aftercooler exit temperature against mass stored at the same cut-out pressure",
        question=("At the same cut-out pressure, how much air does the tank hold, and what does it settle to, "
                  "as the aftercooler exit temperature changes (and with no aftercooler)?"),
        varied="aftercooler exit setting T3_set (C); one further case with the aftercooler bypassed",
        fixed=dict(base=describe(base), build=BASE_BUILD.as_dict(),
                   walls=["bare steel (base UA)", "insulated (UA = 0)"],
                   start="tank at room pressure and temperature", end="first cut-out at P_high"),
        swept_values_C=list(SETTINGS_C),
        series=rows,
        no_aftercooler=off,
        catalog_coolers=cats,
        headline=dict(
            m_cut_bare_20C_kg=rows[0]["bare"]["m_cut_kg"], m_cut_bare_100C_kg=rows[-1]["bare"]["m_cut_kg"],
            m_cut_bare_no_cooler_kg=off["bare"]["m_cut_kg"],
            m_cut_insulated_20C_kg=rows[0]["insulated"]["m_cut_kg"],
            m_cut_insulated_no_cooler_kg=off["insulated"]["m_cut_kg"],
            P_settled_bare_no_cooler_kPa=off["bare"]["P_settled_kPa"],
            P_settled_insulated_no_cooler_kPa=off["insulated"]["P_settled_kPa"],
            t_fill_bare_no_cooler_s=off["bare"]["t_fill_s"],
            catalog_extra_mass_std_vs_none_kg=std["m_cut_kg"] - none["m_cut_kg"],
            catalog_extra_mass_hp_vs_std_kg=hp["m_cut_kg"] - std["m_cut_kg"],
            catalog_price_std_usd=std["price_usd"], catalog_price_hp_usd=hp["price_usd"],
            catalog_g_per_usd_std_vs_none=_grams_per_dollar(none, std),
            catalog_g_per_usd_hp_vs_std=_grams_per_dollar(std, hp),
            catalog_P_settled_none_std_hp_kPa=[none["P_settled_kPa"], std["P_settled_kPa"], hp["P_settled_kPa"]],
            catalog_t_fill_none_std_hp_s=[none["t_fill_s"], std["t_fill_s"], hp["t_fill_s"]]),
        trade_off=("Each step of cooling stores more air at the same cut-out pressure but takes longer to reach "
                   "it, and costs more to buy: the standard cooler adds the most mass per dollar; the "
                   "high-performance cooler adds less for a larger price."),
        cross_check=dict(
            insulated_closed_form_mass=hand,
            exact_case=dict(T3_set_C=exact["T3_set_C"], rel_diff=exact["rel_diff"],
                            why="the discharge is never cooler than the room, so a setting at room temperature "
                                "holds the inlet exactly there for the whole fill"),
            hand_argument=("Insulated tank, constant inlet T_in: m2 = m1 + cv*V*(P2 - P1)/(R*cp*T_in), so the "
                           "added mass is inversely proportional to the inlet temperature (in kelvin), and "
                           "T2 = P2*V/(m2*R).")),
        caveat=("The aftercooler cannot heat the air: the inlet is min(T2, T3_set). For settings above room "
                "temperature the "
                "first part of the fill delivers air cooler than the setting, so the closed form "
                "(constant inlet) slightly under-predicts the mass; the gap grows with the setting. With no "
                "aftercooler the inlet is the discharge temperature itself, which rises with the pressure, so no "
                "constant-inlet closed form applies."),
    )


def plot(res) -> str:
    rows, off = res["series"], res["no_aftercooler"]
    x = [r["T3_set_C"] for r in rows]
    x_off = x[-1] + 30.0                                  # the bypassed case, drawn apart at the right
    fig, (a, b) = figure(3.6, 2, 1, sharex=True)
    for ax, key in ((a, "m_cut_kg"), (b, "P_settled_kPa")):
        ax.plot(x, [r["bare"][key] for r in rows], color=INK, marker="o")
        ax.plot(x, [r["insulated"][key] for r in rows], color=HOT, marker="s", ls="--")
        ax.plot([x_off], [off["bare"][key]], color=INK, marker="o", ls="none")
        ax.plot([x_off], [off["insulated"][key]], color=HOT, marker="s", ls="none")
        ax.axvline((x[-1] + x_off) / 2, color=GREY, lw=0.8, ls=":")
        # below its own line, in the clear space between the two tanks (above it, it ran into the title)
        i_lab = x.index(60.0) if 60.0 in x else len(x) // 2
        end_label(ax, x[i_lab], rows[i_lab]["bare"][key], "bare steel tank", dx=0, dy=-9, ha="center", va="top")
        end_label(ax, x[0], rows[0]["insulated"][key], "insulated tank", dx=2, dy=-16, va="top")
    a.plot(x, [r["insulated_closed_form"]["m_cut_kg"] for r in rows], color=COOL, ls="none", marker="x", ms=7,
           mew=1.6)
    end_label(a, x[-1], rows[-1]["insulated_closed_form"]["m_cut_kg"], "closed form,\nconstant inlet",
              dx=-6, dy=14, ha="right", va="bottom")   # above the insulated line, clear of the bottom axis
    a.set_ylabel("Air in the tank\nat cut-out (kg)")
    a.set_title(f"Same {res['fixed']['base']['P_high_kPa']:.0f} kPa cut-out: cooler inlet air, more mass stored")
    b.set_ylabel(f"Settled pressure\nat {C(res['fixed']['base']['T_room_K']):.0f} °C (kPa abs)")
    b.set_title("The extra mass shows up after the tank cools")
    b.set_xticks(x + [x_off], [f"{v:g}" for v in x] + ["no\ncooler"])
    b.set_xlabel("Aftercooler exit setting (°C)")
    return save(fig, "inv3_aftercooler.png")
