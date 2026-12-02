"""Build mode: the plan type, the engine's new parts, the session, its warnings, results and comparisons.

The new parts must leave the original plant untouched (the other test files and airlab.validation pin that),
and must each agree with a hand calculation (airlab.validation.build_mode_checks)."""
import json
import math
from dataclasses import replace

import pytest

from airlab import alarms, catalog, game, missions, validation
from airlab.catalog import Plan
from airlab.plant import Controls, advance, balances, compression, initial_state, snapshot, state_keys
from airlab.properties import CP, K

FULL = Plan(stages=2, intercooler="std", aftercooler="hp", tanks=(("t200", "bare"), ("t100", "finned")),
            regulator=True, tools=("spray_gun", "blow_gun", "die_grinder"))


# --------------------------------------------------------------------------- the plan
def test_standard_plan_is_the_free_play_plant_with_one_impact_wrench():
    p = catalog.STANDARD_PLAN
    assert p == Plan()
    assert p.controls() == game.FREE_PLAY_BUILD.controls()          # the same engine plant, bit for bit
    wrench = catalog.tool_type("impact_wrench")
    assert (wrench.demand, wrench.P_min) == (Controls().mdot_tool, Controls().P_tool)
    assert p.price() == game.FREE_PLAY_BUILD.price() + wrench.price == 1600.0


@pytest.mark.parametrize("kw, words", [
    (dict(stages=2), "intercooler choice"),
    (dict(intercooler="std"), "one-stage"),
    (dict(stages=3), "one or two stages"),
    (dict(stages=True), "one or two stages"),
    (dict(size="s9"), "compressor size"),
    (dict(aftercooler="ice"), "aftercooler"),
    (dict(tanks=()), "receiver tanks"),
    (dict(tanks=(("t200", "bare"),) * 3), "receiver tanks"),
    (dict(tanks=(("t200",),)), "(size, wall) pair"),
    (dict(tanks=(("t900", "bare"),)), "Unknown tank"),
    (dict(tanks=(("t200", "gold"),)), "tank wall"),
    (dict(regulator="yes"), "regulator"),
    (dict(tools=()), "one to 3 tools"),
    (dict(tools=("impact_wrench",) * 4), "one to 3 tools"),
    (dict(tools=("hammer",)), "Unknown tool"),
])
def test_invalid_plans_raise_a_readable_game_error(kw, words):
    with pytest.raises(game.InvalidOption) as e:
        Plan(**kw)
    assert isinstance(e.value, game.GameError) and words in str(e.value)


def test_plan_maps_to_engine_controls():
    c = FULL.controls(tools_open=[True, False, True])
    assert (c.stages, c.intercooler_on, c.T_ic_set, c.cooler_on, c.T3_set) == (2, True, 323.15, True, 298.15)
    assert c.V == pytest.approx(0.300)
    assert c.UA == pytest.approx(catalog.U_WALL["bare"] * catalog.tank_area(0.2)
                                 + catalog.U_WALL["finned"] * catalog.tank_area(0.1))
    assert (c.tool_open, c.mdot_tool, c.P_tool) == (True, 0.003, 400.0)
    assert c.extra_tools == ((False, 0.0015, 300.0), (True, 0.006, 620.0))
    assert math.isinf(c.P_reg)                                      # the set pressure is an operator setting
    assert Plan(stages=2, intercooler="none").controls().intercooler_on is False


def test_plan_price_is_the_sum_of_its_parts():
    parts = FULL.parts()
    assert [p["part"] for p in parts] == ["compressor", "grade", "second_stage", "intercooler", "aftercooler",
                                          "tank_1", "wall_1", "tank_2", "wall_2", "regulator", "tool_1",
                                          "tool_2", "tool_3"]
    assert FULL.price() == sum(p["price"] for p in parts) == 3395.0


def test_plan_round_trips_through_json_and_with_option():
    d = json.loads(json.dumps(FULL.as_dict()))
    assert Plan.from_dict(d) == FULL
    two = Plan().with_option("stages", 2)
    assert two.intercooler == "none" and two.with_option("stages", 1).intercooler is None
    with pytest.raises(game.InvalidOption):
        Plan().with_option("colour", "red")
    with pytest.raises(game.InvalidOption):
        Plan.from_dict(dict(size="s3", wheels=4))


