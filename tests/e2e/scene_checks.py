"""Browser-side checks of the live scene, shared by the e2e tests and the screenshot script.

Each constant is a JavaScript function for app.eval_scene("svg.world", JS, arg). Boxes are page pixels
[left, top, right, bottom]; a text's box is trimmed 15 % top and bottom so that it holds the glyphs, not the
empty leading of its em box.
"""
import math
import re

# Every visible piece of scene text (SVG texts and the HUD's lines), with its smallest on-screen font size,
# and every part's drawing box. Hidden or emptied texts are left out.
SCENE_TEXT = r"""svg => { const root = svg.getRootNode();
  const shown = (e) => { for (let a = e; a && a.nodeType === 1; a = a.parentNode) {
      const cs = getComputedStyle(a); if (cs.opacity === '0' || cs.display === 'none' || a.hidden) return false; } return true; };
  const texts = [];
  for (const e of root.querySelectorAll('svg.world text')) {
    if (!e.textContent.trim() || !shown(e)) continue;
    const b = e.getBoundingClientRect(); if (!b.width) continue;
    const pad = 0.15 * b.height, px = parseFloat(e.getAttribute('font-size') || getComputedStyle(e).fontSize) * e.getScreenCTM().a;
    texts.push({ id: e.id || e.textContent.trim().slice(0, 24), box: [b.left, b.top + pad, b.right, b.bottom - pad], px });
  }
  const k = new DOMMatrix(getComputedStyle(root.getElementById('layer')).transform).a;
  for (const sel of ['#m-title', '#m-brief', '#m-objectives li', '.hud-right > *', '#hint', '.below-hint']) {
    for (const e of root.querySelectorAll(sel)) {
      if (!e.textContent.trim() || !shown(e)) continue;
      const rg = document.createRange(); rg.selectNodeContents(e);
      for (const r of rg.getClientRects()) if (r.width > 1)
        texts.push({ id: e.id || sel, box: [r.left, r.top, r.right, r.bottom], px: parseFloat(getComputedStyle(e).fontSize) * k, hud: true });
    }
  }
  const parts = [...root.querySelectorAll('.part')].filter(e => !e.hasAttribute('hidden') && e.childElementCount)
    .map(e => { const b = e.getBoundingClientRect(); return { id: e.id, box: [b.left, b.top, b.right, b.bottom] }; });
  const tr = root.querySelector('.transport').getBoundingClientRect();
  const box = (b) => [b.left, b.top, b.right, b.bottom];
  // the numbered state points (centres), except the tank's, whose values are its big readout
  const tank = svg.__dbg && svg.__dbg.tankPoint;
  const markers = [...root.querySelectorAll('#states .state-pt')].filter(e => shown(e) && e.id !== 'pt-' + tank)
    .map(e => { const b = e.getBoundingClientRect(); return { n: e.id.slice(3), c: [b.left + b.width / 2, b.top + b.height / 2] }; });
  // each tool's drawing (everything in its part but the hit area), by row
  const toolArt = ['part-tool', 'part-tool-2', 'part-tool-3'].map((id, row) => {
    const el = root.getElementById(id);
    if (!el || el.hasAttribute('hidden') || !el.childElementCount) return null;
    const bs = [...el.children].filter(c => !c.classList.contains('hit')).map(c => c.getBoundingClientRect()).filter(b => b.width);
    return bs.length ? { row, box: [Math.min(...bs.map(b => b.left)), Math.min(...bs.map(b => b.top)),
      Math.max(...bs.map(b => b.right)), Math.max(...bs.map(b => b.bottom))] } : null; }).filter(Boolean);
  const badges = [...root.querySelectorAll('.badge')].filter(shown).map(e => ({ id: e.dataset.alarm, box: box(e.getBoundingClientRect()) }));
  return { texts, parts, markers, toolArt, badges, vw: innerWidth, vh: innerHeight,
    transport: [tr.left - 90, tr.top - 40, tr.right + 260, tr.bottom + 40] }; }"""


def overlap(a, b) -> float:
    if not a or not b:
        return 0.0
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def layout_problems(r, min_px=14.0) -> list[str]:
    """Problems in a SCENE_TEXT result: texts that overlap each other, texts or parts outside the window,
    texts smaller than min_px."""
    out = []
    t = r["texts"]
    for i, a in enumerate(t):
        if a["px"] < min_px - 0.05:
            out.append(f"{a['id']} is {a['px']:.1f} px")
        b = a["box"]
        if b[0] < -1 or b[1] < -1 or b[2] > r["vw"] + 1 or b[3] > r["vh"] + 1:
            out.append(f"{a['id']} outside the window {[round(x) for x in b]}")
        for c in t[i + 1:]:
            if a.get("hud") and c.get("hud"):
                continue
            if overlap(b, c["box"]) > 1.0:
                out.append(f"{a['id']} overlaps {c['id']}")
    for p in r["parts"]:
        b = p["box"]
        if b[0] < -1 or b[1] < -1 or b[2] > r["vw"] + 1 or b[3] > r["vh"] + 1:
            out.append(f"{p['id']} outside the window {[round(x) for x in b]}")
    out += label_problems(r)
    return out


def _centre(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def label_problems(r) -> list[str]:
    """A state's values nearer another state's number than their own (a reader would take them for that
    state); a tool's caption on another tool's drawing; a warning badge on a caption or a value."""
    out = []
    markers = r.get("markers", [])
    for t in r["texts"]:
        m = re.fullmatch(r"s(\d+)-[TP]", str(t["id"]))
        if not m or not markers:
            continue
        cx, cy = _centre(t["box"])
        dist = sorted((math.hypot(cx - mk["c"][0], cy - mk["c"][1]), mk["n"]) for mk in markers)
        if dist[0][1] != m.group(1):
            own = next((d for d, n in dist if n == m.group(1)), None)
            out.append(f"{t['id']} is nearer marker {dist[0][1]} ({dist[0][0]:.0f} px) than its own "
                       f"({own:.0f} px)" if own is not None else f"{t['id']} has no marker")
    for t in r["texts"]:
        m = re.fullmatch(r"tool-(?:name|need|flow)(?:-(\d))?", str(t["id"]))
        if not m:
            continue
        row = int(m.group(1) or 1) - 1
        for art in r.get("toolArt", []):
            if art["row"] != row and overlap(t["box"], art["box"]) > 1.0:
                out.append(f"{t['id']} lies on the drawing of tool {art['row'] + 1}")
    for b in r.get("badges", []):
        for t in r["texts"]:
            if not t.get("hud") and overlap(b["box"], t["box"]) > 1.0:
                out.append(f"warning {b['id']} lies on {t['id']}")
    return out
