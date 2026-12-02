"""End-to-end regression suite for Shop Air: the real app in a real headless Chrome.

Run from the app folder with the project venv (a plain `pytest -q` skips these; see conftest.py):
    .venv/Scripts/python.exe -m pytest tests/e2e -m e2e -q
Optional: SHOP_AIR_E2E_SHOTS=<folder> saves a screenshot at the end of every test.

One Streamlit server serves the whole module (started through tests/e2e/harness.py with file watching off,
so edits to the source during a run cannot reload it). Every test opens the app afresh, which gives it a new
Streamlit session at the title screen. After every test the autouse fixture `clean` fails it if the browser
logged a console or page error, if Streamlit drew an exception or error box, or if the server log gained a
Python traceback.

Expected numbers are never typed in here: missions, reference solutions, prices and validation checks come
from airlab at test time, and every score the app shows is checked against a headless airlab.game.simulate
of the same build and settings. The live screen is driven at the clock the player sees (wall time x speed),
so its step sizes differ from simulate's; overall scores are compared within SCORE_TOL points.

What is covered: title menu; each mission opens on its build; option changes update the price; an
over-budget start is refused; a run moves; pause freezes the clock and resume continues from the paused
time; the speed button; an operator setting reaches the session; an alarm badge appears and clears; every
equipment mission won with its reference solution and lost with the cheapest build, as the scorecard shows;
Predict the Sag won and lost; the free-play tool valve; the instruments panel under the scene (updating,
with closed mass and energy balances) and under the scorecard; two runs saved and compared; a quick-compare
preset; the live screen inside a 1280 x 720 window; opened warnings legible and clear of the live readings;
the Validation screen; How it works; the scene not remounting while it is played. Polish round: a visible Play
button on every mission station (by mouse and by keyboard), the build tip, the state-2 labels clear of every
compressor size, the gauge labels clear of the money for every tank size, compressor warnings pinned at
state 2 and clear of everything with three at once and on the 500 L tank, pop-outs hiding caption groups
whole, every How it works equation inside its column, Predict the Sag's plant price and discharge plot.
"""
import os
import re
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")          # browser tests: skipped where Playwright is not installed

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from airlab import catalog, game, missions, validation  # noqa: E402
from tests.e2e.harness import StreamlitApp  # noqa: E402

pytestmark = pytest.mark.e2e

SCORE_TOL = 1.5          # points: live play versus game.simulate (different step sizes, same physics)
SHOTS = os.environ.get("SHOP_AIR_E2E_SHOTS")
SLOT_PART = dict(size="compressor", grade="compressor", cooler="aftercooler", tank="tank", wall="tank")
STAR_WORDS = ["Objectives missed", "One star", "Two stars", "Three stars"]
EQUIPMENT_MISSIONS = [k for k, m in missions.MISSIONS.items() if set(m.locked_slots) != set(catalog.SLOTS)]
# Windows asyncio logs a traceback when the browser drops a websocket (every page.goto does). That is the
# server's transport, not the app, so these blocks are removed before the log is searched for tracebacks.
CONNECTION_NOISE = re.compile(r"Exception in callback _ProactorBasePipeTransport\._call_connection_lost\(\)"
                              r".*?ConnectionResetError[^\n]*\n", re.S)
CHEAPEST = catalog.Build(**{s: min(catalog.CATALOG[s], key=lambda o: o.price).key for s in catalog.SLOTS})


def wait_until(fn, timeout=30.0, every=0.25, what="condition"):
    """Poll fn() until it returns something truthy; fail naming `what` after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = fn()
        except Exception as e:           # the page can be between renders; try again
            last = e
        if last and not isinstance(last, Exception):
            return last
        time.sleep(every)
    raise AssertionError(f"timed out after {timeout:.0f} s waiting for {what} (last: {last!r})")


def money(x) -> str:
    return f"${x:,.0f}"


# --------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def app():
    with StreamlitApp("app.py", viewport=(1440, 900), timeout=90,
                      args=["--server.fileWatcherType", "none", "--server.runOnSave", "false"]) as a:
        yield a


class Driver:
    """Helpers over the harness for this app. `s` in dbg() expressions is the scene instance (svg.__dbg):
    s.d is the last data Python sent (s.d.v = Session.view()), s.open the open pop-out, s.anims the animations."""

    def __init__(self, app):
        self.app, self.page = app, app.page

    # ---- navigation
    def home(self):
        self.page.goto(self.app.url)
        self.page.get_by_role("button", name="Missions", exact=True).wait_for(timeout=30000)

    def button(self, name):
        self.page.get_by_role("button", name=name, exact=True).first.click()

    def play_button(self, key):
        """The visible Play pill of a mission's station on the mission select."""
        return self.page.locator(f'div[class*="st-key-play-{key}"] button')

    def open_mission(self, key):
        self.button("Missions")
        self.play_button(key).click()
        self.wait_scene()
        wait_until(lambda: self.dbg("s.d.v.mission.key") == key, 20, what=f"mission {key}")

    def free_play(self):
        self.button("Free play")
        self.wait_scene()

    # ---- the scene
    def dbg(self, expr):
        return self.app.eval_scene("svg.world", f"svg => {{ const s = svg.__dbg; return {expr}; }}")

    def wait_scene(self):
        self.app.wait_for_component("svg.world")
        wait_until(lambda: self.dbg("!!(s && s.d)"), 30, what="first scene data")

    def phase(self):
        return self.dbg("s.d.v.phase")

    def click(self, sel):
        self.app.scene(sel).first.click()

    def open_part(self, part):
        if self.dbg("s.open") != part:
            self.close_bubble()             # an open pop-out can cover the next part
            self.click(f"#part-{part}")
        wait_until(lambda: self.dbg("s.open") == part, 10, what=f"{part} pop-out")
        self.app.scene("#bubble").wait_for(state="visible", timeout=10000)

    def open_conditions(self):
        """The Conditions pop-out (free play and Build mode, before the run): room, starting pressure, run length."""
        if self.dbg("s.open") != "conditions":
            self.close_bubble()
            self.click("#btn-cond")
        wait_until(lambda: self.dbg("s.open") == "conditions", 10, what="Conditions pop-out")
        self.app.scene("#bubble").wait_for(state="visible", timeout=10000)

    def close_bubble(self):
        if self.dbg("s.open"):
            self.click("#bubble .close")
            wait_until(lambda: not self.dbg("s.open"), 10, what="pop-out closed")

    def option(self, slot, key):
        self.open_part(SLOT_PART[slot])
        self.click(f'#bubble button[data-slot="{slot}"][data-key="{key}"]')
        wait_until(lambda: self.dbg(f"s.d.v.build.{slot}") == key, 10, what=f"{slot} = {key}")

    def control(self, part, name, value, check):
        """Click a segmented control in a pop-out and wait until the JS expression `check` holds."""
        self.open_part(part)
        self.click(f'#bubble button[data-control="{name}"][data-value="{value}"]')
        wait_until(lambda: self.dbg(check), 10, what=f"{name} = {value}")

    def slider(self, part, name, value, scale=1.0):
        """Set a range input in a pop-out (value in the input's own units) and wait for the session."""
        self.open_part(part)
        self.app.scene(f'#bubble input[data-control="{name}"]').fill(str(value))
        wait_until(lambda: abs(self.dbg(f"s.d.v.operator.{name}") - value / scale) < 1e-9, 10,
                   what=f"{name} = {value}")

    def band(self, P_low, P_high):
        """Set the switch band from the tank pop-out, moving the end first that keeps the band valid."""
        if P_high > self.dbg("s.d.v.operator.P_high"):
            self.slider("tank", "P_high", P_high)
            self.slider("tank", "P_low", P_low)
        else:
            self.slider("tank", "P_low", P_low)
            self.slider("tank", "P_high", P_high)

    def build(self, build):
        """Choose every unlocked slot of `build` in the pop-outs."""
        locked = set(self.dbg("s.d.v.mission.locked_slots"))
        for slot in catalog.SLOTS:
            if slot not in locked and self.dbg(f"s.d.v.build.{slot}") != getattr(build, slot):
                self.option(slot, getattr(build, slot))
        self.close_bubble()

    def start(self):
        self.click("#btn-main")
        wait_until(lambda: self.phase() == "running", 15, what="run started")

    def set_speed(self, value):
        """Click the speed button until the session runs at `value`. Clicks add up in the scene (each steps on
        from the last one asked for), so every click waits for Python to echo it before the next."""
        def step():
            if self.dbg("s.d.speed") == value:
                return True
            self.click("#btn-speed")
            wait_until(lambda: self.dbg("s.speedAsked == null"), 10, what="speed echoed")
            return False
        wait_until(step, 30, every=0.2, what=f"speed x{value}")

    def clock(self):
        return self.dbg("s.d.v.clock.t")

    def mount_id(self):
        return self.app.eval_scene("svg.world", "svg => svg.dataset.mountId")

    # ---- the scorecard
    def to_scorecard(self):
        self.app.scene("#banner-go").wait_for(timeout=20000)
        self.click("#banner-go")
        self.page.locator(".sc-head").wait_for(timeout=30000)

    def overall(self):
        """The overall score on the scorecard, or None when none is shown (a failed or abandoned run)."""
        if self.page.locator(".sc-overall").count() == 0:
            return None
        return float(re.search(r"(\d+)", self.page.locator(".sc-overall").inner_text()).group(1))

    def headline(self):
        return self.page.locator(".sc-head").inner_text().strip()

    def failed_objectives(self):
        return self.page.locator(".sc-obj li.failed").count()

    def shot(self, name):
        if SHOTS:
            self.app.screenshot(Path(SHOTS) / f"{name}.png")


