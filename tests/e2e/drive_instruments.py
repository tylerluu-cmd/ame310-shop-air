"""Drive the instruments panel and the How it works screen in a real headless Chrome, with screenshots.

Run with the project venv (from any folder):
    .venv/Scripts/python.exe tests/e2e/drive_instruments.py

Checks, each an assert:
    headless   the tank rates the panel shows: dU/dt from airlab.tank equals the sum of the energy terms
               printed beside it (air in, air out, wall), and the panel's payload is JSON-serialisable
    Shop Ready the empty panel in the build phase; during the run the panel updates about once a second,
               its time, sample count and last pressure grow, the energy and mass bars are the same length and
               their residuals are round-off, the steady-flow side shows the compressor power and states 2-3,
               the hover crosshair reads values off every plot; the scene still ticks with the panel on; the
               finished run's panel under the scorecard
    Keep the Tool Running   a run that draws the tank down: both balances still close
    Predict the Sag         the settled pressure stays off the panel until the prediction, then appears
    How it works            the screen renders with its diagram and equations at 1440 x 900 and 1280 x 720
No browser console error and no app exception may occur. Screenshots go to design/app-shots/pages/.
"""
import json
import math
import os
import re
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from airlab import game  # noqa: E402
from drive_game import Game, tick_rate, wait_until  # noqa: E402
from tests.e2e.harness import COMPONENT, StreamlitApp  # noqa: E402

# SHOP_AIR_SHOTS=<folder> and SHOP_AIR_VIEWPORT=<w>x<h> redirect the screenshots and set the window size
SHOTS = Path(os.environ.get("SHOP_AIR_SHOTS") or APP_DIR.parent / "design" / "app-shots" / "pages")
VIEWPORT = tuple(int(x) for x in os.environ.get("SHOP_AIR_VIEWPORT", "1440x900").split("x"))


# --------------------------------------------------------------------------- without a browser
def headless_checks():
    print("headless: the panel's tank rates and payload")
    import streamlit as st          # the payload reads st.session_state; bare mode is enough here
    from ui import instruments, state
    st.session_state[state.PAUSED] = False
    for key in ("shop_ready", "keep_running"):
        session = game.new_mission(key)
        session.start()
        for _ in range(12):
            session.step(10.0)
            r = session.view()["rates"]          # the tank's energy equation, computed by airlab.game
            terms = r["H_in"] - r["H_out"] - r["Q_loss"]
            assert math.isclose(r["dU_dt"], terms, rel_tol=1e-9, abs_tol=1e-12), (key, r)
        data = instruments._payload(session)
        json.dumps(data)
        assert len(data["hist"]["t"]) <= instruments.HISTORY_POINTS + 1
        assert data["hist"]["t"][-1] == session.history["t"][-1]
    print("  dU/dt = air in - air out - wall at every step; payload serialisable")


# --------------------------------------------------------------------------- the browser
class Panel:
    """The instruments component on the current screen (the scene is another component, so find it by
    content rather than by position)."""

    def __init__(self, app):
        self.app, self.page = app, app.page

    def root(self):
        return self.page.locator(COMPONENT).filter(has=self.page.locator("#ins"))

    def data(self):
        return self.root().locator("#ins").evaluate("el => ({...el.dataset})")

    def text(self, sel):
        return self.root().locator(sel).first.text_content()

    def scroll_to(self, sel):
        self.root().locator(sel).first.scroll_into_view_if_needed()
        self.page.wait_for_timeout(500)

    def wait(self):
        self.root().locator("#ins").wait_for(state="attached", timeout=20000)
        wait_until(lambda: int(self.data().get("updates", 0)) >= 1, 20, what="first panel data")


def shot(g, name):
    g.no_exception()
    path = g.app.screenshot(SHOTS / f"{name}.png")
    print("  shot", path.name)


def assert_balances(d, where):
    left, right = float(d["energyLeftPx"]), float(d["energyRightPx"])
    assert abs(left - right) < 0.5, f"{where}: energy bars differ ({left} vs {right} px)"
    assert abs(float(d["massLeftPx"]) - float(d["massRightPx"])) < 0.5, f"{where}: mass bars differ"
    assert float(d["energyRel"]) < 1e-9 and float(d["massRel"]) < 1e-9, f"{where}: residual {d}"
    assert math.isclose(float(d["energyIn"]), float(d["energyOut"]), rel_tol=1e-9), where


