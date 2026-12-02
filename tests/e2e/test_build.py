"""Browser tests of Build mode, every action a real mouse click at the centre of what the player sees.

Run with the rest of the browser suite:  .venv/Scripts/python.exe -m pytest tests/e2e -m e2e -q

What is covered (tests/e2e/build_driver.py does the clicking and checks that each point belongs to the
control it is meant for):
    the menu's six entries fit and answer the mouse at 1440 x 900, 1280 x 720 and 2000 x 983
    every rule (each preset budget, an amount of the player's own, no limit) opens the floor with that budget
    every optional part is added and removed again on the floor; each change redraws the plant, numbers its
        state points as the engine does and prices it as airlab.catalog.Plan does
    an over-budget plant cannot start, says why, and starts once it fits
    while a Build plant runs, its triggers, regulator, coolers and mode answer the mouse and the engine follows
    a kept Build run and a saved free-play run open side by side on Compare
    the largest plant (two stages, two tanks, a regulator, three tools) runs with its triggers; its results
        screen shows the numbers of game.simulate_build for the same plan and operator script; the run is
        kept, built again, run again, compared with the previous build and opened in Compare
    the scene's temperature colours are ui/theme.py's
    the largest plant is legible at all three window sizes, in the build phase and while it runs
"""
import re
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")          # browser tests: skipped where Playwright is not installed

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from airlab import catalog, game  # noqa: E402
from tests.e2e.build_driver import Builder, wait_until  # noqa: E402
from tests.e2e.harness import StreamlitApp  # noqa: E402
from tests.e2e.scene_checks import SCENE_TEXT, layout_problems, overlap  # noqa: E402
from ui import build as build_screen, theme  # noqa: E402

pytestmark = pytest.mark.e2e

SIZES = [(1440, 900), (1280, 720), (2000, 983)]          # the last is the client's own browser window
MENU = ("Missions", "Free play", "Build", "Compare runs", "Validation", "How it works")
RUN_LENGTH = 600.0                                       # s: the "10 min" run length offered on the tank
# Live play steps the plant by wall-clock slices, game.simulate_build by 5 s slices. The engine locates every
# switch event exactly, so the two agree to the solver's tolerance; a shown number may still differ from the
# headless one by one unit of its last displayed digit where the two values straddle a rounding boundary.
REL_TOL = 1e-3


@pytest.fixture(scope="module")
def app():
    with StreamlitApp("app.py", viewport=SIZES[0], timeout=90,
                      args=["--server.fileWatcherType", "none", "--server.runOnSave", "false"]) as a:
        yield a


@pytest.fixture
def b(app):
    """A Builder on a fresh title screen at 1440 x 900 (a reload starts a new browser session)."""
    app.page.set_viewport_size({"width": SIZES[0][0], "height": SIZES[0][1]})
    app.page.goto(app.url)
    app.page.get_by_role("button", name="Build", exact=True).wait_for(timeout=60000)
    time.sleep(0.5)
    return Builder(app)


def _points(b):
    return [(p["id"], p["role"]) for p in b.view("layout")["points"]]


def _money(b):
    return b.dbg("s.root.getElementById('money').textContent")


# --------------------------------------------------------------------------- the menu and the rule
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_menu_has_six_entries_that_answer_the_mouse(b, size):
    """All six entries sit inside the window, none overlaps another, and the centre of each is its button;
    a mouse click on Build opens the Build screen."""
    page = b.page
    page.set_viewport_size({"width": size[0], "height": size[1]})
    time.sleep(1.0)
    boxes = {}
    for name in MENU:
        box = page.get_by_role("button", name=name, exact=True).bounding_box()
        assert box and box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= size[0] \
            and box["y"] + box["height"] <= size[1], f"{name} outside the {size} window: {box}"
        assert box["height"] >= 36 and box["width"] >= 100, f"{name} is too small to aim at: {box}"
        boxes[name] = box
    names = list(boxes)
    for i, a in enumerate(names):
        for c in names[i + 1:]:
            p, q = boxes[a], boxes[c]
            assert (p["x"] + p["width"] <= q["x"] or q["x"] + q["width"] <= p["x"]
                    or p["y"] + p["height"] <= q["y"] or q["y"] + q["height"] <= p["y"]), f"{a} overlaps {c}"
    b.mouse_button("Build")
    page.locator('div[class*="st-key-bd-rule-"]').first.wait_for(timeout=30000)


