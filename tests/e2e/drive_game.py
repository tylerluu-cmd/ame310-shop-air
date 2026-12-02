"""Drive the whole game in a real headless Chrome and save a screenshot of every screen.

Run with the project venv (from any folder):
    .venv/Scripts/python.exe tests/e2e/drive_game.py

What it plays through, in order (every check is an assert, so a failure stops the run with the reason):
    title menu and mission select; the secondary screens (Compare, Validation, How it works) and back
    Shop Ready: equipment changed in the pop-outs, an over-budget start refused with the reason, a valid
        build, the run (pressure rises, the scene never remounts, animations run), a second browser session
        playing its own game at the same time, pause and resume, the switch band changed from the tank
        pop-out, the end of the mission and its scorecard, cross-checked against a headless game.simulate of
        the same build and settings; Save for comparison (then seen on the Compare screen), Retry, Reset
    free play: the tool valve opened and its demand changed, run mode Off and back to Auto, aftercooler bypass,
        the cut-in mark dragged on the tank gauge, the area under the scene, End run and its scorecard
    Keep the Tool Running with the default plant: a forecast alarm and a limit alarm pinned on their parts,
        Give up, the abandoned scorecard with failed objectives and the warning log, Next mission
    Predict the Sag: the switch-only build, the cut-out, the isochoric answer computed from the numbers on the
        screen, the cooling playback, the scorecard with every objective passed, Change settings
    1280 x 720 screens, and a browser refresh returning to the title screen
No Python exception may reach the server log and no browser console error may occur. Screenshots go to
design/app-shots/build/.
"""
import os
import re
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from airlab import game, missions  # noqa: E402
from airlab.catalog import Build  # noqa: E402
from tests.e2e.harness import COMPONENT, StreamlitApp  # noqa: E402

# SHOP_AIR_SHOTS=<folder> and SHOP_AIR_VIEWPORT=<w>x<h> redirect the screenshots and set the window size
SHOTS = Path(os.environ.get("SHOP_AIR_SHOTS") or APP_DIR.parent / "design" / "app-shots" / "build")
VIEWPORT = tuple(int(x) for x in os.environ.get("SHOP_AIR_VIEWPORT", "1440x900").split("x"))


