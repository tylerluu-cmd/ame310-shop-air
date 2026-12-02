"""Investigation 7: a second receiver and a pressure regulator under a fixed burst duty (Build mode).

The standard plan's supply side (3.0 g/s, eta 0.80, standard aftercooler, 200 L bare tank, switch 700/800 kPa)
feeds one die grinder (6.0 g/s, minimum 620 kPa, from the Build tool catalog) pulled for BURST_ON s of every
BURST_PERIOD s for one hour, starting with the tank at the cut-out pressure. Two changes are made:
  - a second bare receiver of each catalog size beside the 200 L tank. The two tanks are joined by a short pipe
    of large bore and treated as one control volume with the summed volume and the summed wall UA (a modelling
    assumption, airlab.catalog.Plan.controls);
  - a pressure regulator ahead of the tool, set to REG_SET. It is a throttle: constant enthalpy, so for an ideal
    gas constant temperature, and the tool sees min(tank pressure, set pressure).
Every run goes through the game layer (game.new_build), so the numbers are those the Build results screen shows.
The tool's flow rule is a modelling assumption (airlab.plant.tool_rule): the full demand at or above the tool's
minimum pressure.
"""
from dataclasses import replace

from airlab import alarms, catalog, game
from airlab.catalog import STANDARD_PLAN
from airlab.compressor import compressor
from airlab.properties import K, R

from .common import COOL, GREY, HOT, INK, TEAL, base_controls, describe, end_label, figure, rel, save

TOOL = "die_grinder"
BURST_ON, BURST_PERIOD, BURST_START = 10.0, 30.0, 5.0   # s: trigger pulled 10 s of every 30 s, first at 5 s
DURATION = 3600.0        # s
REG_SET = 650.0          # kPa abs, regulator setting: above the grinder's 620 kPa and below the 700 kPa cut-in
STEP = 5.0               # s, longest step between trigger changes (the session cuts its own slices)
SECOND_TANKS = (None,) + tuple(o.key for o in catalog.CATALOG["tank"])


def _plan(second, regulator):
    tanks = (("t200", "bare"),) + ((((second, "bare")),) if second else ())
    return replace(STANDARD_PLAN, tools=(TOOL,), tanks=tanks, regulator=regulator)


def _events():
    """Trigger changes (t, open) over the run."""
    ev, t = [], BURST_START
    while t < DURATION:
        ev += [(t, True), (t + BURST_ON, False)]
        t += BURST_PERIOD
    return [e for e in ev if e[0] < DURATION]


def _run(second, regulator) -> dict:
    plan = _plan(second, regulator)
    s = game.new_build(plan, time_limit=DURATION, initial_P=STANDARD_PLAN.controls(base_controls()).P_high)
    if regulator:
        s.set_controls(P_reg=REG_SET)
    events = _events()
    s.start()
    while s.phase == "running":
        t = s.state.t
        s.step(min(t + STEP, events[0][0]) - t if events else STEP)
        while s.phase == "running" and events and events[0][0] <= s.state.t + 1e-9:
            s.set_tool(1, events.pop(0)[1])
    m = game.build_measures(s)
    ons = [t for t, e in s.state.switch_log if e == "on"]
    T_hist = s.history["T"]
    return dict(second_tank=second, regulator=regulator, V_total_m3=sum(plan.tank_volumes()),
                UA_total_kW_per_K=sum(plan.tank_UAs()), price_usd=plan.price(), P_low_kPa=s.operator["P_low"],
                P_high_kPa=s.operator["P_high"], starts=m["starts"],
                mean_starts_per_h=3600.0 * (len(ons) - 1) / (ons[-1] - ons[0]) if len(ons) >= 2 else 0.0,
                peak_starts_per_h=m["peak_start_rate"], P_min_tank_kPa=m["P_min_tank"],
                P_min_tool_kPa=m["P_min_supply"], P_max_tool_kPa=m["P_max_supply"], swing_at_tool_kPa=m["swing"],
                t_starved_s=m["t_starved_total"], supplied_fraction=m["supplied_fraction"],
                W_c_kJ=m["W_c"], m_in_kg=m["m_in"], m_tool_kg=m["m_tools"], work_per_kg_kJ_per_kg=m["energy_per_kg"],
                T_max_K=m["T_max"], T_mean_K=sum(T_hist) / len(T_hist),
                annual_total_usd_per_yr=m["annual_total"], warnings=sorted(w["id"] for w in m["warnings"]))