@pytest.fixture
def d(app, request):
    """A fresh session at the title screen; afterwards, no browser error, error box or server traceback."""
    n_err, log0 = len(app.errors), app.server_log()
    drv = Driver(app)
    drv.home()
    yield drv
    drv.shot(request.node.name.replace("[", "-").replace("]", ""))
    page = app.page
    boxes = page.locator('[data-testid="stException"], [data-testid="stAlertContentError"]')
    new_log = CONNECTION_NOISE.sub("", app.server_log()[len(log0):])
    new_errors = app.errors[n_err:]
    assert boxes.count() == 0, "Streamlit drew an error box:\n" + "\n".join(t[:1500] for t in boxes.all_inner_texts())
    assert "Traceback" not in new_log and "Uncaught app execution" not in new_log, new_log[-3000:]
    assert not new_errors, "browser errors:\n" + "\n".join(e[:300] for e in new_errors[:5])


def expected(mission_key, build, operator, prediction=None):
    return game.simulate(build, mission_key, operator, prediction=prediction).as_dict()["scorecard"]


# --------------------------------------------------------------------------- menus and screens
def test_menu_renders(d):
    for label in ("Missions", "Free play", "Compare runs", "Validation", "How it works"):
        assert d.page.get_by_role("button", name=label, exact=True).count() == 1, label
    assert "Shop" in d.page.locator(".sa-hero").inner_text()
    d.button("Missions")
    for m in missions.MISSIONS.values():
        d.play_button(m.key).wait_for(timeout=10000)
        assert d.page.get_by_text(m.title, exact=True).count() >= 1, m.title


@pytest.mark.parametrize("key", list(missions.MISSIONS))
def test_mission_opens_on_its_build(d, key):
    m = missions.MISSIONS[key]
    d.open_mission(key)
    assert d.phase() == "build"
    assert d.dbg("s.d.v.mission.title") == m.title
    start = m.starting_build or catalog.Build()
    assert d.dbg("s.d.v.build.names") is not None
    for slot in catalog.SLOTS:
        assert d.dbg(f"s.d.v.build.{slot}") == getattr(start, slot), slot
    assert d.app.text("#m-title").strip() == m.title
    assert d.app.scene("#m-objectives").count() == 1


def test_option_changes_update_price(d):
    d.open_mission("shop_ready")
    owned = missions.MISSIONS["shop_ready"].starting_build
    build = catalog.Build()
    assert d.app.text("#money") == money(catalog.spend(build, owned))
    for slot, key in (("size", "s6"), ("grade", "g88"), ("tank", "t100"), ("wall", "insulated")):
        d.option(slot, key)
        build = build.with_option(slot, key)
        want = money(catalog.spend(build, owned))
        wait_until(lambda: d.app.text("#money") == want, 10, what=f"price {want} after {slot}={key}")
        price = next(o.price for o in catalog.CATALOG[slot] if o.key == key)
        shown = d.app.scene(f'#bubble button[data-slot="{slot}"][data-key="{key}"] .p').inner_text()
        assert shown == money(price), (slot, key, shown)
    d.close_bubble()


def test_over_budget_start_refused(d):
    d.open_mission("shop_ready")
    budget = missions.MISSIONS["shop_ready"].budget
    pricey = catalog.Build(size="s6", grade="g88", cooler="hp", tank="t500", wall="finned")
    assert catalog.spend(pricey, None) > budget
    d.build(pricey)
    assert d.dbg("s.d.v.money.over_budget") is True
    assert f"Over budget by {money(catalog.spend(pricey, None) - budget)}" in d.app.text("#money-of")
    assert "Over budget" in d.app.text("#hint")
    d.click("#btn-main")
    wait_until(lambda: "budget" in (d.app.text("#toast") or ""), 10, what="over-budget message")
    time.sleep(1.0)
    assert d.phase() == "build", "the run started although the build is over budget"


# --------------------------------------------------------------------------- the live run
def test_run_pause_resume_speed_controls_no_remount(d):
    d.open_mission("shop_ready")
    mount = d.mount_id()
    d.start()
    p0, t0 = float(d.app.text("#tank-p")), d.clock()
    clock0 = d.app.text("#clock")
    time.sleep(2.0)
    assert float(d.app.text("#tank-p")) > p0, "tank pressure did not rise"
    assert d.clock() > t0 and d.app.text("#clock") != clock0, "clock did not move"

    # pause: the session clock stops and the animations freeze
    d.click("#btn-main")
    wait_until(lambda: d.dbg("s.d.paused") is True, 10, what="paused")
    time.sleep(0.8)
    t_paused = d.clock()
    time.sleep(2.0)
    assert d.clock() == t_paused, "clock moved while paused"
    assert d.dbg("s.anims.air[1].playbackRate") == 0, "air dots still moving while paused"

    # resume: record every payload the scene receives. The first unpaused one may already include one tick
    # of play (payloads can be coalesced), but not the paused time: a resume that counted the pause would
    # advance by the full per-tick cap, play.MAX_WALL_STEP (0.5 s) x speed, because the pause lasted longer.
    d.dbg("(s.__rec = [], (function rec() { if (s.d) s.__rec.push([s.d.paused, s.d.v.clock.t]); "
          "if (s.__rec.length < 4000) requestAnimationFrame(rec); })(), true)")
    d.click("#btn-main")
    wait_until(lambda: d.clock() > t_paused, 10, what="clock moving after resume")
    time.sleep(0.6)
    rec = d.dbg("s.__rec")
    unpaused = [t for p, t in rec if p is False]
    assert unpaused, rec[-5:]
    speed = d.dbg("s.d.speed")
    assert 0 <= unpaused[0] - t_paused < 0.45 * speed, f"resume jumped from {t_paused} to {unpaused[0]}"

    # speed: the button cycles the multiplier and the simulated clock follows it
    d.set_speed(20)
    t1, w1 = d.clock(), time.monotonic()
    time.sleep(3.0)
    rate = (d.clock() - t1) / (time.monotonic() - w1)
    assert 0.4 * 20 < rate < 1.25 * 20, f"x20 gave {rate:.1f} simulated s per s"

    # an operator setting reaches the session (view() is read back from Python)
    d.slider("tank", "P_high", 900)
    assert d.dbg("s.d.v.switch.P_high") == 900
    assert "900" in d.app.eval_scene("#gauge-labels", "el => el.textContent")
    d.control("compressor", "mode", "off", "s.d.v.operator.mode === 'off' && s.d.v.compressor.on === false")
    d.control("compressor", "mode", "auto", "s.d.v.operator.mode === 'auto'")
    d.close_bubble()
    assert d.mount_id() == mount, "the scene remounted during play"


def test_alarm_badge_appears_and_clears(d):
    d.free_play()
    d.start()
    d.control("tool", "tool_open", "true", "s.d.v.operator.tool_open === true")
    d.close_bubble()
    badge = '.badge[data-alarm="tool_starved"]'
    wait_until(lambda: d.app.scene(badge).count() == 1, 15, what="tool_starved badge")
    assert d.app.eval_scene(badge, "el => el.dataset.part") == "tool"
    assert "limit" in d.app.eval_scene(badge, "el => el.className")
    assert any(a["id"] == "tool_starved" for a in d.dbg("s.d.v.alarms"))
    d.control("tool", "tool_open", "false", "s.d.v.operator.tool_open === false")
    d.close_bubble()
    wait_until(lambda: d.app.scene(badge).count() == 0, 15, what="tool_starved badge cleared")
    assert not any(a["id"] == "tool_starved" for a in d.dbg("s.d.v.alarms"))


