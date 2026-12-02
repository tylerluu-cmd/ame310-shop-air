"""Session behaviour: equipment lock, control validation, conservation, the view model, determinism, speed."""
import json
import statistics
import time

import pytest

from airlab import alarms, catalog, game, missions
from airlab.missions import MISSIONS, REFERENCE_SOLUTIONS


def _running(key="keep_running"):
    ref = REFERENCE_SOLUTIONS[key]
    s = game.new_mission(key, ref["build"])
    s.set_controls(**ref["operator"])
    s.start()
    return s


def test_equipment_locked_during_run_and_unlocked_by_reset():
    s = _running()
    s.step(5.0)
    with pytest.raises(game.EquipmentLocked):
        s.set_option("tank", "t500")
    with pytest.raises(game.EquipmentLocked):
        s.set_controls(V=0.5)
    s.reset()
    assert s.phase == "build"
    s.set_option("tank", "t500")
    assert s.build.tank == "t500"


def test_mission_fixed_slots_cannot_change():
    s = game.new_mission("predict_sag")
    with pytest.raises(game.EquipmentLocked):
        s.set_option("cooler", "std")


def test_operator_controls_are_validated_and_live():
    s = _running()
    for bad in (dict(P_low=850.0, P_high=840.0), dict(P_high=1080.0), dict(P_low=100.0), dict(mode="fast"),
                dict(aftercooler="half")):
        with pytest.raises(game.InvalidControl):
            s.set_controls(**bad)
    with pytest.raises(game.InvalidControl):          # the mission's schedule drives the tool
        s.set_controls(tool_open=True)
    s.set_controls(P_low=650.0, P_high=850.0, mode="off")
    v = s.step(5.0)
    assert v["switch"]["P_low"] == 650.0 and v["compressor"]["on"] is False


def test_free_play_unlocks_every_control():
    s = game.new_free_play()
    s.set_controls(tool_open=True, tool_demand=0.004, P_tool=550.0, mode="on")
    s.start()
    v = s.step(10.0)
    assert v["tool"]["open"] and v["tool"]["P_required"] == 550.0 and v["money"]["budget"] is None
    with pytest.raises(game.InvalidControl):
        s.set_controls(tool_demand=0.05)


@pytest.mark.parametrize("key", list(MISSIONS))
def test_step_conserves_mass_and_energy(key):
    ref = REFERENCE_SOLUTIONS[key]
    s = game.new_mission(key, ref["build"])
    s.set_controls(**ref["operator"])
    s.start()
    while s.phase == "running":
        v = s.step(7.0)
        assert v["balances"]["mass_rel"] < 1e-9 and v["balances"]["energy_rel"] < 1e-9
    if s.phase == "awaiting_prediction":
        s.submit_prediction(400.0)
    b = s.finish().scorecard.balances
    assert b["mass_rel"] < 1e-9 and b["energy_rel"] < 1e-9


def test_view_model_is_json_serialisable_in_every_phase():
    s = game.new_mission("predict_sag")
    views = [s.view()]
    s.start()
    while s.phase == "running":
        views.append(s.step(10.0))
    views.append(s.view())
    s.submit_prediction(500.0)
    views.append(s.view())
    for v in views:
        json.dumps(v, allow_nan=False)
    run = s.finish()
    json.dumps(run.as_dict(), allow_nan=False)
    for key in ("states", "compressor", "aftercooler", "tank", "tool", "switch", "alarms", "objectives",
                "money", "balances", "clock", "flows"):
        assert key in views[-1]
    assert set(views[-1]["states"]) == {"1", "2", "3"}


def test_simulate_is_deterministic():
    ref = REFERENCE_SOLUTIONS["keep_running"]
    a = game.simulate(ref["build"], "keep_running", ref["operator"]).as_dict()
    b = game.simulate(ref["build"], "keep_running", ref["operator"]).as_dict()
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_result_does_not_depend_on_step_size():
    for key in ("keep_running", "shop_ready"):
        ref = REFERENCE_SOLUTIONS[key]
        fine = game.simulate(ref["build"], key, ref["operator"], dt=1.0).stats
        coarse = game.simulate(ref["build"], key, ref["operator"], dt=10.0).stats
        assert fine["starts"] == coarse["starts"]
        assert fine["W_c"] == pytest.approx(coarse["W_c"], rel=1e-4)
        assert fine["m"] == pytest.approx(coarse["m"], rel=1e-5)
        for k in ("T_max", "T2_max", "P_min_tool", "P_max_tool"):      # tool pressures are None without a tool
            assert fine[k] is coarse[k] is None or fine[k] == pytest.approx(coarse[k], rel=1e-5), k
        assert fine["W_isen"] == pytest.approx(coarse["W_isen"], rel=1e-4)    # exact only while P_ref is linear
        if key == "shop_ready":
            assert fine["t_target"] == pytest.approx(coarse["t_target"], abs=0.01)


