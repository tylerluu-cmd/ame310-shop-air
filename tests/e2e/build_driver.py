"""Drive Build mode the way a player does: real mouse clicks at the centre of what is on screen.

Shared by tests/e2e/test_build.py and tests/e2e/shoot_build.py. Every click here is page.mouse.click at the
centre of the element the player sees (a part of the plant, a button in a pop-out, a menu pill), never a
locator click, after checking that the point really belongs to that element (elementFromPoint), so an
invisible or covered control fails here as it would fail a person.

    b = Builder(app)                 # app: a tests.e2e.harness.StreamlitApp on the title screen
    b.open_build("none")             # Build -> the rule ("none", "1500", "2500", "4000" or "own")
    b.click_part("part-add-stage"); b.press("Standard"); b.close()
    b.plan()                         # the plan the scene was last sent (catalog.Plan.as_dict())
"""
import time

# Centres of the parts drawn on the scene (visible ones only), in page pixels.
PARTS_JS = """svg => [...svg.getRootNode().querySelectorAll('.part')].filter(e => !e.hasAttribute('hidden')
    && e.childElementCount).map(e => { const r = e.getBoundingClientRect();
    return {id: e.id, x: r.x + r.width / 2, y: r.y + r.height / 2}; })"""
# Every button of the open pop-out: its text, centre and whether it is enabled.
BUBBLE_JS = """svg => [...svg.getRootNode().querySelectorAll('#bubble button')].map(b => {
    const r = b.getBoundingClientRect();
    return {t: b.textContent.trim().replace(/[ \\n\\t]+/g, ' '), x: r.x + r.width / 2, y: r.y + r.height / 2,
            disabled: b.disabled}; })"""
# What is under a page point inside the scene's shadow root: the id of the nearest element with one, and
# whether it is (inside) the element with id `want`.
HIT_JS = """(svg, [x, y, want]) => { const root = svg.getRootNode(); let e = root.elementFromPoint(x, y);
    const top = e; while (e && e.id !== want) e = e.parentElement || (e.parentNode && e.parentNode.host) || null;
    return {ok: !!e, top: top ? (top.id || top.tagName) : null}; }"""


def wait_until(fn, timeout=60.0, every=0.25, what="condition"):
    end = time.monotonic() + timeout
    while True:
        v = fn()
        if v:
            return v
        if time.monotonic() > end:
            raise TimeoutError(f"timed out waiting for {what}")
        time.sleep(every)