def test_free_play_tool_valve(d):
    d.free_play()
    assert d.dbg("s.d.free") is True and d.dbg("s.d.v.mission.key") == "free_play"
    d.start()
    d.control("tool", "tool_open", "true", "s.d.v.tool.open === true")
    d.slider("tool", "tool_demand", 0.004)
    assert d.dbg("s.d.v.tool.demand") == pytest.approx(0.004)
    wait_until(lambda: d.dbg("s.d.v.flows.to_tool") > 0, 10, what="air flowing to the tool")
    wait_until(lambda: "g/s" in (d.app.text("#tool-flow") or ""), 10, what="tool flow label")
    d.close_bubble()
    d.click("#btn-end")
    d.page.locator(".sc-overall").wait_for(timeout=30000)
    assert d.headline() == "Run finished"


# --------------------------------------------------------------------------- winning and losing
def _play(d, key, build, operator):
    d.open_mission(key)
    mount = d.mount_id()
    d.build(build)
    lo, hi = operator.get("P_low"), operator.get("P_high")
    if lo is not None and (lo, hi) != (d.dbg("s.d.v.operator.P_low"), d.dbg("s.d.v.operator.P_high")):
        d.band(lo, hi)
    if operator.get("aftercooler") and d.dbg("s.d.v.operator.aftercooler") != operator["aftercooler"]:
        d.control("aftercooler", "aftercooler", operator["aftercooler"],
                  f"s.d.v.operator.aftercooler === '{operator['aftercooler']}'")
    d.close_bubble()
    assert d.dbg("s.d.v.money.over_budget") is False
    d.start()
    d.set_speed(60)
    wait_until(lambda: d.phase() == "finished", 120, every=0.5, what="run finished")
    assert d.mount_id() == mount, "the scene remounted while the mission was played"
    d.app.scene("#banner h2").wait_for(timeout=20000)
    d.banner = d.app.scene("#banner h2").inner_text().strip()
    d.to_scorecard()
    return mount


WIN_TITLES = ("Goal reached", "Shift complete")     # end-banner titles that say the job was done


@pytest.mark.parametrize("key", EQUIPMENT_MISSIONS)
def test_mission_won_with_reference(d, key):
    ref = missions.REFERENCE_SOLUTIONS[key]
    want = expected(key, ref["build"], ref["operator"])
    assert want["passed"] and want["stars"] >= 1, "airlab's own reference solution does not win"
    _play(d, key, ref["build"], ref["operator"])
    assert d.headline() == STAR_WORDS[want["stars"]], d.headline()
    assert d.banner in WIN_TITLES, d.banner
    assert d.failed_objectives() == 0
    assert d.overall() == pytest.approx(want["overall"], abs=SCORE_TOL)


@pytest.mark.parametrize("key", EQUIPMENT_MISSIONS)
def test_mission_lost_with_cheapest_build(d, key):
    m = missions.MISSIONS[key]
    want = expected(key, CHEAPEST, dict(m.operator))
    assert not want["passed"] and want["stars"] == 0
    _play(d, key, CHEAPEST, {})
    assert d.headline() == "Objectives missed", d.headline()
    assert d.banner not in WIN_TITLES, f"a failed run's end banner says {d.banner!r}"
    n_failed = sum(o["status"] == "failed" for o in want["objectives"])
    assert d.failed_objectives() == n_failed
    assert want["overall"] is None and d.overall() is None, "a failed run must show no overall score"
    assert d.page.locator(".sc-stars img[alt='0 of 3 stars']").count() == 1


def test_target_reached_with_objectives_failed_is_not_a_win(d):
    """Shop Ready reaches 800 kPa with a standard cooler on a bare tank but its settled pressure is too low:
    the end banner must not call that a win, and the scorecard must show no overall score."""
    alt = missions.ALTERNATIVE_SOLUTIONS["shop_ready"]
    build = alt["build"].with_option("cooler", "std")
    want = expected("shop_ready", build, alt["operator"])
    assert not want["passed"] and want["overall"] is None
    _play(d, "shop_ready", build, alt["operator"])
    assert d.banner == "Objectives missed", d.banner
    assert d.headline() == "Objectives missed" and d.overall() is None


def _sag_to_prediction(d):
    d.open_mission("predict_sag")
    d.open_part("compressor")
    assert d.app.scene('#bubble button[data-slot]:not([disabled])').count() == 0, "equipment must be fixed"
    d.close_bubble()
    d.start()
    d.set_speed(60)
    wait_until(lambda: d.phase() == "awaiting_prediction", 120, every=0.5, what="cut-out")
    assert d.dbg("s.d.v.tank.P_settled") is None, "the settled pressure leaked before the prediction"
    d.app.scene("#predict-input").wait_for(timeout=10000)
    text = d.app.scene("#bubble p").first.inner_text()
    P_cut = float(re.search(r"cut out at ([\d,]+) kPa", text).group(1).replace(",", ""))
    T_cut = float(re.search(r"air at (-?\d+)°C", text).group(1)) + 273.15
    T_room = float(re.search(r"(-?\d+)°C room", text).group(1)) + 273.15
    v = d.dbg("s.d.v")
    assert P_cut == pytest.approx(v["prediction"]["P_cut"], abs=0.5)
    assert T_cut == pytest.approx(v["prediction"]["T_cut"], abs=0.5)
    return P_cut, T_cut, T_room


def _sag_submit(d, value):
    d.app.scene("#predict-input").fill(str(value))
    d.click("#predict-go")
    wait_until(lambda: d.phase() == "finished", 20, what="prediction accepted")
    assert d.dbg("s.d.v.prediction.actual") is not None
    d.to_scorecard()


def test_predict_the_sag_won(d):
    P_cut, T_cut, T_room = _sag_to_prediction(d)
    guess = round(P_cut * T_room / T_cut)   # isochoric: m and V fixed, so P/T is constant (ideal gas)
    _sag_submit(d, guess)
    assert d.failed_objectives() == 0
    assert d.headline() in STAR_WORDS[1:], d.headline()


def test_predict_the_sag_lost(d):
    P_cut, _, _ = _sag_to_prediction(d)
    _sag_submit(d, round(P_cut))           # "no sag": far outside the 10 % tolerance
    assert d.headline() == "Objectives missed", d.headline()
    assert d.page.locator(".sc-obj li.failed").first.inner_text().startswith("Prediction error")


# --------------------------------------------------------------------------- the instruments panel
def _panel_data(d):
    """data-* of the instruments panel (#ins): the panel is the v2 component that contains #ins."""
    root = d.page.locator('[data-testid="stBidiComponentIsolated"]').filter(has=d.page.locator("#ins"))
    return root.locator("#ins").evaluate("el => ({...el.dataset})")


def _panel_when(d, condition, what, timeout=30):
    """The panel's data-* once `condition(data)` holds."""
    def ready():
        data = _panel_data(d)
        return data if condition(data) else None
    return wait_until(ready, timeout, what=what)


def _assert_balances(data, where):
    """The bars of the energy and mass balances are equal and the residuals are round-off."""
    assert abs(float(data["energyLeftPx"]) - float(data["energyRightPx"])) < 0.5, (where, data)
    assert abs(float(data["massLeftPx"]) - float(data["massRightPx"])) < 0.5, (where, data)
    assert float(data["energyRel"]) < 1e-9 and float(data["massRel"]) < 1e-9, (where, data)


def test_instruments_panel_live_and_on_scorecard(d):
    d.open_mission("shop_ready")
    wait_until(lambda: _panel_data(d).get("phase") == "build", 30, what="instruments panel in the build phase")
    d.start()
    d.set_speed(20)
    first = _panel_when(d, lambda x: int(x.get("updates", 0)) >= 2, "panel updates")
    wait_until(lambda: float(_panel_data(d)["t"]) > float(first["t"]), 15, what="panel time advancing")
    data = _panel_data(d)
    assert data["phase"] == "running" and int(data["n"]) > 1
    _assert_balances(data, "during the run")
    d.page.locator('[data-testid="stBidiComponentIsolated"]').filter(has=d.page.locator("#ins")) \
        .locator("#ch-P").scroll_into_view_if_needed()
    d.shot("instruments-during-run")
    d.page.mouse.wheel(0, -3000)
    d.set_speed(60)
    wait_until(lambda: d.phase() == "finished", 120, every=0.5, what="run finished")
    d.to_scorecard()
    data = _panel_when(d, lambda x: x.get("phase") == "finished", "instruments panel under the scorecard")
    _assert_balances(data, "on the scorecard")


