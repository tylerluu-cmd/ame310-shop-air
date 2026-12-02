"""Every mission is winnable inside its budget, the cheapest build fails, and the best build is unaffordable.
Three stars are reachable in every mission but not with the default equipment or a typical answer.

The winning setups are the documented solutions in airlab.missions (REFERENCE_SOLUTIONS,
ALTERNATIVE_SOLUTIONS and THREE_STAR_SOLUTIONS); their scores and stars are pinned so a change to the
balance shows up here.
"""
import pytest

from airlab import catalog, game, missions
from airlab.missions import ALTERNATIVE_SOLUTIONS, MISSIONS, REFERENCE_SOLUTIONS, THREE_STAR_SOLUTIONS

KEYS = list(MISSIONS)


def _run(key, build, prediction=None):
    ref = REFERENCE_SOLUTIONS[key]
    return game.simulate(build, key, ref["operator"], prediction=prediction or ref.get("prediction"))


@pytest.mark.parametrize("key", KEYS)
def test_reference_solution_wins_inside_budget(key):
    ref = REFERENCE_SOLUTIONS[key]
    mission = MISSIONS[key]
    assert catalog.spend(ref["build"], mission.starting_build) <= mission.budget
    run = _run(key, ref["build"])
    failed = [o for o in run.scorecard.objectives if o["status"] != "passed"]
    assert not failed, failed
    assert run.scorecard.stars >= 1


@pytest.mark.parametrize("key", KEYS)
def test_cheapest_build_fails(key):
    """The cheapest catalog build fails with the winning operator settings. For a mission with owned
    equipment, buying nothing (the preset plant) fails too. Predict the Sag fixes every slot, so its
    "cheapest" answer is the naive one: predicting no sag at all."""
    mission = MISSIONS[key]
    if key == "predict_sag":
        run = _run(key, None, prediction=lambda v: v["prediction"]["P_cut"])
        assert not run.scorecard.passed
        return
    builds = [catalog.cheapest_build()] + ([mission.starting_build] if mission.starting_build else [])
    for b in builds:
        assert catalog.spend(b, mission.starting_build) <= mission.budget
        assert not _run(key, b).scorecard.passed, b


@pytest.mark.parametrize("key", [k for k in KEYS if MISSIONS[k].starting_build is None])
def test_default_build_fails(key):
    assert not _run(key, catalog.Build()).scorecard.passed


@pytest.mark.parametrize("key", KEYS)
def test_best_of_everything_exceeds_budget(key):
    mission = MISSIONS[key]
    assert catalog.spend(catalog.best_build(), mission.starting_build) > mission.budget


def test_over_budget_build_cannot_start():
    s = game.new_mission("shop_ready", catalog.best_build())
    assert s.over_budget
    assert [a["id"] for a in s.view()["alarms"]] == ["over_budget"]
    with pytest.raises(game.OverBudget):
        s.start()


def test_predict_the_sag_waits_for_prediction_then_cools():
    s = game.new_mission("predict_sag")
    s.start()
    while s.phase == "running":
        s.step(10.0)
    assert s.phase == "awaiting_prediction" and s.view()["awaiting_prediction"]
    t = s.state.t
    s.step(10.0)                                      # nothing happens while waiting
    assert s.state.t == t
    v = s.view()
    guess = missions.isochoric_prediction(v)
    s.submit_prediction(guess)
    assert s.phase == "finished"
    st = s.stats
    assert st.P_settled_true == pytest.approx(st.P_cut * s._c.T_amb / st.T_cut, rel=1e-9)
    assert s.view()["tank"]["P"] == pytest.approx(st.P_settled_true, rel=5e-3)   # cooled to within 0.5 %
    card = s.finish().scorecard
    assert card.passed and card.criterion("prediction").score > 99.0


def test_schedule_is_piecewise_and_periodic():
    sch = missions.ToolSchedule.cycle(on=40.0, off=20.0, demand=0.006, start=5.0)
    assert sch.at(0.0) == (False, 0.0)
    assert sch.at(5.0) == (True, 0.006) and sch.at(44.9) == (True, 0.006)
    assert sch.at(45.0) == (False, 0.0) and sch.at(65.0) == (True, 0.006)
    assert sch.next_change(0.0) == 5.0 and sch.next_change(5.0) == 45.0 and sch.next_change(45.0) == 65.0
    assert sch.average_demand() == pytest.approx(0.004)
    # round-off just below a breakpoint counts as on it, so the next slice is never a sliver
    assert sch.at(65.0 - 1e-12) == (True, 0.006) and sch.next_change(65.0 - 1e-12) == pytest.approx(105.0)
    assert sch.next_change(5.0 - 1e-12) == pytest.approx(45.0)