def wait_until(fn, timeout=60.0, every=0.25, what="condition"):
    """Poll fn() until it returns something truthy; fail with `what` after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = fn()
        except Exception:          # the scene can be between renders; try again
            value = None
        if value:
            return value
        time.sleep(every)
    raise AssertionError(f"timed out waiting for {what}")


class Game:
    """Small helpers over the harness for this app."""

    def __init__(self, app):
        self.app, self.page = app, app.page

    # ---- pages
    def shot(self, name):
        self.no_exception()
        path = self.app.screenshot(SHOTS / f"{name}.png")
        print("  shot", path.name)

    def shot_scrolled(self, name, pages=4):
        """Screenshots of a long screen, one window at a time (Streamlit scrolls its main block, not the page)."""
        for i in range(pages):
            at_end = self.page.evaluate("""(i) => {
                const el = [...document.querySelectorAll('[data-testid="stMain"], [data-testid="stAppViewContainer"]')]
                    .find(e => e.scrollHeight > e.clientHeight + 4) || document.scrollingElement;
                el.scrollTop = i * el.clientHeight * 0.9;
                return el.scrollTop + el.clientHeight >= el.scrollHeight - 4; }""", i)
            self.page.wait_for_timeout(400)
            self.shot(f"{name}-{i + 1}")
            if at_end:
                break
        self.page.evaluate("""() => document.querySelectorAll('[data-testid="stMain"], [data-testid="stAppViewContainer"]')
            .forEach(e => { e.scrollTop = 0; })""")

    def no_exception(self):
        """No app exception on the page or in the server log (the app hides error details from players, so a
        script error shows only as Streamlit's "Uncaught app execution" entry in the log). Asyncio connection
        noise from closed browser pages is not an app error and is ignored."""
        assert self.page.locator('[data-testid="stException"]').count() == 0, "exception shown on the page"
        log = self.app.server_log()
        assert "Uncaught app execution" not in log, log[-3000:]

    def button(self, name):
        self.page.get_by_role("button", name=name, exact=True).first.click()      # some screens repeat a button at their foot

    def to_menu(self):
        self.page.get_by_role("button", name="Menu", exact=True).first.click()
        self.page.get_by_role("button", name="Missions", exact=True).first.wait_for(timeout=20000)

    def start_mission(self, title):
        self.button("Missions")
        key = next(k for k, m in missions.MISSIONS.items() if m.title == title)
        self.page.locator(f'div[class*="st-key-play-{key}"] button').click()      # the station's Play pill
        self.wait_scene()

    def wait_scorecard(self):
        self.page.locator(".sc-head").wait_for(timeout=20000)
        self.page.wait_for_timeout(700)

    # ---- the scene
    def dbg(self, expr):
        """Evaluate `expr` with `s` bound to the scene instance (svg.__dbg)."""
        return self.app.eval_scene("svg.world", f"svg => {{ const s = svg.__dbg; return {expr}; }}")

    def wait_scene(self):
        self.app.wait_for_component("svg.world")
        wait_until(lambda: self.dbg("!!s.d"), 20, what="first scene data")

    def phase(self):
        return self.app.eval_scene("#stage", "el => el.dataset.phase")

    def mount_id(self):
        return self.app.eval_scene("svg.world", "svg => svg.dataset.mountId")

    def tank_p(self):
        return float(self.app.text("#tank-p"))

    def scene_click(self, sel):
        self.app.scene(sel).first.click()

    def start_run(self):
        self.scene_click("#btn-main")
        wait_until(lambda: self.phase() == "running", 15, what="running")

    def open_part(self, part):
        if self.dbg("s.open") != part:
            self.scene_click(f"#part-{part}")
        wait_until(lambda: self.dbg("s.open") == part, 10, what=f"{part} pop-out")
        self.page.wait_for_timeout(300)

    def close_bubble(self):
        if self.dbg("s.open"):
            self.scene_click("#bubble .close")
            wait_until(lambda: not self.dbg("s.open"), 10, what="pop-out closed")

    def option(self, slot, key):
        self.scene_click(f'#bubble button[data-slot="{slot}"][data-key="{key}"]')
        wait_until(lambda: self.dbg(f"s.d.v.build.{slot}") == key, 10, what=f"{slot} = {key}")

    def control(self, name, value, check):
        """Click a segmented control in the open pop-out and wait until `check` (a JS expression) holds."""
        self.scene_click(f'#bubble button[data-control="{name}"][data-value="{value}"]')
        wait_until(lambda: self.dbg(check), 10, what=f"{name} = {value}")

    def set_speed(self, value):
        def step():
            if self.dbg("s.d.speed") == value:
                return True
            self.scene_click("#btn-speed")       # clicks add up in the scene: wait for each to be echoed
            wait_until(lambda: self.dbg("s.speedAsked == null"), 10, what="speed echoed")
            return False
        wait_until(step, 30, every=0.2, what=f"speed x{value}")


def tick_rate(g, seconds=4.0):
    """Scene data arrivals per second, measured in the browser."""
    n0 = g.dbg("s.arrivals.length")
    time.sleep(seconds)
    return (g.dbg("s.arrivals.length") - n0) / seconds


def scorecard_overall(page):
    """The overall score shown on the scorecard, or None when there is none (a failed or abandoned run)."""
    if page.locator(".sc-overall").count() == 0:
        return None
    return float(re.search(r"(\d+)", page.locator(".sc-overall").inner_text()).group(1))


# --------------------------------------------------------------------------- sections
def menus(g):
    print("menu, mission select and the secondary screens")
    page = g.page
    page.get_by_role("button", name="Missions", exact=True).first.wait_for()
    page.wait_for_timeout(800)
    g.shot("01-menu")
    for label, name in (("Compare runs", "01b-compare"), ("Validation", "01c-validation"),
                        ("How it works", "01d-how-it-works")):
        g.button(label)
        page.get_by_role("button", name="Menu", exact=True).first.wait_for(timeout=20000)
        page.wait_for_timeout(800)
        g.shot(name)
        g.to_menu()
    g.button("Missions")
    page.locator('div[class*="st-key-play-shop_ready"] button').wait_for()
    page.wait_for_timeout(600)
    g.shot("02-missions")
    page.get_by_role("button", name="Menu", exact=True).first.click()
    page.get_by_role("button", name="Missions", exact=True).first.wait_for()


def shop_ready(g, app):
    print("Shop Ready: build")
    page = g.page
    g.start_mission("Shop Ready")
    assert g.phase() == "build"
    g.shot("03-build")
    mount = g.mount_id()

    g.open_part("compressor")
    g.option("size", "s6")
    g.option("grade", "g88")
    g.shot("04-compressor-popout")
    g.close_bubble()
    g.open_part("tank")
    g.option("tank", "t500")
    assert g.dbg("s.d.v.money.over_budget") is True
    g.close_bubble()
    g.scene_click("#btn-main")                     # Start while over budget: refused, with the reason
    wait_until(lambda: "budget" in (app.text("#toast") or ""), 10, what="over-budget message")
    page.wait_for_timeout(400)
    assert g.phase() == "build", "the run must not start over budget"
    assert "Over budget by" in app.text("#money-of")
    g.shot("05-over-budget")

    g.open_part("compressor")                      # the reference Shop Ready plant
    g.option("size", "s45")
    g.option("grade", "g80")
    g.close_bubble()
    g.open_part("tank")
    g.option("tank", "t200")
    g.option("wall", "finned")
    g.close_bubble()
    assert g.dbg("s.d.v.money.over_budget") is False
    assert app.text("#money") == "$2,050", app.text("#money")
    g.shot("06-valid-build")

    print("Shop Ready: run")
    g.start_run()
    p0 = g.tank_p()
    time.sleep(2.0)
    p1 = g.tank_p()
    assert p1 > p0, f"tank pressure should rise ({p0} -> {p1})"
    rate = tick_rate(g)
    print(f"  scene updates {rate:.1f} per s")
    assert rate >= 1.0, rate          # liveness only: about 4.5-5 per s measured alone on an idle machine
    assert g.dbg("s.anims.air[1].playbackRate") > 0 and g.dbg("s.anims.fly.playbackRate") > 0
    assert g.dbg("s.anims.air[1].currentTime") > 0
    g.shot("07-running")

    other = app.browser.new_page(viewport={"width": 1440, "height": 900})   # a second player, playing too
    other.goto(app.url)
    other.get_by_role("button", name="Free play", exact=True).click()
    o_scene = other.locator(COMPONENT).locator("svg.world")
    wait_until(lambda: o_scene.evaluate("svg => !!(svg.__dbg && svg.__dbg.d)"), 30, what="second scene")
    assert o_scene.evaluate("svg => svg.__dbg.d.v.mission.key") == "free_play"
    assert o_scene.evaluate("svg => svg.__dbg.d.v.phase") == "build", "sessions must not share a game"
    assert g.dbg("s.d.v.mission.key") == "shop_ready" and g.phase() == "running"
    other.locator(COMPONENT).locator("#btn-main").click()
    wait_until(lambda: o_scene.evaluate("svg => svg.__dbg.d.v.clock.t") > 0, 20, what="second session runs")
    other.close()

    g.scene_click("#btn-main")                     # pause
    wait_until(lambda: g.dbg("s.d.paused") is True, 10, what="paused")
    page.wait_for_timeout(800)
    a = g.dbg("s.d.v.clock.t")
    time.sleep(1.5)
    assert g.dbg("s.d.v.clock.t") == a, "the clock must stop while paused"
    assert g.dbg("s.anims.air[1].playbackRate") == 0
    g.shot("08-paused")
    g.scene_click("#btn-main")                     # resume
    wait_until(lambda: g.dbg("s.d.v.clock.t") > a, 10, what="resumed")

    g.open_part("tank")                            # change the switch band from the pop-out
    app.scene('#bubble input[data-control="P_high"]').fill("950")
    wait_until(lambda: g.dbg("s.d.v.switch.P_high") == 950, 10, what="cut-out 950")
    assert "cut-out 950" in app.eval_scene("#gauge-labels", "el => el.textContent")
    g.shot("09-tank-popout-band")
    g.close_bubble()

    g.set_speed(60)
    wait_until(lambda: g.phase() == "finished", 60, what="Shop Ready to finish")
    app.scene("#banner-go").wait_for(timeout=10000)
    assert g.mount_id() == mount, "the scene remounted during the run"
    g.shot("10-mission-complete")

    print("Shop Ready: scorecard")
    app.scene("#banner-go").click()
    g.wait_scorecard()
    g.shot_scrolled("11-scorecard")
    ref = game.simulate(Build(size="s45", grade="g80", cooler="std", tank="t200", wall="finned"), "shop_ready",
                        operator_script=dict(P_low=700.0, P_high=950.0))
    shown = scorecard_overall(page)
    print(f"  overall on screen {shown}, headless simulate {ref.scorecard.overall}")
    if ref.scorecard.overall is None:            # a failed run: no overall score on either side
        assert shown is None
    else:
        assert abs(shown - ref.scorecard.overall) <= 1.0
    headline = ["Objectives missed", "One star", "Two stars", "Three stars"][ref.scorecard.stars]
    assert page.get_by_text(headline, exact=True).count() > 0
    g.button("Save for comparison")
    page.get_by_role("button", name="Saved for comparison", exact=True).wait_for(timeout=10000)
    g.button("Retry")
    g.wait_scene()
    wait_until(lambda: g.phase() == "running", 15, what="retry runs again")
    g.scene_click("#btn-reset")
    wait_until(lambda: g.phase() == "build", 15, what="reset to the build")
    assert g.dbg("s.d.v.build.wall") == "finned", "reset keeps the equipment"
    g.to_menu()
    g.button("Compare runs")                       # the saved run reaches the Compare screen's list
    page.get_by_text(re.compile(r"\b1 runs? saved|Run 1: Shop Ready")).first.wait_for(timeout=20000)
    g.to_menu()


def free_play(g, app):
    print("free play")
    page = g.page
    g.button("Free play")
    g.wait_scene()
    g.start_run()
    g.open_part("tool")
    g.control("tool_open", "true", "s.d.v.tool.open === true")
    app.scene('#bubble input[data-control="tool_demand"]').fill("0.004")
    wait_until(lambda: abs(g.dbg("s.d.v.operator.tool_demand") - 0.004) < 1e-9, 10, what="demand 4 g/s")
    wait_until(lambda: "g/s used" in app.text("#tool-flow"), 10, what="tool flow shown")
    g.shot("12-free-play-tool")
    g.close_bubble()

    g.open_part("compressor")                      # run mode Off, then back to Auto
    g.control("mode", "off", "s.d.v.compressor.on === false")
    page.wait_for_timeout(500)
    assert g.dbg("s.anims.fly.playbackRate") == 0, "the flywheel stops with the compressor"
    g.control("mode", "auto", "s.d.v.compressor.on === true")
    g.close_bubble()
    g.open_part("aftercooler")                     # bypass, then back on
    g.control("aftercooler", "bypass", "s.d.v.aftercooler.on === false")
    wait_until(lambda: "bypassed" in app.text("#ac-heat"), 10, what="bypass shown")
    g.shot("12b-aftercooler-bypass")
    g.control("aftercooler", "on", "s.d.v.aftercooler.on === true")
    g.close_bubble()

    low0 = g.dbg("s.d.v.switch.P_low")             # drag the cut-in mark on the tank gauge upwards
    x, y = g.dbg("[+s.root.getElementById('h-low').getAttribute('cx'), +s.root.getElementById('h-low').getAttribute('cy')]")
    px, py = app.svg_point_to_page("svg.world", x, y)
    page.mouse.move(px, py)
    page.mouse.down()
    page.mouse.move(px, py - 30, steps=8)
    page.mouse.up()
    wait_until(lambda: g.dbg("s.d.v.switch.P_low") > low0, 10, what="cut-in raised by dragging")
    print(f"  dragged the cut-in from {low0:.0f} to {g.dbg('s.d.v.switch.P_low'):.0f} kPa")

    page.mouse.move(700, 500)                      # the instruments area under the scene
    page.mouse.wheel(0, 700)
    page.wait_for_timeout(1500)
    g.shot("12c-below-the-scene")
    page.mouse.wheel(0, -2000)
    page.wait_for_timeout(500)
    g.scene_click("#btn-end")
    g.wait_scorecard()
    g.shot("13-free-play-result")
    g.to_menu()


def keep_running(g, app):
    print("alarms on their parts: Keep the Tool Running with the default plant")
    page = g.page
    g.start_mission("Keep the Tool Running")
    g.start_run()
    g.set_speed(20)
    wait_until(lambda: app.scene('.badge[data-alarm="cannot_keep_up"]').count(), 30, what="cannot_keep_up badge")
    badge = '.badge[data-alarm="cannot_keep_up"]'
    assert "forecast" in app.eval_scene(badge, "el => el.className")
    assert app.eval_scene(badge, "el => el.dataset.part") == "compressor"
    wait_until(lambda: app.scene('.badge[data-alarm="tool_starved"]').count(), 90, what="tool_starved badge")
    assert "limit" in app.eval_scene('.badge[data-alarm="tool_starved"]', "el => el.className")
    g.scene_click("#btn-main")                     # pause to photograph it
    page.wait_for_timeout(600)
    g.shot("14-alarms")
    page.set_viewport_size({"width": 1280, "height": 720})
    page.wait_for_timeout(800)
    g.shot("14b-alarms-1280")
    page.set_viewport_size({"width": VIEWPORT[0], "height": VIEWPORT[1]})
    g.scene_click("#btn-main")                     # resume, then give up
    wait_until(lambda: g.dbg("s.d.paused") is False, 10, what="resumed")
    app.scene("#btn-end").wait_for(timeout=10000)
    assert app.text("#btn-end") == "Give up"
    g.scene_click("#btn-end")
    g.wait_scorecard()
    assert page.get_by_text("Run abandoned", exact=True).count() == 1
    assert page.locator(".sc-obj li.failed").count() >= 1
    assert page.locator(".sc-alarm.limit").count() >= 1
    g.shot_scrolled("15-abandoned-scorecard")
    g.button("Next: Fix the Plant")
    g.wait_scene()
    assert g.dbg("s.d.v.mission.key") == "fix_the_plant" and g.phase() == "build"
    g.to_menu()


def predict_the_sag(g, app):
    print("Predict the Sag")
    page = g.page
    g.start_mission("Predict the Sag")
    g.open_part("compressor")
    assert app.scene('#bubble button[data-slot="size"]:not([disabled])').count() == 0, "equipment is fixed"
    g.close_bubble()
    g.open_part("tank")
    g.shot("16-sag-build")
    g.close_bubble()
    g.start_run()
    g.set_speed(60)
    wait_until(lambda: g.phase() == "awaiting_prediction", 120, what="cut-out")
    app.scene("#predict-input").wait_for(timeout=10000)
    page.wait_for_timeout(500)
    g.shot("17-sag-predict")
    text = app.scene("#bubble p").first.inner_text()
    P_cut = float(re.search(r"cut out at ([\d,]+) kPa", text).group(1).replace(",", ""))
    T_cut = float(re.search(r"air at (-?\d+)°C", text).group(1)) + 273.15
    T_room = float(re.search(r"cooled to the (-?\d+)°C room", text).group(1)) + 273.15
    guess = round(P_cut * T_room / T_cut)          # isochoric: m and V fixed, so P/T stays constant
    print(f"  screen says cut-out {P_cut} kPa at {T_cut:.2f} K; predicting {guess} kPa")
    app.scene("#predict-input").fill(str(guess))
    app.scene("#predict-go").click()
    wait_until(lambda: g.phase() == "finished", 20, what="prediction accepted")
    page.wait_for_timeout(1500)
    g.shot("18-sag-cooling")
    app.scene("#banner-go").wait_for(timeout=15000)
    g.shot("19-sag-settled")
    app.scene("#banner-go").click()
    g.wait_scorecard()
    g.shot("20-sag-scorecard")
    assert page.locator(".sc-obj li.passed").count() == page.locator(".sc-obj li").count(), "all objectives pass"
    page.set_viewport_size({"width": 1280, "height": 720})
    page.wait_for_timeout(600)
    g.shot("20b-sag-scorecard-1280")
    g.button("Change settings")
    g.wait_scene()
    assert g.phase() == "build" and g.dbg("s.d.v.mission.key") == "predict_sag"
    g.to_menu()


def small_screens(g):
    print("1280 x 720")
    page = g.page
    page.set_viewport_size({"width": 1280, "height": 720})
    page.wait_for_timeout(600)
    g.shot("21-menu-1280")
    g.button("Missions")
    page.wait_for_timeout(800)
    g.shot("22-missions-1280")
    page.locator('div[class*="st-key-play-fix_the_plant"] button').click()
    g.wait_scene()
    page.wait_for_timeout(800)
    g.shot("23-fix-the-plant-build-1280")
    g.open_part("compressor")
    g.shot("24-fix-the-plant-popout-1280")


def run():
    SHOTS.mkdir(parents=True, exist_ok=True)
    with StreamlitApp("app.py", viewport=VIEWPORT, timeout=90) as app:
        g = Game(app)
        menus(g)
        shop_ready(g, app)
        free_play(g, app)
        keep_running(g, app)
        predict_the_sag(g, app)
        small_screens(g)

        g.page.reload()                            # a refresh starts a fresh session at the title screen
        g.page.get_by_role("button", name="Missions", exact=True).first.wait_for(timeout=30000)
        assert app.component().count() == 0
        g.no_exception()
        assert not app.errors, app.errors
        print("all checks passed; no browser errors, no server exceptions")


if __name__ == "__main__":
    run()