def test_catalog_prices_sorted_and_tools_distinct():
    for opts in (catalog.STAGE_OPTIONS, catalog.INTERCOOLER_OPTIONS):
        prices = [o.price for o in opts]
        assert prices == sorted(prices)
    assert len({(t.demand, t.P_min) for t in catalog.TOOLS}) == len(catalog.TOOLS) >= 3
    assert len({t.P_min for t in catalog.TOOLS}) >= 3
    for o in catalog.INTERCOOLER_OPTIONS:
        assert dict(o.params)["T_ic_set"] >= Controls().T_amb     # never below the room


# --------------------------------------------------------------------------- the engine's new parts
def test_original_plant_integrates_exactly_the_original_state():
    assert state_keys(Controls()) == ("m", "T", "W_c", "Q_ac", "Q_loss", "m_in", "m_tool", "m_relief", "E_out",
                                      "t_starved")
    assert state_keys(FULL.controls()) == state_keys(Controls()) + ("Q_ic", "m_tool_2", "t_starved_2",
                                                                    "m_tool_3", "t_starved_3")


def test_two_stages_without_intercooling_need_more_work_than_with_it():
    one = replace(Controls(), eta_c=0.8)
    hot = replace(one, stages=2, intercooler_on=False)
    cool = replace(hot, intercooler_on=True, T_ic_set=one.T_amb)
    w = {k: compression(900.0, 0.003, c)["W"] for k, c in (("one", one), ("hot", hot), ("cool", cool))}
    assert w["cool"] < w["one"] < w["hot"]
    # each stage of the intercooled machine has the pressure ratio sqrt(900/101.325)
    st = compression(900.0, 0.003, cool)["stages"]
    assert st[0]["P_out"] / st[0]["P_in"] == pytest.approx(st[1]["P_out"] / st[1]["P_in"], rel=1e-12)
    assert st[0]["P_out"] == pytest.approx(math.sqrt(101.325 * 900.0), rel=1e-12)


def test_regulator_supply_and_tool_flows():
    c = replace(FULL.controls(tools_open=[True, True, True]), P_reg=500.0)
    hi = snapshot(initial_state(c, P0=800.0, T0=300.0), c)
    assert hi["P_supply"] == 500.0 and hi["mdot_tools"] == [0.003, 0.0015, 0.006 * (500 - 101.325) / (620 - 101.325)]
    assert hi["starved_tools"] == [False, False, True] and hi["mdot_tool"] == pytest.approx(sum(hi["mdot_tools"]))
    lo = snapshot(initial_state(c, P0=350.0, T0=300.0), c)
    assert lo["P_supply"] == pytest.approx(350.0) and lo["starved_tools"] == [True, False, True]


def test_build_mode_validation_checks_pass_and_come_after_the_original_ones():
    every = validation.every_check()
    names = [r["name"] for r in every]
    assert names[:18] == [r["name"] for r in validation.all_checks()]
    assert len(names) == 18 + len(validation.build_mode_checks()) and len(set(names)) == len(names)
    assert all(r["ok"] for r in every), [r["name"] for r in every if not r["ok"]]


def test_two_stage_hand_numbers():
    """The two-stage check, by hand once more: 101.325 -> 900 kPa, eta 0.80, intercooler to 30 C."""
    a = (K - 1) / K
    P_i = math.sqrt(101.325 * 900.0)
    T_a = 293.15 * (1 + ((P_i / 101.325) ** a - 1) / 0.8)
    T_2 = 303.15 * (1 + ((900.0 / P_i) ** a - 1) / 0.8)
    got = compression(900.0, 0.003, validation.TWO_STAGE)
    assert got["stages"][0]["T_out"] == pytest.approx(T_a, rel=1e-12) == pytest.approx(427.405, abs=1e-3)
    assert got["T2"] == pytest.approx(T_2, rel=1e-12) == pytest.approx(441.985, abs=1e-3)
    assert got["W"] / 0.003 == pytest.approx(CP * (T_a - 293.15 + T_2 - 303.15), rel=1e-12)


