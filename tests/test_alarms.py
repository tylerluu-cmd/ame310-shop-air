"""Every alarm is reachable with some purchasable setup and avoidable with another."""
from dataclasses import replace

from airlab import alarms, catalog, game, missions
from airlab.catalog import Build
from airlab.missions import REFERENCE_SOLUTIONS
from airlab.plant import State

CHEAP = catalog.cheapest_build()                          # 2 g/s, eta 0.60, no cooler, 100 L, bare
SMALL_FAST = Build(size="s6", grade="g80", cooler="std", tank="t100", wall="bare")
BIG_TANK = Build(size="s6", grade="g80", cooler="std", tank="t500", wall="bare")


def _ids(run):
    return {a["id"] for a in run.alarm_log}


def _keep(build, **op):
    """The Keep the Tool Running schedule with no budget, so any purchasable build can be tried."""
    ref = REFERENCE_SOLUTIONS["keep_running"]
    return game.simulate(build, replace(missions.KEEP_RUNNING, budget=None), dict(ref["operator"], **op))


def test_reference_keep_running_raises_no_alarm():
    """A good purchasable setup under the cycling tool avoids short-cycling, starvation, cannot-keep-up,
    reserve-low, hot discharge and the relief valve all at once."""
    ref = REFERENCE_SOLUTIONS["keep_running"]
    assert _ids(_keep(ref["build"])) == set()


def test_short_cycle_reachable_and_avoidable():
    assert "short_cycle" in _ids(_keep(SMALL_FAST, P_low=760.0, P_high=810.0))
    assert "short_cycle" not in _ids(_keep(BIG_TANK, P_low=660.0, P_high=820.0))


def test_tool_starved_cannot_keep_up_and_reserve_low_reachable():
    ids = _ids(_keep(CHEAP))
    assert {"tool_starved", "cannot_keep_up", "reserve_low"} <= ids


def test_cannot_keep_up_follows_sustained_not_burst_demand():
    """The 6 g/s bursts average 4.0 g/s. A 4.5 g/s compressor covers that on average, so it is not flagged
    even on a small tank, while a 3 g/s one is flagged although a 500 L tank carries it through the run."""
    small_tank = _keep(Build(size="s45", grade="g80", cooler="std", tank="t100", wall="bare"),
                       P_low=680.0, P_high=800.0)
    assert "cannot_keep_up" not in _ids(small_tank) and small_tank.stats["t_starved"] == 0.0
    big_tank = _keep(Build(size="s3", grade="g80", cooler="none", tank="t500", wall="bare"),
                     P_low=660.0, P_high=820.0)
    assert "cannot_keep_up" in _ids(big_tank) and big_tank.stats["t_starved"] == 0.0


def test_cannot_keep_up_with_an_operator_held_tool():
    fill = missions.free_play(time_limit=300.0, initial_P=900.0)
    over = game.simulate(SMALL_FAST, fill, dict(tool_open=True, tool_demand=0.008))
    under = game.simulate(SMALL_FAST, fill, dict(tool_open=True, tool_demand=0.005))
    assert "cannot_keep_up" in _ids(over) and "cannot_keep_up" not in _ids(under)


def test_reserve_low_does_not_project_past_the_end_of_a_burst():
    """Under a schedule, a deficit that the burst's end relieves before the tank reaches the tool's pressure
    is not reported; without the schedule's end time the same slice would be."""
    c = Build(size="s45", grade="g80", tank="t100").controls()
    c = replace(c, tool_open=True, mdot_tool=0.006, P_tool=620.0)
    s0 = State(t=0.0, m=0.80, T=300.0, comp_on=True)
    s1 = State(t=5.0, m=0.79, T=299.0, comp_on=True)
    assert [a.id for a in alarms.evaluate(s0, s1, c, t_next_change=float("inf"))] == ["reserve_low"]
    assert alarms.evaluate(s0, s1, c, t_next_change=8.0) == []


def test_alarm_ids_and_levels_are_declared():
    seen = _ids(_keep(CHEAP)) | {"short_cycle", "relief_open", "over_budget"}
    assert seen <= set(alarms.ALARM_IDS)
    assert alarms.FORECASTS <= set(alarms.ALARM_IDS)
    assert {e["level"] for e in _keep(CHEAP).alarm_log} == {"limit", "forecast"}


def test_hot_discharge_reachable_and_avoidable_by_grade_and_cut_out():
    fill = missions.free_play(time_limit=1200.0)
    hot = game.simulate(Build(grade="g60"), fill, dict(P_low=700.0, P_high=900.0))
    cool = game.simulate(Build(grade="g80"), fill, dict(P_low=650.0, P_high=800.0))
    assert "hot_discharge" in _ids(hot)
    assert "hot_discharge" not in _ids(cool)
    assert cool.stats["T2_max"] <= alarms.DISCHARGE_T_LIMIT < hot.stats["T2_max"]


def test_relief_reachable_in_manual_and_avoided_in_auto():
    fill = missions.free_play(time_limit=900.0)
    manual = game.simulate(SMALL_FAST, fill, dict(mode="on"))
    auto = game.simulate(SMALL_FAST, fill, dict(mode="auto"))
    assert "relief_open" in _ids(manual) and manual.stats["m_relief"] > 0.0
    assert "relief_open" not in _ids(auto) and auto.stats["m_relief"] == 0.0


def test_over_budget_reachable_and_avoidable():
    assert alarms.over_budget(catalog.best_build().price(), missions.SHOP_READY.budget) is not None
    ref = REFERENCE_SOLUTIONS["shop_ready"]["build"]
    assert alarms.over_budget(ref.price(), missions.SHOP_READY.budget) is None


def test_alarm_fields_are_complete():
    run = _keep(CHEAP)
    s = game.new_mission("keep_running", CHEAP)
    s.start()
    seen = {}
    while s.phase == "running":
        for a in s.step(5.0)["alarms"]:
            seen[a["id"]] = a
    assert set(seen) == _ids(run)
    for a in seen.values():
        assert a["part"] in alarms.PARTS
        assert a["title"] and a["message"].endswith(".")
    log = {e["id"]: e for e in s.view()["alarm_log"]}
    assert all(e["duration"] > 0 and e["first_seen"] <= e["last_seen"] for e in log.values())


def test_forecasts_stay_quiet_or_say_so_once_the_tank_is_below_the_tool():
    """Below the tool's pressure there is nothing left to forecast: reserve_low is not raised (tool_starved
    reports the shortfall) and cannot_keep_up says the tank is already below, not that it lasts 0 s."""
    c = Build(size="s45", grade="g80", tank="t100").controls()
    c = replace(c, tool_open=True, mdot_tool=0.006, P_tool=620.0)
    s0 = State(t=0.0, m=0.60, T=300.0, comp_on=True)
    s1 = State(t=5.0, m=0.59, T=299.0, comp_on=True)       # about 510 kPa in 100 L, below 620 kPa
    found = {a.id: a for a in alarms.evaluate(s0, s1, c, sustained_demand=0.006)}
    assert "reserve_low" not in found and "tool_starved" in found
    assert "already below the tool's 620 kPa" in found["cannot_keep_up"].message
    assert "lasts about" not in found["cannot_keep_up"].message


def test_a_forecast_never_says_zero_seconds():
    for t in (0.0, 0.2, 0.5, 0.99):
        assert alarms._seconds(t) == "under 1 s"
    assert alarms._seconds(1.0) == "about 1 s" and alarms._seconds(42.4) == "about 42 s"