@pytest.mark.parametrize("rule, budget", [("1500", 1500.0), ("2500", 2500.0), ("4000", 4000.0), ("none", None),
                                          ("own", 3500.0)])
def test_every_rule_opens_the_floor_with_its_budget(b, rule, budget):
    """A click anywhere on a rule's tile (its number and its caption) is a click on its button; the floor
    then carries that budget. The own amount is stepped up by $500 from its $3,000 start first."""
    b.mouse_button("Build")
    page = b.page
    # the tiles are drawn before their buttons: wait for every rule's button and the web font, so the
    # layout under the pointer is the final one
    wait_until(lambda: page.locator('div[class*="st-key-bd-rule-"] button').count() == 4, 30, what="rule buttons")
    page.evaluate("document.fonts.ready.then(() => true)")
    time.sleep(0.5)
    if rule == "own":
        b.mouse_button("+$500")
        page.get_by_role("button", name="Build with $3,500", exact=True).wait_for(timeout=20000)
        b.mouse_button("Build with $3,500")
    else:
        for part in (".n", ".c"):
            assert page.evaluate("""sel => { const r = document.querySelector(sel).getBoundingClientRect();
                const e = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                return !!(e && e.closest('button')); }""",
                                 f'div[class*="st-key-bd-rule-{rule}"] .bd-tile {part}'), \
                f"the {rule} tile's {part} is not on its button"
        assert b.mouse_on(f'div[class*="st-key-bd-rule-{rule}"] .bd-tile .c')
    b.wait_scene()
    assert b.view("mission")["budget"] == budget
    assert b.phase() == "build"


# --------------------------------------------------------------------------- assembling on the floor
def test_add_and_remove_every_part(b):
    """Each optional part is fitted at its add point and taken off again from its own pop-out. After every
    change the plan, the price shown and the numbered state points are the engine's."""
    b.open_build("none")

    def check(**expect):
        plan = catalog.Plan.from_dict(b.plan())
        for k, v in expect.items():
            got = getattr(plan, k)
            assert got == v, f"{k}: {got!r}, expected {v!r}"
        wait_until(lambda: _money(b) == f"${plan.price():,.0f}", 10, what=f"price ${plan.price():,.0f} shown")
        engine = game.new_build(plan).view()["layout"]["points"]
        assert _points(b) == [(p["id"], p["role"]) for p in engine]
        shown = b.dbg("[...s.root.querySelectorAll('#states .state-pt')].map(e => e.textContent)")
        assert sorted(shown, key=int) == [p["id"] for p in engine], shown
        return plan

    plan = check(stages=1, regulator=False)
    assert [r for _, r in _points(b)] == ["intake", "compressor_out", "aftercooler_out", "tank"]
    for option, key in (("None", "none"), ("Standard", "std"), ("High-performance", "hp")):
        b.add("part-add-stage", option)
        check(stages=2, intercooler=key)
        b.click_part("part-compressor"); b.press("One stage"); b.close()
        check(stages=1, intercooler=None)
    b.add("part-add-stage", "Standard")
    assert [r for _, r in _points(b)][:4] == ["intake", "stage_1_out", "intercooler_out", "stage_2_out"]
    b.add("part-add-tank", "100 L")
    check(tanks=(("t200", "bare"), ("t100", "bare")))
    b.add("part-add-regulator", "Fit a regulator")
    assert _points(b)[-1][1] == "regulator_out"
    check(regulator=True)
    b.add("part-add-tool-2", "Spray gun")
    b.add("part-add-tool-3", "Die grinder")
    plan = check(tools=("impact_wrench", "spray_gun", "die_grinder"))
    assert [q["id"] for q in b.parts() if q["id"].startswith("part-add")] == [], "an add point is left"

    b.click_part("part-tool-2"); b.press("Remove this tool")
    check(tools=("impact_wrench", "die_grinder"))
    b.click_part("part-regulator"); b.press("Remove the regulator")
    check(regulator=False)
    b.click_tank(1); b.press("Remove")
    check(tanks=(("t200", "bare"),))
    b.click_part("part-aftercooler"); b.press("None"); b.close()
    check(aftercooler="none")
    assert [r for _, r in _points(b)][-2:] == ["stage_2_out", "tank"], "no aftercooler, no aftercooler point"
    b.click_part("part-intercooler"); b.press("None"); b.close()
    check(stages=2, intercooler="none")
    assert "intercooler_out" not in [r for _, r in _points(b)]
    # the empty aftercooler slot and the bare intercooler pipe are add points of their own: fit both again
    b.click_part("part-aftercooler"); b.press("Standard"); b.close()
    check(aftercooler="std")
    b.click_part("part-intercooler"); b.press("High-performance"); b.close()
    check(stages=2, intercooler="hp")
    b.click_part("part-compressor"); b.press("One stage"); b.close()
    check(stages=1, tools=("impact_wrench", "die_grinder"))