@pytest.mark.parametrize("key", list(MISSIONS))
def test_outcome_does_not_depend_on_step_size(key):
    """Objective statuses and the overall score match for step sizes of 1, 5 and 10 s and for fractional
    and irregular steps (slices end exactly on schedule changes and mission end points)."""
    ref = REFERENCE_SOLUTIONS[key]

    def outcome(steps):
        s = game.new_mission(key, ref["build"])
        s.set_controls(**ref["operator"])
        s.start()
        i = 0
        while s.phase == "running":
            s.step(steps[i % len(steps)])
            i += 1
        if s.phase == "awaiting_prediction":
            s.submit_prediction(ref["prediction"](s.view()))
        card = s.finish().scorecard
        return [o["status"] for o in card.objectives], card.overall

    base = outcome([5.0])
    for steps in ([1.0], [10.0], [0.37], [2.9, 0.13, 7.71, 4.05]):
        status, overall = outcome(steps)
        assert status == base[0]
        assert overall == pytest.approx(base[1], abs=0.05)


def test_step_is_fast():
    times = []
    for dt in (1.0, 5.0, 10.0):
        s = _running()
        while s.phase == "running":
            t0 = time.perf_counter()
            s.step(dt)
            times.append(time.perf_counter() - t0)
    mean, worst = statistics.mean(times) * 1e3, max(times) * 1e3
    p95 = sorted(times)[int(0.95 * len(times))] * 1e3
    print(f"\nstep(): {len(times)} calls, mean {mean:.2f} ms, 95th percentile {p95:.2f} ms, worst {worst:.2f} ms")
    assert mean < 10.0 and p95 < 50.0


def test_history_is_bounded_and_spans_the_run():
    s = game.new_free_play(time_limit=1e6)
    s.start()
    for _ in range(game.MAX_HISTORY + 500):
        s.step(1.0)
    h = s.history
    assert len(h["t"]) <= game.MAX_HISTORY
    assert h["t"][0] == 0.0 and h["t"][-1] == s.state.t
    assert all(len(col) == len(h["t"]) for col in h.values())
    assert set(h) == set(game.HISTORY_KEYS)


def test_finish_early_fails_pending_objectives():
    s = _running("shop_ready")
    s.step(30.0)
    card = s.finish().scorecard
    assert not card.passed and card.stars == 0
    assert {o["status"] for o in card.objectives} <= {"passed", "failed"}


def test_compare_reports_every_metric_as_b_minus_a():
    ref = REFERENCE_SOLUTIONS["cheapest_air"]
    a = game.simulate(ref["build"], "cheapest_air", ref["operator"])
    b = game.simulate(ref["build"].with_option("grade", "g70"), "cheapest_air", ref["operator"])
    rows = {r["key"]: r for r in game.compare(a, b.as_dict())}
    assert {"P_final", "T_final", "m_final", "W_c", "Q_ac", "Q_loss", "energy_per_kg", "effectiveness",
            "t_fill", "annual_cost", "score"} <= set(rows)
    w = rows["W_c"]
    assert w["diff"] == pytest.approx(w["b"] - w["a"]) and w["diff"] > 0      # lower grade, more work
    json.dumps(rows, allow_nan=False)


def test_free_play_schedule_drives_tool():
    sched = missions.ToolSchedule.cycle(on=30.0, off=30.0, demand=0.003)
    s = game.new_free_play(catalog.Build(), time_limit=120.0, schedule=sched, initial_P=800.0)
    with pytest.raises(game.InvalidControl):
        s.set_controls(tool_open=True)
    s.start()
    assert s.step(10.0)["tool"]["open"] is True
    assert s.step(25.0)["tool"]["open"] is False


