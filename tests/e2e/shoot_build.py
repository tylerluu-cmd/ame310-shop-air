"""Screenshots of Build mode for the client, driven with real mouse clicks (tests/e2e/build_driver.py).

Run with the project venv (from any folder):
    .venv/Scripts/python.exe tests/e2e/shoot_build.py [out_dir]
Default out_dir: design/app-shots/dark/. Window 1440 x 900 unless the name says otherwise:
    build-01-menu                       the title screen with Build beside Missions and Free play
    build-02-rule                       the Build screen: the budget rule
    build-03-empty-add-points           the standard plant on the floor with every add point
    build-04-adding-second-stage        the second stage's pop-out, opened from its add point
    build-05-largest-plant              every part fitted, before the run
    build-06-over-budget                the $1,500 rule: Start refused, with the reason
    build-07-running                    the largest plant running, the wrench and the blow gun in use
    build-08-running-1280               the same at 1280 x 720
    build-09-results                    the results of the 10-minute run
    build-10-results-changes            what the choices changed, against the standard plant and the
                                        previous build
    build-11-compare                    the two kept Build runs on the Compare screen
    build-12-how-it-works-new-parts     How it works: the parts Build mode adds
    build-13-validation-build-checks    Validation: the Build-mode checks
"""
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from tests.e2e.build_driver import Builder, wait_until  # noqa: E402
from tests.e2e.harness import StreamlitApp  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else APP_DIR.parent / "design" / "app-shots" / "dark"


def scroll_to(page, text):
    """Bring the first element containing `text` to the top of the window."""
    page.get_by_text(text, exact=False).first.evaluate("e => e.scrollIntoView({block: 'start'})")
    time.sleep(0.8)


def run_to_results(b, speed=60):
    """Start, run at `speed` to the time limit, and open the results from the end-of-run banner."""
    b.button("btn-main")
    wait_until(lambda: b.phase() == "running", 20, what="running")
    b.set_speed(speed)
    wait_until(lambda: b.phase() == "finished", 120, what="the time limit")
    wait_until(lambda: b.dbg("!s.root.getElementById('banner').hidden"), 20, what="the end-of-run banner")
    b.button("banner-go")
    b.page.get_by_text("What the plant did").first.wait_for(timeout=60000)
    b.page.get_by_text("What your choices changed").first.wait_for(timeout=60000)
    time.sleep(1.5)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with StreamlitApp("app.py", viewport=(1440, 900), timeout=90,
                      args=["--server.fileWatcherType", "none", "--server.runOnSave", "false"]) as app:
        page, b = app.page, Builder(app)
        page.get_by_role("button", name="Build", exact=True).wait_for(timeout=30000)
        time.sleep(1.5)
        app.screenshot(OUT / "build-01-menu.png")
        b.mouse_button("Build")
        page.locator('div[class*="st-key-bd-rule-"]').first.wait_for(timeout=30000)
        time.sleep(1.0)
        app.screenshot(OUT / "build-02-rule.png")

        # the $1,500 rule: the standard plant does not fit, so Start is refused
        assert b.mouse_on('div[class*="st-key-bd-rule-1500"] .bd-tile .n')
        b.wait_scene()
        b.button("btn-main")
        wait_until(lambda: b.dbg("!!(s.d.msg && /budget/.test(s.d.msg.text))"), 15, what="the refusal")
        time.sleep(0.6)
        app.screenshot(OUT / "build-06-over-budget.png")
        b.button("btn-rule")
        page.locator('div[class*="st-key-bd-rule-none"]').first.wait_for(timeout=30000)
        assert b.mouse_on('div[class*="st-key-bd-rule-none"] .bd-tile .n')
        b.wait_scene()
        time.sleep(0.8)
        app.screenshot(OUT / "build-03-empty-add-points.png")
        b.click_part("part-add-stage")
        app.screenshot(OUT / "build-04-adding-second-stage.png")
        b.close()

        b.build_largest()
        b.conditions(); b.press("10 min"); b.close()
        b.open_triggers(which=(1, 3))          # the impact wrench and the blow gun
        time.sleep(0.8)
        app.screenshot(OUT / "build-05-largest-plant.png")

        b.button("btn-main")
        wait_until(lambda: b.phase() == "running", 20, what="running")
        wait_until(lambda: b.view("clock")["t"] > 60, 60, what="a minute of running")
        app.screenshot(OUT / "build-07-running.png")
        page.set_viewport_size({"width": 1280, "height": 720})
        time.sleep(2.0)
        app.screenshot(OUT / "build-08-running-1280.png")
        page.set_viewport_size({"width": 1440, "height": 900})
        b.set_speed(60)
        wait_until(lambda: b.phase() == "finished", 120, what="the time limit")
        wait_until(lambda: b.dbg("!s.root.getElementById('banner').hidden"), 20, what="the end-of-run banner")
        b.button("banner-go")
        page.get_by_text("What your choices changed").first.wait_for(timeout=60000)
        time.sleep(1.5)
        app.screenshot(OUT / "build-09-results.png")
        b.mouse_button("Save for comparison")
        page.get_by_role("button", name="Saved for comparison").first.wait_for(timeout=20000)

        # a second build: the same plan without the regulator, run the same way
        b.mouse_button("Build again")
        b.wait_scene()
        b.click_part("part-regulator"); b.press("Remove the regulator")
        run_to_results(b)
        scroll_to(page, "What your choices changed")
        app.screenshot(OUT / "build-10-results-changes.png")
        b.mouse_button("Save for comparison")
        page.get_by_role("button", name="Saved for comparison").first.wait_for(timeout=20000)
        b.mouse_button("Open Compare")
        page.get_by_text("What the two plants differ in").first.wait_for(timeout=60000)
        time.sleep(1.5)
        scroll_to(page, "What the two plants differ in")
        app.screenshot(OUT / "build-11-compare.png")

        b.mouse_button("Menu")
        b.mouse_button("How it works")
        page.get_by_text("The parts Build mode adds").first.wait_for(timeout=60000)
        time.sleep(1.5)
        scroll_to(page, "The parts Build mode adds")
        app.screenshot(OUT / "build-12-how-it-works-new-parts.png")

        page.mouse.wheel(0, -100000)
        b.mouse_button("Menu")
        b.mouse_button("Validation")
        b.mouse_button("Run the checks")
        page.locator(".va-head").wait_for(timeout=120000)
        time.sleep(1.0)
        scroll_to(page, "The parts Build mode adds")
        app.screenshot(OUT / "build-13-validation-build-checks.png")
        print("errors:", app.errors)


if __name__ == "__main__":
    main()