class Builder:
    """Real-mouse actions on the title screen, the Build rule screen, the shop floor and the results."""

    def __init__(self, app):
        self.app, self.page = app, app.page

    # ---------------------------------------------------------------- page (Streamlit) buttons
    def mouse_button(self, name, exact=True):
        """Click the centre of the visible Streamlit button called `name` with the mouse, after checking that
        the point is on that button."""
        btn = self.page.get_by_role("button", name=name, exact=exact).first
        btn.wait_for(timeout=30000)
        btn.scroll_into_view_if_needed()
        box = btn.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        assert self.page.evaluate("([x, y, n]) => { const e = document.elementFromPoint(x, y);"
                                  " const b = e && e.closest('button'); return !!b && b.innerText.trim() === n; }",
                                  [x, y, name]), f"the centre of {name!r} is not on that button"
        self.page.mouse.click(x, y)

    def mouse_on(self, selector):
        """Click the centre of the first element matching `selector` on the page (outside the scene), and
        return whether the point belonged to a button."""
        el = self.page.locator(selector).first
        el.wait_for(timeout=30000)
        el.scroll_into_view_if_needed()
        box = el.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        in_button = self.page.evaluate("([x, y]) => { const e = document.elementFromPoint(x, y);"
                                       " return !!(e && e.closest('button')); }", [x, y])
        self.page.mouse.click(x, y)
        return in_button

    def open_build(self, rule="none"):
        """From the title screen: Build, then a rule tile (or, for "own", the own-amount button)."""
        self.mouse_button("Build")
        wait_until(lambda: self.page.locator('div[class*="st-key-bd-rule-"] button').count() == 4, 30,
                   what="the rule tiles' buttons")
        self.page.evaluate("document.fonts.ready.then(() => true)")
        time.sleep(0.3)
        if rule == "own":
            self.mouse_button(self.page.locator('div[class*="st-key-bd-own-go"] button').inner_text().strip())
        else:
            assert self.mouse_on(f'div[class*="st-key-bd-rule-{rule}"] .bd-tile .n'), \
                f"the {rule} tile's number is not on its button"
        self.wait_scene()

    # ---------------------------------------------------------------- the scene
    def wait_scene(self):
        self.app.wait_for_component("svg.world", timeout=60)
        wait_until(lambda: self.app.eval_scene("svg.world", "svg => !!(svg.__dbg && svg.__dbg.d && svg.__dbg.g)"),
                   30, what="the scene's first data")
        time.sleep(0.6)

    def dbg(self, expr):
        return self.app.eval_scene("svg.world", f"svg => {{ const s = svg.__dbg; return {expr}; }}")

    def view(self, key):
        return self.dbg(f"s.d.v[{key!r}]")

    def plan(self):
        return self.dbg("s.d.build && s.d.build.plan")

    def phase(self):
        return self.dbg("s.d.v.phase")

    def parts(self):
        return self.app.eval_scene("svg.world", PARTS_JS)

    def click_at(self, x, y, owner):
        hit = self.app.eval_scene("svg.world", HIT_JS, [x, y, owner])
        assert hit["ok"], f"the point ({x:.0f}, {y:.0f}) is on {hit['top']}, not on {owner}"
        self.page.mouse.click(x, y)

    def click_part(self, part_id):
        """Click a part (or an add point) of the plant at its centre and wait for its pop-out."""
        p = [q for q in self.parts() if q["id"] == part_id]
        assert p, f"{part_id} is not on the floor: {[q['id'] for q in self.parts()]}"
        self.click_at(p[0]["x"], p[0]["y"], part_id)
        wait_until(lambda: self.dbg("!s.root.getElementById('bubble').hidden"), 10, what=f"{part_id} pop-out")
        time.sleep(0.3)

    def bubble(self):
        return self.app.eval_scene("svg.world", BUBBLE_JS)

    def press(self, text, settle=None):
        """Click the pop-out button whose text starts with `text`; wait for the change to come back."""
        b = [i for i, q in enumerate(self.bubble()) if q["t"].startswith(text)]
        assert b, f"no {text!r} in the pop-out: {[q['t'] for q in self.bubble()]}"
        # no scripted scrolling: the pop-out fits the window, so the button is where the player sees it
        b = [self.bubble()[b[0]]]
        assert not b[0]["disabled"], f"{text!r} is disabled"
        ack = self.dbg("s.d.ack")
        self.click_at(b[0]["x"], b[0]["y"], "bubble")
        wait_until(lambda: self.dbg("s.d.ack") > ack, 15, what=f"{text!r} applied")
        if settle:
            wait_until(settle, 15, what=f"{text!r} shown")
        time.sleep(0.3)

    def conditions(self):
        """Open the Conditions pop-out (room, starting pressure, run length) from its HUD button."""
        self.button("btn-cond")
        wait_until(lambda: self.dbg("s.open === 'conditions'"), 10, what="the Conditions pop-out")
        time.sleep(0.3)

    def close(self):
        self.page.keyboard.press("Escape")
        wait_until(lambda: self.dbg("s.root.getElementById('bubble').hidden"), 10, what="pop-out closed")

    def button(self, el_id):
        """Click one of the scene's own buttons (#btn-main, #btn-speed, #btn-end, #btn-rule, #banner-go...)."""
        x, y = self.app.eval_scene("svg.world", "(svg, id) => { const r = svg.getRootNode().getElementById(id)"
                                   ".getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }", el_id)
        self.click_at(x, y, el_id)

    def add(self, add_id, option, close=True):
        """Fit a part at an add point: click the dashed outline, then the option."""
        n = len(self.parts())
        self.click_part(add_id)
        self.press(option)
        wait_until(lambda: len(self.parts()) != n or add_id not in [q["id"] for q in self.parts()], 15,
                   what=f"{add_id} fitted")
        if close and not self.dbg("s.root.getElementById('bubble').hidden"):
            self.close()

    def click_tank(self, i):
        """Click receiver i (0 or 1) at the centre of its own hit area and wait for its pop-out."""
        x, y = self.app.eval_scene("svg.world", "(svg, i) => { const r = svg.getRootNode().querySelector("
                                   "`#part-tank [data-tank=\"${i}\"]`).getBoundingClientRect();"
                                   " return [r.x + r.width / 2, r.y + r.height / 2]; }", i)
        self.click_at(x, y, "part-tank")
        wait_until(lambda: self.dbg("!s.root.getElementById('bubble').hidden"), 10, what=f"tank {i} pop-out")
        time.sleep(0.3)

    def build_largest(self):
        """Fit every part on the floor with the mouse: LARGEST of tests/e2e/layouts.py (two stages with the
        high-performance intercooler, the high-performance aftercooler, a 500 L finned and a 500 L insulated
        receiver, a regulator, an impact wrench, a spray gun and a blow gun), on the 6.0 g/s compressor."""
        self.click_part("part-compressor"); self.press("6.0 g/s"); self.close()
        self.click_part("part-aftercooler"); self.press("High-performance"); self.close()
        self.add("part-add-stage", "High-performance")
        self.click_tank(0); self.press("500 L"); self.press("Finned"); self.close()
        self.add("part-add-tank", "500 L")
        self.click_tank(1); self.press("Insulated"); self.close()
        self.add("part-add-regulator", "Fit a regulator")
        self.add("part-add-tool-2", "Spray gun")
        self.add("part-add-tool-3", "Blow gun")

    def open_triggers(self, which=None):
        """Pull the triggers of the tools numbered in `which` (1-based; all by default): each tool's pop-out,
        Open."""
        for i in range(len(self.plan()["tools"])):
            if which is not None and i + 1 not in which:
                continue
            self.click_part("part-tool" if i == 0 else f"part-tool-{i + 1}")
            self.press("Open", settle=lambda i=i: self.dbg(f"s.d.v.operator.tools_open[{i}]"))
            self.close()

    def set_speed(self, value):
        while self.dbg("s.d.speed") != value:
            before = self.dbg("s.d.speed")
            self.button("btn-speed")
            wait_until(lambda: self.dbg("s.d.speed") != before, 10, what="speed changed")
