"""Screenshots of the live scene for the client, taken while the plant runs (never paused).

Run with the project venv (from any folder):
    .venv/Scripts/python.exe tests/e2e/shoot_scene.py [out_dir]
Default out_dir: design/app-shots/dark/. Window 1440 x 900 unless the name says otherwise:
    scene-01-build-phase              free play before the run
    scene-02-running-early            the first seconds of a fill
    scene-03-running-hot-near-cutout  economy grade, high cut-out: a hot discharge just before the cut-out
    scene-04-compressor-popout        the compressor's pop-out, opened by a mouse click on the drawing
    scene-05-warnings                 compressor warnings pinned at the discharge while the plant runs
    scene-06-tool-running             the tool drawing air from a charged tank
    scene-07-largest-layout-preview   every Build part at once (test preview, values from airlab)
    scene-08-two-stage-closeup        the two-stage compressor, drawn at twice the pixel density
    scene-09-running-1280             a running fill at 1280 x 720
    scene-10-running-2000             a running fill at 2000 x 983
"""
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from tests.e2e.harness import COMPONENT, StreamlitApp  # noqa: E402
from tests.e2e.layouts import LARGEST, preview_spec  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else APP_DIR.parent / "design" / "app-shots" / "dark"


def wait_until(fn, timeout=60.0, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if fn():
                return
        except Exception:
            pass
        time.sleep(0.15)
    raise SystemExit(f"timed out waiting for {what}")


class Scene:
    def __init__(self, app, page):
        self.app, self.page = app, page
        self.svg = page.locator(COMPONENT).first.locator("svg.world")

    def dbg(self, expr):
        return self.svg.evaluate(f"svg => {{ const s = svg.__dbg; return {expr}; }}")

    def emit(self, kind, value):
        self.svg.evaluate("(svg, a) => svg.__dbg.emit(a[0], a[1])", [kind, value])

    def free_play(self, size=(1440, 900)):
        self.page.set_viewport_size({"width": size[0], "height": size[1]})
        self.page.goto(self.app.url)
        self.page.get_by_role("button", name="Free play", exact=True).click()
        wait_until(lambda: self.dbg("!!(s && s.d)"), 30, "the scene")
        self.page.evaluate("document.fonts.ready.then(() => true)")
        time.sleep(0.8)

    def start(self):
        self.page.locator(COMPONENT).first.locator("#btn-main").click()
        wait_until(lambda: self.dbg("s.d.v.phase") == "running", 15, "the run")

    def shot(self, name, clip=None):
        OUT.mkdir(parents=True, exist_ok=True)
        assert self.dbg("s.d.v.phase") != "running" or not self.dbg("s.d.paused"), f"{name}: paused"
        self.page.screenshot(path=str(OUT / f"{name}.png"), clip=clip)
        print("saved", name)


def main():
    with StreamlitApp("app.py", viewport=(1440, 900), timeout=90,
                      args=["--server.fileWatcherType", "none", "--server.runOnSave", "false"]) as app:
        sc = Scene(app, app.page)

        sc.free_play()
        sc.shot("scene-01-build-phase")
        sc.start()
        wait_until(lambda: sc.dbg("s.d.v.clock.t") > 40, 30, "40 s of the fill")
        sc.shot("scene-02-running-early")

        sc.free_play()                                   # economy grade (eta 0.60), cut-out 1000 kPa
        sc.emit("option", dict(slot="grade", key="g60"))
        wait_until(lambda: sc.dbg("s.d.v.build.grade") == "g60", 10, "economy grade")
        sc.emit("controls", dict(P_low=900, P_high=1000))
        sc.emit("start_conditions", dict(initial_P=900))
        wait_until(lambda: abs(sc.dbg("s.d.v.tank.P") - 900) < 1, 15, "a tank at 900 kPa")
        sc.start()
        wait_until(lambda: sc.dbg("s.d.v.tank.P") > 965, 60, "the tank near the cut-out")
        sc.shot("scene-03-running-hot-near-cutout")

        sc.free_play()
        box = sc.svg.evaluate("svg => { const b = svg.getRootNode().querySelector('#part-compressor .hit')"
                              ".getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; }")
        app.page.mouse.click(*box)
        wait_until(lambda: sc.dbg("s.open") == "compressor", 10, "the compressor pop-out")
        time.sleep(0.5)
        sc.shot("scene-04-compressor-popout")

        sc.free_play()                                   # the e2e suite's stacked-warnings plant
        for slot, key in (("tank", "t100"), ("grade", "g60")):
            sc.emit("option", dict(slot=slot, key=key))
            wait_until(lambda: sc.dbg(f"s.d.v.build.{slot}") == key, 10, f"{slot} {key}")
        sc.emit("start_conditions", dict(initial_P=900))
        wait_until(lambda: abs(sc.dbg("s.d.v.tank.P") - 900) < 1, 15, "a tank at 900 kPa")
        sc.start()
        sc.emit("controls", dict(aftercooler="bypass"))
        sc.emit("controls", dict(tool_open=True))
        sc.emit("controls", dict(tool_demand=0.004))
        sc.emit("speed", 20)
        comp = "['short_cycle', 'hot_discharge', 'cannot_keep_up'].includes(a.id)"
        wait_until(lambda: sc.dbg(f"s.d.v.alarms.filter(a => {comp}).length") >= 2, 240, "two compressor warnings")
        sc.emit("speed", 1)
        time.sleep(1.0)
        sc.shot("scene-05-warnings")

        sc.free_play()                                   # a charged tank, so the tool gets its full demand
        sc.emit("start_conditions", dict(initial_P=700))
        wait_until(lambda: abs(sc.dbg("s.d.v.tank.P") - 700) < 1, 15, "a tank at 700 kPa")
        sc.start()
        sc.emit("controls", dict(tool_open=True))
        sc.emit("controls", dict(tool_demand=0.003))
        wait_until(lambda: sc.dbg("s.d.v.flows.to_tool") > 0, 30, "air to the tool")
        time.sleep(1.5)
        sc.shot("scene-06-tool-running")

        sc.free_play()
        sc.start()
        sc.svg.evaluate("(svg, spec) => svg.__dbg.preview(spec)", preview_spec(LARGEST))
        time.sleep(1.5)
        sc.shot("scene-07-largest-layout-preview")

        for size, name in (((1280, 720), "scene-09-running-1280"), ((2000, 983), "scene-10-running-2000")):
            sc.free_play(size)
            sc.start()
            wait_until(lambda: sc.dbg("s.d.v.tank.P") > 400, 60, "a fill under way")
            sc.shot(name)

        # the two-stage machine up close: a page at twice the pixel density, clipped to the compressor
        ctx = app.browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        try:
            close = Scene(app, ctx.new_page())
            close.free_play()
            close.start()
            two = dict(stages=2, intercooler="std", aftercooler="hp", tanks=[("t300", "bare")], regulator=False,
                       tools=["impact_wrench"])
            close.svg.evaluate("(svg, spec) => svg.__dbg.preview(spec)", preview_spec(two))
            time.sleep(1.5)
            x0, y0, x1, y1 = close.svg.evaluate("""svg => { const g = svg.__dbg.g.comp, m = svg.getScreenCTM();
                const a = new DOMPoint(g.x - 30, g.y - 110).matrixTransform(m), b = new DOMPoint(g.x + g.w + 150, 760).matrixTransform(m);
                return [a.x, a.y, b.x, b.y]; }""")
            close.shot("scene-08-two-stage-closeup", clip=dict(x=max(0, x0), y=max(0, y0), width=x1 - max(0, x0),
                                                              height=y1 - max(0, y0)))
        finally:
            ctx.close()
        assert not app.errors, app.errors[:5]


if __name__ == "__main__":
    main()