def test_over_budget_plant_cannot_start(b):
    """Under the $1,500 rule the $1,600 standard plant is refused at Start with the reason; a smaller tank
    brings it under the budget and Start then runs it."""
    b.open_build("1500")
    assert catalog.STANDARD_PLAN.price() > 1500
    assert "Over budget" in b.dbg("s.root.getElementById('money-of').textContent")
    b.button("btn-main")
    wait_until(lambda: b.dbg("!!(s.d.msg && /budget/.test(s.d.msg.text))"), 15, what="the refusal")
    assert b.phase() == "build"
    b.click_tank(0); b.press("100 L"); b.close()
    assert catalog.Plan.from_dict(b.plan()).price() <= 1500
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 15, what="the run to start")


# --------------------------------------------------------------------------- the run and its results
def _numbers(text: str) -> list[float]:
    return [float(x.replace(",", "")) for x in re.findall(r"-?\d[\d,]*\.?\d*", text)]


def test_largest_plant_runs_and_its_results_match_the_engine(b):
    """The largest plant runs 10 minutes with every trigger pulled before the start. The results screen's
    numbers equal those of game.simulate_build of the same plan and the same operator script. Keep the run,
    build again, take the regulator off, run again: the results compare with the previous build, and Compare
    opens both kept runs."""
    b.open_build("none")
    b.build_largest()
    b.conditions(); b.press("10 min"); b.close()
    b.open_triggers()
    plan = catalog.Plan.from_dict(b.plan())
    assert (plan.stages, len(plan.tanks), plan.regulator, len(plan.tools)) == (2, 2, True, 3)
    operator = b.view("operator")
    assert operator["tools_open"] == [True, True, True]
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")
    # every state point of the built plant shows its live values, both stages their power
    time.sleep(2.0)
    for p in b.view("layout")["points"]:
        if p["role"] != "tank":
            assert b.dbg(f"s.root.getElementById('s{p['id']}-T').textContent").strip(), p
    assert " + " in b.dbg("s.root.getElementById('comp-power').textContent")
    b.set_speed(60)
    wait_until(lambda: b.phase() == "finished", 120, what="the time limit")
    wait_until(lambda: b.dbg("!s.root.getElementById('banner').hidden"), 20, what="the end-of-run banner")
    b.button("banner-go")
    page = b.page
    page.get_by_text("What your choices changed").first.wait_for(timeout=60000)

    want = game.simulate_build(plan, script=[(0.0, operator)], time_limit=RUN_LENGTH).measures
    # each big numeral's own text, without its unit (the <small> after it)
    shown = _numbers(" ".join(page.locator(".bd-grid .sa-num").evaluate_all(
        "els => els.map(e => e.firstChild ? e.firstChild.textContent : '')")))
    # the headless run's measures formatted by the results screen's own code: each big numeral's text
    expect = _numbers(" ".join(re.findall(r'class="sa-num"[^>]*>([^<]*)', build_screen._numbers_html(want))))
    assert len(shown) == len(expect) >= 6, (shown, expect)
    for s_, e_ in zip(shown, expect):
        assert abs(s_ - e_) <= max(REL_TOL * abs(e_), 1.0 if float(e_).is_integer() else 0.1), (shown, expect)
    assert _numbers(page.locator(".bd-money .sa-num").first.inner_text())[0] == plan.price()

    b.mouse_button("Save for comparison")
    page.get_by_role("button", name="Saved for comparison", exact=True).first.wait_for(timeout=20000)
    b.mouse_button("Build again")
    b.wait_scene()
    assert catalog.Plan.from_dict(b.plan()) == plan, "Build again keeps the plan"
    b.click_part("part-regulator"); b.press("Remove the regulator")
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")
    b.set_speed(60)
    wait_until(lambda: b.phase() == "finished", 120, what="the time limit")
    wait_until(lambda: b.dbg("!s.root.getElementById('banner').hidden"), 20, what="the end-of-run banner")
    b.button("banner-go")
    page.get_by_text("Against your previous build").first.wait_for(timeout=60000)
    assert "Regulator" in page.locator(".bd-parts").last.inner_text()
    b.mouse_button("Save for comparison")
    page.get_by_role("button", name="Saved for comparison", exact=True).first.wait_for(timeout=20000)
    b.mouse_button("Open Compare")
    page.get_by_text("What the two plants differ in").first.wait_for(timeout=60000)
    assert "Build mode" in page.locator(".cp-vs").first.inner_text()
    assert not b.app.errors