def shop_ready(g, app, panel):
    print("Shop Ready: the panel before the run")
    page = g.page
    g.start_mission("Shop Ready")
    panel.wait()
    d = panel.data()
    assert d["phase"] == "build" and d["n"] in ("0", "1"), d
    panel.scroll_to("#ch-P")
    shot(g, "01-instruments-build")
    assert "Start the run" in panel.text("#ch-P")
    page.evaluate("() => document.querySelectorAll('[data-testid=\"stMain\"]').forEach(e => e.scrollTop = 0)")

    g.open_part("compressor")                      # the reference Shop Ready plant
    g.option("size", "s45")
    g.option("grade", "g80")
    g.close_bubble()
    g.open_part("tank")
    g.option("wall", "finned")
    g.close_bubble()
    g.start_run()
    rate = tick_rate(g)
    print(f"  scene updates {rate:.1f} per s with the panel running")
    assert rate >= 1.0, rate
    time.sleep(2.0)

    print("Shop Ready: the panel during the run")
    a = panel.data()
    time.sleep(3.0)
    b = panel.data()
    assert int(b["updates"]) >= int(a["updates"]) + 2, (a["updates"], b["updates"])
    assert float(b["t"]) > float(a["t"]) and int(b["n"]) > int(a["n"]), (a, b)
    assert float(b["lastP"]) > float(a["lastP"]), "the plotted pressure must rise during the fill"
    assert b["settled"] == "shown"
    assert_balances(b, "Shop Ready")
    print(f"  {b['updates']} updates; t {float(b['t']):.0f} s; {b['n']} samples; "
          f"energy in {float(b['energyIn']):.1f} kJ = out {float(b['energyOut']):.1f} kJ, "
          f"relative residual {float(b['energyRel']):.1e}")
    now = panel.text("#now-text")
    assert "kW shaft power in" in now and "kW heat removed" in now and "dU/dt" in now, now
    assert "g/s in =" in now, now
    panel.scroll_to("#now")
    shot(g, "02-instruments-now")
    panel.scroll_to("#ch-T")
    shot(g, "03-instruments-plots")

    # hover: one instant read off every plot
    panel.scroll_to("#ch-P")
    box = panel.root().locator("#ch-P").bounding_box()
    page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.5)
    wait_until(lambda: panel.root().locator("#ch-T g.hover circle").count() >= 2, 10, what="hover markers")
    assert re.search(r"\d+ s", panel.text("#ch-P g.hover")), panel.text("#ch-P g.hover")
    shot(g, "04-instruments-hover")
    page.mouse.move(5, 5)
    wait_until(lambda: panel.root().locator("#ch-P g.hover *").count() == 0, 10, what="hover cleared")

    panel.scroll_to("#bal")
    shot(g, "05-instruments-balance")
    page.set_viewport_size({"width": 1280, "height": 720})
    panel.scroll_to("#now")
    shot(g, "06-instruments-now-1280")
    panel.scroll_to("#bal")
    shot(g, "07-instruments-balance-1280")
    page.set_viewport_size({"width": VIEWPORT[0], "height": VIEWPORT[1]})
    page.evaluate("() => document.querySelectorAll('[data-testid=\"stMain\"]').forEach(e => e.scrollTop = 0)")

    print("Shop Ready: the panel under the scorecard")
    g.set_speed(60)
    wait_until(lambda: g.phase() == "finished", 90, what="Shop Ready to finish")
    app.scene("#banner-go").wait_for(timeout=10000)
    app.scene("#banner-go").click()
    g.wait_scorecard()
    panel.wait()
    d = panel.data()
    assert d["phase"] == "finished", d
    assert_balances(d, "scorecard")
    panel.scroll_to("#ch-P")
    shot(g, "08-scorecard-instruments")
    g.to_menu()


def keep_running(g, app, panel):
    print("Keep the Tool Running: a run that draws the tank down")
    g.start_mission("Keep the Tool Running")
    g.start_run()
    g.set_speed(20)
    wait_until(lambda: float(panel.data().get("t", 0)) > 120, 60, what="two minutes of tool work")
    d = panel.data()
    assert_balances(d, "Keep the Tool Running")
    panel.scroll_to("#ch-S")
    shot(g, "09-keep-running-plots")
    panel.scroll_to("#bal")
    shot(g, "10-keep-running-balance")
    g.page.evaluate("() => document.querySelectorAll('[data-testid=\"stMain\"]').forEach(e => e.scrollTop = 0)")
    g.scene_click("#btn-end")                      # give up
    g.wait_scorecard()
    g.to_menu()