# --------------------------------------------------------------------------- review regressions
@pytest.mark.parametrize("key", ["keep_running", "fix_the_plant"])
@pytest.mark.parametrize("t_stop", [0.0, 30.0])
def test_finishing_before_the_end_condition_abandons_the_mission(key, t_stop):
    """A mission of "<=" limits cannot be won by stopping before its time limit: every pending objective
    fails, the scorecard gives 0 stars, and a later view() agrees."""
    for build in (catalog.cheapest_build(), REFERENCE_SOLUTIONS[key]["build"]):
        s = game.new_mission(key, build)
        s.set_controls(**REFERENCE_SOLUTIONS[key]["operator"])
        s.start()
        if t_stop:
            s.step(t_stop)
        card = s.finish().scorecard
        assert not s.completed and not card.completed
        assert not card.passed and card.stars == 0
        assert {o["status"] for o in card.objectives} == {"failed"}
        assert {o["status"] for o in s.view()["objectives"]} == {"failed"}


def test_finishing_while_awaiting_the_prediction_abandons_it():
    s = game.new_mission("predict_sag")
    s.start()
    while s.phase == "running":
        s.step(20.0)
    card = s.finish().scorecard
    assert not card.completed and card.stars == 0


def test_completed_run_is_flagged():
    s = _running("keep_running")
    while s.phase == "running":
        s.step(50.0)
    assert s.completed and s.view()["completed"] and s.finish().scorecard.completed


@pytest.mark.parametrize("bad", [dict(P_low=float("nan")), dict(P_high=float("nan")), dict(P_low=float("inf")),
                                 dict(P_low="700"), dict(P_high=None), dict(P_low=True),
                                 dict(tool_demand=float("nan")), dict(P_tool=float("nan"))])
def test_non_finite_or_non_numeric_controls_are_rejected(bad):
    s = game.new_free_play()
    with pytest.raises(game.InvalidControl):
        s.set_controls(**bad)
    s.start()
    json.dumps(s.step(10.0), allow_nan=False)


def test_numeric_controls_are_stored_as_float_and_view_is_json():
    s = game.new_free_play()
    s.set_controls(P_low=650, P_high=850)
    assert isinstance(s.operator["P_low"], float)
    s.start()
    json.dumps(s.step(5.0), allow_nan=False)


def test_invalid_inputs_raise_game_errors_only():
    s = game.new_free_play()
    with pytest.raises(game.InvalidOption):
        s.set_option("size", "s99")
    with pytest.raises(game.InvalidOption):
        s.set_option("color", "red")
    assert issubclass(game.InvalidOption, game.GameError)
    p = game.new_mission("predict_sag")
    p.start()
    while p.phase == "running":
        p.step(20.0)
    for bad in ("abc", None, float("nan"), -5.0, True):
        with pytest.raises(game.InvalidControl):
            p.submit_prediction(bad)


@pytest.mark.parametrize("kw", [dict(initial_P=0.0), dict(initial_P=-50.0), dict(initial_P=5000.0),
                                dict(initial_P=float("nan")), dict(time_limit=0.0), dict(time_limit=-10.0),
                                dict(time_limit=float("inf"))])
def test_free_play_rejects_impossible_starting_conditions(kw):
    with pytest.raises(game.InvalidControl):
        game.new_free_play(**kw)


@pytest.mark.parametrize("dt", [0.0, -1.0, float("nan"), float("inf")])
def test_step_that_advances_nothing_changes_nothing(dt):
    s = game.new_free_play()
    s.set_controls(mode="on")
    s.start()
    for _ in range(80):
        v = s.step(10.0)
    alarms = [a["id"] for a in v["alarms"]]
    n = len(s.history["t"])
    assert alarms
    v = s.step(dt)
    assert [a["id"] for a in v["alarms"]] == alarms and len(s.history["t"]) == n


def test_controls_cannot_change_after_the_run():
    s = _running("shop_ready")
    while s.phase == "running":
        s.step(30.0)
    with pytest.raises(game.WrongPhase):
        s.set_controls(P_high=900.0)


def test_history_spacing_stays_uniform(monkeypatch):
    """Thinning keeps one sample interval over the whole run (the early part is not left sparser)."""
    monkeypatch.setattr(game, "MAX_HISTORY", 200)
    s = game.new_free_play(time_limit=1e6)
    s.start()
    for _ in range(3000):
        s.step(1.0)
    t = s.history["t"]
    gaps = [b - a for a, b in zip(t, t[1:])]
    n = len(gaps) // 10
    early, late = statistics.median(gaps[:n]), statistics.median(gaps[-n - 1:-1])
    assert len(t) <= 200 and t[0] == 0.0 and t[-1] == s.state.t
    assert 0.5 <= early / late <= 2.0


