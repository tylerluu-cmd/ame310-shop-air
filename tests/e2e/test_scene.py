"""Browser tests of the live scene's drawing: every part answers a real mouse, every plant layout fits and
stays legible, the machines move only as they should.

Run with the rest of the browser suite:  .venv/Scripts/python.exe -m pytest tests/e2e -m e2e -q

What is covered:
    a coordinate click (page.mouse, no locator) on the drawing of every part opens that part's pop-out, in
        today's plant and in the largest Build layout
    every layout the scene can draw (tests/e2e/layouts.py: 108) at 1440 x 900, 1280 x 720 and 2000 x 983:
        no two texts overlap, nothing leaves the window, no text under 14 px
    every compressor size and every tank size in free play, and every mission while it runs: the same checks
    the machines: the crank turns while the compressor runs and stands still when it is off, paused or
        when the viewer asks for reduced motion; the discharge valve's opening point moves later in the
        stroke as the pressure ratio rises; the tank's level window fills with the pressure
    the layout preview survives the scene's own updates, and the scene does not remount while playing
"""
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")          # browser tests: skipped where Playwright is not installed

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from airlab import catalog, missions  # noqa: E402
from tests.e2e.harness import StreamlitApp  # noqa: E402
from tests.e2e.layouts import LARGEST, all_layouts, layout_id, preview_spec  # noqa: E402
from tests.e2e.scene_checks import SCENE_TEXT, layout_problems  # noqa: E402

pytestmark = pytest.mark.e2e

SIZES = [(1440, 900), (1280, 720), (2000, 983)]          # the last is the client's own browser window
DEFAULT_PARTS = ("compressor", "aftercooler", "tank", "tool")
LARGEST_PARTS = ("compressor", "intercooler", "aftercooler", "tank", "regulator", "tool", "tool-2", "tool-3")


@pytest.fixture(scope="module")
def app():
    with StreamlitApp("app.py", viewport=SIZES[0], timeout=90,
                      args=["--server.fileWatcherType", "none", "--server.runOnSave", "false"]) as a:
        yield a


def wait_until(fn, timeout=30.0, every=0.2, what="condition"):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = fn()
        except Exception as e:           # the page can be between renders
            last = e
        if last and not isinstance(last, Exception):
            return last
        time.sleep(every)
    raise AssertionError(f"timed out after {timeout:.0f} s waiting for {what} (last: {last!r})")


def dbg(app, expr):
    return app.eval_scene("svg.world", f"svg => {{ const s = svg.__dbg; return {expr}; }}")


def free_play(app, size=SIZES[0]):
    app.page.set_viewport_size({"width": size[0], "height": size[1]})
    app.page.goto(app.url)
    app.page.get_by_role("button", name="Free play", exact=True).click()
    app.wait_for_component("svg.world")
    wait_until(lambda: dbg(app, "!!(s && s.d)"), 30, what="first scene data")
    app.page.evaluate("document.fonts.ready.then(() => true)")


def preview(app, spec):
    app.eval_scene("svg.world", "(svg, spec) => svg.__dbg.preview(spec)", spec)
    time.sleep(0.3)


def start(app):
    app.scene("#btn-main").first.click()
    wait_until(lambda: dbg(app, "s.d.v.phase") == "running", 15, what="run started")


# Page coordinates of the middle of a part's drawing (its hit area), and the part key its pop-out opens as.
_PART_POINT = """(svg, id) => { const root = svg.getRootNode(), el = root.getElementById('part-' + id);
  if (!el || el.hasAttribute('hidden')) return null;
  const b = el.querySelector('.hit').getBoundingClientRect();
  return [b.left + b.width / 2, b.top + b.height / 2]; }"""
OPENS_AS = {"tool-2": "tool:1", "tool-3": "tool:2"}


def _click_every_part(app, parts):
    problems = []
    for part in parts:
        if dbg(app, "s.open"):
            app.page.keyboard.press("Escape")
            wait_until(lambda: not dbg(app, "s.open"), 5, what="pop-out closed")
        point = app.eval_scene("svg.world", _PART_POINT, part)
        if not point:
            problems.append(f"{part}: not drawn")
            continue
        app.page.mouse.click(*point)
        want = OPENS_AS.get(part, part)
        try:
            wait_until(lambda: dbg(app, "s.open") == want, 5, what=f"{part} pop-out")
            app.scene("#bubble").wait_for(state="visible", timeout=5000)
        except (AssertionError, Exception):
            problems.append(f"{part}: a mouse click at {point} opened {dbg(app, 's.open')!r}")
    app.page.keyboard.press("Escape")
    return problems


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_mouse_click_on_every_part_opens_its_popout(app, size):
    """A coordinate click on the middle of each part's drawing opens its pop-out, in today's plant and in the
    largest layout (both compression stages, the intercooler, two receivers, the regulator, three tools)."""
    free_play(app, size)
    problems = [f"today's plant, {p}" for p in _click_every_part(app, DEFAULT_PARTS)]
    preview(app, preview_spec(LARGEST))
    problems += [f"largest layout, {p}" for p in _click_every_part(app, LARGEST_PARTS)]
    assert not problems, "\n".join(problems)
    assert not app.errors, app.errors[:3]


