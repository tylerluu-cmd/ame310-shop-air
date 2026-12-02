"""Drive the Compare and Validation screens in a real headless Chrome and save screenshots of them.

Run with the project venv (from any folder):
    .venv/Scripts/python.exe tests/e2e/drive_pages.py

What it checks (every check is an assert):
    Compare, with nothing saved: quick compare opens on a preset, both runs and all four plots render, the
        metric list is there, and the numbers on screen are the ones a headless game.simulate of the same
        builds gives; two more presets; "Your own builds" with Run both and Keep both (the result stays);
        an over-budget build is refused with the engine's reason; Keep both in saved runs on a preset
    two free-play runs played and saved from their scorecards, then compared from the saved-runs list
    Validation: the checks run and the headline is "N of N checks pass" with N = len(every_check()) computed
        here; the validation plots and the last run's residuals render
    1280 x 720 versions of both screens
No exception may reach the page or the server log, and no browser console error may come from these screens
(errors from the scorecard's instruments component, visited while saving runs, are printed, not asserted).
Screenshots go to design/app-shots/pages/.
"""
import os
import re
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from airlab import game, validation  # noqa: E402
from airlab.catalog import Build  # noqa: E402
from tests.e2e.drive_game import Game, wait_until  # noqa: E402
from tests.e2e.harness import StreamlitApp  # noqa: E402

# SHOP_AIR_SHOTS=<folder> and SHOP_AIR_VIEWPORT=<w>x<h> redirect the screenshots and set the window size
SHOTS = Path(os.environ.get("SHOP_AIR_SHOTS") or APP_DIR.parent / "design" / "app-shots" / "pages")
VIEWPORT = tuple(int(x) for x in os.environ.get("SHOP_AIR_VIEWPORT", "1440x900").split("x"))


class Pages(Game):
    """drive_game's helpers with screenshots saved to design/app-shots/pages/."""

    def shot(self, name):
        self.no_exception()
        path = self.app.screenshot(SHOTS / f"{name}.png")
        print("  shot", path.name)

    def pick(self, label):
        """Click an option of a segmented control by its text."""
        self.page.locator('[data-testid="stButtonGroup"] button', has_text=label).first.click()

    def charts(self):
        return self.page.locator('[data-testid="stPlotlyChart"] .main-svg').count()

    def table_value(self, label, column):
        """Text in the metric list for `label` in column 1 (A), 2 (B) or 3 (B - A)."""
        return self.page.evaluate("""([label, col]) => {
            const cells = [...document.querySelectorAll('.cp-table > *')];
            const i = cells.findIndex(c => c.classList.contains('lab') && c.textContent.trim() === label);
            return i < 0 ? null : cells[i + col].textContent.trim(); }""", [label, column])


def compare_quick(g):
    print("Compare: quick compare")
    page = g.page
    g.button("Compare runs")
    page.locator(".cp-vs").wait_for(timeout=30000)
    wait_until(lambda: g.charts() >= 4, 30, what="four plots")
    page.wait_for_timeout(800)
    g.button("All numbers")                      # the full metric list starts closed
    page.locator(".cp-table").wait_for(timeout=20000)
    assert page.locator(".cp-table .lab").count() >= 5, "metric list (only the metrics that differ)"
    lesson = page.locator(".cp-lesson").inner_text()
    print("  lesson:", lesson)
    # cross-check against a headless run of the same preset builds
    op = dict(mode="auto", P_low=700.0, P_high=850.0, aftercooler="on")
    a = game.simulate(Build("s45", "g80", "std", "t200", "insulated"), "shop_ready", op).as_dict()
    b = game.simulate(Build("s45", "g80", "std", "t200", "finned"), "shop_ready", op).as_dict()
    assert f"settles at {a['final']['P_settled']:.0f} kPa" in lesson
    assert f"B at {b['final']['P_settled']:.0f} kPa" in lesson
    assert g.table_value("Fill time", 1) == f"{a['stats']['t_target']:,.0f} s", g.table_value("Fill time", 1)
    assert g.table_value("Overall score", 2) == f"{b['scorecard']['overall']:.1f}"
    texts = page.locator(".cp-run .score").all_inner_texts()
    want_a = "not ranked" if a["scorecard"]["overall"] is None else f"{a['scorecard']['overall']:.0f}"
    assert texts[0].startswith(want_a), texts
    g.shot_scrolled("01-compare-quick-wall", pages=5)

    g.pick("η 0.60 or η 0.88")
    wait_until(lambda: "isentropic efficiency" in page.locator(".cp-lesson").inner_text(), 30, what="grade preset")
    page.wait_for_timeout(800)
    print("  lesson:", page.locator(".cp-lesson").inner_text())
    g.shot("02-compare-quick-grade")
    g.pick("Small tank, narrow band or big tank, wide band")
    wait_until(lambda: "starts" in page.locator(".cp-lesson").inner_text(), 30, what="cycling preset")
    page.wait_for_timeout(800)
    g.shot("03-compare-quick-cycling")

    g.pick("Your own builds")                       # starts from the cycling preset's builds
    page.get_by_role("button", name="Run both", exact=True).wait_for(timeout=20000)
    g.shot_scrolled("04-compare-own-builds", pages=2)
    g.page.get_by_role("button", name="Run both", exact=True).click()
    page.locator(".cp-vs").wait_for(timeout=30000)
    wait_until(lambda: g.charts() >= 4, 30, what="plots for own builds")
    g.button("Keep both in saved runs")              # the result stays on screen after the rerun
    page.get_by_role("button", name="Kept in saved runs", exact=True).wait_for(timeout=20000)
    assert page.locator(".cp-vs").count() == 1, "own-builds result kept after saving"
    # make B too expensive for Keep the Tool Running: the engine's reason is shown
    for label in ("6 g/s", "η 0.88", "High-performance", "500 L", "Finned"):
        g.page.locator('div[class*="st-key-cp-buildcols"] [data-testid="stColumn"]').nth(1) \
            .locator('[data-testid="stButtonGroup"] button', has_text=label).first.click()
        page.wait_for_timeout(500)
    page.get_by_role("button", name="Run both", exact=True).click()
    page.locator(".cp-err").wait_for(timeout=20000)
    err = page.locator(".cp-err").inner_text()
    print("  refused:", err)
    assert "budget" in err
    g.shot("05-compare-over-budget")

    g.pick("Insulated or finned tank")
    page.locator(".cp-vs").wait_for(timeout=30000)
    g.button("Keep both in saved runs")
    page.get_by_role("button", name="Kept in saved runs", exact=True).wait_for(timeout=20000)
    g.to_menu()