# --------------------------------------------------------------------------- the session
def test_build_session_life_cycle():
    s = game.new_build(budget=2500.0)
    assert s.build == catalog.STANDARD_PLAN and s.spend == 1600.0 and not s.over_budget
    s.set_option("stages", 2)
    s.set_option("intercooler", "std")
    s.set_option("tools", ("impact_wrench", "blow_gun"))
    assert s.operator["tools_open"] == [False, False]
    assert s.spend == 1600.0 + 450.0 + 150.0 + 25.0
    s.set_option("tanks", (("t500", "bare"), ("t300", "finned")))
    assert s.over_budget and [a["id"] for a in s.view()["alarms"]] == ["over_budget"]
    with pytest.raises(game.OverBudget):
        s.start()
    s.set_budget(None)                                   # unlimited
    s.set_conditions(time_limit=300.0, T_room=303.15, initial_P=500.0)
    s.set_controls(tools_open=[True, False], P_high=850.0)
    s.start()
    with pytest.raises(game.EquipmentLocked):
        s.set_option("regulator", True)
    with pytest.raises(game.WrongPhase):
        s.set_conditions(time_limit=60.0)
    s.set_tool(2, True)
    while s.phase == "running":
        v = s.step(20.0)
    assert v["clock"]["t"] == 300.0 and v["room"]["T"] == 303.15
    r = s.finish()
    assert isinstance(r, game.BuildSummary) and r.plan == s.build.as_dict() and r.budget is None
    assert r.script[0][0] == 0.0 and r.script[0][1]["tools_open"] == [True, False]
    assert r.script[1][1] == dict(tools_open=[True, True])
    json.dumps(r.as_dict())
    s.reset()
    assert s.phase == "build" and s.script == []


@pytest.mark.parametrize("changes, error", [
    (dict(tools_open=[True]), game.InvalidControl),
    (dict(tools_open=[1, 0]), game.InvalidControl),
    (dict(P_reg=100.0), game.InvalidControl),
    (dict(P_reg=float("nan")), game.InvalidControl),
    (dict(intercooler="off"), game.InvalidControl),
    (dict(P_high=1080.0), game.InvalidControl),
    (dict(tool_demand=0.003), game.InvalidControl),
    (dict(size="s6"), game.EquipmentLocked),
    (dict(V=0.5), game.EquipmentLocked),
])
def test_build_controls_are_validated(changes, error):
    s = game.new_build(Plan(tools=("impact_wrench", "blow_gun")))
    before = dict(s.operator)
    with pytest.raises(error):
        s.set_controls(**changes)
    assert s.operator == before


def test_invalid_budget_and_conditions_raise():
    with pytest.raises(game.InvalidControl):
        game.new_build(budget=100.0)
    with pytest.raises(game.InvalidControl):
        game.new_build(budget=float("inf"))
    with pytest.raises(game.InvalidControl):
        game.new_build(T_room=400.0)
    with pytest.raises(game.InvalidOption):
        game.new_build(plan="big")
    with pytest.raises(game.InvalidControl):
        game.new_build().set_tool(2, True)
    assert game.new_build(budget=catalog.BUILD_BUDGETS[0]).budget == 1500.0


def test_standard_build_run_matches_free_play_physics():
    """The standard plan with its wrench held open is free play's plant with its tool open at 2 g/s."""
    b = game.simulate_build(None, [(0.0, dict(tools_open=[True], P_high=800.0))], time_limit=600.0)
    f = game.simulate(game.FREE_PLAY_BUILD, missions.free_play(time_limit=600.0),
                      dict(tool_open=True, tool_demand=0.002, P_tool=620.0))
    for k in ("W_c", "m_in", "m_tool", "T_max", "T2_max", "starts", "t_starved"):
        assert b.stats[k] == pytest.approx(f.stats[k], rel=1e-12, abs=1e-12), k


# --------------------------------------------------------------------------- the view
def _layout(v):
    return [p["role"] for p in v["layout"]["points"]], [d["id"] for d in v["layout"]["devices"]]


def test_every_mode_reports_layout_rated_and_live():
    for s in (game.new_mission("shop_ready"), game.new_free_play(), game.new_build(FULL)):
        v = s.view()
        json.dumps(v)
        assert {"layout", "rated", "live"} <= set(v)
        assert set(v["live"]["points"]) == {p["id"] for p in v["layout"]["points"]}
        assert [p["id"] for p in v["layout"]["points"]] == [str(i) for i in range(1, len(v["layout"]["points"]) + 1)]
    roles, devices = _layout(game.new_mission("shop_ready").view())
    assert roles == ["intake", "compressor_out", "aftercooler_out", "tank"]
    assert devices == ["stage_1", "aftercooler", "tank", "tool_1", "relief"]
    roles, devices = _layout(game.new_build(FULL).view())
    assert roles == ["intake", "stage_1_out", "intercooler_out", "stage_2_out", "aftercooler_out", "tank",
                     "regulator_out"]
    assert devices == ["stage_1", "intercooler", "stage_2", "aftercooler", "tank", "regulator", "tool_1",
                       "tool_2", "tool_3", "relief"]
    roles, _ = _layout(game.new_build(Plan(stages=2, intercooler="none", aftercooler="none")).view())
    assert roles == ["intake", "stage_1_out", "stage_2_out", "tank"]