def test_predict_the_sag_hides_the_settled_pressure_until_finished():
    s = game.new_mission("predict_sag")
    s.start()
    while s.phase == "running":
        v = s.step(20.0)
        assert v["tank"]["P_settled"] is None
    assert s.phase == "awaiting_prediction"
    assert s.view()["tank"]["P_settled"] is None
    assert all(p is None for p in s.history["P_settled"])
    v = s.submit_prediction(missions.isochoric_prediction(s.view()))
    assert v["tank"]["P_settled"] == pytest.approx(s.stats.P_settled_true, rel=1e-9)
    assert all(isinstance(p, float) for p in s.history["P_settled"])
    json.dumps(s.finish().as_dict(), allow_nan=False)


def test_view_exposes_limits():
    lim = game.new_mission("keep_running").view()["limits"]
    assert lim["T2_max"] == alarms.DISCHARGE_T_LIMIT and lim["starts_per_h"] == 10.0
    assert lim["P_high_max"] == missions.P_HIGH_MAX and lim["P_tool"] == 620.0


@pytest.mark.parametrize("cooler,wall", [("none", "bare"), ("none", "insulated")])
def test_extremes_do_not_depend_on_step_size(cooler, wall):
    """T_max sits at a compressor cut-out inside a slice; switch-event probes make it exact for any step."""
    fill = missions.free_play(time_limit=1200.0)
    op = dict(P_low=700.0, P_high=900.0, tool_open=True, tool_demand=0.0015)
    runs = [game.simulate(catalog.Build(size="s6", cooler=cooler, tank="t100", wall=wall), fill, op, dt=dt).stats
            for dt in (0.5, 7.0, 30.0)]
    for r in runs[1:]:
        for k in ("T_max", "T2_max", "P_min_tool", "P_max_tool"):
            assert r[k] == pytest.approx(runs[0][k], rel=1e-5), k
        assert r["W_isen"] == pytest.approx(runs[0]["W_isen"], rel=1e-3)    # the tool starves while filling


def test_unknown_mission_and_malformed_builds_raise_invalid_option():
    with pytest.raises(game.InvalidOption):
        game.new_mission("bogus")
    s = game.new_free_play()
    for bad in (dict(size="s99", grade="g70", cooler="std", tank="t200", wall="bare"), dict(size="s3"), "s3"):
        with pytest.raises(game.InvalidOption):
            s.set_build(bad)
    s.set_build(dict(size="s6", grade="g80", cooler="hp", tank="t500", wall="finned"))
    assert s.build == catalog.Build(size="s6", grade="g80", cooler="hp", tank="t500", wall="finned")


def test_view_says_why_the_run_ended():
    """The end banner needs the reason: the clock running out before a fill target is not the goal reached."""
    s = game.new_mission("shop_ready")
    assert s.view()["end"]["reason"] is None
    s.start()
    s.step(10.0)
    assert s.view()["end"]["reason"] is None
    s.set_controls(mode="off")
    s.step(s.mission.time_limit)
    end = s.view()["end"]
    assert end["reason"] == "time" and end["goal"] == "pressure" and end["target"] == s.mission.end_target
    assert end["value"] < end["target"]
    sol = missions.REFERENCE_SOLUTIONS["shop_ready"]
    s = game.new_mission("shop_ready", sol["build"])
    s.set_controls(**sol["operator"])
    s.start()
    s.step(s.mission.time_limit)
    assert s.view()["end"]["reason"] == "pressure"


def test_alarm_log_times_do_not_depend_on_step_size():
    """Regression: the warning log took the slice start as first_seen and added whole slices to the
    duration, so the scorecard's times changed with the game speed (360 s / 240 s at dt = 60)."""
    logs = []
    for dt in (0.2, 12.0, 60.0):
        run = game.simulate(catalog.Build(size="s3", grade="g70"), missions.free_play(time_limit=800.0),
                            dict(P_low=700.0, P_high=900.0), dt=dt)        # eta 0.70 to 900 kPa overheats
        logs.append(next(a for a in run.alarm_log if a["id"] == "hot_discharge"))
    for e in logs[1:]:
        assert abs(e["first_seen"] - logs[0]["first_seen"]) <= game.ALARM_LOG_RESOLUTION
        assert abs(e["duration"] - logs[0]["duration"]) <= 2 * game.ALARM_LOG_RESOLUTION
        assert e["occurrences"] == logs[0]["occurrences"]


