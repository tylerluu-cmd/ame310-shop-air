"""Export the title screen's plant drawing (ui/title_plant.svg) from the live scene's own art.

The title screen shows the same technical cutaways as the game: the compressor, the aftercooler and the
receiver of the free-play plant, with their pipes, exactly as ui/scene.js draws them (the line to the tool runs
off the frame). This script runs that
plant in free play with the tool open, pauses it STEADY_S seconds into the run (so the air in the pipes and
the cylinder carries the colours of the model's temperatures at that moment), and saves the drawing as one
static SVG: the scene's classes are resolved to plain attributes, and every text, hit area, warning mark and
hidden element is left out (no number is shown on the title screen). Run it again after a change to the
scene's drawings:

    .venv/Scripts/python.exe tests/e2e/export_title_art.py
"""
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP_DIR))

from tests.e2e.harness import StreamlitApp  # noqa: E402

OUT = APP_DIR / "ui" / "title_plant.svg"
STEADY_S = 60.0          # simulated seconds into the free-play run when the drawing is taken

# Clone the drawn plant with its computed paint baked into attributes, drop what a still image must not show,
# and fit the view box round what is left.
EXPORT_JS = r"""svg => {
  const root = svg.getRootNode(), NS = 'http://www.w3.org/2000/svg';
  const keep = ['pipes', 'heat', 'part-compressor', 'part-aftercooler', 'part-tank'];
  const framed = ['part-compressor', 'part-aftercooler', 'part-tank'];      // what the view box is fitted to
  const props = ['fill', 'stroke', 'stroke-width', 'stroke-dasharray', 'stroke-dashoffset', 'stroke-linecap',
                 'stroke-linejoin', 'opacity'];
  const out = document.createElementNS(NS, 'svg');
  const bake = (src, dst) => {
    const cs = getComputedStyle(src);
    if (cs.display === 'none' || src.hasAttribute('hidden') || src.tagName === 'text' ||
        (src.classList && (src.classList.contains('hit') || src.classList.contains('add-mark'))) ||
        src.id === 'alert-comp' || src.id === 'comp-base') { dst.remove(); return; }
    if (!['defs', 'pattern', 'clipPath'].includes(src.tagName) && !src.closest('defs, clipPath'))
      for (const p of props) { const v = cs.getPropertyValue(p); if (v) dst.setAttribute(p, v); }
    dst.removeAttribute('class'); dst.removeAttribute('tabindex'); dst.removeAttribute('role');
    dst.removeAttribute('aria-label'); dst.removeAttribute('data-part');
    const kids = [...dst.children];                        // paired before any copy is removed
    [...src.children].forEach((c, i) => bake(c, kids[i]));
  };
  let box = null;
  for (const id of keep) {
    const el = root.getElementById(id), copy = el.cloneNode(true);
    out.appendChild(copy);
    bake(el, copy);
    if (!framed.includes(id)) continue;
    const b = el.getBBox();
    box = box ? [Math.min(box[0], b.x), Math.min(box[1], b.y), Math.max(box[2], b.x + b.width), Math.max(box[3], b.y + b.height)]
      : [b.x, b.y, b.x + b.width, b.y + b.height];
  }
  const floor = 680, pad = 16, stub = 70;          // the outlet pipe runs on past the receiver, off the frame
  box[2] += stub;
  const line = document.createElementNS(NS, 'rect');
  line.setAttribute('x', box[0] - pad); line.setAttribute('y', floor); line.setAttribute('width', box[2] - box[0] + 2 * pad);
  line.setAttribute('height', 3); line.setAttribute('fill', getComputedStyle(root.querySelector('.pipe-case')).stroke);
  out.insertBefore(line, out.firstChild);
  const vb = [box[0] - pad, box[1] - pad, box[2] - box[0] + 2 * pad, Math.max(box[3], floor + 3) - box[1] + 2 * pad];
  out.setAttribute('xmlns', NS);
  out.setAttribute('viewBox', vb.map((x) => Math.round(x * 10) / 10).join(' '));
  return out.outerHTML; }"""


def main():
    with StreamlitApp("app.py", viewport=(1440, 900), timeout=90,
                      args=["--server.fileWatcherType", "none", "--server.runOnSave", "false"]) as app:
        page = app.page
        page.get_by_role("button", name="Free play", exact=True).click()
        app.wait_for_component("svg.world")
        dbg = lambda expr: app.eval_scene("svg.world", f"svg => {{ const s = svg.__dbg; return {expr}; }}")
        deadline = time.monotonic() + 30
        while not dbg("!!(s && s.d)") and time.monotonic() < deadline:
            time.sleep(0.2)
        app.eval_scene("svg.world", "svg => svg.__dbg.emit('controls', {tool_open: true})")
        app.scene("#btn-main").first.click()
        app.eval_scene("svg.world", "svg => svg.__dbg.emit('speed', 10)")
        while dbg("s.d.v.clock.t") < STEADY_S:
            time.sleep(0.2)
        app.scene("#btn-main").first.click()                 # pause: the mechanism stops where it is
        time.sleep(1.0)
        OUT.write_text(app.eval_scene("svg.world", EXPORT_JS) + "\n", encoding="utf-8")
        print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
