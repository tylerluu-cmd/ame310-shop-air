"""Real-mouse regression test for the mission-select screen.

Run with the rest of the browser suite:  .venv/Scripts/python.exe -m pytest tests/e2e -m e2e -q

Why this file exists: test_app.py starts missions with Playwright's locator click, which clicks the centre of
the Play button wherever that button happens to be. On 2026-11-30 the button was an invisible 54 x 23 px box
under the stars instead of covering its station, so every locator click passed while a person with a mouse
could not start any mission. These tests click screen coordinates on the parts of a station a player actually
aims at (the numbered block, the title, the budget line) and require that the point belongs to the Play
button and that the click opens the mission.
"""
import sys
from pathlib import Path

import pytest

pytest.importorskip("playwright")          # browser tests: skipped where Playwright is not installed

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from airlab import missions  # noqa: E402
from tests.e2e.harness import StreamlitApp  # noqa: E402

pytestmark = pytest.mark.e2e

SIZES = [(1440, 900), (1280, 720), (2000, 983)]          # the last is the client's own browser window
TARGETS = [".sa-lvl-block", "h3", ".facts"]              # numbered block, mission title, budget and time

# Centre of a target inside one station, and whether the topmost element there is inside a <button>.
POINT_JS = """([key, sel]) => {
  const station = document.querySelector('.st-key-lvl-' + key);
  if (!station) return null;
  const r = station.querySelector(sel).getBoundingClientRect();
  const x = r.x + r.width / 2, y = r.y + r.height / 2;
  const top = document.elementFromPoint(x, y);
  return {x, y, in_button: !!(top && top.closest('button'))};
}"""


@pytest.fixture(scope="module")
def app():
    with StreamlitApp("app.py", viewport=SIZES[0], timeout=90,
                      args=["--server.fileWatcherType", "none", "--server.runOnSave", "false"]) as a:
        yield a


def _open_mission_select(app, size):
    page = app.page
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.goto(app.url)
    page.get_by_role("button", name="Missions", exact=True).click()
    page.locator('div[class*="st-key-lvl-"]').first.wait_for(timeout=30000)
    # the stations are drawn before their Play buttons: under load the first check could otherwise run
    # against a half-drawn screen. Wait for every button and the web font, so the layout is final.
    n = len(missions.MISSIONS)
    page.wait_for_function(f"() => document.querySelectorAll('div[class*=\"st-key-lvl-\"] button').length >= {n}",
                           timeout=30000)
    page.evaluate("document.fonts.ready.then(() => true)")
    page.wait_for_timeout(500)
    return page


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_every_station_is_covered_by_its_play_button(app, size):
    """At every window size, the block, title and budget line of all five stations sit under a button."""
    page = _open_mission_select(app, size)
    for key in missions.MISSIONS:
        for sel in TARGETS:
            point = page.evaluate(POINT_JS, [key, sel])
            assert point, f"station {key} not found"
            assert point["in_button"], f"{size}: a mouse click on {sel} of {key} would not reach its Play button"


@pytest.mark.parametrize("key", list(missions.MISSIONS))
def test_mouse_click_on_the_numbered_block_starts_the_mission(app, key):
    """A coordinate click on the numbered block (no locator, no keyboard) opens that mission's plant."""
    page = _open_mission_select(app, SIZES[0])
    point = page.evaluate(POINT_JS, [key, ".sa-lvl-block"])
    page.mouse.click(point["x"], point["y"])
    app.wait_for_component("svg.world")
    opened = app.eval_scene("svg.world", "svg => new Promise(done => { const t0 = Date.now(); (function poll() {"
                                         " const s = svg.__dbg; if (s && s.d) return done(s.d.v.mission.key);"
                                         " if (Date.now() - t0 > 20000) return done(null); setTimeout(poll, 200); })(); })")
    assert opened == key
    assert not app.errors


def test_hovered_station_lights_up_and_the_others_stay_dark(app):
    """Client request, 2026-12-01: no station is highlighted on its own; the numbered block of the column
    under the pointer turns TEXT (white) with a BG numeral, and turns back when the pointer leaves."""
    from ui import theme
    rgb = lambda h: f"rgb({int(h[1:3], 16)}, {int(h[3:5], 16)}, {int(h[5:7], 16)})"
    lit, dark = rgb(theme.TEXT), rgb(theme.SURFACE)
    fills_js = "() => [...document.querySelectorAll('.sa-lvl-block')].map(e => getComputedStyle(e).backgroundColor)"
    page = _open_mission_select(app, SIZES[0])
    keys = list(missions.MISSIONS)
    page.mouse.move(5, 5)
    page.wait_for_timeout(400)
    assert page.evaluate(fills_js) == [dark] * len(keys), "a station is lit with the pointer away from all of them"
    for n, key in enumerate(keys):
        for sel in (".sa-lvl-block", "h3"):                  # anywhere in the column counts
            point = page.evaluate(POINT_JS, [key, sel])
            page.mouse.move(point["x"], point["y"])
            page.wait_for_timeout(400)                       # the colour change is a 0.1 s transition
            want = [lit if i == n else dark for i in range(len(keys))]
            assert page.evaluate(fills_js) == want, f"hovering {sel} of {key}"
    page.mouse.move(5, 5)
    page.wait_for_timeout(400)
    assert page.evaluate(fills_js) == [dark] * len(keys)