def predict_the_sag(g, app, panel):
    print("Predict the Sag: the settled pressure stays hidden until the prediction")
    page = g.page
    g.start_mission("Predict the Sag")
    g.start_run()
    g.set_speed(60)
    wait_until(lambda: g.phase() == "awaiting_prediction", 120, what="cut-out")
    wait_until(lambda: panel.data().get("phase") == "awaiting_prediction", 10, what="panel at cut-out")
    d = panel.data()
    assert d["settled"] == "hidden", d
    assert "once cooled" not in panel.text("#ch-P"), "the answer leaked onto the pressure plot"
    panel.scroll_to("#ch-P")
    shot(g, "11-sag-hidden")
    page.evaluate("() => document.querySelectorAll('[data-testid=\"stMain\"]').forEach(e => e.scrollTop = 0)")
    app.scene("#predict-input").wait_for(timeout=10000)
    app.scene("#predict-input").fill("300")
    app.scene("#predict-go").click()
    wait_until(lambda: g.phase() == "finished", 20, what="prediction accepted")
    app.scene("#banner-go").wait_for(timeout=15000)
    app.scene("#banner-go").click()
    g.wait_scorecard()
    panel.wait()
    d = panel.data()
    assert d["settled"] == "shown", d
    assert "once cooled" in panel.text("#ch-P")
    assert_balances(d, "Predict the Sag scorecard")
    panel.scroll_to("#ch-P")
    shot(g, "12-sag-revealed")
    g.to_menu()


def how_it_works(g, app):
    print("How it works")
    page = g.page
    g.button("How it works")
    page.get_by_role("button", name="Menu", exact=True).first.wait_for(timeout=20000)
    page.get_by_text("The equations", exact=True).wait_for(timeout=20000)
    app.page.locator(COMPONENT).locator("svg.dia").wait_for(timeout=20000)
    page.wait_for_timeout(1500)
    assert page.locator(".katex-display").count() >= 10
    for text in ("Sec. 4.3", "Eq. 7.28", "6.23", "Eq. 2.9", "Eq. 3.24", "Eq. 4.1", "Table A.5"):
        assert page.get_by_text(text, exact=False).count() > 0, text
    shoot_scrolled(g, "13-how-it-works", pages=14)
    page.set_viewport_size({"width": 1280, "height": 720})
    page.wait_for_timeout(800)
    shoot_scrolled(g, "14-how-it-works-1280", pages=3)
    page.set_viewport_size({"width": VIEWPORT[0], "height": VIEWPORT[1]})
    g.to_menu()


def shoot_scrolled(g, name, pages):
    """Screenshots of a long screen one window at a time (Streamlit scrolls its main block, not the page)."""
    for i in range(pages):
        at_end = g.page.evaluate("""(i) => {
            const el = [...document.querySelectorAll('[data-testid="stMain"], [data-testid="stAppViewContainer"]')]
                .find(e => e.scrollHeight > e.clientHeight + 4) || document.scrollingElement;
            el.scrollTop = i * el.clientHeight * 0.9;
            return el.scrollTop + el.clientHeight >= el.scrollHeight - 4; }""", i)
        g.page.wait_for_timeout(400)
        shot(g, f"{name}-{i + 1}")
        if at_end:
            break
    g.page.evaluate("""() => document.querySelectorAll('[data-testid="stMain"], [data-testid="stAppViewContainer"]')
        .forEach(e => { e.scrollTop = 0; })""")


def run():
    headless_checks()
    with StreamlitApp("app.py", viewport=VIEWPORT) as app:
        g, panel = Game(app), Panel(app)
        app.page.get_by_role("button", name="Missions", exact=True).first.wait_for()
        how_it_works(g, app)
        shop_ready(g, app, panel)
        keep_running(g, app, panel)
        predict_the_sag(g, app, panel)
        g.no_exception()
        assert not app.errors, app.errors
    print("all checks passed; no browser errors, no server exceptions")


if __name__ == "__main__":
    run()
