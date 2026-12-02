"""Browser regression tests for the findings of the reviews of the dark redesign and Build mode.

Run with the rest of the browser suite:  .venv/Scripts/python.exe -m pytest tests/e2e -m e2e -q

Each test names the finding it guards. Pop-out fit, state labels by their own numbers, tool captions clear
of the next tool, warnings off captions and the two-player freeze are in test_build.py and scene_checks.py;
these cover the rest:
    each receiver's pop-out shows its own wall UA and the pair's total, and offers no starting conditions
        (they are in the Conditions pop-out)
    the tank's readout and its state number are hidden together or not at all, and stay in view under the
        tool and regulator pop-outs and the end-of-run banner
    the mission brief goes once the run starts; the tank reads "kPa abs"
    the belt is drawn over the motor and under the pulley's face; the cooler fans are behind the tubes
    the mission stations use the fixed palette
    the scene's tick retry follows the measured answer time
"""
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")          # browser tests: skipped where Playwright is not installed

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from airlab import catalog, game  # noqa: E402
from airlab.catalog import Plan  # noqa: E402
from tests.e2e.build_driver import Builder, wait_until  # noqa: E402
from tests.e2e.harness import StreamlitApp  # noqa: E402
from ui import theme  # noqa: E402

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def app():
    with StreamlitApp("app.py", viewport=(1440, 900), timeout=90,
                      args=["--server.fileWatcherType", "none", "--server.runOnSave", "false"]) as a:
        yield a


@pytest.fixture
def b(app):
    app.page.set_viewport_size({"width": 1440, "height": 900})
    app.page.goto(app.url)
    app.page.get_by_role("button", name="Build", exact=True).wait_for(timeout=60000)
    time.sleep(0.5)
    return Builder(app)


def _bubble_text(b):
    return b.app.eval_scene("svg.world", "svg => svg.getRootNode().getElementById('bubble').innerText")


# Whether the tank's readout is hidden (covered) and whether its state number is.
READOUT_JS = """svg => { const root = svg.getRootNode(), s = svg.__dbg;
  const disc = root.getElementById('pt-' + s.tankPoint);
  return [root.querySelector('.tank-read').classList.contains('covered'), !!disc && disc.classList.contains('covered')]; }"""


def test_each_receiver_shows_its_own_wall_and_no_starting_conditions(b):
    """Review blocker: receiver 2 said the starting pressure was on receiver 1 and then offered it, and both
    receivers showed the pair's total UA as their own."""
    b.open_build("none")
    b.add("part-add-tank", "500 L")
    b.click_tank(0); b.press("500 L"); b.press("Finned"); b.close()
    b.click_tank(1); b.press("Insulated"); b.close()
    plan = Plan.from_dict(b.plan())
    own = [catalog.U_WALL[w] * catalog.tank_area(dict(catalog.option("tank", t).params)["V"]) for t, w in plan.tanks]
    for i in (0, 1):
        b.click_tank(i)
        text = _bubble_text(b)
        assert f"This receiver's wall UA (assumed)\n{own[i] * 1000:.1f} W/K" in text, text
        assert f"Both receivers, one volume\n{sum(own) * 1000:.1f} W/K" in text, text
        assert b.app.scene("#bubble button[data-start]").count() == 0, "starting conditions on a receiver"
        b.close()
    assert "pressure switch is set on receiver 1" in (b.click_tank(1) or _bubble_text(b))
    b.close()
    b.conditions()
    assert b.app.scene("#bubble button[data-start]").count() > 0
    b.press("300 kPa")
    wait_until(lambda: abs(b.view("tank")["P"] - 300.0) < 1e-6, 15, what="tank at 300 kPa")
    b.close()


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=lambda s: f"{s[0]}x{s[1]}")
def test_tank_readout_stays_in_view_under_popouts_and_the_banner(b, size):
    """Review finding: the tool and regulator pop-outs and the end banner hid the receiver's readout and left
    its state number alone on the floor."""
    b.open_build("none")
    b.build_largest()
    b.conditions(); b.press("10 min"); b.close()
    b.page.set_viewport_size({"width": size[0], "height": size[1]})
    time.sleep(1.0)
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")
    assert b.dbg("s.root.getElementById('m-brief').hidden") is True, "the brief stays up while the run plays"
    time.sleep(1.0)
    b.button("btn-main")
    wait_until(lambda: b.dbg("s.d.paused") is True, 10, what="paused")
    for part in ("part-tool", "part-tool-2", "part-tool-3", "part-regulator"):
        b.click_part(part)
        covered, disc = b.app.eval_scene("svg.world", READOUT_JS)
        assert not covered and not disc, f"{part}'s pop-out hides the tank's readout at {size}"
        b.close()
    b.button("btn-main")
    b.set_speed(60)
    wait_until(lambda: b.phase() == "finished", 120, what="the time limit")
    wait_until(lambda: b.dbg("!s.root.getElementById('banner').hidden"), 20, what="the end banner")
    time.sleep(0.5)
    covered, disc = b.app.eval_scene("svg.world", READOUT_JS)
    assert not covered and not disc, f"the end banner hides the tank's readout at {size}"
    b.page.set_viewport_size({"width": 1440, "height": 900})