# --------------------------------------------------------------------------- comparison
def test_save_two_runs_and_compare(d):
    shown = []
    for i in range(2):
        d.free_play()
        d.start()
        d.set_speed(60)
        time.sleep(2.0 + 2.0 * i)            # two runs of different length
        d.click("#btn-end")
        d.page.locator(".sc-overall").wait_for(timeout=30000)
        shown.append(d.overall())
        d.button("Save for comparison")
        d.page.get_by_role("button", name="Saved for comparison", exact=True).wait_for(timeout=10000)
        d.button("Menu")
        d.page.get_by_role("button", name="Free play", exact=True).wait_for(timeout=20000)
    d.button("Compare runs")
    d.page.locator(".cp-vs").wait_for(timeout=30000)
    who = d.page.locator(".cp-run .who").all_inner_texts()
    assert who[0].startswith("Run 1") and who[1].startswith("Run 2"), who
    wait_until(lambda: d.page.locator('[data-testid="stPlotlyChart"]').count() >= 4, 30, what="compare plots")
    _open_all_numbers(d)
    a = _table_value(d, "Overall score", 1)       # one decimal here, a whole number on the scorecard
    b = _table_value(d, "Overall score", 2)
    assert abs(float(a) - shown[0]) <= 0.55 and abs(float(b) - shown[1]) <= 0.55, (a, b, shown)


def _open_all_numbers(d):
    """Open the full metric list under a comparison (it starts closed)."""
    if d.page.locator(".cp-table").count() == 0:
        d.button("All numbers")
    d.page.locator(".cp-table").wait_for(timeout=20000)


def _table_value(d, label, column):
    return d.page.evaluate("""([label, col]) => {
        const cells = [...document.querySelectorAll('.cp-table > *')];
        const i = cells.findIndex(c => c.classList.contains('lab') && c.textContent.trim() === label);
        return i < 0 ? null : cells[i + col].textContent.trim(); }""", [label, column])


def test_quick_compare_preset(d):
    from ui.pages import compare     # the preset definitions (plain data next to the screen code)
    d.button("Compare runs")
    d.page.locator(".cp-vs").wait_for(timeout=30000)
    _open_all_numbers(d)
    for key in ("grade", "cooler"):
        p = compare.PRESETS[key]
        d.page.locator('[data-testid="stButtonGroup"] button', has_text=p["title"]).first.click()
        runs = {}
        for side in "AB":
            build, (lo, hi) = p[side]
            op = dict(mode="auto", P_low=lo, P_high=hi)
            if build.has_cooler:
                op["aftercooler"] = "on"
            runs[side] = game.simulate(build, p["mission"], op).as_dict()
        rows = {r["key"]: r for r in game.compare(runs["A"], runs["B"])}
        want = compare._num(rows["score"]["b"], "/100")          # "-" for a run with no overall score
        wait_until(lambda: _table_value(d, "Overall score", 2) == want, 30, what=f"{key} preset score {want}")
        assert _table_value(d, "Overall score", 1) == compare._num(rows["score"]["a"], "/100")
        assert _table_value(d, "Compressor work", 1) == f"{runs['A']['stats']['W_c']:,.1f} kJ"
        assert d.page.locator(".cp-lesson").inner_text().strip()


# --------------------------------------------------------------------------- small window
def test_live_screen_fits_1280x720(d):
    """At 1280 x 720 every HUD item and every part of the plant is inside the window, with no sideways scroll."""
    d.page.set_viewport_size({"width": 1280, "height": 720})
    try:
        for name in ("Missions", "Free play", "Build", "Compare runs", "Validation", "How it works"):
            box = d.page.get_by_role("button", name=name, exact=True).bounding_box()
            assert box and box["y"] + box["height"] <= 720, f"menu item {name} below the fold: {box}"
        d.open_mission("fix_the_plant")
        time.sleep(1.0)
        for sel in ("#m-title", "#clock", "#money", "#btn-main", "#btn-speed", "#btn-reset", "#btn-menu",
                    "#part-compressor", "#part-aftercooler", "#part-tank", "#part-tool"):
            box = d.app.scene(sel).first.bounding_box()
            assert box and box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= 1280 \
                and box["y"] + box["height"] <= 720, f"{sel} outside the 1280 x 720 window: {box}"
        assert d.page.evaluate("() => document.documentElement.scrollWidth") <= 1280, "sideways scroll"
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


# --------------------------------------------------------------------------- reference screens
def test_validation_all_checks_pass(d):
    """The Validation screen runs every check, the plant's own and Build mode's (validation.every_check())."""
    n = len(validation.every_check())
    d.button("Validation")
    d.button("Run the checks")
    d.page.locator(".va-head").wait_for(timeout=90000)
    head = " ".join(d.page.locator(".va-head").inner_text().split())
    assert re.search(rf"\b{n} of {n}\b", head), head
    assert d.page.locator(".va-row").count() == n


def test_how_it_works_renders(d):
    d.button("How it works")
    d.page.get_by_role("button", name="Menu", exact=True).first.wait_for(timeout=20000)
    cited = re.compile(r"Eq(\.|uation) ?\d+\.\d+")

    def body_complete():               # the page streams in: wait for its citations and its last section
        text = d.page.locator("body").inner_text()
        return text if cited.search(text) and "What the model leaves out" in text else None

    body = wait_until(body_complete, 30, what="the whole page with its equation numbers")
    assert "Borgnakke" in body
    for term in ("steady", "transient", "isentropic"):
        assert term in body.lower(), term


# --------------------------------------------------------------------------- two players on one server
def test_two_sessions_do_not_stall_each_other(d, app):
    """Two players run free play at x10 on the same server for 30 s. Sampled once a second, neither screen
    may freeze for 2 s or more (a freeze: the plant step counter does not move) and both clocks must keep
    their speed. Regression test: a run_every timer on the scene froze both players for up to 11 s."""
    other_ctx = app.browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page2 = other_ctx.new_page()
        page2.goto(app.url)
        scene2 = page2.locator('[data-testid="stBidiComponentIsolated"]').locator("svg.world")
        d.free_play()
        d.start()
        page2.get_by_role("button", name="Free play", exact=True).click()
        wait_until(lambda: scene2.evaluate("svg => !!(svg.__dbg && svg.__dbg.d)"), 30, what="second scene")
        page2.locator('[data-testid="stBidiComponentIsolated"]').locator("#btn-main").click()
        wait_until(lambda: scene2.evaluate("svg => svg.__dbg.d.v.phase") == "running", 15, what="second run")
        scenes = [d.page.locator('[data-testid="stBidiComponentIsolated"]').locator("svg.world"), scene2]

        def sample(scene):
            return scene.evaluate("svg => [svg.__dbg.d.seq, svg.__dbg.d.v.clock.t]")

        rows = [[] for _ in scenes]
        for _ in range(30):
            t0 = time.monotonic()
            for i, scene in enumerate(scenes):
                rows[i].append((time.monotonic(), *sample(scene)))
            time.sleep(max(0.0, 1.0 - (time.monotonic() - t0)))
        for i, r in enumerate(rows):
            run, longest = 0, 0
            for a, b in zip(r, r[1:]):
                run = run + 1 if b[1] == a[1] else 0
                longest = max(longest, run)
            speed = (r[-1][2] - r[0][2]) / (r[-1][0] - r[0][0])
            assert longest < 2, f"player {i + 1} froze for {longest} s"
            assert speed >= 9.0, f"player {i + 1} ran at x{speed:.1f} instead of x10"
    finally:
        other_ctx.close()


# --------------------------------------------------------------------------- free-play starting conditions
def test_free_play_starting_conditions(d):
    """Part F: in free play the Conditions pop-out sets the starting tank pressure and the run length before
    the run; the equipment and operator settings chosen so far are kept."""
    d.free_play()
    d.option("cooler", "none")
    d.open_conditions()
    d.click('#bubble button[data-start="initial_P"][data-value="500"]')
    wait_until(lambda: abs(d.dbg("s.d.v.tank.P") - 500.0) < 1e-6, 15, what="tank starts at 500 kPa")
    d.open_conditions()
    d.click('#bubble button[data-start="time_limit"][data-value="600"]')
    wait_until(lambda: d.dbg("s.d.v.clock.time_limit") == 600.0, 15, what="run length 10 min")
    assert d.dbg("s.d.v.build.cooler") == "none" and abs(d.dbg("s.d.v.tank.P") - 500.0) < 1e-6
    assert d.dbg("s.d.start.initial_P") == 500.0
    d.close_bubble()
    d.start()
    wait_until(lambda: d.clock() > 0, 15, what="run moving")