def test_view_rated_attributes_come_from_the_catalog():
    v = game.new_build(FULL).view()
    r = v["rated"]
    assert (r["compressor"]["mdot"], r["compressor"]["eta"], r["compressor"]["stages"]) == (0.003, 0.80, 2)
    assert r["compressor"]["price"] == 550.0 + 350.0 + 450.0
    assert r["intercooler"]["T_set"] == 323.15 and r["aftercooler"]["T_set"] == 298.15
    assert [t["V"] for t in r["tanks"]] == [0.2, 0.1] and r["tank_total"]["V"] == pytest.approx(0.3)
    assert [(t["demand"], t["P_min"]) for t in r["tools"]] == [(0.003, 400.0), (0.0015, 300.0), (0.006, 620.0)]
    assert r["regulator"]["price"] == catalog.REGULATOR_PRICE
    kr = game.new_mission("keep_running").view()["rated"]["tools"][0]
    assert (kr["demand"], kr["P_min"], kr["price"]) == (0.006, 620.0, None)


def test_view_live_values_follow_the_air_path():
    s = game.new_build(FULL, initial_P=600.0)
    s.set_controls(tools_open=[True, False, False], P_reg=450.0)
    s.start()
    v = s.step(1.0)
    pts, dev = v["live"]["points"], v["live"]["devices"]
    assert pts["1"]["T"] == 293.15 and pts["2"]["P"] == pytest.approx(math.sqrt(101.325 * pts["4"]["P"]))
    assert pts["3"]["T"] == pytest.approx(323.15) and pts["5"]["T"] == pytest.approx(298.15)
    assert pts["7"]["P"] == 450.0 and pts["7"]["T"] == pts["6"]["T"]           # constant-enthalpy throttle
    assert dev["stage_1"]["W"] + dev["stage_2"]["W"] == pytest.approx(v["compressor"]["W"])
    assert dev["regulator"]["regulating"] and dev["tool_1"]["flow"] == 0.003
    # the original view keys keep their meaning: 2 = compressor discharge into the aftercooler
    assert v["states"]["2"]["T"] == pytest.approx(pts["4"]["T"]) and v["states"]["3"]["T"] == pts["5"]["T"]


# --------------------------------------------------------------------------- warnings
def test_second_stage_discharge_alarm():
    """Two economy stages with no intercooler at a 1050 kPa cut-out: stage 1 stays under 320 C, stage 2 does not."""
    plan = Plan(grade="g60", stages=2, intercooler="none", tanks=(("t100", "bare"),))
    r = game.simulate_build(plan, [(0.0, dict(P_low=950.0, P_high=1050.0))], time_limit=900.0)
    ids = {a["id"] for a in r.alarm_log}
    assert "hot_discharge_2" in ids and "hot_discharge" not in ids
    assert r.measures["T2_max_stages"][0] < alarms.DISCHARGE_T_LIMIT < r.measures["T2_max_stages"][1]
    cooled = game.simulate_build(replace(plan, intercooler="hp"), [(0.0, dict(P_low=950.0, P_high=1050.0))],
                                 time_limit=900.0)
    assert not {"hot_discharge", "hot_discharge_2"} & {a["id"] for a in cooled.alarm_log}


def test_each_tool_has_its_own_starved_alarm():
    plan = Plan(tools=("blow_gun", "die_grinder"))
    s = game.new_build(plan, initial_P=500.0)            # above the blow gun's 300 kPa, below the grinder's 620
    s.set_controls(tools_open=[True, True], mode="off")
    s.start()
    v = s.step(5.0)
    live = {a["id"]: a for a in v["alarms"]}
    assert "tool_starved_2" in live and live["tool_starved_2"]["part"] == "tool_2" and "tool_starved" not in live
    s.set_tool(2, False)
    assert "tool_starved_2" not in {a["id"] for a in s.step(5.0)["alarms"]}
    assert set(alarms.ALARM_IDS) >= {"hot_discharge_2", "tool_starved_2", "tool_starved_3"}