# --------------------------------------------------------------------------- balance, pinned outcomes
# (overall score, stars) of each documented solution at the default dt = 5 s; game.simulate is deterministic.
PINNED = {
    ("reference", "shop_ready"): (76.28, 2), ("reference", "cheapest_air"): (76.25, 2),
    ("reference", "keep_running"): (74.89, 2), ("reference", "fix_the_plant"): (73.13, 2),
    ("reference", "predict_sag"): (81.73, 3),
    ("alternative", "shop_ready"): (76.40, 2), ("alternative", "cheapest_air"): (77.22, 2),
    ("alternative", "keep_running"): (77.27, 2), ("alternative", "fix_the_plant"): (73.37, 2),
    ("three_star", "shop_ready"): (81.44, 3), ("three_star", "cheapest_air"): (81.40, 3),
    ("three_star", "keep_running"): (80.20, 3), ("three_star", "fix_the_plant"): (81.57, 3),
    ("three_star", "predict_sag"): (81.73, 3),
}
SOLUTIONS = {"reference": REFERENCE_SOLUTIONS, "alternative": ALTERNATIVE_SOLUTIONS,
             "three_star": THREE_STAR_SOLUTIONS}


@pytest.mark.parametrize("kind,key", list(PINNED))
def test_documented_solutions_win_with_pinned_scores_and_no_limit_alarm(kind, key):
    sol = SOLUTIONS[kind][key]
    mission = MISSIONS[key]
    assert catalog.spend(sol["build"], mission.starting_build) <= mission.budget
    run = game.simulate(sol["build"], key, sol["operator"], prediction=sol.get("prediction"))
    card = run.scorecard
    assert card.passed and card.completed
    assert (round(card.overall, 2), card.stars) == pytest.approx(PINNED[kind, key], abs=0.5)
    assert card.overall > 0.0
    assert not [a["id"] for a in run.alarm_log if a["level"] == "limit"]


@pytest.mark.parametrize("key", list(ALTERNATIVE_SOLUTIONS))
def test_each_equipment_mission_has_two_different_answers(key):
    ref, alt = REFERENCE_SOLUTIONS[key]["build"], ALTERNATIVE_SOLUTIONS[key]["build"]
    assert ref != alt
    assert ref.tank != alt.tank or ref.size != alt.size or ref.cooler != alt.cooler


def test_high_performance_cooler_and_premium_grade_each_decide_a_mission():
    """hp lets a bare 200 L tank pass Shop Ready where the standard cooler fails; eta 0.88 lets a 300 L tank
    pass Cheapest Air where eta 0.80 fails, and outscores the 500 L reference."""
    sr = ALTERNATIVE_SOLUTIONS["shop_ready"]
    assert sr["build"].cooler == "hp"
    std = sr["build"].with_option("cooler", "std")
    assert not game.simulate(std, "shop_ready", sr["operator"]).scorecard.passed
    ca = THREE_STAR_SOLUTIONS["cheapest_air"]
    assert ca["build"].grade == "g88" and ca["build"].tank == "t300"
    assert not game.simulate(ca["build"].with_option("grade", "g80"), "cheapest_air",
                             ca["operator"]).scorecard.passed
    assert PINNED["three_star", "cheapest_air"][0] > PINNED["reference", "cheapest_air"][0]


@pytest.mark.parametrize("key", KEYS)
def test_every_mission_has_a_three_star_solution_in_budget(key):
    """The top rating is reachable: the documented 3-star setup is affordable, passes every objective, raises
    no limit alarm, and keeps its 3 stars at a fine and a coarse step size."""
    sol, mission = THREE_STAR_SOLUTIONS[key], MISSIONS[key]
    assert catalog.spend(sol["build"], mission.starting_build) <= mission.budget
    for dt in (1.0, 5.0, 30.0):
        run = game.simulate(sol["build"], key, sol["operator"], dt=dt, prediction=sol.get("prediction"))
        assert run.scorecard.passed and run.scorecard.stars == 3, (dt, run.scorecard.overall)
        assert not [a["id"] for a in run.alarm_log if a["level"] == "limit"]


@pytest.mark.parametrize("key", [k for k in KEYS if k != "predict_sag"])
def test_typical_answers_earn_two_stars_not_three(key):
    """The reference and alternative answers pass but stay below the 3-star threshold: three stars is hard."""
    for sols in (REFERENCE_SOLUTIONS, ALTERNATIVE_SOLUTIONS):
        sol = sols[key]
        card = game.simulate(sol["build"], key, sol["operator"]).scorecard
        assert card.passed and card.stars == 2, (key, card.overall)