# --------------------------------------------------------------------------- layout at 1280 x 720
_RECTS = """svg => { const root = svg.getRootNode(); const box = (e) => { const b = e.getBoundingClientRect();
  return [b.left, b.top, b.right, b.bottom]; };
  const one = (sel) => { const e = root.querySelector(sel); return e && !e.hidden ? box(e) : null; };
  let small = 99;
  for (const e of root.querySelectorAll('text, p, span, b, h2, h3, li, button, em')) {
    if (![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const b = e.getBoundingClientRect(); if (!b.width) continue;
    let px = parseFloat(getComputedStyle(e).fontSize);
    if (e instanceof SVGElement) px = parseFloat(e.getAttribute('font-size') || px) * e.getScreenCTM().a;
    else if (root.getElementById('layer').contains(e)) px *= new DOMMatrix(getComputedStyle(root.getElementById('layer')).transform).a;
    small = Math.min(small, px); }
  return { badges: [...root.querySelectorAll('.badge')].map(box), bubble: one('#bubble'),
    transport: one('.transport'), digits: one('.tank-p'), small }; }"""


def _overlap(a, b):
    if not a or not b:
        return 0.0
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _stacked_compressor_warnings(d):
    """Free play with economy grade on a 100 L tank that starts near full and a tool drawing 4 g/s: the
    discharge gets too hot and the compressor cannot keep up. Returns paused, with two or more compressor
    warnings shown."""
    d.free_play()
    d.option("tank", "t100")
    d.option("grade", "g60")
    d.open_conditions()                                        # start near full, so the warnings come fast
    d.click('#bubble button[data-start="initial_P"][data-value="900"]')
    wait_until(lambda: abs(d.dbg("s.d.v.tank.P") - 900.0) < 1e-6, 15, what="tank starts at 900 kPa")
    d.close_bubble()
    d.start()
    d.control("tool", "tool_open", "true", "s.d.v.operator.tool_open === true")
    d.slider("tool", "tool_demand", 0.004)
    d.close_bubble()
    d.set_speed(20)
    comp = ("short_cycle", "hot_discharge", "cannot_keep_up")
    wait_until(lambda: sum(a["id"] in comp for a in d.dbg("s.d.v.alarms")) >= 2, 90, every=0.5,
               what="stacked compressor warnings")
    d.click("#btn-main")                                       # pause, so the warnings stay put
    wait_until(lambda: d.dbg("s.d.paused") is True, 10, what="paused")


# Live readings a warning must never hide: the state numbers on the pipes and the tank's labels and digits.
READINGS = ("s1-T", "s1-P", "s2-T", "s2-P", "s3-T", "s3-P", "tank-p", "tank-t", "tank-name", "tank-settled",
            "tank-store", "tank-loss")
_BADGE_CHECK = """(svg, ids) => { const root = svg.getRootNode(); const box = (e) => { const b = e.getBoundingClientRect();
  return [b.left, b.top, b.right, b.bottom]; };
  const read = {}; for (const id of ids) { const e = root.getElementById(id);
    if (!e || !e.textContent.trim()) continue;
    // a text's box is its em box; trim 15 % top and bottom so it holds the glyphs, not the empty leading
    const [l, t, r, b] = box(e), pad = 0.15 * (b - t); read[id] = [[l, t + pad, r, b - pad], e.textContent.trim()]; }
  const badges = [...root.querySelectorAll('.badge')].map(e => ({ id: e.dataset.alarm, box: box(e),
    bg: getComputedStyle(e).backgroundColor, open: e.classList.contains('open') }));
  // an opened warning shows its full sentence in a pop-out (#badge-more): it counts as part of that warning
  const more = root.getElementById('badge-more'), open = badges.find(b => b.open);
  if (more && !more.hidden && open) badges.push({ id: open.id + ' (sentence)', box: box(more),
    bg: getComputedStyle(more).backgroundColor, open: true });
  return { read, badges }; }"""


def _see_through(css_color):
    """True when a computed CSS colour has an alpha below 1."""
    parts = re.match(r"rgba?\(([^)]*)\)", css_color).group(1).split(",")
    return len(parts) == 4 and float(parts[3]) < 1.0