SLIDER_POINT = """(svg, [name, v]) => { const i = svg.getRootNode().querySelector(
    `#bubble input[data-control="${name}"]`); i.scrollIntoView({block: 'nearest'});
    const r = i.getBoundingClientRect(), f = (v - Number(i.min)) / (Number(i.max) - Number(i.min));
    return [r.left + 8 + f * (r.width - 16), r.top + r.height / 2]; }"""


def _slider_to(b, control, value):
    """Click a pop-out slider's track where `value` lies (a mouse click moves an HTML range to that point)."""
    x, y = b.app.eval_scene("svg.world", SLIDER_POINT, [control, value])
    b.click_at(x, y, "bubble")


def test_build_run_controls(b):
    """While a Build plant runs, every control of item 3 answers the mouse and the engine follows: a tool's
    own trigger (pulled and released), the regulator's set pressure, intercooler and aftercooler bypass, the
    run mode."""
    b.open_build("none")
    b.add("part-add-stage", "Standard")
    b.add("part-add-regulator", "Fit a regulator")
    b.add("part-add-tool-2", "Blow gun")
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")

    def live(dev):
        return b.view("live")["devices"][dev]

    for i, tool in ((0, "part-tool"), (1, "part-tool-2")):
        b.click_part(tool)
        b.press("Open", settle=lambda i=i: b.view("operator")["tools_open"][i])
        b.close()
    wait_until(lambda: live("tool_1")["flow"] > 0 and live("tool_2")["flow"] > 0, 20, what="both tools drawing")
    b.click_part("part-tool-2")
    b.press("Closed", settle=lambda: not b.view("operator")["tools_open"][1])
    b.close()
    wait_until(lambda: live("tool_2")["flow"] == 0 and live("tool_1")["flow"] > 0, 20, what="tool 2 released")
    b.click_part("part-regulator")
    _slider_to(b, "P_reg", 400.0)
    wait_until(lambda: abs(b.view("operator")["P_reg"] - 400.0) <= 10.0, 20, what="regulator set near 400 kPa")
    wait_until(lambda: live("regulator")["P_set"] == b.view("operator")["P_reg"], 20, what="regulator follows")
    b.close()
    b.click_part("part-intercooler")
    b.press("Bypass", settle=lambda: b.view("operator")["intercooler"] == "bypass")
    b.close()
    wait_until(lambda: not live("intercooler")["on"], 20, what="intercooler bypassed")
    b.click_part("part-aftercooler")
    b.press("Bypass", settle=lambda: b.view("operator")["aftercooler"] == "bypass")
    b.close()
    wait_until(lambda: not live("aftercooler")["on"], 20, what="aftercooler bypassed")
    b.click_part("part-compressor")
    b.press("Off", settle=lambda: b.view("operator")["mode"] == "off")
    b.close()
    wait_until(lambda: not live("stage_1")["running"], 20, what="compressor off")
    assert not b.app.errors


def _ten_minutes_to_results(b):
    """Set the 10-minute run length on the tank, run at x60 to the limit and open the results."""
    b.conditions(); b.press("10 min"); b.close()
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")
    b.set_speed(60)
    wait_until(lambda: b.phase() == "finished", 120, what="the time limit")
    wait_until(lambda: b.dbg("!s.root.getElementById('banner').hidden"), 20, what="the end-of-run banner")
    b.button("banner-go")