def _hand(r, c) -> dict:
    """Hand values with the average tool demand, as investigation 5: isothermal and insulated-tank limits of the
    starts per hour, and the insulated bound on how far a burst pulls the tank below the cut-in pressure."""
    tool = catalog.tool_type(TOOL)
    mdot_t = tool.demand * BURST_ON / BURST_PERIOD
    band, V, Tr, T = r["P_high_kPa"] - r["P_low_kPa"], r["V_total_m3"], c.T_amb, r["T_mean_K"]
    T3 = min(c.T3_set, compressor(c.P_amb, Tr, r["P_low_kPa"], c.mdot_c, c.eta_c)[1])
    dm = band * V / (R * Tr)
    iso = 3600.0 / (dm / (c.mdot_c - mdot_t) + dm / mdot_t)
    up = K * R / V * (c.mdot_c * T3 - mdot_t * T)
    down = K * R / V * (mdot_t * T)
    ins = 3600.0 / (band / up + band / down)
    excess = (tool.demand - c.mdot_c) * BURST_ON
    return dict(average_demand_kg_per_s=mdot_t, isothermal_starts_per_h=iso, insulated_starts_per_h=ins,
                burst_drawdown_insulated_kPa=K * excess * R * T / V,
                drawdown_simulated_kPa=r["P_low_kPa"] - r["P_min_tank_kPa"])


def _limits_sentence(between) -> str:
    """Where the simulated starts per hour lie against the two hand limits, in words, from the data."""
    inside = [b for b in between if b["isothermal"] <= b["simulated"] <= b["insulated"]]
    above = [b for b in between if b["simulated"] > b["insulated"]]
    nearer = all(b["insulated"] - b["simulated"] < b["simulated"] - b["isothermal"] for b in inside)
    text = f"The simulated rate lies between the two limits in {len(inside)} of {len(between)} cases"
    text += ", nearer the insulated one" if inside and nearer else ""
    if above:
        text += "; it is above the insulated limit for " + ", ".join(
            f"{1000 * b['V_total_m3']:.0f} L ({100 * b['rel_diff_to_insulated']:+.0f} %)" for b in above)
    return text + ". "