def _covered(r, only_open=False):
    """'<alarm> covers <reading> <text>' for every warning box that overlaps a live reading's glyphs."""
    return [f"{b['id']} covers {key} {text!r}" for b in r["badges"] if b["open"] or not only_open
            for key, (box, text) in r["read"].items() if _overlap(b["box"], box) > 0]


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_warnings_legible_and_clear_of_readings(d, size):
    """Three separate checks on the stacked compressor warnings, reported together:
    (a) every warning is drawn on an opaque bubble, so no scene text shows through its words;
    (b) collapsed, the warnings cover none of the live readings in READINGS;
    (c) each warning, opened to its full sentence in turn (the sentence pops out beside it), covers none of
        them either."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        _stacked_compressor_warnings(d)
        r = d.app.eval_scene("svg.world", _BADGE_CHECK, list(READINGS))
        problems = {
            "(a) see-through": [f"{b['id']}: background {b['bg']}" for b in r["badges"] if _see_through(b["bg"])],
            "(b) collapsed": _covered(r),
            "(c) opened": [],
        }
        badges = d.app.scene(".badge-col.comp .badge")
        for i in range(badges.count()):
            badges.nth(i).click()
            wait_until(lambda: d.app.scene(".badge.open").count() == 1, 10, what="warning opened")
            problems["(c) opened"] += _covered(d.app.eval_scene("svg.world", _BADGE_CHECK, list(READINGS)), True)
            badges.nth(i).click()
            wait_until(lambda: d.app.scene(".badge.open").count() == 0, 10, what="warning closed")
        report = [f"{k}: {p}" for k, v in problems.items() for p in sorted(set(v))]
        assert not report, "\n".join(report)
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


def test_warnings_and_popouts_stay_clear_at_1280x720(d):
    """With two compressor warnings stacked (economy grade, so the discharge is too hot, and a tool that
    needs more air than the compressor gives), one opened to its full sentence, none slides under the transport
    buttons; the tool pop-out covers neither the tank's digits nor the buttons; no scene text is smaller
    than 14 px."""
    d.page.set_viewport_size({"width": 1280, "height": 720})
    try:
        _stacked_compressor_warnings(d)
        d.click(".badge-col.comp .badge")                      # open one to its full sentence
        r = d.app.eval_scene("svg.world", _RECTS)
        assert r["small"] >= 14.0, f"scene text {r['small']:.1f} px at 1280 x 720"
        assert len(r["badges"]) >= 2
        assert all(_overlap(b, r["transport"]) == 0 for b in r["badges"]), "a warning is under the buttons"
        d.open_part("tool")
        r = d.app.eval_scene("svg.world", _RECTS)
        assert _overlap(r["bubble"], r["digits"]) == 0, "the tool pop-out hides the tank's digits"
        assert _overlap(r["bubble"], r["transport"]) == 0, "the tool pop-out covers the buttons"
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


# --------------------------------------------------------------------------- regression checks, fix round 2
_POPOUT_CHECK = r"""svg => { const root = svg.getRootNode(), el = root.getElementById('bubble');
  const box = (e) => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
  const tail = getComputedStyle(el, '::after'), side = (el.className.match(/tail-(\w+)/) || [])[1] || null;
  const [l, t, r, b] = box(el), k = new DOMMatrix(getComputedStyle(root.getElementById('layer')).transform).a;
  const T = 34 * k, grown = side === 'left' ? [l - T, t, r, b] : side === 'right' ? [l, t, r + T, b]
    : side === 'up' ? [l, t - T, r, b] : side === 'down' ? [l, t, r, b + T] : [l, t, r, b];
  const half = [];
  for (const e of root.querySelectorAll('#states text, #labels text, .tank-read text, #gauge-labels text')) {
    if (!e.textContent.trim()) continue;
    const [a, c, d, f] = box(e), pad = 0.15 * (f - c);
    const over = Math.min(d, grown[2]) > Math.max(a, grown[0]) && Math.min(f - pad, grown[3]) > Math.max(c + pad, grown[1]);
    let shown = true;                 // hidden by itself or by a group it belongs to (see cover in scene.js)
    for (let a = e; a && a.nodeType === 1; a = a.parentNode) if (getComputedStyle(a).opacity === '0') shown = false;
    if (over && shown) half.push(e.id || e.textContent.trim());
  }
  return { side, overflow: getComputedStyle(el).overflow, tailBorder: tail.borderTopWidth + ' ' + tail.borderBottomWidth
    + ' ' + tail.borderLeftWidth + ' ' + tail.borderRightWidth, half }; }"""


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_popouts_have_tails_and_leave_no_reading_half_covered(d, size):
    """Every pop-out comes out of its part with a visible tail (the bubble's own box must not clip it), and no
    live reading is left half-covered: a reading under a pop-out or its tail is hidden whole."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        d.open_mission("shop_ready")
        problems = []
        for part in ("compressor", "aftercooler", "tank", "tool"):
            d.open_part(part)
            r = d.app.eval_scene("svg.world", _POPOUT_CHECK)
            if not r["side"]:
                problems.append(f"{part}: no tail side")
            if r["overflow"] != "visible":
                problems.append(f"{part}: bubble overflow {r['overflow']} clips its tail")
            problems += [f"{part}: {x} half-covered" for x in r["half"]]
        d.close_bubble()
        assert not problems, "\n".join(problems)
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


def test_sag_playback_shows_its_heat_loss_and_verdict(d):
    """During the Predict the Sag playback the tank's heat loss follows the cooling (it was stuck at the
    end-of-cooling 0.00 kW), the hot tank's settled pressure is reached 'once it cools', and the banner says
    whether the prediction was within the mission's tolerance."""
    P_cut, T_cut, T_room = _sag_to_prediction(d)
    d.app.scene("#predict-input").fill(str(round(P_cut * T_room / T_cut)))
    d.click("#predict-go")
    wait_until(lambda: d.phase() == "finished", 20, what="prediction accepted")
    loss = wait_until(lambda: re.match(r"([\d.]+) kW heat lost", d.app.text("#tank-loss")), 5, what="heat loss")
    assert float(loss.group(1)) >= 0.05, d.app.text("#tank-loss")
    assert d.dbg("s.replay[0].Q_loss") > 0.0
    d.app.scene("#banner-go").wait_for(timeout=20000)
    target = round(d.dbg("s.d.v.objectives.find(o => o.metric === 'prediction_error_pct').target"))
    assert d.app.text("#banner h2").startswith(f"Within {target} %"), d.app.text("#banner h2")


def test_menu_during_a_run_asks_before_leaving(d):
    """Menu in the middle of a run asks first ('Leave this run?'); only a second click leaves."""
    d.open_mission("shop_ready")
    d.start()
    d.click("#btn-menu")
    wait_until(lambda: "Leave this run" in d.app.text("#btn-menu"), 5, what="confirmation")
    time.sleep(1.0)
    assert d.phase() == "running", "one click on Menu left the run"
    d.click("#btn-menu")
    d.page.get_by_role("button", name="Missions", exact=True).wait_for(timeout=20000)


def test_escape_closes_a_popout_after_an_option_click(d):
    """Escape closes the pop-out even after an option was clicked (the click rebuilds the pop-out and focus
    falls back to the page body)."""
    d.open_mission("shop_ready")
    d.option("size", "s45")
    d.page.keyboard.press("Escape")
    wait_until(lambda: not d.dbg("s.open"), 5, what="pop-out closed by Escape")


def test_free_play_room_air_and_empty_start(d):
    """Part F's inlet conditions: the compressor pop-out sets the room (intake) temperature and pressure, which
    reach the engine and state 1; 'Empty' after a pressurised start puts the tank back at the room's pressure
    (regression: the Empty button raised a TypeError and only showed 'That value was not understood')."""
    d.free_play()
    d.open_conditions()
    d.click('#bubble button[data-start="T_room"][data-value="303.15"]')
    wait_until(lambda: abs(d.dbg("s.d.v.room.T") - 303.15) < 1e-9, 15, what="room at 30 C")
    d.open_conditions()
    d.click('#bubble button[data-start="P_room"][data-value="85"]')
    wait_until(lambda: abs(d.dbg("s.d.v.room.P") - 85.0) < 1e-9, 15, what="room at 85 kPa")
    assert d.app.text("#s1-T") == "30°C" and d.app.text("#s1-P") == "85 kPa"
    assert abs(d.dbg("s.d.v.tank.T") - 303.15) < 1e-9, "the tank starts at the room's temperature"
    d.open_conditions()
    d.click('#bubble button[data-start="initial_P"][data-value="500"]')
    wait_until(lambda: abs(d.dbg("s.d.v.tank.P") - 500.0) < 1e-6, 15, what="tank starts at 500 kPa")
    d.open_conditions()
    d.click('#bubble button[data-start="initial_P"][data-value="85"]')
    wait_until(lambda: abs(d.dbg("s.d.v.tank.P") - 85.0) < 1e-6, 15, what="tank empty again")
    assert d.dbg("s.d.msg") is None or "not understood" not in d.dbg("s.d.msg.text")
    assert abs(d.dbg("s.d.v.room.T") - 303.15) < 1e-9, "the room is kept when the start changes"
    d.close_bubble()


# --------------------------------------------------------------------------- polish round: the way onward
_PLAY_CHECK = """b => { const r = b.getBoundingClientRect(), cs = getComputedStyle(b);
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return { x: r.left, y: r.top, w: r.width, h: r.height, opacity: parseFloat(cs.opacity), visibility: cs.visibility,
    text: b.innerText, bg: cs.backgroundColor, fg: cs.color, hit: !!hit && (hit === b || b.contains(hit)),
    vw: innerWidth, vh: innerHeight }; }"""


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_mission_select_shows_a_play_button_on_every_station(d, size):
    """The client could not find how to start a mission. Every station shows a solid Play pill, opaque, inside
    the window without scrolling, not covered by anything; a click on its centre starts that mission."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        d.button("Missions")
        for key in missions.MISSIONS:
            d.play_button(key).wait_for(timeout=10000)
        d.page.evaluate("document.fonts.ready.then(() => true)")
        for key in missions.MISSIONS:
            r = d.play_button(key).evaluate(_PLAY_CHECK)
            where = f"{key} at {size}: {r}"
            assert "Play" in r["text"] and r["opacity"] == 1.0 and r["visibility"] == "visible", where
            assert r["w"] >= 80 and r["h"] >= 36, where
            assert r["x"] >= 0 and r["y"] >= 0 and r["x"] + r["w"] <= r["vw"] and r["y"] + r["h"] <= r["vh"], where
            assert r["hit"], f"something covers the Play button: {where}"
            assert r["bg"] != r["fg"], where
        r = d.play_button("cheapest_air").evaluate(_PLAY_CHECK)
        d.page.mouse.click(r["x"] + r["w"] / 2, r["y"] + r["h"] / 2)
        d.wait_scene()
        wait_until(lambda: d.dbg("s.d.v.mission.key") == "cheapest_air", 20, what="Cheapest Air opened")
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


def test_play_button_is_reachable_by_keyboard(d):
    """Tab reaches the first station's Play pill (the focus ring is on the pill itself) and Enter starts it."""
    d.button("Missions")
    first = next(iter(missions.MISSIONS))
    d.play_button(first).wait_for(timeout=10000)
    for _ in range(20):
        d.page.keyboard.press("Tab")
        if d.play_button(first).evaluate("b => document.activeElement === b"):
            break
    else:
        raise AssertionError("Tab never reached the first Play button")
    outline = d.play_button(first).evaluate("b => getComputedStyle(b).outlineStyle")
    assert outline != "none", "no visible focus ring on the Play button"
    d.page.keyboard.press("Enter")
    d.wait_scene()
    wait_until(lambda: d.dbg("s.d.v.mission.key") == first, 20, what=f"{first} opened by keyboard")


def test_build_tip_says_parts_are_clickable_until_the_first_click(d):
    """The first build phase says on screen that the parts are clickable (a tip on the compressor), and the
    tip goes away once a part has been opened; Start pulses while the plant can start."""
    d.open_mission("shop_ready")
    tip = d.app.scene("#tip")
    tip.wait_for(state="visible", timeout=10000)
    assert "Click a part" in tip.inner_text()
    assert d.app.eval_scene(".transport", "el => el.classList.contains('ready')")
    d.open_part("tank")
    wait_until(lambda: not tip.is_visible(), 5, what="tip gone after the first click")
    d.close_bubble()
    assert not tip.is_visible(), "the tip came back after the pop-out closed"


# --------------------------------------------------------------------------- polish round: layout of the scene
_BOX = """(svg, sel) => { const root = svg.getRootNode();
  return [...root.querySelectorAll(sel)].filter(e => e.textContent.trim() || e.tagName === 'rect')
    .map(e => { const b = e.getBoundingClientRect(); const pad = e.tagName === 'text' ? 0.15 * b.height : 0;
      return [b.left, b.top + pad, b.right, b.bottom - pad, e.id || e.textContent.trim()]; }); }"""


def _boxes(d, sel):
    return d.app.eval_scene("svg.world", _BOX, sel)


def _reset_to_build(d):
    d.click("#btn-reset")
    wait_until(lambda: d.phase() == "build", 15, what="back to the build")


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_discharge_labels_clear_of_every_compressor(d, size):
    """For every compressor size the state-2 temperature and pressure are drawn clear of the compressor
    (the 6 g/s block once covered the hundreds digit: '15°C' for 315°C) and of the pipe that rises to the
    aftercooler (its inner edge: the riser's centre line, ui/scene.js compose riseX, less half its width)."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        d.free_play()
        d.open_conditions()                                   # a high tank pressure: a long, hot T2 label
        d.click('#bubble button[data-start="initial_P"][data-value="900"]')
        wait_until(lambda: abs(d.dbg("s.d.v.tank.P") - 900.0) < 1e-6, 15, what="tank starts at 900 kPa")
        d.control("compressor", "mode", "on", "s.d.v.operator.mode === 'on'")   # runs above the cut-out
        d.close_bubble()
        problems = []
        for opt in catalog.CATALOG["size"]:
            d.option("size", opt.key)
            d.close_bubble()
            d.start()
            wait_until(lambda: "°C" in (d.app.text("#s2-T") or ""), 10, what="a discharge temperature")
            d.click("#btn-main")
            wait_until(lambda: d.dbg("s.d.paused") is True, 10, what="paused")
            time.sleep(0.5)
            block = _boxes(d, "#comp-base")[0]
            rise_x = d.dbg("s.g.riseX - 9")                   # the riser is 18 world units wide
            pipe = d.app.svg_point_to_page("svg.world", rise_x, 500)[0]
            for lab in _boxes(d, "#s2-T, #s2-P"):
                if _overlap(block, lab) > 0 or lab[0] < block[2]:
                    problems.append(f"{opt.key}: {lab[4]} at x {lab[0]:.0f}, block ends at {block[2]:.0f}")
                if lab[2] > pipe:
                    problems.append(f"{opt.key}: {lab[4]} ends at x {lab[2]:.0f}, the pipe starts at {pipe:.0f}")
            _reset_to_build(d)
        assert not problems, "\n".join(problems)
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


HUD_RIGHT = "#clock, #clock-of, #money, #money-of, #money-run"
_HUD_BOX = """(svg, sel) => { const root = svg.getRootNode();
  return [...root.querySelectorAll(sel)].filter(e => e.textContent.trim()).map(e => {
    const rg = document.createRange(); rg.selectNodeContents(e); const b = rg.getBoundingClientRect();
    return [b.left, b.top, b.right, b.bottom, e.id]; }); }"""


# Page boxes of the gauge's horizontal ticks: each "M x y h w" move of #gauge-lines, mapped through the
# path's screen matrix (2 px tall, as stroked).
_GAUGE_TICKS = """svg => { const root = svg.getRootNode(); const p = root.getElementById('gauge-lines');
  const m = p.getScreenCTM(); const out = [];
  for (const [, x, y, w] of (p.getAttribute('d') || '').matchAll(/M([\\d.-]+) ([\\d.-]+)h([\\d.-]+)/g)) {
    const a = new DOMPoint(+x, +y).matrixTransform(m), b = new DOMPoint(+x + +w, +y).matrixTransform(m);
    out.push([a.x, a.y - 1, b.x, b.y + 1]); }
  return out; }"""


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720), (2000, 983)], ids=["1440x900", "1280x720", "2000x983"])
def test_gauge_labels_clear_of_the_money_for_every_tank(d, size):
    """For every tank size, while a run shows its electricity line, the gauge labels beside the tank (relief,
    cut-out, cut-in, tool) stay clear of the clock and money in the top-right corner (the 500 L tank once put
    'relief 1100' on top of the electricity line). The gauge's ticks must not sit in any HUD line's row either
    (a relief tick level with the money line read as a bullet on it), and a relief that moves above the tank
    must stay clear of the HUD too."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        d.free_play()
        problems = []
        for opt in catalog.CATALOG["tank"]:
            d.option("tank", opt.key)
            d.close_bubble()
            d.start()
            wait_until(lambda: d.app.text("#money-run").strip(), 10, what="the electricity line")
            d.click("#btn-main")
            wait_until(lambda: d.dbg("s.d.paused") is True, 10, what="paused")
            time.sleep(0.5)
            hud = d.app.eval_scene("svg.world", _HUD_BOX, HUD_RIGHT)
            for lab in _boxes(d, "#gauge-labels text, #tank-relief"):
                problems += [f"{opt.key}: {lab[4]!r} on {h[4]}" for h in hud if _overlap(lab, h) > 0]
            ticks = d.app.eval_scene("svg.world", _GAUGE_TICKS)
            for h in hud:      # the HUD line's row with half a line of margin, stretched left over the gauge
                pad = 0.5 * (h[3] - h[1])
                row = [min([h[0]] + [t[0] for t in ticks]), h[1] - pad, h[2], h[3] + pad]
                problems += [f"{opt.key}: gauge tick at y {t[1]:.0f} in the row of {h[4]}"
                             for t in ticks if _overlap(t, row) > 0]
            _reset_to_build(d)
        assert not problems, "\n".join(problems)
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


# What a compressor warning must never cover: every live reading, the part captions, the gauge labels, the
# HUD, the transport buttons and the trace (a text's box is trimmed to its glyphs, as in _BADGE_CHECK).
CLEAR_OF = ("#states text, #labels text, .tank-read text, #gauge-labels text, #trace text, #comp-base, "
            "#m-title, #m-brief, #m-objectives li, .hud-right > *, #hint, .transport, .below-hint")
_CLEAR_CHECK = """(svg, sel) => { const root = svg.getRootNode();
  const box = (e) => { const b = e.getBoundingClientRect(); const pad = e.tagName === 'text' ? 0.15 * b.height : 0;
    return [b.left, b.top + pad, b.right, b.bottom - pad]; };
  const name = (e) => e.id || (typeof e.className === 'string' ? e.className : e.className.baseVal) || e.tagName;
  const things = [...root.querySelectorAll(sel)].filter(e => (e.textContent.trim() || e.tagName === 'rect'
    || e.classList.contains('transport')) && getComputedStyle(e).opacity !== '0')
    .map(e => [box(e), name(e), e.textContent.trim().slice(0, 30)]);
  const badges = [...root.querySelectorAll('.badge')].map(e => { const f = e.querySelector('.fact');
    return [box(e), e.dataset.alarm, getComputedStyle(f).display === 'none' ? '' : f.textContent]; });
  return { things, badges, s2: (root.getElementById('s2-T').textContent || '').trim() }; }"""


def _warnings_state(d, variant):
    """Free play, paused with compressor warnings showing: "three" (economy grade, a 100 L tank started near
    full, the tool at 4 g/s and the aftercooler bypassed: too hot, cannot keep up and short-cycling) or
    "500 L" (the same on the largest tank with the aftercooler on: too hot and cannot keep up). Returns how
    many compressor warnings were waited for."""
    d.free_play()
    d.option("tank", "t500" if variant == "500 L" else "t100")
    d.option("grade", "g60")
    d.open_conditions()
    d.click('#bubble button[data-start="initial_P"][data-value="900"]')
    wait_until(lambda: abs(d.dbg("s.d.v.tank.P") - 900.0) < 1e-6, 15, what="tank starts at 900 kPa")
    d.close_bubble()
    d.start()
    if variant == "three":
        d.control("aftercooler", "aftercooler", "bypass", "s.d.v.operator.aftercooler === 'bypass'")
    d.control("tool", "tool_open", "true", "s.d.v.operator.tool_open === true")
    d.slider("tool", "tool_demand", 0.004)
    d.close_bubble()
    d.set_speed(60 if variant == "three" else 20)
    comp = ("short_cycle", "hot_discharge", "cannot_keep_up")
    want = 3 if variant == "three" else 2
    wait_until(lambda: sum(a["id"] in comp for a in d.dbg("s.d.v.alarms")) >= want, 240, every=0.1,
               what=f"{want} compressor warnings")
    d.click("#btn-main")
    wait_until(lambda: d.dbg("s.d.paused") is True, 10, what="paused")
    time.sleep(0.6)
    return want


@pytest.mark.parametrize("variant", ["three", "500 L"])
@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_compressor_warnings_pinned_and_clear(d, size, variant):
    """Compressor warnings stand next to the compressor (within 120 px of its block on any side, never on it
    and never on the aftercooler beside it) and cover no reading, caption, gauge label, HUD item, button or
    trace, with three at once and on the 500 L tank. A too-hot badge's number is the state-2 label's number,
    or is marked as the step's peak. (Until 2026-12-01 the column had to stand right of the compressor; there
    it sat on the aftercooler's stand, which the review rejected.)"""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        want = _warnings_state(d, variant)
        r = d.app.eval_scene("svg.world", _CLEAR_CHECK, CLEAR_OF)
        comp = [b for b in r["badges"] if b[1] in ("short_cycle", "hot_discharge", "cannot_keep_up")]
        assert len(comp) >= want, r["badges"]
        block = next(t[0] for t in r["things"] if t[1] == "comp-base")
        problems = [f"{b[1]} covers {t[1]} {t[2]!r}" for b in r["badges"] for t in r["things"] if _overlap(b[0], t[0]) > 0]
        cooler = _boxes(d, "#part-aftercooler .hit")[0]
        for b in comp:          # pinned: close to the compressor block, on neither machine
            gap = max(block[0] - b[0][2], b[0][0] - block[2], block[1] - b[0][3], b[0][1] - block[3])
            if not (0 <= gap <= 120 * size[0] / 1440):
                problems.append(f"{b[1]} is {gap:.0f} px from the compressor")
            if _overlap(b[0], cooler) > 0:
                problems.append(f"{b[1]} stands on the aftercooler")
        hot = next((b for b in comp if b[1] == "hot_discharge" and b[2]), None)
        if hot and not hot[2].startswith("peak"):
            assert hot[2].split(",")[0] == r["s2"], f"badge {hot[2]!r} against label {r['s2']!r}"
        assert not problems, "\n".join(problems)
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


# Whether each text of a group is shown: hidden by itself or by a group it belongs to (see cover in scene.js).
_GROUPS_CHECK = """svg => { const root = svg.getRootNode();
  const shown = (e) => { for (let a = e; a && a.nodeType === 1; a = a.parentNode) if (getComputedStyle(a).opacity === '0') return '0';
    return '1'; };
  const op = (sel) => [...root.querySelectorAll(sel)].filter(e => e.textContent.trim()).map(shown);
  const groups = { compressor: '#comp-name, #comp-flow, #comp-power', aftercooler: '#ac-name, #ac-flow, #ac-heat',
    tank: '.tank-read text, #tank-name, #tank-store, #tank-loss, #tank-settled',
    tool: '#tool-name, #tool-need, #tool-flow', objectives: '#m-objectives li' };
  const out = {}; for (const [k, sel] of Object.entries(groups)) out[k] = [...new Set(op(sel))];
  return out; }"""


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_popouts_hide_caption_groups_whole(d, size):
    """A pop-out hides a part's captions and the objectives list as a whole or not at all: no orphaned caption
    line and no gap in the objectives list (in the build phase and during the run)."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        d.open_mission("shop_ready")
        problems = []
        for phase in ("build", "running"):
            if phase == "running":
                d.close_bubble()
                d.start()
                time.sleep(1.0)
            for part in ("compressor", "aftercooler", "tank", "tool"):
                d.open_part(part)
                time.sleep(0.3)
                for group, ops in d.app.eval_scene("svg.world", _GROUPS_CHECK).items():
                    if len(ops) > 1:
                        problems.append(f"{phase}, {part} pop-out: {group} partly hidden {ops}")
        d.close_bubble()
        assert not problems, "\n".join(problems)
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


# --------------------------------------------------------------------------- polish round: other screens
@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_how_it_works_formulas_fit(d, size):
    """No displayed equation on How it works is wider than its column (the relief-valve rule was cut off), and
    the page has its way back to the menu at the top and at the foot."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        d.button("How it works")
        wait_until(lambda: "What the model leaves out" in d.page.locator("body").inner_text(), 30, what="page")
        d.page.evaluate("document.fonts.ready.then(() => true)")
        time.sleep(1.0)
        wide = d.page.evaluate("""() => [...document.querySelectorAll('.katex-display')]
            .filter(e => e.scrollWidth > e.clientWidth + 1)
            .map(e => [e.scrollWidth, e.clientWidth, e.textContent.slice(0, 60)])""")
        assert not wide, wide
        for key in ("model-back", "model-back-foot"):
            assert d.page.locator(f".st-key-sa-cream-{key} button").count() == 1, key
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


def test_predict_the_sag_scorecard_and_discharge_plot(d):
    """Predict the Sag's scorecard shows the fixed plant's real price (not $0) beside its yearly equipment
    charge, and the instruments' discharge line ends at the cut-out with the objective's peak temperature."""
    P_cut, T_cut, T_room = _sag_to_prediction(d)
    _sag_submit(d, round(P_cut * T_room / T_cut))
    price = missions.MISSIONS["predict_sag"].starting_build.price()
    first = d.page.locator(".sc-money > div").first.inner_text()
    assert money(price) in first and "fixed by the mission" in first, first
    root = d.page.locator('[data-testid="stBidiComponentIsolated"]').filter(has=d.page.locator("#ins"))
    wait_until(lambda: root.locator("#ins").evaluate("el => el.dataset.phase") == "finished", 30, what="panel")
    label = wait_until(lambda: re.search(r"discharge, T2 (\d+)°C", root.locator("#ch-T").text_content()), 15,
                       what="the discharge line's end label")
    peak = d.page.locator(".sc-obj li", has_text="Discharge temperature").inner_text()
    assert f"peak {label.group(1)}°C" in peak, (label.group(0), peak)


_TIP_CHECK = """svg => { const root = svg.getRootNode(); const tip = root.getElementById('tip');
  if (tip.hidden) return null;
  const box = (e) => { const b = e.getBoundingClientRect(); const pad = e.tagName === 'text' ? 0.15 * b.height : 0;
    return [b.left, b.top + pad, b.right, b.bottom - pad]; };
  const t = tip.getBoundingClientRect(), tail = 20 * new DOMMatrix(getComputedStyle(root.getElementById('layer')).transform).a;
  const tipBox = [t.left, t.top, t.right, t.bottom + tail];
  const sel = '#states text, #labels text, .tank-read text, #gauge-labels text, #m-title, #m-brief, #m-objectives li, '
    + '.hud-right > *, #hint, #part-compressor, #part-aftercooler, #part-tank, #part-tool';
  const things = [...root.querySelectorAll(sel)].filter(e => e.textContent.trim() || e.id.startsWith('part-'))
    .map(e => { if (e.tagName === 'P' || e.tagName === 'LI' || e.parentElement.classList.contains('hud-right')) {
        const rg = document.createRange(); rg.selectNodeContents(e); const b = rg.getBoundingClientRect();
        return [[b.left, b.top, b.right, b.bottom], e.id || e.textContent.trim().slice(0, 30)]; }
      return [box(e), e.id || e.textContent.trim().slice(0, 30)]; });
  return { text: tip.textContent, target: tip.dataset.target, tip: tipBox, things }; }"""


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_build_tip_clear_in_every_mission(d, size):
    """In every mission and in free play the build tip (on the compressor, or on another part when the
    compressor has no clear floor above it, or on the tank when only the switch can be set) covers no reading,
    caption, objective, HUD line or part other than the one it points at."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        problems = []
        for key in [*missions.MISSIONS, "free"]:
            d.home()
            d.free_play() if key == "free" else d.open_mission(key)
            r = wait_until(lambda: d.app.eval_scene("svg.world", _TIP_CHECK), 10, what=f"{key}: the tip")
            target = "part-" + r["target"]                     # the part its tail points at
            problems += [f"{key}: the tip covers {name!r}" for b, name in r["things"]
                         if name != target and _overlap(r["tip"], b) > 0]
        assert not problems, "\n".join(problems)
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})


_SHOWN = """(svg, sel) => { const root = svg.getRootNode();
  return [...root.querySelectorAll(sel)].map(e => { let shown = true;
    for (let a = e; a && a.nodeType === 1; a = a.parentNode) if (getComputedStyle(a).opacity === '0') shown = false;
    return [e.id || e.dataset.alarm, shown]; }); }"""


@pytest.mark.parametrize("variant", ["three", "500 L"])
@pytest.mark.parametrize("size", [(1440, 900), (1280, 720)], ids=["1440x900", "1280x720"])
def test_opened_compressor_warnings_stay_legible(d, size, variant):
    """Each compressor warning opened to its full sentence, with three at once and on the 500 L tank: the
    sentence covers no live reading, the other warnings and the compressor stay shown."""
    d.page.set_viewport_size({"width": size[0], "height": size[1]})
    try:
        _warnings_state(d, variant)
        problems = []
        badges = d.app.scene(".badge-col.comp .badge")
        for i in range(badges.count()):
            badges.nth(i).click()
            wait_until(lambda: d.app.scene(".badge.open").count() == 1, 10, what="warning opened")
            problems += _covered(d.app.eval_scene("svg.world", _BADGE_CHECK, list(READINGS)), True)
            problems += [f"{name} hidden while a warning is open" for name, shown in
                         d.app.eval_scene("svg.world", _SHOWN, ".badge, #part-compressor") if not shown]
            badges.nth(i).click()
            wait_until(lambda: d.app.scene(".badge.open").count() == 0, 10, what="warning closed")
        assert not problems, "\n".join(sorted(set(problems)))
    finally:
        d.page.set_viewport_size({"width": 1440, "height": 900})
