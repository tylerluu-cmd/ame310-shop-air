"""Sub-scores are bounded 0-100 and monotonic in their physical quantity; stars, weights and the overall score
follow the stated rules; the scorecard cannot be gamed by the switch band or a tiny fill."""
import numpy as np
import pytest

from airlab import catalog, game, missions, scoring
from airlab.catalog import Build
from airlab.properties import CP, K, R
from airlab.stats import RunStats


def _monotonic(xs, f, decreasing=True):
    s = np.array([f(x) for x in xs])
    assert np.all((s >= 0.0) & (s <= 100.0))
    d = np.diff(s)
    assert np.all(d <= 1e-12) if decreasing else np.all(d >= -1e-12)
    assert s.max() - s.min() > 50.0          # the score actually responds over the range


def test_fill_score_falls_with_fill_time():
    _monotonic(np.linspace(0.0, 1000.0, 201), lambda t: scoring.fill_score(t, 360.0))
    assert abs(scoring.fill_score(360.0, 360.0) - 100.0 * 2 / 3) < 1e-9


def test_energy_score_falls_with_work_per_kg():
    _monotonic(np.linspace(100.0, 600.0, 201), lambda e: scoring.energy_score(e, 150.0))
    assert scoring.energy_score(150.0, 150.0) == 100.0
    assert scoring.energy_score(140.0, 150.0) == 100.0      # capped: never above the ideal


def test_stability_score_rises_with_supply_and_falls_with_swing():
    _monotonic(np.linspace(0.0, 1.0, 101), lambda f: scoring.stability_score(f, 0.0, 430.0), decreasing=False)
    _monotonic(np.linspace(0.0, 600.0, 101), lambda d: scoring.stability_score(1.0, d, 430.0))


def test_cost_score_falls_with_annual_cost():
    _monotonic(np.linspace(0.0, 3000.0, 301), lambda C: scoring.cost_score(C, 800.0))


def test_prediction_score_falls_with_error():
    _monotonic(np.linspace(0.0, 500.0, 101), lambda e: scoring.prediction_score(e, 300.0))


def test_stars_follow_the_thresholds():
    assert scoring.STAR_THRESHOLDS == (65.0, 80.0)
    assert [scoring.stars(x, True) for x in (0.0, 64.9, 65.0, 79.9, 80.0, 100.0)] == [1, 1, 2, 2, 3, 3]
    assert scoring.stars(95.0, False) == 0
    assert scoring.ramp(5.0, 0.0, 10.0) == 50.0


def _stats(**kw):
    base = dict(V=0.2, T_amb=293.15, P_tool=620.0, m0=0.24, m=1.8, P0=101.325, W_c=300.0, m_in=1.56,
                W_isen=230.0, t_target=300.0, t_tool_open=100.0, t_starved=0.0, P_max_tool=800.0,
                P_min_tool=700.0)
    base.update(kw)
    return RunStats(**base)


def test_scorecard_weights_and_stars_from_known_criteria():
    """Shop Ready weights fill 0.4, energy 0.3, cost 0.3 against hand-computed sub-scores."""
    m = missions.SHOP_READY
    annual = dict(total=700.0)
    passed = [dict(status="passed")]
    card = scoring.build_scorecard(_stats(), m, annual, passed, {})
    fill = scoring.ramp(300.0, 180.0, 720.0)
    energy = 100.0 * 230.0 / 300.0
    C_ref = m.cost_reference
    cost = scoring.ramp(700.0, 0.5 * C_ref, 2.0 * C_ref)
    assert card.overall == pytest.approx(0.4 * fill + 0.3 * energy + 0.3 * cost)
    assert card.stars == scoring.stars(card.overall, True) and card.passed
    assert scoring.build_scorecard(_stats(), m, annual, [dict(status="failed")], {}).stars == 0
    assert scoring.build_scorecard(_stats(), m, annual, passed, {}, completed=False).stars == 0


@pytest.mark.parametrize("mission", list(missions.MISSIONS.values()) + [missions.free_play()])
def test_every_mission_has_positive_weights(mission):
    assert sum(mission.weights.values()) > 0.0 and all(w >= 0.0 for w in mission.weights.values())
    assert set(mission.weights) <= {"fill", "energy", "stability", "cost", "prediction"}


def test_stability_ignores_the_final_band_and_penalises_a_wide_one():
    """Widening the switch band in the last seconds does not change the score; a wide band all run long
    scores lower than the reference band because the tool sees a larger swing."""
    ref = missions.REFERENCE_SOLUTIONS["keep_running"]
    base = game.simulate(ref["build"], "keep_running", ref["operator"]).scorecard
    late = game.simulate(ref["build"], "keep_running",
                         [(0.0, ref["operator"]), (595.0, dict(P_low=150.0, P_high=1050.0))]).scorecard
    wide = game.simulate(ref["build"], "keep_running", dict(P_low=630.0, P_high=1000.0)).scorecard
    assert late.criterion("stability").score == pytest.approx(base.criterion("stability").score, abs=1e-9)
    assert late.overall == pytest.approx(base.overall, abs=1e-9)
    assert wide.criterion("stability").score < base.criterion("stability").score - 5.0


@pytest.mark.parametrize("band", [(800.0, 1000.0), (1000.0, 1050.0)])
def test_stability_counts_the_whole_swing_the_tool_sees(band):
    """A band the tank starts below (or never reaches) does not shorten the measured swing or drop the
    criterion: the swing is the full range of tank pressure while the tool is open."""
    ref = missions.REFERENCE_SOLUTIONS["keep_running"]
    run = game.simulate(ref["build"].with_option("tank", "t300"), "keep_running",
                        dict(P_low=band[0], P_high=band[1]))
    P = run.history["P"]
    assert run.stats["pressure_swing"] >= 0.95 * (max(P) - min(P))
    assert run.scorecard.criterion("stability").score is not None