def test_compare_build_run_against_free_play(b):
    """A kept Build run and a saved free-play run open side by side on Compare."""
    page = b.page
    b.mouse_button("Free play")
    b.wait_scene()
    _ten_minutes_to_results(b)
    b.mouse_button("Save for comparison")
    page.get_by_role("button", name="Saved for comparison", exact=True).first.wait_for(timeout=20000)
    b.mouse_button("Menu")
    b.open_build("none")
    _ten_minutes_to_results(b)
    page.get_by_text("What your choices changed").first.wait_for(timeout=60000)
    b.mouse_button("Save for comparison")
    b.mouse_button("Open Compare")
    page.locator(".cp-vs").first.wait_for(timeout=60000)
    poster = page.locator(".cp-vs").first.inner_text()
    assert "Free play" in poster and "Build mode" in poster, poster
    assert not b.app.errors


# --------------------------------------------------------------------------- one palette
def test_scene_temperature_colours_are_themes(b):
    """The live scene's temperature colours are ui/theme.py's (sent from Python, no copy in the scene): the
    same colour at the anchors, between them and outside them, so the scene, the instruments, the plots and
    the colour key on How it works agree."""
    b.open_build("none")
    for T in (250.0, 293.15, 330.0, 423.15, 500.0, theme.TEMP_SCALE[-1][0], 700.0):
        assert b.dbg(f"s.tempColour({T})").lower() == theme.temp_colour(T).lower(), T


# --------------------------------------------------------------------------- legibility
# The warning badges on the scene, as page boxes.
BADGES = """svg => [...svg.getRootNode().querySelectorAll('.badge')].map(e => { const r = e.getBoundingClientRect();
    return { id: e.dataset.alarm, box: [r.left, r.top, r.right, r.bottom] }; })"""


# Where the open pop-out is against the Start button, and whether the centre of each of its buttons is that
# button for the mouse (elementFromPoint in the scene's shadow root), with no scrolling of any kind.
POPOUT_JS = r"""svg => { const root = svg.getRootNode(), el = root.getElementById('bubble'), r = el.getBoundingClientRect();
  const start = root.getElementById('btn-main').getBoundingClientRect();
  const off = [...el.querySelectorAll('button')].map((bt) => { const q = bt.getBoundingClientRect();
    const x = q.left + q.width / 2, y = q.top + q.height / 2, hit = root.elementFromPoint(x, y);
    return hit && (hit === bt || bt.contains(hit)) ? null : bt.textContent.trim().replace(/\s+/g, ' ') || bt.className; })
    .filter(Boolean);
  return { top: r.top, bottom: r.bottom, start: start.top, off, scrolls: el.classList.contains('scrolls') }; }"""


def _popout_problems(b, label):
    """Every pop-out of the plant on the floor: above the transport row, inside the window, every button's
    centre on that button, nothing scrolled out of reach."""
    openers = [("compressor", lambda: b.click_part("part-compressor")),
               ("intercooler", lambda: b.click_part("part-intercooler")),
               ("aftercooler", lambda: b.click_part("part-aftercooler")),
               ("receiver 1", lambda: b.click_tank(0)), ("receiver 2", lambda: b.click_tank(1)),
               ("regulator", lambda: b.click_part("part-regulator")), ("tool 1", lambda: b.click_part("part-tool")),
               ("tool 2", lambda: b.click_part("part-tool-2")), ("tool 3", lambda: b.click_part("part-tool-3"))]
    if b.phase() == "build":
        openers.append(("conditions", b.conditions))
    problems = []
    for name, open_it in openers:
        open_it()
        r = b.app.eval_scene("svg.world", POPOUT_JS)
        if r["bottom"] > r["start"] + 0.5:
            problems.append(f"{label} {name}: ends at {r['bottom']:.0f} px, over Start at {r['start']:.0f} px")
        if r["top"] < -0.5:
            problems.append(f"{label} {name}: starts above the window ({r['top']:.0f} px)")
        if r["scrolls"]:
            problems.append(f"{label} {name}: does not fit, it scrolls")
        problems += [f"{label} {name}: the centre of {t!r} is not on it" for t in r["off"]]
        b.close()
    return problems


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_largest_plant_popouts_fit_and_answer_the_mouse(b, size):
    """Review finding: pop-outs ran under the transport row and were clipped with no scroll cue, so rows and
    rated attributes were out of reach of the mouse. Every pop-out of the largest plant, before the run and
    while it runs, ends above Start and every one of its buttons is under the mouse at its centre."""
    b.open_build("none")
    b.build_largest()
    b.page.set_viewport_size({"width": size[0], "height": size[1]})
    time.sleep(1.5)
    problems = _popout_problems(b, "build phase")
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")
    time.sleep(2.0)
    b.button("btn-main")
    wait_until(lambda: b.dbg("s.d.paused") is True, 10, what="paused")
    problems += _popout_problems(b, "running")
    b.page.set_viewport_size({"width": SIZES[0][0], "height": SIZES[0][1]})
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_largest_plant_is_legible(b, size):
    """The standard plant with every add point, then the largest plant built by hand: no two texts overlap,
    nothing leaves the window and no text is under 14 px, before the run and while it runs with every trigger
    pulled; no warning covers a text."""
    b.open_build("none")
    b.page.set_viewport_size({"width": size[0], "height": size[1]})
    time.sleep(1.5)
    problems = layout_problems(b.app.eval_scene("svg.world", SCENE_TEXT))
    assert not problems, f"standard plant with its add points at {size}: " + "; ".join(problems)
    b.page.set_viewport_size({"width": SIZES[0][0], "height": SIZES[0][1]})
    b.build_largest()
    b.open_triggers()
    b.page.set_viewport_size({"width": size[0], "height": size[1]})
    time.sleep(1.5)
    problems = layout_problems(b.app.eval_scene("svg.world", SCENE_TEXT))
    assert not problems, f"build phase at {size}: " + "; ".join(problems)
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")
    time.sleep(4.0)
    b.button("btn-main")                                # pause, so the texts hold still while measured
    wait_until(lambda: b.dbg("s.d.paused") is True, 10, what="paused")
    time.sleep(0.8)
    r = b.app.eval_scene("svg.world", SCENE_TEXT)
    problems = layout_problems(r)
    badges = b.app.eval_scene("svg.world", BADGES)
    assert badges, "the starved tools raise a warning"
    problems += [f"warning {w['id']} covers {t['id']}" for w in badges for t in r["texts"] if overlap(w["box"], t["box"]) > 1]
    assert not problems, f"running at {size}: " + "; ".join(problems)


