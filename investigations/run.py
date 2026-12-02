"""Run every investigation and write investigations/results.json and investigations/figures/*.png.

    cd AME-310/project/app
    python -m investigations.run

Deterministic: the engine has no randomness, and results.json holds no timestamps or paths, so two runs give
byte-identical JSON. It prints the headline numbers at the end.
"""
import inspect
import json
import platform
import re

import matplotlib
import numpy as np
import scipy

from airlab import alarms, costs, plant, validation

from . import (aftercooler_exit, base_history, checks, efficiency, fill_rate, heat_loss, receiver_regulator,
               steady_transient, switch_band, two_stage)
from .common import BASE_BUILD, FILL_DT, HERE, STIFF_UA, C, base_controls, base_description, clean, fill

INVESTIGATIONS = (
    ("1_fill_rate", fill_rate),
    ("2_efficiency", efficiency),
    ("3_aftercooler_exit", aftercooler_exit),
    ("4_heat_loss", heat_loss),
    ("5_switch_band", switch_band),
)
# Build-mode investigations, added after the instructor's feedback; their plot() returns a list of figures
BUILD_INVESTIGATIONS = (
    ("6_two_stage", two_stage),
    ("7_receiver_regulator", receiver_regulator),
)

ADDITIONS = [
    dict(what="Investigations 6 and 7 on the Build-mode parts: one stage against two stages with an intercooler, "
              "and a second receiver and a pressure regulator under a burst duty.",
         reason="The instructor asked for a Build mode in which the player assembles any plant; these two studies "
                "show what its new parts do, with hand cross-checks."),
    dict(what="base_plant_history: temperature, mass and running energy-balance histories of the base plant over "
              "the Part F run.",
         reason="Part F of the project prompt asks for pressure and temperature histories, a mass-versus-time plot "
                "and an energy balance display."),
]

DEVIATIONS = [
    dict(proposal="Feasibility base case: 200 L tank filled from 1 atm to 9 bar abs at 3 g/s, eta_c = 0.75, room "
                  "20 C; one row held at 20 C, one insulated with the aftercooler to 30 C.",
         now="Base case: the game's free-play plant, game.FREE_PLAY_BUILD with the free-play switch setting "
             "(its values are in baseline.description).",
         reason="The investigations describe the plant the player starts with. At 900 kPa an eta of 0.75 gives a "
                "discharge above the game's discharge-temperature model limit (alarms.DISCHARGE_T_LIMIT); the "
                "free-play plant stays under it."),
    dict(proposal="Investigation 2: compressor efficiency against discharge temperature and energy per kg stored.",
         now="Investigation 2 reports the shaft work per kg delivered (equal to the mass stored, since no air "
             "leaves during a fill), includes eta = 1 as the isentropic end of the sweep, and adds the yearly "
             "cost of each catalog grade (game rule).",
         reason="The yearly cost shows the trade-off between purchase price and electricity that the instructor "
                "asked the game to model. Separately, the proposal's performance feedback compared against an "
                "eta = 1 compressor at the actual tank pressure; the game now uses an isentropic compressor at "
                "the settled pressure, because the former rewards a hot fill (airlab/stats.py)."),
    dict(proposal="Investigation 5: switch band and tank size under tool demand.",
         now="The tool follows the Keep Running mission's duty cycle (bursts) rather than a steady demand.",
         reason="Under a steady demand the lowest tool pressure is simply the cut-in setting, so tank size would "
                "not affect it. The bursts make the minimum pressure depend on the tank size."),
    dict(proposal="Not listed.",
         now="Added a Part F comparison between the steady-flow devices and the transient tank.",
         reason="The project prompt's Part F asks for a comparison between steady-flow operation and transient "
                "system behaviour."),
]


