"""Plant layouts for the live scene's browser tests and screenshots.

Building each of the 108 layouts by hand on the Build screen would take hours, so the exhaustive layout tests
draw them through the scene's test hook, svg.__dbg.preview(spec) (tests/e2e/test_build.py builds the largest
by hand with the mouse): the plant's parts and live values come from a real engine run of that layout
(airlab.game.new_build, a few tens of seconds into a fill with every tool's trigger pulled), merged over the
view of the session the browser is playing. Nothing here is reachable by a player.

    spec = preview_spec(LARGEST)          # every part at once
    app.eval_scene("svg.world", "(svg, spec) => svg.__dbg.preview(spec)", spec)

A layout here is a dict of catalog.Plan fields: stages, intercooler (two stages only), aftercooler, tanks
[(tank key, wall key), ...], regulator, tools [tool keys].
"""
import itertools

from airlab import catalog, game

LARGEST = dict(stages=2, intercooler="hp", aftercooler="hp", tanks=[("t500", "finned"), ("t500", "insulated")],
               regulator=True, tools=["impact_wrench", "spray_gun", "blow_gun"])
TOOL_KEYS = ("impact_wrench", "spray_gun", "blow_gun")
# the view keys a preview takes from the engine run: the plant's parts, rating and live values, and the
# older per-part keys the HUD and the captions also read
VIEW_KEYS = ("layout", "rated", "live", "states", "tank", "flows", "relief", "compressor", "aftercooler", "tool")


def all_layouts():
    """Every kind of layout the scene must draw (108): one stage, two stages with or without an intercooler;
    each aftercooler; one or two receivers; with or without a regulator; one to three tools. The receivers are
    the largest, which take the most room."""
    compression = ((1, None), (2, "std"), (2, "none"))
    for (stages, ic), cooler, n_tanks, reg, n_tools in itertools.product(
            compression, ("none", "std", "hp"), (1, 2), (False, True), (1, 2, 3)):
        yield dict(stages=stages, intercooler=ic, aftercooler=cooler, tanks=[("t500", "bare")] * n_tanks,
                   regulator=reg, tools=list(TOOL_KEYS[:n_tools]))


def layout_id(layout) -> str:
    ic = f"-ic{layout['intercooler']}" if layout["stages"] == 2 else ""
    return (f"{layout['stages']}st{ic}-{layout['aftercooler']}-{len(layout['tanks'])}tk-"
            f"{'reg' if layout['regulator'] else 'noreg'}-{len(layout['tools'])}tl")


def plan(layout, size="s45", grade="g80") -> catalog.Plan:
    return catalog.Plan(size=size, grade=grade, stages=layout["stages"],
                        intercooler=layout["intercooler"] if layout["stages"] == 2 else None,
                        aftercooler=layout["aftercooler"], tanks=tuple(tuple(t) for t in layout["tanks"]),
                        regulator=layout["regulator"], tools=tuple(layout["tools"]))


def preview_spec(layout, seconds=40.0, initial_P=600.0, size="s45", grade="g80", moving=True, full=False, **controls):
    """A scene preview of `layout`: the engine's view of that plant `seconds` into a run from `initial_P`
    (kPa) with every tool open and any other operator `controls` (for example mode="on"). `moving` makes the
    scene animate it as a running plant; `full` also takes the Build session's operator settings, limits and
    unlocked controls, as the Build screen's live run will send them."""
    s = game.new_build(plan(layout, size, grade), initial_P=initial_P)
    s.set_controls(tools_open=[True] * len(layout["tools"]), **controls)
    s.start()
    s.step(seconds)
    view = s.view()
    keys = VIEW_KEYS + (("operator", "limits", "unlocked") if full else ())
    return dict(v={k: view[k] for k in keys if k in view}, moving=moving)
