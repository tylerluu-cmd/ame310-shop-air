"""Formatting rules of the interface that a reader can check against each other on one screen."""
from ui import build, theme


def test_clock_rounds_to_the_nearest_second():
    """Review finding: 599.9999999999999 s read 9:59 beside the same duration's 10:00."""
    assert theme.fmt_clock(599.9999999999999) == "10:00"
    assert theme.fmt_clock(3599.9999999) == "1:00:00"
    assert theme.fmt_clock(59.4) == "0:59"


def test_differences_agree_with_the_rounded_values_shown():
    """Review finding: $774 → $756 was labelled −$17 and $271 → $272 was labelled +$0."""
    equip = dict(key="annual_equipment", unit="$/yr", a=773.57, b=756.43, diff=756.43 - 773.57, rel=-0.022)
    elec = dict(key="annual_electricity", unit="$/yr", a=271.37, b=271.8, diff=0.43, rel=0.0016)
    assert build.fmt_diff(equip).startswith("−$18/yr")
    assert build.fmt_diff(elec) == "+$1/yr"
    temp = dict(key="T_max", unit="K", a=273.15 + 40.4, b=273.15 + 41.6, diff=1.2, rel=0.004)
    assert build.fmt_diff(temp) == "+2°C"
    frac = dict(key="supplied_fraction", unit="-", a=0.104, b=0.126, diff=0.022, rel=None)
    assert build.fmt_diff(frac) == "+3 points"


def test_yearly_parts_in_the_comparison_add_up_to_the_total():
    """Review finding: the comparison table showed equipment $774/yr + electricity $243/yr beside a total of
    $1,016/yr, while the Money block on the same screen showed $773 + $243."""
    def row(key, a, b):
        return dict(key=key, label=key, unit="$/yr", a=a, b=b, diff=b - a, rel=(b - a) / a)
    rows = {r["key"]: r for r in (row("annual_equipment", 264.29, 773.57), row("annual_electricity", 280.56, 242.6),
                                  row("annual_total", 544.85, 1016.17))}
    shown = build._dollar_split(rows)
    for side in ("a", "b"):
        assert shown["annual_equipment"][side] + shown["annual_electricity"][side] == round(rows["annual_total"][side])
    assert (shown["annual_equipment"]["b"], shown["annual_electricity"]["b"]) == (773.0, 243.0)
    assert rows["annual_equipment"]["b"] == 773.57          # the measures themselves are not changed