def baseline() -> dict:
    """Key figures of the base plant on one fill from room conditions to the first cut-out."""
    c = base_controls()
    f = fill(c)
    a = costs.annual_cost(BASE_BUILD.price(), f["effectiveness"])
    return dict(
        description=base_description(),
        definition="game.FREE_PLAY_BUILD with the free-play switch setting, filled from room conditions to the "
                   "first cut-out",
        t_fill_s=f["t_fill_s"], W_c_kJ=f["W_c_kJ"], work_per_kg_kJ_per_kg=f["work_per_kg_kJ_per_kg"],
        T2_peak_K=f["T2_cut_K"], T2_peak_C=C(f["T2_cut_K"]), T_cut_K=f["T_cut_K"], T_cut_C=C(f["T_cut_K"]),
        m_cut_kg=f["m_cut_kg"], stored_kg=f["stored_kg"], P_settled_kPa=f["P_settled_kPa"],
        W_dot_cut_kW=f["W_dot_cut_kW"], Q_ac_kJ=f["Q_ac_kJ"], Q_loss_kJ=f["Q_loss_kJ"],
        effectiveness=f["effectiveness"], electricity_cost_of_fill_usd=costs.electricity_cost(f["W_c_kJ"]),
        build_price_usd=BASE_BUILD.price(), annual_electricity_usd_per_yr=a["electricity"],
        annual_capital_usd_per_yr=a["capital"], annual_total_usd_per_yr=a["total"],
        cost_assumptions=dict(costs.ASSUMPTIONS, note="game rules and modelling assumptions, not course theory"))


def meta() -> dict:
    """Software versions and solver settings, read from the code."""
    adv = inspect.signature(plant.advance).parameters
    vsrc = inspect.getsource(validation)
    return dict(
        python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__,
        matplotlib=matplotlib.__version__,
        engine_solver=dict(method=adv["method"].default, rtol=adv["rtol"].default, atol=adv["atol"].default,
                           stepping="plant.advance drives scipy.integrate's solver class step by step and locates "
                                    "pressure-switch crossings with scipy.optimize.brentq on the step's dense "
                                    "output"),
        investigations_solver=f"engine default; Radau for UA >= {STIFF_UA} kW/K (stiff tank temperature)",
        validation_solvers=sorted(set(re.findall(r'method="(\w+)"', vsrc))),
        validation_check_counts=dict(all_checks=len(validation.all_checks()),
                                     build_mode_checks=len(validation.build_mode_checks()),
                                     every_check=len(validation.every_check())),
        alarm_ids=list(alarms.ALARM_IDS), alarm_id_count=len(alarms.ALARM_IDS),
        fill_output_interval_s=FILL_DT,
        units="kPa absolute, K (and C where marked), kg, m3, s, kJ, kW, $")


