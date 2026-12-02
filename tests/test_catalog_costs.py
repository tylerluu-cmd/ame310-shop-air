"""Catalog-to-engine mapping, the insulation finding, and the cost model's stated trade-offs."""
import math

import pytest

from airlab import catalog, costs, game, missions
from airlab.catalog import Build


def test_build_maps_to_engine_controls():
    c = Build(size="s45", grade="g88", cooler="hp", tank="t300", wall="finned").controls()
    assert (c.mdot_c, c.eta_c, c.cooler_on, c.T3_set, c.V) == (0.0045, 0.88, True, 298.15, 0.300)
    assert c.UA == pytest.approx(catalog.U_WALL["finned"] * catalog.tank_area(0.300))
    assert Build(cooler="none").controls().cooler_on is False
    for o in catalog.CATALOG["cooler"]:
        assert dict(o.params)["T3_set"] >= c.T_amb     # never below the room


def test_tank_area_and_wall_ordering():
    D = (4 * 0.2 / (3 * math.pi)) ** (1 / 3)
    assert catalog.tank_area(0.2) == pytest.approx(math.pi * D * 3 * D + 2 * math.pi * D * D / 4)
    assert catalog.U_WALL["insulated"] < catalog.U_WALL["bare"] < catalog.U_WALL["finned"]


def test_prices_and_extreme_builds():
    assert catalog.cheapest_build().price() == 550.0
    assert catalog.best_build().price() == 3500.0
    for slot, opts in catalog.CATALOG.items():
        prices = [o.price for o in opts]
        assert prices == sorted(prices) and len(set(prices)) == len(prices), slot
    assert len(list(catalog.all_builds())) == 576


def test_spend_counts_only_changes_to_owned_equipment():
    owned = missions.FIX_THE_PLANT.starting_build
    assert catalog.spend(owned, owned) == 0.0
    assert catalog.spend(owned.with_option("grade", "g80"), owned) == 350.0


def test_insulation_reaches_pressure_sooner_but_holds_less():
    """The insulation finding of this lumped model (no wall heat capacity, see catalog.py): an insulated tank
    reaches 800 kPa sooner but settles far lower; a finned one is slower and settles higher."""
    m = missions.SHOP_READY
    runs = {w: game.simulate(Build(size="s45", grade="g80", cooler="std", tank="t200", wall=w), m).stats
            for w in ("insulated", "bare", "finned")}
    t = {w: r["t_target"] for w, r in runs.items()}
    P = {w: r["P_settled_target"] for w, r in runs.items()}
    assert t["insulated"] < t["bare"] < t["finned"]
    assert P["insulated"] < P["bare"] < P["finned"]
    assert P["bare"] - P["insulated"] > 100.0


def test_straight_line_capital_and_run_electricity():
    a = costs.annual_cost(700.0, 0.8)
    assert a["capital"] == pytest.approx(700.0 / costs.SERVICE_LIFE) == pytest.approx(100.0)
    assert a["total"] == pytest.approx(a["capital"] + a["electricity"])
    assert costs.electricity_cost(3600.0 * costs.MOTOR_EFFICIENCY) == pytest.approx(costs.ELECTRICITY_PRICE)
    assert costs.isentropic_work_per_kg(costs.P_ATM) == 0.0


def test_grade_pays_back_up_to_industrial_but_not_premium():
    """Annual cost of the same plant with each grade, using each run's measured effectiveness."""
    fill = missions.free_play(time_limit=900.0)
    total = {}
    for g in ("g60", "g70", "g80", "g88"):
        b = Build(grade=g)
        run = game.simulate(b, fill)
        total[g] = costs.annual_cost(b.price(), run.stats["effectiveness"])["total"]
    assert total["g60"] > total["g70"] > total["g80"] < total["g88"]


def test_size_names_show_only_quantities_the_model_uses():
    """Review blocker: the names once carried motor ratings (1 to 3 hp) that the model never computes and that
    its own shaft power exceeded. A name gives the delivery in g/s and the same flow as free air in CFM."""
    for o in catalog.CATALOG["size"]:
        mdot = dict(o.params)["mdot_c"]
        assert "hp" not in o.name
        cfm = mdot / 1.204 / 0.3048 ** 3 * 60.0
        assert o.name == f"{mdot * 1e3:.1f} g/s ({cfm:.1f} CFM)"
    assert catalog.option("size", "s6").name == "6.0 g/s (10.6 CFM)"


def test_heat_loss_is_never_presented_as_course_theory():
    """The client's rule: the tank's heat loss UA(T - T_room) is a modelling assumption, never "theory", a
    "rate equation" or "convection" (Sec. 3.6, Eq. 3.24, p. 76 may appear as a pointer only)."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for folder in ("airlab", "ui", "investigations"):
        for f in (root / folder).rglob("*"):
            if f.suffix in (".py", ".js", ".html") and "__pycache__" not in f.parts:
                text = f.read_text(encoding="utf-8").lower()
                for word in ("rate equation", "convection", "newton's law of cooling"):
                    assert word not in text, f"{f.name} says {word!r}"
