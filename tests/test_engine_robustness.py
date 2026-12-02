"""Robustness of the engine's switch-event location (plant.advance) on legal player settings.

The failure these tests pin: stats.probe_states and game.Session._locate_end re-integrate a slice from its
start to a logged switch time, so that integration ends exactly on the switch point. scipy's solve_ivp then
saw the event function reach 0 at the last step (step values) but evaluated +1 ulp on its own interpolant at
the same instant, and its root bracket raised "f(a) and f(b) must have different signs". plant.advance now
locates the switch points itself (see plant._integrate) and treats that case as a switch at the step end.
"""
import math
import random
from dataclasses import replace

import numpy as np
import pytest

from airlab import catalog, game, missions, plant
from airlab.catalog import Build
from airlab.plant import Controls, advance, initial_state
from airlab.properties import pressure

# The two settings that crashed the census (107,690 runs, 16 crashes, all of this kind).
REPRODUCTIONS = [
    (Build(size="s45", grade="g70", cooler="std", tank="t100", wall="bare"), "fix_the_plant",
     dict(mode="auto", P_low=860.0, P_high=1020.0, aftercooler="on")),
    (Build(size="s6", grade="g70", cooler="none", tank="t200", wall="insulated"), "keep_running",
     dict(mode="auto", P_low=620.0, P_high=660.0)),
]


def _assert_sound(summary):
    """No NaN, positive mass and pressure, mass and energy closed to 1e-6 of what moved."""
    final, stats = summary.final, summary.stats
    for k, v in final.items():
        assert v is not None and math.isfinite(v), (k, v)
    assert final["m"] > 0.0 and final["P"] > 0.0 and final["T"] > 0.0
    for k in ("W_c", "Q_ac", "m_in", "m_tool", "m_relief", "W_isen", "T_max", "T2_max"):
        assert stats[k] is not None and math.isfinite(stats[k]), (k, stats[k])
    bal = summary.scorecard.balances
    assert bal["mass_rel"] < 1e-6 and bal["energy_rel"] < 1e-6, bal


@pytest.mark.parametrize("build, key, operator", REPRODUCTIONS, ids=["fix_the_plant", "keep_running"])
def test_census_reproductions_run(build, key, operator):
    _assert_sound(game.simulate(build, key, operator))


@pytest.mark.parametrize("build, key, operator", REPRODUCTIONS, ids=["fix_the_plant", "keep_running"])
def test_census_reproductions_do_not_depend_on_step_size(build, key, operator):
    """The fix must not trade the crash for a step-size dependence of the switch points."""
    runs = [game.simulate(build, key, operator, dt=dt).stats for dt in (1.0, 5.0, 30.0)]
    for st in runs[1:]:
        assert st["starts"] == runs[0]["starts"]
        for k in ("W_c", "m_in", "m_tool", "T_max", "P_min_tool", "P_max_tool"):
            assert st[k] == pytest.approx(runs[0][k], rel=1e-6, abs=1e-9), k
        # the benchmark work is integrated between sampled states, exact only while the settled pressure rises
        # linearly; stats.py documents a drift below 0.1 % otherwise (the same holds for the reference runs)
        assert st["W_isen"] == pytest.approx(runs[0]["W_isen"], rel=1e-3)


# Plant-level cases from a 21,872-probe census of re-integrations to a switch time (2 crashed before the fix):
# the compressor is off, the tool draws a fixed flow, and the run is re-integrated from the start to the
# logged restart time at P_low.
PROBE_CRASHES = [
    (dict(mdot_c=0.006, eta_c=0.7, cooler_on=False, P_low=999.6738038317573, P_high=1039.6738038317571, V=0.5,
          UA=0.008, tool_open=True, mdot_tool=0.006847260149869278, P_tool=300.0), 24.45771619846898),
    (dict(mdot_c=0.0045, eta_c=0.7, cooler_on=False, P_low=855.0273986185931, P_high=895.0273986185931, V=0.1,
          UA=0.0013, tool_open=True, mdot_tool=0.002457483889309961, P_tool=300.0), 13.601167843350638),
]


@pytest.mark.parametrize("controls, t_switch", PROBE_CRASHES)
def test_reintegration_ending_on_the_switch_point(controls, t_switch):
    c = Controls(**controls)
    s0 = initial_state(c, P0=c.P_high - 1.0)
    full = advance(s0, c, 30.0)
    assert full.switch_log and full.switch_log[0] == (pytest.approx(t_switch, abs=1e-9), "on")
    probe = advance(s0, c, t_switch)                    # crashed before the fix
    assert probe.t == t_switch
    assert pressure(probe.m, probe.T, c.V) == pytest.approx(c.P_low, abs=1e-6)
    for k in ("m", "T", "W_c", "m_tool"):              # the same instant as in the uninterrupted run
        assert getattr(probe, k) == pytest.approx(getattr(advance(s0, c, t_switch - 1e-7), k), rel=1e-6)