def main():
    results = dict(meta=meta(), baseline=baseline(), deviations_from_proposal=DEVIATIONS, investigations={})
    figures = {}
    for key, mod in INVESTIGATIONS:
        print(f"running investigation {key} ...", flush=True)
        r = mod.study()
        r["figure"] = mod.plot(r)
        results["investigations"][key] = r
        figures[key] = r["figure"]

    for key, mod in BUILD_INVESTIGATIONS:
        print(f"running investigation {key} ...", flush=True)
        r = mod.study()
        r["figures"] = mod.plot(r)
        results["investigations"][key] = r
    results["additions_after_proposal"] = ADDITIONS

    print("running the steady-flow vs transient comparison ...", flush=True)
    st = steady_transient.study()
    st["figure"] = steady_transient.plot(st)
    results["steady_vs_transient"] = st

    print("running the base-plant histories ...", flush=True)
    bh = base_history.study()
    bh["cross_check"] = dict(same_states_as_steady_vs_transient=base_history.check_same_run(bh, st))
    bh["figures"] = base_history.plot(bh)
    results["base_plant_history"] = bh

    print("running validation ...", flush=True)
    rows = checks.table()
    fills = checks.linear_fills()
    resid = checks.residual_history()
    results["validation"] = dict(
        checks=rows, passed=sum(r["passed"] for r in rows), total=len(rows),
        closed_form_fills=fills, cycling_run_residuals=resid,
        figures=[checks.plot_validation(rows, fills), checks.plot_residuals(resid)],
        cycling_tool_open_periods_s=checks.cycling_tool_periods(), euler_step_ratios=checks.euler_step_ratios(rows))
    brows = checks.build_table()
    results["validation_build"] = dict(
        source="airlab.validation.build_mode_checks()", checks=brows, passed=sum(r["passed"] for r in brows),
        total=len(brows), figure=checks.plot_validation_build(brows))

    path = HERE / "results.json"
    text = json.dumps(clean(results), indent=1, sort_keys=True, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")
    _print_table(results)


KEYS6 = ("one", "two_none", "two_std", "two_hp")


def _print_table(res):
    b = res["baseline"]
    inv = res["investigations"]
    h1, h2, h3, h4, h5 = (inv[k]["headline"] for k, _ in INVESTIGATIONS)
    v, vb = res["validation"], res["validation_build"]
    h6, h7 = inv["6_two_stage"]["headline"], inv["7_receiver_regulator"]["headline"]
    lines = [
        ("Baseline fill time to 800 kPa", f"{b['t_fill_s']:.0f} s"),
        ("Baseline compressor work / per kg", f"{b['W_c_kJ']:.1f} kJ / {b['work_per_kg_kJ_per_kg']:.1f} kJ/kg"),
        ("Baseline discharge T at cut-out", f"{b['T2_peak_C']:.1f} C"),
        ("Baseline settled pressure", f"{b['P_settled_kPa']:.1f} kPa"),
        ("Baseline power at cut-out", f"{b['W_dot_cut_kW']:.3f} kW"),
        ("Baseline price / yearly total", f"${b['build_price_usd']:.0f} / ${b['annual_total_usd_per_yr']:.0f}/yr"),
        ("1 Fill time 2 -> 6 g/s", f"{h1['t_fill_slow_s']:.0f} -> {h1['t_fill_fast_s']:.0f} s"),
        ("1 Settled pressure 2 -> 6 g/s", f"{h1['P_settled_slow_kPa']:.0f} -> {h1['P_settled_fast_kPa']:.0f} kPa"),
        (f"2 eta for the {h2['discharge_limit_C']:.0f} C limit", f"{h2['eta_min_for_discharge_limit']:.3f}"),
        ("2 Work per kg eta 0.60 / 0.88 / 1.0",
         f"{h2['work_per_kg_eta_060_kJ_per_kg']:.1f} / {h2['work_per_kg_eta_088_kJ_per_kg']:.1f} / "
         f"{h2['work_per_kg_isentropic_kJ_per_kg']:.1f} kJ/kg"),
        ("2 Cheapest grade per year",
         f"{h2['cheapest_grade_per_year']} ${h2['cheapest_grade_total_usd_per_yr']:.0f}/yr"),
        ("3 Mass at cut-out, bare: coolest setting / none",
         f"{h3['m_cut_bare_20C_kg']:.3f} / {h3['m_cut_bare_no_cooler_kg']:.3f} kg"),
        ("4 Fill time insulated / isothermal", f"{h4['t_fill_insulated_s']:.0f} / {h4['t_fill_isothermal_s']:.0f} s"),
        ("4 Settled insulated / isothermal",
         f"{h4['P_settled_insulated_kPa']:.0f} / {h4['P_settled_isothermal_kPa']:.0f} kPa"),
        ("5 Feasible bands (kPa) by tank", json.dumps(h5["feasible_bands_kPa_by_tank"])),
        ("6 Hottest discharge at 800 kPa: one / two none / std / hp",
         " / ".join(f"{h6['hottest_discharge_at_800_kPa_C'][k]:.1f}" for k in KEYS6) + " C"),
        ("6 Work per kg at 800 kPa: one / two none / std / hp",
         " / ".join(f"{h6['work_per_kg_at_800_kPa_kJ_per_kg'][k]:.1f}" for k in KEYS6) + " kJ/kg"),
        ("6 Pressure where the hottest stage reaches the limit",
         " / ".join(f"{h6['limit_crossing_kPa'][k]:.0f}" for k in KEYS6) + " kPa"),
        ("6 Yearly total: one / two none / std / hp",
         " / ".join(f"${h6['annual_total_usd_per_yr'][k]:.0f}" for k in KEYS6) + "/yr"),
        ("7 Starts per hour by total volume (L)",
         ", ".join(f"{k}: {v:.1f}" for k, v in h7["starts_per_h_by_total_volume_L"].items())),
        ("7 Tool pressure 200 L, no regulator / regulator",
         f"{h7['tool_pressure_range_200L_kPa'][0]:.0f}-{h7['tool_pressure_range_200L_kPa'][1]:.0f} / "
         f"{h7['tool_pressure_range_with_regulator_kPa'][0]:.0f} kPa"),
        ("Validation checks", f"{v['passed']} of {v['total']} pass"),
        ("Build-mode validation checks", f"{vb['passed']} of {vb['total']} pass"),
        ("Cycling run max residual mass / energy",
         f"{v['cycling_run_residuals']['max_mass_residual_rel']:.1e} / "
         f"{v['cycling_run_residuals']['max_energy_residual_rel']:.1e}"),
    ]
    w = max(len(k) for k, _ in lines)
    print()
    for k, val in lines:
        print(f"{k:<{w}}  {val}")


if __name__ == "__main__":
    main()
