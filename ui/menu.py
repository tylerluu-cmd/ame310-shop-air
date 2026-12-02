"""Title screen and mission select.

The title screen is a poster: the game's name, one plain sentence, the menu, and a still of the live scene's
technical cutaway of the plant (ui/title_plant.svg). The menu has two tiers: the three ways to play (Missions, Free play, Build)
as big flat pills, and the three reference screens (Compare runs, Validation, How it works) as smaller pills in
one row under them. Mission select lays the five missions out as
stations on one pipe, like a level map; each station shows its title, a one-sentence brief, the budget, the
time limit, the best stars earned in this browser session and a Play button (a click anywhere on the
station plays it too). The physics and the mission data come from airlab.
"""
from pathlib import Path

import streamlit as st

from airlab import game, missions

from . import play, state, theme
from .theme import BG, COOL, RULE, SURFACE, TEXT, TEXT_DIM, esc


def tagline(m) -> str:
    """One short sentence for the level map, built from the mission's own numbers (the full brief is shown
    on the game screen)."""
    minutes = f"{m.time_limit / 60:.0f} minutes"
    if m.end == "pressure":
        return f"Fill the tank to {m.end_target:.0f} kPa within {minutes}, and make it hold once it cools."
    if m.end == "mass":
        return f"Store {m.end_target:.1f} kg of air within {minutes} on as little compressor work as you can."
    if m.end == "cutout":
        return "Fill an insulated tank with hot air, then predict where its pressure settles."
    if m.starting_build is not None:
        return f"Repair a plant that overheats and short-cycles, on a {theme.fmt_money(m.budget)} budget."
    return f"Keep a tool fed above {m.P_tool:.0f} kPa through {minutes} of bursts."


MENU_ITEMS = (       # (label, key, tone, action): the ways to play, one of them primary
    ("Missions", "menu-missions", "ink", "missions"),
    ("Free play", "menu-free", "cream", "free"),
    ("Build", "menu-build", "cream", "build"),
)
MENU_REFERENCE = (   # the reference screens, smaller, in one row under the ways to play
    ("Compare runs", "menu-compare", "cream", "compare"),
    ("Validation", "menu-validation", "cream", "validation"),
    ("How it works", "menu-model", "cream", "model"),
)

_TITLE_CSS = """<style>
.sa-hero { font-weight:900; font-stretch:78%; font-size:clamp(60px,min(10vw,15.5vh),160px); line-height:.82;
  margin:0; color:var(--sa-text); }
.sa-hero-lead { font-size:clamp(17px,2.5vh,22px); font-weight:500; line-height:1.35; max-width:30ch;
  margin:2.2vh 0 3vh; color:var(--sa-dim); }
div[class*="st-key-menu-"] [data-testid="stButton"] button { min-width:300px; justify-content:flex-start;
  padding:.36em 1.3em; }
div[class*="st-key-menu-"] [data-testid="stButton"] button p { font-size:clamp(20px,3.1vh,26px); font-weight:800; }
div[class*="st-key-sa-ink-menu-missions"] [data-testid="stButton"] button p { font-size:clamp(24px,3.9vh,34px); }
div[class*="st-key-menu-reference"] { margin-top:1.6vh; gap:10px; flex-wrap:wrap; justify-content:flex-start; }
div[class*="st-key-menu-reference"] > div { width:auto !important; flex:0 0 auto !important; }
div[class*="st-key-menu-reference"] [data-testid="stButton"] button { min-width:0; padding:.42em 1.1em; }
div[class*="st-key-menu-reference"] [data-testid="stButton"] button p { font-size:clamp(16px,2.3vh,19px); font-weight:800;
  white-space:nowrap; }
.sa-plant img { width:100%; height:auto; display:block; }
</style>"""