def test_crossing_on_a_step_end_is_reported_there():
    """_locate_crossing on a step whose interpolant stops 1 ulp short of the level that the step point
    reached exactly (the census crash): the crossing is the step end, at the step point."""
    level = 860.0
    event = lambda t, y: y[0] - level
    short = np.nextafter(level, np.inf)                                     # 1 ulp above the level
    sol = lambda t: np.array([short if t == 2.0 else level + 7.6 - (7.6 - (short - level)) * (t - 1.0)])
    t, y = plant._locate_crossing(event, -1, sol, 1.0, np.array([level + 7.6]), 2.0, np.array([level]))
    assert t == 2.0 and y[0] == level
    # a genuine bracket still goes to Brent's method
    t, y = plant._locate_crossing(event, -1, lambda t: np.array([level + 7.6 - 15.2 * (t - 1.0)]), 1.0,
                                  np.array([level + 7.6]), 2.0, np.array([level - 7.6]))
    assert t == pytest.approx(1.5, abs=1e-12)
    # a disagreement far above roundoff is an error, never silently accepted
    with pytest.raises(RuntimeError):
        plant._locate_crossing(event, -1, lambda t: np.array([level + 1.0]), 1.0, np.array([level + 7.6]), 2.0,
                               np.array([level]))


def test_reintegrating_to_every_switch_point_lands_on_it():
    """What probe_states does, done directly: run a slice, then re-run from its start to each logged switch
    time. Each re-run ends exactly on a switch point, which is where scipy's own event bracket failed. The
    re-run must reach the same pressure as the switch setting (to solver tolerance)."""
    rng = random.Random(20261129)
    hits = 0
    for _ in range(30):
        V = rng.choice((0.1, 0.2, 0.3, 0.5))
        P_low = rng.uniform(300.0, 900.0)
        c = Controls(mdot_c=rng.choice((0.002, 0.003, 0.0045, 0.006)), eta_c=rng.choice((0.6, 0.7, 0.8, 0.88)),
                     cooler_on=rng.random() < 0.5, P_low=P_low,
                     P_high=min(P_low + rng.choice((20.0, 25.0, 40.0, 100.0)), 1050.0), V=V,
                     UA=rng.choice((0.0, 0.0013, 0.008, 0.02)), tool_open=True,
                     mdot_tool=rng.uniform(0.001, 0.008), P_tool=620.0)
        s0 = initial_state(c, P0=rng.uniform(c.P_low - 50.0, c.P_high))
        s1 = advance(s0, c, 300.0)
        for t, e in s1.switch_log:
            if t <= s0.t + 1e-9:         # the switch applied to the starting pressure, not a crossing
                continue
            probe = advance(s0, c, t - s0.t)
            assert probe.t == pytest.approx(t, abs=1e-9)
            level = c.P_high if e == "off" else c.P_low
            assert pressure(probe.m, probe.T, c.V) == pytest.approx(level, rel=1e-6)
            hits += 1
    assert hits > 100            # the sample must actually exercise many switch points


# --------------------------------------------------------------------------- census-style fuzz
def _random_setup(rng):
    """A random legal (mission, build, operator, dt) the interface would accept."""
    key = rng.choice(list(missions.MISSIONS) + ["free_play"])
    mission = missions.free_play(time_limit=600.0) if key == "free_play" else missions.get(key)
    owned = mission.starting_build
    for _ in range(200):                 # rejection-sample a build inside the budget and the locked slots
        build = Build(**{slot: (getattr(owned, slot) if slot in mission.locked_slots
                                else rng.choice(catalog.CATALOG[slot]).key) for slot in catalog.SLOTS})
        if mission.budget is None or catalog.spend(build, owned) <= mission.budget + 1e-9:
            break
    else:
        build = owned or catalog.cheapest_build()
    op = {}
    if "switch" in mission.unlocked:
        # half the runs at the narrowest band the switch accepts, where the crashes clustered
        band = game.BAND_MIN if rng.random() < 0.5 else rng.choice((25.0, 30.0, 40.0, 80.0, 200.0))
        P_low = round(rng.uniform(400.0, game.P_HIGH_MAX - band), rng.choice((0, 3)))
        op.update(P_low=P_low, P_high=P_low + band)
    if "mode" in mission.unlocked:
        op["mode"] = rng.choices(("auto", "on", "off"), weights=(8, 1, 1))[0]
    if "aftercooler" in mission.unlocked:
        op["aftercooler"] = rng.choice(("on", "bypass"))
    if "tool" in mission.unlocked:
        op.update(tool_open=rng.random() < 0.7, tool_demand=rng.uniform(0.0, game.TOOL_DEMAND_MAX))
    dt = rng.choice((1.0, 5.0, 7.3, 30.0))
    return key if key != "free_play" else mission, build, op, dt