def study() -> dict:
    c = STANDARD_PLAN.controls(base_controls())
    rows = [_run(v, reg) for v in SECOND_TANKS for reg in (False, True)]
    for r in rows:
        r["hand"] = _hand(r, c)
    plain = [r for r in rows if not r["regulator"]]
    reg = [r for r in rows if r["regulator"]]
    tank_side = ("starts", "W_c_kJ", "m_in_kg", "m_tool_kg", "P_min_tank_kPa", "T_max_K", "t_starved_s")
    same = [dict(second_tank=a["second_tank"],
                 max_abs_diff={k: abs(a[k] - b[k]) for k in tank_side}) for a, b in zip(plain, reg)]
    one, two = plain[0], next(r for r in plain if r["second_tank"] == "t200")
    tool = catalog.tool_type(TOOL)
    # one burst's air as a share of the air the band holds in the 200 L tank alone: dm = dP*V/(R*T) with the
    # tank at room temperature, dm = dP*V/(k*R*T) for a fast (insulated) change
    band_mass = (one["P_high_kPa"] - one["P_low_kPa"]) * one["V_total_m3"] / (R * c.T_amb)
    inside = [100 * tool.demand * BURST_ON / band_mass * f for f in (1.0, K)]
    ok = [r for r in plain if r["peak_starts_per_h"] <= alarms.SHORT_CYCLE_MAX_RATE]
    between = [dict(V_total_m3=r["V_total_m3"], simulated=r["mean_starts_per_h"],
                    isothermal=r["hand"]["isothermal_starts_per_h"], insulated=r["hand"]["insulated_starts_per_h"],
                    rel_diff_to_insulated=rel(r["hand"]["insulated_starts_per_h"], r["mean_starts_per_h"]))
               for r in plain]
    return dict(
        title="A second receiver and a pressure regulator under a burst duty",
        question=("For a fixed burst duty, what do a second receiver and a pressure regulator do to the pressure "
                  "the tool sees and to the compressor starts per hour?"),
        varied="second receiver (none or each catalog size, bare steel); regulator fitted or not",
        fixed=dict(supply=describe(c), plan="standard plan with one die grinder", tool=dict(
            key=tool.key, name=tool.name, demand_kg_per_s=tool.demand, P_min_kPa=tool.P_min,
            note="tool catalog values are game rules"),
            burst=dict(on_s=BURST_ON, period_s=BURST_PERIOD, first_at_s=BURST_START,
                       average_demand_kg_per_s=tool.demand * BURST_ON / BURST_PERIOD),
            duration_s=DURATION, start=f"tank at the {c.P_high:.0f} kPa cut-out, room temperature, compressor off",
            regulator_set_kPa=REG_SET, short_cycle_limit_starts_per_h=alarms.SHORT_CYCLE_MAX_RATE,
            tank_rule="two tanks = one control volume of the summed volume and summed wall UA (modelling "
                      "assumption)"),
        swept_values=dict(second_tank=list(SECOND_TANKS), regulator=[False, True]),
        series=rows,
        headline=dict(
            starts_per_h_by_total_volume_L={f"{1000 * r['V_total_m3']:.0f}": r["mean_starts_per_h"] for r in plain},
            peak_starts_per_h_by_total_volume_L={f"{1000 * r['V_total_m3']:.0f}": r["peak_starts_per_h"]
                                                 for r in plain},
            starts_200L=one["starts"], starts_200L_plus_200L=two["starts"],
            tool_pressure_range_200L_kPa=[one["P_min_tool_kPa"], one["P_max_tool_kPa"]],
            tool_pressure_range_with_regulator_kPa=[reg[0]["P_min_tool_kPa"], reg[0]["P_max_tool_kPa"]],
            swing_at_tool_200L_kPa=one["swing_at_tool_kPa"], swing_at_tool_with_regulator_kPa=reg[0][
                "swing_at_tool_kPa"],
            short_cycle_limit_starts_per_h=alarms.SHORT_CYCLE_MAX_RATE,
            smallest_total_volume_under_short_cycle_limit_L=1000 * min(r["V_total_m3"] for r in ok) if ok else None,
            regulator_changes_tank_side=any(v > 0 for s in same for v in s["max_abs_diff"].values())),
        trade_off=(f"A second receiver cuts the compressor starts, from {one['mean_starts_per_h']:.1f} per hour with "
                   f"the 200 L tank alone to {plain[-1]['mean_starts_per_h']:.1f} with "
                   f"{1000 * plain[-1]['V_total_m3']:.0f} L in all, but adds its price; the game's peak start rate "
                   f"stays within its {alarms.SHORT_CYCLE_MAX_RATE:.0f} starts/h limit only from "
                   + (f"{1000 * min(r['V_total_m3'] for r in ok):.0f} L. " if ok else "no volume tried. ")
                   + "The regulator holds the tool at one steady pressure instead of the tank's swing, at the cost "
                   "of a lower pressure at the tool than the tank holds."),
        cross_check=dict(
            regulator_tank_side_identical=same,
            starts_per_h_against_hand_limits=between,
            burst_drawdown=[dict(V_total_m3=r["V_total_m3"], simulated_kPa=r["hand"]["drawdown_simulated_kPa"],
                                 hand_insulated_bound_kPa=r["hand"]["burst_drawdown_insulated_kPa"],
                                 within_bound=r["hand"]["drawdown_simulated_kPa"] <=
                                 r["hand"]["burst_drawdown_insulated_kPa"]) for r in plain],
            hand_argument=("As investigation 5: with the average tool demand mdot_t, t_on = dm/(mdot_c - mdot_t), "
                           "t_off = dm/mdot_t, dm = dP*V/(R*T), starts per hour 3600/(t_on + t_off), proportional "
                           "to 1/V (isothermal limit); the insulated limit from dP/dt = k*R/V*(mdot_in*T_in - "
                           "mdot_out*T) with the run's mean tank temperature. A burst that starts the compressor "
                           "keeps pulling the tank down at (burst demand - mdot_c) until it ends. Regulator: the "
                           "tool flow depends only on whether the supply is at or above its minimum, so with the "
                           "setting above 620 kPa and below the tank pressure the tank side of the run must not "
                           "change at all.")),
        caveat=("The regulator result rests on the tool flow rule, a modelling assumption: the tool takes its "
                "rated flow at any pressure at or above its minimum. So in this model a regulator changes only the "
                "pressure the tool sees, never the air it uses, the starts or the work. The hand limits use the "
                "average tool demand, but one burst is "
                f"{min(inside):.0f} % (tank at room temperature) to {max(inside):.0f} % (insulated) of the air "
                "the band holds in the 200 L tank alone, and less in the larger volumes. "
                + _limits_sentence(between)
                + f"The compressor ({1000 * c.mdot_c:.1f} g/s) delivers less than the grinder draws during a burst "
                f"({1000 * tool.demand:.1f} g/s), so the game raises its cannot-keep-up warning in every case; the "
                "tank carries each burst."),
    )