# --------------------------------------------------------------------------- the plant drawing
# The title screen's drawing is a still of the live scene's own art (the free-play plant's compressor,
# aftercooler and receiver, with the air coloured by the model's temperatures one minute into a run), exported
# from the scene by tests/e2e/export_title_art.py. It is a picture: no model runs on the title screen.
_PLANT_IMG = theme.svg_image(
    (Path(__file__).parent / "title_plant.svg").read_text(encoding="utf-8"),
    alt="Cutaway of the plant: an electric motor drives a reciprocating compressor by belt; the hot discharge "
    "passes through a finned-tube aftercooler into a welded receiver tank, whose outlet runs on to the tools")


def _start(kind: str, key: str = None) -> None:
    """Button callback: open a new game session and go to the live screen."""
    ss = st.session_state
    ss[state.GAME] = game.new_free_play() if kind == "free" else game.new_mission(key)
    ss[state.SUMMARY] = None
    play.prepare(ss[state.GAME])
    state.go("play")


def _menu_action(action: str) -> None:
    if action == "free":
        _start("free")
    else:
        state.go(action)          # "build" opens the Build screen, where the rule is chosen first


def render_title() -> None:
    """The title screen."""
    st.html(_TITLE_CSS)
    left, right = st.columns([5, 6], gap="large", vertical_alignment="center")
    with left:
        st.html('<h1 class="sa-hero">Shop<br>Air</h1>'
                '<p class="sa-hero-lead">Build a compressed-air plant, run it, and keep the tools fed. '
                'A thermodynamics lab you can play.</p>')
        for label, key, tone, action in MENU_ITEMS:
            theme.button(label, key=key, tone=tone, on_click=_menu_action, args=(action,))
        with st.container(key="menu-reference", horizontal=True):
            for label, key, tone, action in MENU_REFERENCE:
                theme.button(label, key=key, tone=tone, on_click=_menu_action, args=(action,))
    with right:
        st.html(f'<div class="sa-plant">{_PLANT_IMG}</div>')


# --------------------------------------------------------------------------- mission select
_LEVEL_CSS = """<style>
.sa-lvl { position:relative; padding-top:6px; }
.sa-lvl-pipe { position:absolute; left:-40px; right:-40px; top:50px; height:30px; background:{RULE};
  z-index:0; overflow:hidden; }
.sa-lvl-pipe img { position:absolute; left:0; top:0; max-width:none; }
.sa-lvl-block { position:relative; z-index:1; width:112px; height:112px; border-radius:26px; display:flex;
  align-items:center; justify-content:center; font-weight:900; font-stretch:85%; font-size:68px;
  background:{SURFACE}; color:{TEXT}; transition:transform .1s ease, background .1s ease, color .1s ease; }
.sa-lvl-pipe.first { left:-100vw; }
.sa-lvl-pipe.last { right:-100vw; }
.sa-lvl h3 { margin:34px 0 6px !important; font-size:28px !important; font-weight:900 !important;
  font-stretch:90%; line-height:1.05; padding:0 !important; min-height:2.1em; }
.sa-lvl p { margin:0 0 14px; font-size:17px; line-height:1.35; font-weight:500; max-width:24ch; min-height:6.75em;
  color:{TEXT_DIM}; }
.sa-lvl .facts { display:flex; gap:22px; }
.sa-lvl .facts div { font-size:22px; font-weight:800; line-height:1.15; }
.sa-lvl .facts span { display:block; font-size:15px; font-weight:600; color:{TEXT_DIM}; }
.sa-lvl .stars { margin-top:8px; display:flex; flex-wrap:wrap; gap:4px; }
/* The station's Play pill is its real button. Its ::after is stretched over the whole station: the wrappers
   between the station and the button (the keyed element container is position:relative by default) are
   made static, so the station is the containing block. A click anywhere on the station plays it, and
   keyboard focus lands on the visible pill. */
div[class*="st-key-lvl-"] { position:relative; }
div[class*="st-key-lvl-"] div[class*="st-key-play-"], div[class*="st-key-lvl-"] [data-testid="stButton"],
div[class*="st-key-lvl-"] [data-testid="stButton"] > * { position:static !important; }
div[class*="st-key-lvl-"] [data-testid="stButton"] button { position:static; margin-top:14px; width:max-content;
  white-space:nowrap; gap:6px; padding:.42em 1.5em .42em 1.1em; background:{TEXT}; color:{BG};
  cursor:pointer; }
div[class*="st-key-lvl-"] [data-testid="stButton"] button p { font-size:21px; font-weight:800; }
div[class*="st-key-lvl-"] [data-testid="stButton"] button [data-testid="stIconMaterial"] { font-size:28px; }
div[class*="st-key-lvl-"] [data-testid="stButton"] button::after { content:""; position:absolute;
  inset:-8px -12px; border-radius:28px; z-index:3; cursor:pointer; }
/* the station under the pointer (or holding keyboard focus) lights up: block TEXT, numeral BG */
div[class*="st-key-lvl-"]:hover .sa-lvl-block { transform:translateY(-4px); background:{TEXT}; color:{BG}; }
div[class*="st-key-lvl-"]:has(button:focus-visible) .sa-lvl-block { background:{TEXT}; color:{BG}; }
div[class*="st-key-lvl-"]:hover [data-testid="stButton"] button { background:{TEXT}; color:{BG}; }
div[class*="st-key-lvl-"]:has(button:focus-visible) .sa-lvl-block { outline:3px solid {COOL}; outline-offset:4px; }
@media (max-height: 760px) {      /* a short window: tighter rows so the Play pills clear the bottom */
  .sa-title { font-size:54px; }
  div:has(> h1.sa-title) { margin-bottom:12px !important; }
  .sa-lvl h3 { margin-top:32px !important; }
  .sa-lvl p { margin-bottom:6px; min-height:5.4em; }
  .sa-lvl .stars { margin-top:2px; }
  div[class*="st-key-lvl-"] [data-testid="stButton"] button { margin-top:8px; }
}
</style>"""
for _name, _value in dict(RULE=RULE, TEXT=TEXT, TEXT_DIM=TEXT_DIM, BG=BG, COOL=COOL, SURFACE=SURFACE).items():
    _LEVEL_CSS = _LEVEL_CSS.replace("{" + _name + "}", _value)