def test_drawing_order_units_and_tick_timing(b):
    """Review findings: the belt ran into the motor housing; the high-performance coolers' fans hid the air's
    colours; no pressure said it was absolute. The tick retry is set by the answers it measures."""
    b.open_build("none")
    b.build_largest()
    order = b.app.eval_scene("svg.world", """svg => { const root = svg.getRootNode();
      const all = [...root.querySelectorAll('*')], at = (el) => all.indexOf(el);
      const motor = [...root.querySelectorAll('#part-compressor circle')].find((c) => c.nextElementSibling &&
        c.nextElementSibling.matches('circle') && c.getAttribute('r') && !c.closest('#pulley-pos'));
      return { belt: at(root.getElementById('belt-ribs')), pulley: at(root.getElementById('pulley-pos')),
        motor: at(motor), acFan: at(root.getElementById('ac-fan')), acAir: at(root.getElementById('ac-air')),
        icFan: at(root.getElementById('ic-fan')), icAir: at(root.getElementById('ic-air')),
        unit: root.querySelector('.tank-p-unit').textContent }; }""")
    assert order["motor"] < order["belt"] < order["pulley"], order
    assert order["acFan"] < order["acAir"] and order["icFan"] < order["icAir"], order
    assert order["unit"] == "kPa abs"
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")
    wait_until(lambda: b.dbg("s.slowAnswer") > 0, 15, what="a measured answer time")
    assert b.dbg("s.retryWait") >= 1000


def test_mission_stations_use_the_fixed_palette(app):
    """Review finding: the station blocks were five colours outside the palette, one of them mustard."""
    app.page.goto(app.url)
    app.page.get_by_role("button", name="Missions", exact=True).first.click()
    app.page.locator(".sa-lvl-block").first.wait_for(timeout=30000)
    # the pointer is still where the Missions button was, which can be over a station: its block then fades
    # to TEXT over 0.1 s (the hover rule), so let the fade finish before reading the colours
    app.page.wait_for_timeout(500)
    fills = app.page.evaluate("[...document.querySelectorAll('.sa-lvl-block')].map(e => getComputedStyle(e).backgroundColor)")
    rgb = lambda h: f"rgb({int(h[1:3], 16)}, {int(h[3:5], 16)}, {int(h[5:7], 16)})"
    assert set(fills) <= {rgb(theme.SURFACE), rgb(theme.TEXT)}, fills


def test_how_it_works_says_pressures_are_absolute(app):
    app.page.goto(app.url)
    app.page.get_by_role("button", name="How it works", exact=True).first.click()
    app.page.get_by_text("Pressures are absolute.").first.wait_for(timeout=60000)
    assert f"reads {game.DEFAULT_ROOM_P:.1f} kPa, not zero" in app.page.locator("body").inner_text()