def plot(res) -> list:
    rows = [r for r in res["series"] if not r["regulator"]]
    reg = [r for r in res["series"] if r["regulator"]]
    fx = res["fixed"]
    V = [1000 * r["V_total_m3"] for r in rows]
    fig, (a, b) = figure(6.0, 2, 1, sharex=True)
    a.plot(V, [r["hand"]["isothermal_starts_per_h"] for r in rows], color=COOL, ls="--", lw=1.6)
    a.plot(V, [r["hand"]["insulated_starts_per_h"] for r in rows], color=HOT, ls="--", lw=1.6)
    a.plot(V, [r["mean_starts_per_h"] for r in rows], color=INK, marker="o")
    a.plot(V, [r["peak_starts_per_h"] for r in rows], color=INK, ls=":", lw=1.6, marker="o", mfc="white", ms=5)
    end_label(a, V[1], rows[1]["peak_starts_per_h"], "simulated peak (the game's short-cycling measure)", dx=8,
              dy=4, va="bottom")
    end_label(a, V[-1], rows[-1]["hand"]["insulated_starts_per_h"], "hand, insulated tank", dy=4)
    end_label(a, V[-1], rows[-1]["hand"]["isothermal_starts_per_h"], "hand, tank at room temperature", dy=-4)
    end_label(a, V[-1], rows[-1]["mean_starts_per_h"], "simulated, first to last start", dy=-1)
    a.axhline(fx["short_cycle_limit_starts_per_h"], color=GREY, ls=":", lw=1.2)
    end_label(a, V[-1], fx["short_cycle_limit_starts_per_h"],
              f"short-cycling limit, {fx['short_cycle_limit_starts_per_h']:.0f} starts/h", dx=0, dy=3, va="bottom",
              ha="right")
    a.set_ylim(0, max(r["hand"]["insulated_starts_per_h"] for r in rows) * 1.25)
    a.set_ylabel("Starts per hour,\nfirst to last start")
    ts = fx["burst"]
    a.set_title(f"Compressor starts: grinder {1000 * fx['tool']['demand_kg_per_s']:.0f} g/s for {ts['on_s']:.0f} s "
                f"of every {ts['period_s']:.0f} s,\ncompressor {1000 * fx['supply']['mdot_c_kg_per_s']:.1f} g/s, "
                f"switch {fx['supply']['P_low_kPa']:.0f}/{fx['supply']['P_high_kPa']:.0f} kPa")

    for v, r, q in zip(V, rows, reg):
        b.plot([v - 9, v - 9], [r["P_min_tool_kPa"], r["P_max_tool_kPa"]], color=INK, lw=4, solid_capstyle="butt")
        b.plot([v + 9], [q["P_min_tool_kPa"]], color=TEAL, marker="D", ms=6, ls="none")
    b.axhline(fx["tool"]["P_min_kPa"], color=HOT, ls="--", lw=1.4)
    end_label(b, V[-1] + 190, fx["tool"]["P_min_kPa"], f"grinder needs {fx['tool']['P_min_kPa']:.0f} kPa", dx=0,
              dy=-3, va="top", ha="right", color=HOT)
    end_label(b, V[-1] - 9, 0.5 * (rows[-1]["P_min_tool_kPa"] + rows[-1]["P_max_tool_kPa"]),
              "bars: no regulator,\nthe tool sees the\ntank's whole range", dx=14)
    end_label(b, V[-1] + 9, reg[-1]["P_min_tool_kPa"],
              f"diamonds: regulator\nset to {fx['regulator_set_kPa']:.0f} kPa, steady", dx=8)
    b.set_ylim(fx["tool"]["P_min_kPa"] - 20, max(r["P_max_tool_kPa"] for r in rows) + 25)
    b.set_ylabel("Pressure at the tool\nwhile it runs (kPa abs)")
    b.set_title("Pressure the tool sees over the hour")
    b.set_xlabel("Total receiver volume (L) and starts in the hour: the 200 L tank alone, then with a second bare "
                 "tank")
    b.set_xlim(V[0] - 60, V[-1] + 200)
    b.set_xticks(V, [f"{v:.0f}\n{r['starts']} starts" for v, r in zip(V, rows)])
    return [save(fig, "inv7_receiver_regulator.png")]