_PIPE_DOTS = theme.pipe_strip()         # air dots along the level-map pipe (cropped by the pipe)


def _level_html(i: int, m, n: int) -> str:
    """One station of the level map: its block on the pipe (which runs off both screen edges from the first
    and last station), title, tagline, budget, time limit and best stars. Titles and taglines get fixed
    heights so the facts and stars of all stations line up. Every block is SURFACE with TEXT numerals; the
    one under the pointer turns TEXT with BG numerals (a hover rule in _LEVEL_CSS). The stars show progress."""
    best = st.session_state[state.BEST_STARS].get(m.key)
    budget = "Fixed" if not m.budget else f"{theme.fmt_money(m.budget)}"
    budget_cap = "equipment" if not m.budget else "budget"
    minutes = f"{m.time_limit / 60:.0f} min"
    return (f'<div class="sa-lvl">'
            f'<div class="sa-lvl-pipe{" first" if i == 1 else " last" if i == n else ""}">{_PIPE_DOTS}</div>'
            f'<div class="sa-lvl-block">{i}</div>'
            f'<h3>{esc(m.title)}</h3><p>{esc(tagline(m))}</p>'
            f'<div class="facts"><div>{budget}<span>{budget_cap}</span></div>'
            f'<div>{minutes}<span>simulated</span></div></div>'
            f'<div class="stars">{theme.stars_svg(best or 0)}</div></div>')


def render_missions() -> None:
    """The mission select: five stations on one pipe."""
    st.html(_LEVEL_CSS)
    theme.back_to_menu("missions-back")
    theme.page_header("Missions", "Pick a job and press Play to start it.")
    cols = st.columns(len(missions.MISSIONS), gap="large")
    best = st.session_state[state.BEST_STARS]
    for i, (key, m) in enumerate(missions.MISSIONS.items(), start=1):
        with cols[i - 1], st.container(key=f"lvl-{key}"):
            st.html(_level_html(i, m, len(missions.MISSIONS)))
            st.button("Play", key=f"play-{key}", icon=":material/play_arrow:", on_click=_start,
                      args=("mission", key))