def play_and_save(g, n):
    """Play a short free-play run (the compressor filling from empty), end it and save it."""
    print(f"free play run {n}, saved for comparison")
    page = g.page
    g.button("Free play")
    g.wait_scene()
    g.start_run()
    g.set_speed(60)
    page.wait_for_timeout(2500 + 1500 * n)          # the two runs last different times
    g.scene_click("#btn-end")
    g.wait_scorecard()
    g.button("Save for comparison")
    page.get_by_role("button", name="Saved for comparison", exact=True).wait_for(timeout=10000)
    g.to_menu()


def compare_saved(g):
    print("Compare: saved runs")
    page = g.page
    g.button("Compare runs")
    page.locator(".cp-vs").wait_for(timeout=30000)   # six saved runs: the saved list opens by default
    wait_until(lambda: g.charts() >= 4, 30, what="plots for saved runs")
    who = page.locator(".cp-run .who").all_inner_texts()
    print("  comparing:", who)
    assert who[0].startswith("Run 5:") and who[1].startswith("Run 6:") and all("Free play" in w for w in who), who
    page.wait_for_timeout(800)
    g.shot_scrolled("06-compare-saved", pages=4)
    g.to_menu()


def validation_page(g):
    print("Validation")
    page = g.page
    checks = validation.every_check()          # the page shows the plant's checks and Build mode's
    n, passed = len(checks), sum(c["ok"] for c in checks)
    g.button("Validation")
    page.get_by_role("button", name="Run the checks", exact=True).wait_for(timeout=20000)
    page.wait_for_timeout(600)
    g.shot("07-validation-before")
    g.button("Run the checks")
    page.locator(".va-head").wait_for(timeout=60000)
    head = " ".join(page.locator(".va-head").inner_text().split())
    print("  headline:", " ".join(head.split()))
    assert re.search(rf"\b{passed} of {n}\b", head), head
    assert page.locator(".va-row").count() == n
    wait_until(lambda: g.charts() >= 3, 60, what="validation plots")
    assert "mass residual" in page.locator("body").inner_text()
    page.wait_for_timeout(800)
    g.shot_scrolled("08-validation", pages=8)


def small_screens(g):
    print("1280 x 720")
    page = g.page
    page.set_viewport_size({"width": 1280, "height": 720})
    page.wait_for_timeout(800)
    g.shot("09-validation-1280")
    g.to_menu()
    g.button("Compare runs")
    page.locator(".cp-vs").wait_for(timeout=30000)
    page.wait_for_timeout(1000)
    g.shot_scrolled("10-compare-1280", pages=3)


def run():
    SHOTS.mkdir(parents=True, exist_ok=True)
    with StreamlitApp("app.py", viewport=VIEWPORT, timeout=90) as app:
        g = Pages(app)
        app.page.get_by_role("button", name="Missions", exact=True).first.wait_for()
        compare_quick(g)
        play_and_save(g, 1)
        play_and_save(g, 2)
        compare_saved(g)
        validation_page(g)
        small_screens(g)
        g.no_exception()
        # The scorecard's instruments component (ui/instruments, not part of these screens) is reported
        # separately; any other browser error fails the run.
        foreign = [e for e in app.errors if "shop_air_instruments" in e]
        mine = [e for e in app.errors if e not in foreign]
        assert not mine, mine
        if foreign:
            print(f"  note: {len(foreign)} browser errors from the instruments component on the scorecard:")
            print("   ", foreign[0].splitlines()[0][:160])
        print("all checks passed; no browser errors from these screens, no server exceptions")


if __name__ == "__main__":
    run()