# Operator grid for the default-build test: switch bands from the lowest cut-in to the highest cut-out
# (narrow and wide), the aftercooler on and bypassed, and the manual modes.
GRID = ([dict(mode="auto", P_low=float(lo), P_high=float(lo + band), aftercooler=ac)
         for lo in (150, 450, 620, 680, 740, 800, 900) for band in (20, 100, 250)
         if lo + band <= 1050 for ac in ("on", "bypass")]
        + [dict(mode="on"), dict(mode="off"), dict(mode="auto", P_low=150.0, P_high=1050.0)])


@pytest.mark.parametrize("key", [k for k in KEYS if k != "predict_sag"])
def test_the_default_build_never_gets_three_stars(key):
    """The default equipment (Build(), or the plant the mission starts with) gets at most 2 stars under any
    operator setting in the grid. Predict the Sag fixes the equipment, so its test is the prediction below."""
    build = MISSIONS[key].starting_build or catalog.Build()
    best = max(game.simulate(build, key, op).scorecard.stars for op in GRID)
    assert best < 3


@pytest.mark.parametrize("error_pct,stars", [(0.0, 3), (5.0, 2), (9.5, 2)])
def test_predict_the_sag_needs_a_precise_prediction_for_three_stars(error_pct, stars):
    """At the default cut-out, an exact isochoric prediction earns 3 stars; one 5 % of the sag off, or one
    that only just meets the 10 % objective, earns 2."""
    sol = REFERENCE_SOLUTIONS["predict_sag"]

    def predict(view):
        exact = missions.isochoric_prediction(view)
        return exact + error_pct / 100.0 * (view["prediction"]["P_cut"] - exact)

    card = game.simulate(sol["build"], "predict_sag", sol["operator"], prediction=predict).scorecard
    assert card.passed and card.stars == stars


def test_missions_fit_the_playable_window():
    """Every mission runs at most 12 simulated minutes (Predict the Sag: until its cut-out)."""
    for key, sol in REFERENCE_SOLUTIONS.items():
        m = MISSIONS[key]
        run = game.simulate(sol["build"], key, sol["operator"], prediction=sol.get("prediction"))
        played = run.stats["t_first_cutout"] if m.end == "cutout" else run.duration
        assert m.time_limit <= 720.0 and played <= 720.0, key


def test_keep_running_cycling_objective_matches_the_short_cycle_alarm():
    """A 100 L tank on a 680-800 kPa band restarts at 20 per hour: the alarm fires and the objective fails."""
    run = game.simulate(catalog.Build(size="s45", grade="g80", cooler="std", tank="t100", wall="bare"),
                        "keep_running", dict(P_low=680.0, P_high=800.0))
    status = {o["id"]: o["status"] for o in run.scorecard.objectives}
    assert run.stats["peak_start_rate"] > 10.0
    assert "short_cycle" in {a["id"] for a in run.alarm_log} and status["cycling"] == "failed"


@pytest.mark.parametrize("band", [(150.0, 170.0), (450.0, 650.0)])
@pytest.mark.parametrize("offset", [0.0, 12.0])
def test_predict_the_sag_rejects_guesses_that_skip_the_physics(band, offset):
    """The tolerance is 10 % of the sag, so "the cut-out pressure" or "a little below it" fails even at a
    low cut-out where the sag is only about 23 kPa."""
    run = game.simulate(None, "predict_sag", dict(P_low=band[0], P_high=band[1]),
                        prediction=lambda v: v["prediction"]["P_cut"] - offset)
    assert not run.scorecard.passed


@pytest.mark.parametrize("dt", [1.0, 5.0, 30.0])
def test_restart_exactly_at_the_tool_pressure_is_not_starvation(dt):
    """P_low = P_tool: the solver leaves about 1e-8 s of "starved" time at each restart. Within
    STARVED_TOLERANCE the objective passes and the tool_starved alarm stays off, at every step size."""
    b = catalog.Build(size="s45", grade="g80", cooler="std", tank="t300", wall="bare")
    run = game.simulate(b, "fix_the_plant", dict(P_low=620.0, P_high=780.0, aftercooler="on"), dt=dt)
    status = {o["id"]: o["status"] for o in run.scorecard.objectives}
    assert run.stats["t_starved"] < missions.STARVED_TOLERANCE
    assert status["supplied"] == "passed"
    assert "tool_starved" not in {a["id"] for a in run.alarm_log}