def test_free_play_fill_counts_a_cut_out_at_the_service_pressure():
    run = game.simulate(None, missions.free_play(), dict(P_low=700.0, P_high=800.0))
    assert run.stats["t_service"] is not None and run.scorecard.criterion("fill").score > 0.0


def test_effectiveness_never_exceeds_eta_with_a_cold_tank():
    """A heavy draw expands the gas below room temperature; the benchmark is then charged the actual
    pressure, so the measured effectiveness stays below the compressor's eta."""
    b = Build(size="s6", grade="g70", cooler="hp", tank="t100", wall="insulated")
    run = game.simulate(b, missions.free_play(time_limit=1200.0, initial_P=1000.0),
                        dict(P_low=950.0, P_high=1040.0, tool_open=True, tool_demand=0.010, P_tool=200.0))
    assert min(run.history["T"]) < 293.15 - 20.0
    assert run.stats["effectiveness"] <= 0.70 + 1e-6


def test_benchmark_works_match_closed_form():
    """Shop Ready reference, tank above room temperature throughout: the benchmark integrates
    w_s(P_set) dm with P_set = m R T0 / V, whose closed form is
    W_isen = V cp/R [P0/(a+1) ((Pf/P0)^(a+1) - 1) - (Pf - P0)]."""
    ref = missions.REFERENCE_SOLUTIONS["shop_ready"]
    st = game.simulate(ref["build"], "shop_ready", ref["operator"], dt=30.0).stats
    V, P0, Pf, a = 0.2, 101.325, st["P_settled"], (K - 1.0) / K
    W_isen = V * CP / R * (P0 / (a + 1) * ((Pf / P0) ** (a + 1) - 1) - (Pf - P0))
    assert st["W_isen"] == pytest.approx(W_isen, rel=1e-9)
    assert st["W_isen"] < st["W_c"]
    assert "W_iso" not in st


def test_free_play_fill_is_judged_at_a_fixed_pressure():
    """A tiny switch band that cuts out at 170 kPa never fills to 800 kPa, so it cannot score a fast fill."""
    fp = missions.free_play()
    normal = game.simulate(None, fp, dict(P_low=700.0, P_high=900.0)).scorecard
    tiny = game.simulate(None, fp, dict(P_low=150.0, P_high=170.0)).scorecard
    assert tiny.criterion("fill").score == 0.0 < normal.criterion("fill").score
    assert tiny.overall < normal.overall


def test_a_failed_run_gets_no_overall_score():
    """Fix the Plant as delivered (cooler bypassed, 820/880 band) fails objectives although its criteria rate
    well; it must get no overall score and no stars, while the documented repair passes and is ranked."""
    m = missions.MISSIONS["fix_the_plant"]
    broken = game.simulate(m.starting_build, "fix_the_plant").scorecard
    sol = missions.REFERENCE_SOLUTIONS["fix_the_plant"]
    fixed = game.simulate(sol["build"], "fix_the_plant", sol["operator"]).scorecard
    assert not broken.passed and broken.overall is None and broken.stars == 0
    assert broken.performance > 0.0                       # the criteria are still reported
    assert fixed.passed and fixed.overall == fixed.performance and fixed.stars >= 1


def test_an_abandoned_run_gets_no_overall_score():
    s = game.new_mission("shop_ready")
    s.start()
    s.step(30.0)
    card = s.finish().scorecard
    assert not card.completed and not card.passed
    assert card.overall is None and card.stars == 0


def test_no_failing_run_outranks_a_passing_one():
    """The ordering as a property over many runs: every passing run has an overall score and every failing
    run has none, so ranking by (passed, overall) can never put a failing plant above a passing one."""
    cards = []
    for key in ("shop_ready", "keep_running", "fix_the_plant"):
        m, base = missions.MISSIONS[key], missions.REFERENCE_SOLUTIONS[key]["build"]
        for size in ("s2", "s3", "s45", "s6"):
            build = base.with_option("size", size)
            if catalog.spend(build, m.starting_build) > m.budget:
                continue
            for band in ((600.0, 700.0), (700.0, 850.0), (820.0, 880.0)):
                cards.append(game.simulate(build, key,
                                           dict(P_low=band[0], P_high=band[1]), dt=10.0).scorecard)
    assert any(c.passed for c in cards) and any(not c.passed for c in cards)
    for c in cards:
        assert (c.overall is not None) == c.passed
        assert (c.stars > 0) == c.passed


def test_free_play_always_gets_an_overall_score():
    card = game.simulate(None, missions.free_play(time_limit=300.0), dict(P_low=700.0, P_high=900.0)).scorecard
    assert card.passed and card.overall == card.performance


def test_applied_weights_renormalised_when_a_criterion_drops_out():
    """Free play from 900 kPa: fill cannot be judged (the tank starts above the service pressure), so the
    other three criteria share the score equally and each says so in applied_weight (regression: the
    scorecard printed the raw 25 % weights)."""
    from airlab import game, missions
    run = game.simulate(None, missions.free_play(600.0, initial_P=900.0),
                        dict(tool_open=True, tool_demand=0.010, P_tool=620.0))
    crit = {c.key: c for c in run.scorecard.criteria}
    assert crit["fill"].score is None and crit["fill"].applied_weight == 0.0
    used = [c for c in run.scorecard.criteria if c.score is not None]
    assert abs(sum(c.applied_weight for c in used) - 1.0) < 1e-12
    for c in used:
        assert abs(c.applied_weight - 1.0 / len(used)) < 1e-12
    mean = sum(c.score for c in used) / len(used)
    assert abs(run.scorecard.overall - mean) < 1e-9