def test_every_layout_fits_and_stays_legible(app):
    """Every layout the scene can draw, at each window size: no text overlaps another, every text and part
    is inside the window, no text is smaller than 14 px. Drawn while a run plays (so the HUD shows its
    electricity line) with the layout's live values from airlab (tests/e2e/layouts.py)."""
    free_play(app)
    start(app)
    problems = []
    for size in SIZES:
        app.page.set_viewport_size({"width": size[0], "height": size[1]})
        for lay in all_layouts():
            preview(app, preview_spec(lay))
            problems += [f"{size[0]}x{size[1]} {layout_id(lay)}: {p}"
                         for p in layout_problems(app.eval_scene("svg.world", SCENE_TEXT))]
    app.page.set_viewport_size({"width": SIZES[0][0], "height": SIZES[0][1]})
    assert not problems, "\n".join(sorted(set(problems))[:40])


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_every_compressor_and_tank_size_stays_legible(app, size):
    """Free play with each compressor size and each tank size, in the build phase and running: the texts do
    not overlap, stay in the window and are at least 14 px."""
    free_play(app, size)
    problems = []
    for slot in ("size", "tank", "grade", "wall", "cooler"):
        for opt in catalog.CATALOG[slot]:
            app.eval_scene("svg.world", "(svg, v) => svg.__dbg.emit('option', v)", dict(slot=slot, key=opt.key))
            wait_until(lambda: dbg(app, f"s.d.v.build.{slot}") == opt.key, 10, what=f"{slot} = {opt.key}")
            time.sleep(0.3)
            problems += [f"{slot}={opt.key}: {p}" for p in layout_problems(app.eval_scene("svg.world", SCENE_TEXT))]
    start(app)
    time.sleep(1.0)
    problems += [f"running: {p}" for p in layout_problems(app.eval_scene("svg.world", SCENE_TEXT))]
    assert not problems, "\n".join(sorted(set(problems)))


def test_machines_move_only_while_working(app):
    """The crank turns while the compressor runs, stops when the compressor is switched off and while the
    run is paused; the level window fills with the tank pressure; the scene never remounts."""
    free_play(app)
    mount = app.eval_scene("svg.world", "svg => svg.dataset.mountId")
    a0 = dbg(app, "s.motion.crank")
    time.sleep(0.6)
    assert dbg(app, "s.motion.crank") == a0, "the crank turned before the run started"
    start(app)
    a1 = dbg(app, "s.motion.crank")
    time.sleep(0.8)
    assert dbg(app, "s.motion.crank") > a1, "the crank does not turn while the compressor runs"
    h0 = float(app.eval_scene("#tank-fill-0", "el => el.getAttribute('height')"))
    time.sleep(2.0)
    assert float(app.eval_scene("#tank-fill-0", "el => el.getAttribute('height')")) > h0, "the level did not rise"
    app.eval_scene("svg.world", "svg => svg.__dbg.emit('controls', {mode: 'off'})")
    wait_until(lambda: dbg(app, "s.d.v.compressor.on") is False, 10, what="compressor off")
    time.sleep(0.3)
    a2 = dbg(app, "s.motion.crank")
    time.sleep(0.8)
    assert dbg(app, "s.motion.crank") == a2, "the crank turned with the compressor off"
    app.eval_scene("svg.world", "svg => svg.__dbg.emit('controls', {mode: 'auto'})")
    wait_until(lambda: dbg(app, "s.d.v.compressor.on") is True, 10, what="compressor on")
    app.scene("#btn-main").first.click()
    wait_until(lambda: dbg(app, "s.d.paused") is True, 10, what="paused")
    time.sleep(0.3)
    a3 = dbg(app, "s.motion.crank")
    time.sleep(0.8)
    assert dbg(app, "s.motion.crank") == a3, "the crank turned while paused"
    assert app.eval_scene("svg.world", "svg => svg.dataset.mountId") == mount, "the scene remounted"