# --------------------------------------------------------------------------- two players, the heaviest plant
# The longest time between two changes of a scene's clock text, watched by a MutationObserver in the page.
CLOCK_WATCH = """svg => { const el = svg.getRootNode().getElementById('clock');
  window.__clockGaps = { last: performance.now(), longest: 0, changes: 0 };
  new MutationObserver(() => { const g = window.__clockGaps, t = performance.now();
    g.longest = Math.max(g.longest, t - g.last); g.last = t; g.changes++; })
    .observe(el, { childList: true, characterData: true, subtree: true }); return true; }"""
CLOCK_GAPS = "() => { const g = window.__clockGaps; return [Math.max(g.longest, performance.now() - g.last), g.changes]; }"


def test_largest_plant_and_a_second_player_do_not_freeze(b, app):
    """Review finding: with the largest plant at x60 and a second live scene on the same server, the first
    scene froze for 13 to 36 s (its one-second retry kept interrupting slow answers). Both scenes' clocks must
    keep changing: no gap of FREEZE_S or more over 40 s."""
    FREEZE_S = 5.0
    b.open_build("none")
    b.build_largest()
    b.open_triggers()
    other = app.browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page2 = other.new_page()
        page2.goto(app.url)
        page2.get_by_role("button", name="Free play", exact=True).click()
        scene2 = page2.locator('[data-testid="stBidiComponentIsolated"]').locator("svg.world")
        wait_until(lambda: scene2.evaluate("svg => !!(svg.__dbg && svg.__dbg.d)"), 30, what="second scene")
        page2.locator('[data-testid="stBidiComponentIsolated"]').locator("#btn-main").click()
        wait_until(lambda: scene2.evaluate("svg => svg.__dbg.d.v.phase") == "running", 15, what="second run")
        scene2.evaluate("svg => svg.__dbg.emit('speed', 60)")
        b.button("btn-main")
        wait_until(lambda: b.phase() == "running", 20, what="running")
        b.set_speed(60)
        scene1 = b.page.locator('[data-testid="stBidiComponentIsolated"]').locator("svg.world")
        for sc in (scene1, scene2):
            sc.evaluate(CLOCK_WATCH)
        time.sleep(40.0)
        for i, page in enumerate((b.page, page2), start=1):
            longest, changes = page.evaluate(CLOCK_GAPS)
            assert changes > 20, f"player {i}'s clock changed only {changes} times in 40 s"
            assert longest < FREEZE_S * 1000, f"player {i}'s screen froze for {longest / 1000:.1f} s"
    finally:
        other.close()