def test_the_regulator_can_starve_a_tool_the_tank_could_supply():
    plan = Plan(regulator=True, tools=("impact_wrench",))
    s = game.new_build(plan, initial_P=900.0)
    s.set_controls(tools_open=[True], P_reg=500.0)
    s.start()
    v = s.step(5.0)
    assert v["tank"]["P"] > 620.0 and "tool_starved" in {a["id"] for a in v["alarms"]}
    assert v["live"]["devices"]["tool_1"]["starved"]


@pytest.mark.parametrize("P_reg", [200.0, 390.0])
def test_a_regulator_below_the_tools_minimum_is_not_called_an_undersized_compressor(P_reg):
    """Review blocker: three open tools rated 6.5 g/s in total behind a regulator set below their minimum draw
    only the tool rule's flow at the set pressure (2.1 or 5.5 g/s), less than the 6.0 g/s delivered. The
    compressor cycles with the tank above 700 kPa, so 'cannot keep up' and its stored-air forecast are false."""
    plan = Plan(size="s6", grade="g80", stages=2, intercooler="std", aftercooler="std", regulator=True,
                tools=("impact_wrench", "spray_gun", "blow_gun"))
    run = game.simulate_build(plan, [(0.0, dict(tools_open=[True, True, True], P_reg=P_reg))], initial_P=900.0)
    c = replace(plan.controls(tools_open=[True, True, True]), P_reg=P_reg)
    draw, P_need = alarms.open_demand(c)
    assert draw < c.mdot_c and P_need == P_reg
    assert run.measures["P_min_tank"] > 699.0 and run.measures["starts"] >= 2
    assert "cannot_keep_up" not in {a["id"] for a in run.alarm_log}
    assert "reserve_low" not in {a["id"] for a in run.alarm_log}


def test_a_regulator_at_the_tools_minimum_still_reports_a_real_shortfall():
    """The same plant with the regulator at 620 kPa draws the full 6.5 g/s against 6.0 g/s: still flagged."""
    plan = Plan(size="s6", grade="g80", stages=2, intercooler="std", aftercooler="std", regulator=True,
                tools=("impact_wrench", "spray_gun", "blow_gun"))
    s = game.new_build(plan, initial_P=900.0)
    s.set_controls(tools_open=[True, True, True], P_reg=620.0)
    s.start()
    found = {a["id"]: a for a in s.step(5.0)["alarms"]}
    assert "6.5 g/s" in found["cannot_keep_up"]["message"]
    assert "above the regulator's 620 kPa" in found["cannot_keep_up"]["message"]


# --------------------------------------------------------------------------- results and comparison
def test_measures_and_comparison_with_the_standard_plant():
    script = [(0.0, dict(tools_open=[True, False, False], P_reg=450.0)), (200.0, dict(tools_open=[True, True, True])),
              (400.0, dict(tools_open=[False, False, False]))]
    r = game.simulate_build(FULL, script, time_limit=900.0)
    m = r.measures
    assert len(m["T2_max_stages"]) == 2 and len(m["tools"]) == 3
    assert m["annual_total"] == pytest.approx(m["annual_equipment"] + m["annual_electricity"])
    assert m["annual_equipment"] == pytest.approx(FULL.price() / 7.0)
    assert m["mass_residual_rel"] < 1e-9 and m["energy_residual_rel"] < 1e-9
    assert sum(t["m_used"] for t in m["tools"]) == pytest.approx(m["m_tools"], rel=1e-12)
    assert m["tools"][0]["t_open"] == pytest.approx(400.0) and m["tools"][1]["t_open"] == pytest.approx(200.0)
    cmp = game.compare_to_standard(r)
    assert {p["part"] for p in cmp["parts"]} == {"stages", "intercooler", "aftercooler", "tanks", "regulator"}
    row = {x["key"]: x for x in cmp["metrics"]}
    assert row["T2_max_2"]["a"] is None and row["T2_max_2"]["diff"] is None
    assert row["price"]["diff"] == FULL.price() - catalog.standard_counterpart(FULL).price()
    for x in cmp["metrics"]:
        if x["diff"] is not None:
            assert x["diff"] == pytest.approx(x["b"] - x["a"])


def test_the_standard_plant_compared_with_itself_changes_nothing():
    r = game.simulate_build(None, [(0.0, dict(tools_open=[True])), (100.0, dict(tools_open=[False]))],
                            time_limit=400.0)
    cmp = game.compare_to_standard(r)
    assert cmp["parts"] == []
    assert all(x["diff"] in (None, 0.0) for x in cmp["metrics"]), [x for x in cmp["metrics"] if x["diff"]]