def test_fuzz_legal_settings_never_crash():
    rng = random.Random(310)
    for i in range(150):
        mission, build, op, dt = _random_setup(rng)
        try:
            summary = game.simulate(build, mission, op, dt=dt, prediction=missions.isochoric_prediction)
        except Exception as e:           # report the setup that failed, not just the traceback
            key = mission if isinstance(mission, str) else mission.key
            raise AssertionError(f"run {i}: {key} {build} {op} dt={dt}: {e!r}") from e
        _assert_sound(summary)


# --------------------------------------------------------------------------- Build-mode plants
def _random_plan(rng):
    stages = rng.choice((1, 2))
    return catalog.Plan(
        size=rng.choice(catalog.CATALOG["size"]).key, grade=rng.choice(catalog.CATALOG["grade"]).key,
        stages=stages, intercooler=rng.choice(catalog.INTERCOOLER_OPTIONS).key if stages == 2 else None,
        aftercooler=rng.choice(catalog.CATALOG["cooler"]).key,
        tanks=tuple((rng.choice(catalog.CATALOG["tank"]).key, rng.choice(catalog.CATALOG["wall"]).key)
                    for _ in range(rng.choice((1, 2)))),
        regulator=rng.random() < 0.5, tools=tuple(rng.choice(catalog.TOOLS).key for _ in range(rng.randint(1, 3))))


def test_fuzz_build_mode_plants_at_engine_level():
    """5000 random Build-mode plants and settings (stages, intercooler, coolers, one or two tanks, regulator
    set anywhere, one to three tools in any trigger state, narrow switch bands, manual modes, cold and hot
    starts, warm and thin rooms), each advanced through one slice: nothing raises, mass and temperature stay
    positive, and mass and energy balance."""
    rng = random.Random(2026113)
    worst = 0.0
    for i in range(5000):
        plan = _random_plan(rng)
        band = game.BAND_MIN if rng.random() < 0.5 else rng.choice((25.0, 60.0, 200.0))
        P_low = rng.uniform(150.0, game.P_HIGH_MAX - band)
        base = Controls(run=rng.random() < 0.9, auto=rng.random() < 0.8, P_low=P_low, P_high=P_low + band,
                        T_amb=rng.uniform(273.15, 313.15), P_amb=rng.uniform(80.0, 105.0),
                        P_reg=rng.uniform(200.0, 900.0) if plan.regulator else math.inf)
        c = plan.controls(base, tools_open=[rng.random() < 0.7 for _ in plan.tools])
        c = replace(c, T3_set=max(c.T3_set, c.T_amb), T_ic_set=max(c.T_ic_set, c.T_amb),
                          intercooler_on=c.intercooler_on and rng.random() < 0.8,
                          cooler_on=c.cooler_on and rng.random() < 0.8)
        s0 = initial_state(c, P0=rng.uniform(c.P_amb, 1100.0), T0=rng.uniform(260.0, 450.0))
        try:
            s1 = advance(s0, c, rng.choice((0.7, 5.0, 30.0, 120.0)))
        except Exception as e:
            raise AssertionError(f"case {i}: {plan} {c}: {e!r}") from e
        assert s1.m > 0.0 and s1.T > 0.0 and math.isfinite(s1.m) and math.isfinite(s1.T), (i, plan, c)
        b = plant.balances(s1, c)
        assert b["mass_rel"] < 1e-6 and b["energy_rel"] < 1e-6, (i, plan, c, b)
        worst = max(worst, b["energy_rel"])
    assert worst < 1e-6


def test_fuzz_build_mode_sessions():
    """60 random Build-mode sessions through the game layer, with tool triggers, band and regulator changes
    at random times and random step sizes: sound results (see _assert_sound)."""
    rng = random.Random(3101)
    for i in range(60):
        plan = _random_plan(rng)
        script = []
        for _ in range(rng.randint(1, 5)):
            t = 0.0 if not script else rng.uniform(0.0, 600.0)
            band = game.BAND_MIN if rng.random() < 0.5 else 100.0
            P_low = round(rng.uniform(400.0, game.P_HIGH_MAX - band), rng.choice((0, 3)))
            script.append((t, dict(tools_open=[rng.random() < 0.6 for _ in plan.tools], P_low=P_low,
                                   P_high=P_low + band, P_reg=rng.uniform(200.0, 900.0),
                                   mode=rng.choices(("auto", "on", "off"), weights=(8, 1, 1))[0],
                                   aftercooler=rng.choice(("on", "bypass")),
                                   intercooler=rng.choice(("on", "bypass")))))
        try:
            summary = game.simulate_build(plan, script, time_limit=600.0, dt=rng.choice((1.0, 5.0, 7.3, 30.0)),
                                          initial_P=rng.choice((None, 500.0, 900.0)))
        except Exception as e:
            raise AssertionError(f"session {i}: {plan} {script}: {e!r}") from e
        _assert_sound(summary)