def test_reduced_motion_is_honoured(app):
    """With the system's reduced-motion setting the mechanism, the air and the fans do not move, although
    the plant runs and its numbers still change."""
    free_play(app)
    app.page.emulate_media(reduced_motion="reduce")
    try:
        start(app)
        time.sleep(0.5)
        before = dbg(app, "JSON.stringify(s.motion)")
        p0 = dbg(app, "s.d.v.tank.P")
        time.sleep(1.5)
        assert dbg(app, "JSON.stringify(s.motion)") == before, "something moved with reduced motion"
        assert dbg(app, "s.d.v.tank.P") > p0, "the plant itself must keep running"
    finally:
        app.page.emulate_media(reduced_motion="no-preference")


def test_discharge_valve_opens_later_at_higher_pressure_ratio(app):
    """The discharge reed opens at the point of the up-stroke where the trapped air reaches the discharge
    pressure (isentropic, no clearance: V/V_bdc = ratio^(-1/k)): later at a higher pressure ratio. The scene
    reads k from airlab (data.art.k). Checked by sweeping the crank angle through one revolution."""
    free_play(app)
    # step the crank through the up-stroke (pi to 2 pi from top dead centre) one frame at a time and note
    # where the discharge reed first shows open
    sweep = """async svg => { const s = svg.__dbg; let first = null;
      for (let i = 0; i <= 90; i++) { s.motion.crank = Math.PI + (i / 90) * Math.PI;
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
        const t = s.root.getElementById('c1-vout').getAttribute('transform') || '';
        if (first === null && t.includes('rotate')) first = i / 90; }
      return first; }"""
    opened = {}
    for ratio in (2.0, 8.0):
        one = dict(stages=1, intercooler=None, aftercooler="std", tanks=[("t200", "bare")], regulator=False,
                   tools=["impact_wrench"])
        spec = preview_spec(one, seconds=0.5, initial_P=101.325 * ratio, moving=False, mode="on")
        preview(app, spec)
        opened[ratio] = app.eval_scene("svg.world", sweep)
    assert opened[2.0] is not None and opened[8.0] is not None, opened
    assert opened[8.0] > opened[2.0], f"the valve opened at {opened} (fraction of the up-stroke) for ratios 2 and 8"


def test_layout_preview_survives_updates(app):
    """The test hook's layout stays drawn while Python keeps sending snapshots, until it is cleared."""
    free_play(app)
    start(app)
    preview(app, preview_spec(LARGEST))
    time.sleep(1.5)
    assert app.scene("#part-regulator").first.evaluate("el => !el.hasAttribute('hidden')")
    assert app.scene("#part-tool-3").first.evaluate("el => !el.hasAttribute('hidden')")
    app.eval_scene("svg.world", "svg => svg.__dbg.preview(null)")
    wait_until(lambda: app.scene("#part-regulator").first.evaluate("el => el.hasAttribute('hidden')"), 5,
               what="today's plant again")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_every_mission_stays_legible_while_running(app, size):
    """Each mission a few seconds into its run, when the objectives show their values (a longer brief and
    objective list pushes the plant down): no text overlaps another, leaves the window or is under 14 px."""
    problems = []
    for key in missions.MISSIONS:
        app.page.set_viewport_size({"width": size[0], "height": size[1]})
        app.page.goto(app.url)
        app.page.get_by_role("button", name="Missions", exact=True).click()
        app.page.locator(f'div[class*="st-key-play-{key}"] button').click()
        app.wait_for_component("svg.world")
        wait_until(lambda: dbg(app, "s && s.d && s.d.v.mission.key") == key, 30, what=f"mission {key}")
        start(app)
        time.sleep(3.0)
        problems += [f"{key}: {p}" for p in layout_problems(app.eval_scene("svg.world", SCENE_TEXT))]
    assert not problems, "\n".join(sorted(set(problems)))


def test_build_session_popouts_read_cleanly(app):
    """The largest plant as a Build session sends it (its own operator settings: a trigger per tool, the
    regulator setting, the intercooler valve): every pop-out opens and shows no "NaN" or "undefined"."""
    free_play(app)
    preview(app, preview_spec(LARGEST, full=True))
    problems = []
    for part in LARGEST_PARTS:
        point = app.eval_scene("svg.world", _PART_POINT, part)
        app.page.mouse.click(*point)
        wait_until(lambda: dbg(app, "s.open") == OPENS_AS.get(part, part), 5, what=f"{part} pop-out")
        text = app.text("#bubble")
        problems += [f"{part}: {word!r} in {text!r}" for word in ("NaN", "undefined", "null") if word in text]
        if part.startswith("tool") and app.scene('#bubble button[data-control="tools_open"]').count() != 2:
            problems.append(f"{part}: no Open / Closed trigger of its own")
        app.page.keyboard.press("Escape")
        wait_until(lambda: not dbg(app, "s.open"), 5, what="pop-out closed")
    assert not problems, "\n".join(problems)