def test_build_runs_open_in_compare_beside_mission_runs():
    b = game.simulate_build(FULL, [(0.0, dict(tools_open=[True, False, False]))], time_limit=300.0)
    m = game.simulate(None, "shop_ready")
    rows = {x["key"]: x for x in game.compare(m, b.as_dict())}
    assert rows["V"]["b"] == pytest.approx(300.0) and rows["V"]["a"] == pytest.approx(200.0)
    assert game.compare_builds(b, b)["parts"] == []
    with pytest.raises(game.InvalidControl):     # a plan with one tool cannot replay three triggers
        game.simulate_build(None, b.script, time_limit=300.0)


# --------------------------------------------------------------------------- Part D: Keep the Tool Running
def test_keep_running_three_star_plant_keeps_up_with_the_tool():
    """The stored 3-star answer must sustain the tool's average demand, not just outlast a 10-minute job."""
    sol, m = missions.THREE_STAR_SOLUTIONS["keep_running"], missions.KEEP_RUNNING
    assert sol["build"].controls().mdot_c >= m.schedule.average_demand()
    run = game.simulate(sol["build"], "keep_running", sol["operator"])
    assert run.scorecard.stars == 3
    assert "cannot_keep_up" not in {a["id"] for a in run.alarm_log}
    assert run.stats["t_starved"] < missions.STARVED_TOLERANCE


def test_wall_notes_quote_the_engine_values():
    """Checker finding: the notes once said 0.6 and 14 W/m2-K where the engine uses 0.62687 and 13.636."""
    notes = {o.key: o.note for o in catalog.CATALOG["wall"]}
    assert "0.63 W/m2-K" in notes["insulated"] and "13.6 W/m2-K" in notes["finned"] and "6.0 W/m2-K" in notes["bare"]


def test_balances_close_for_a_two_stage_two_tank_plant():
    c = replace(FULL.controls(replace(Controls(), P_low=600.0, P_high=800.0), tools_open=[True, True, True]),
                P_reg=500.0)
    s = advance(initial_state(c), c, 1200.0)
    b = balances(s, c)
    assert b["mass_rel"] < 1e-9 and b["energy_rel"] < 1e-9 and s.Q_ic > 0.0


def test_build_results_do_not_depend_on_step_size():
    """The interface steps on frame ticks while compare_to_standard replays at 5 s, so the measures must not
    move with the step: a cycling three-tool plant at dt = 1, 5 and 30 s."""
    script = [(0.0, dict(tools_open=[True, False, False], P_reg=450.0, P_low=650.0, P_high=800.0)),
              (200.0, dict(tools_open=[True, True, False])), (450.0, dict(tools_open=[False, False, True])),
              (520.0, dict(tools_open=[False, False, False]))]
    plan = replace(FULL, size="s6", tanks=(("t100", "bare"),))
    runs = [game.simulate_build(plan, script, time_limit=900.0, initial_P=700.0, dt=dt).measures
            for dt in (1.0, 5.0, 30.0)]
    assert runs[0]["starts"] >= 2
    for m in runs[1:]:
        assert m["starts"] == runs[0]["starts"]
        assert {w["id"] for w in m["warnings"]} == {w["id"] for w in runs[0]["warnings"]}
        for k in ("W_c", "m_in", "m_tools", "P_min_supply", "P_max_supply", "t_first_cutout"):
            assert m[k] == pytest.approx(runs[0][k], rel=1e-6), k
        assert m["T2_max_stages"] == pytest.approx(runs[0]["T2_max_stages"], rel=1e-6)
        assert [t["t_starved"] for t in m["tools"]] == pytest.approx([t["t_starved"] for t in runs[0]["tools"]],
                                                                     abs=1e-3)


def test_build_conservation_check_can_fail_a_first_order_integrator():
    """Review finding: a 1e-3 balance limit also passed forward Euler. The Build-mode limit is tight enough that
    Euler at a 0.5 s step misses it by more than four orders of magnitude while RK45 passes."""
    rk = validation.build_conservation()
    euler = validation.build_conservation(euler_h=0.5)
    assert all(r["ok"] for r in rk) and rk[0]["tol"] == validation.BUILD_BALANCE_TOL
    assert euler[1]["rel_err"] > 1e4 * validation.BUILD_BALANCE_TOL and not euler[1]["ok"]


def test_regulated_discharge_matches_the_isentropic_hand_value():
    assert all(r["ok"] for r in validation.regulated_discharge())