def test_tool_warnings_clear_when_the_valve_is_closed():
    """Regression: a step that spanned a schedule change kept 'Tool starved' pinned after the tool closed."""
    s = game.new_mission("keep_running")
    s.set_controls(P_low=150.0, P_high=1050.0)
    s.start()
    seen_closed = 0
    while s.phase == "running" and s.state.t < 300.0:
        v = s.step(4.0)
        if not v["tool"]["open"]:
            seen_closed += 1
            assert not {a["id"] for a in v["alarms"]} & game.TOOL_ALARMS, v["clock"]["t"]
    assert seen_closed > 0


def test_compare_fill_time_matches_the_scorecard():
    """Regression: Compare's 'Fill time' fell back to the time to 800 kPa when the mission's own fill was
    never reached; it now shows the scorecard's fill (None) and the service time in its own row. No
    percentage is given for temperatures (a kelvin ratio beside Celsius values)."""
    a = game.simulate(None, "cheapest_air")
    b = game.simulate(None, "shop_ready")
    rows = {r["key"]: r for r in game.compare(a, b)}
    fill_a = next(c for c in a.scorecard.criteria if c.key == "fill")
    assert rows["t_fill"]["a"] == fill_a.value
    assert rows["t_service"]["a"] == a.stats["t_service"]
    assert all(r["rel"] is None for r in rows.values() if r["unit"] == "K")


def test_view_tank_rates_close_the_tank_energy_equation():
    s = game.new_free_play()
    s.set_controls(tool_open=True, tool_demand=0.004)
    s.start()
    v = s.step(120.0)
    r = v["rates"]
    assert abs(r["dU_dt"] - (r["H_in"] - r["H_out"] - r["Q_loss"])) < 1e-9
    assert abs(r["dm_dt"] - (r["m_in"] - r["m_out"])) < 1e-15


@pytest.mark.parametrize("dt", [0.2, 3.0, 12.0, 60.0])
def test_cutout_view_shows_the_compressor_off(dt):
    """Regression: at large steps the state returned at the Predict the Sag cut-out was the instant just
    before the switch flipped, so the prediction screen still showed the compressor running."""
    s = game.new_mission("predict_sag")
    s.start()
    while s.phase == "running":
        v = s.step(dt)
    assert s.phase == "awaiting_prediction"
    assert v["compressor"]["on"] is False and v["compressor"]["W"] == 0.0 and v["flows"]["discharge"] == 0.0


def test_free_play_room_conditions_reach_the_engine():
    """Part F: free play sets the intake/room temperature and pressure; the tank starts at that room air,
    state 1 shows it, and an aftercooler never cools below it."""
    s = game.new_free_play(T_room=308.15, P_room=85.0)
    v = s.view()
    assert v["room"] == dict(P=85.0, T=308.15, T_C=35.0) and v["states"]["1"]["P"] == 85.0
    assert abs(v["tank"]["P"] - 85.0) < 1e-9 and abs(v["tank"]["T"] - 308.15) < 1e-9
    s.set_option("cooler", "hp")                     # sells a 25 C exit, below this room
    s.start()
    v = s.step(60.0)
    assert v["states"]["3"]["T"] >= 308.15 - 1e-9
    for bad in (dict(T_room=200.0), dict(P_room=20.0), dict(T_room=float("nan"))):
        with pytest.raises(game.InvalidControl):
            game.new_free_play(**bad)
    with pytest.raises(game.InvalidControl):          # a start below the (thinner) room air is refused
        game.new_free_play(P_room=85.0, initial_P=80.0)


def test_untouched_free_play_breaks_no_limit():
    """Regression: free play's default build and switch overheated the discharge (383 C, 'Discharge too
    hot' on the scorecard of a run nobody had touched)."""
    run = game.simulate(None, missions.free_play(time_limit=1800.0))
    assert run.stats["T2_max"] <= alarms.DISCHARGE_T_LIMIT
    assert not [a for a in run.alarm_log if a["level"] == "limit"]
