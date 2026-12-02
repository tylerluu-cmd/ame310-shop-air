"""Shop Air: an interactive thermodynamics laboratory for AME 310 (run with `streamlit run app.py`).

A shop air compressor and aftercooler (steady-flow devices) fill a rigid receiver tank (a transient control
volume) that feeds an air tool. In Build mode the player assembles a plant of their own (two compression stages
with an intercooler, a second tank, a regulator, up to three tools) and runs it. The physics, the game rules, the
scoring and the costs live in the airlab package; this file and the ui package only draw them and pass the
player's actions to airlab.game.

Screens are routed through st.session_state["view"] (see ui/state.py) rather than Streamlit's multipage
navigation, so the game keeps one full-bleed page and every screen has its own way back to the menu.
"""
import streamlit as st

from airlab import game
from ui import build, menu, play, result, state, theme
from ui.pages import compare, model, validation

st.set_page_config(page_title="Shop Air", layout="wide", initial_sidebar_state="collapsed")

state.init()
ss = st.session_state
view = ss[state.VIEW]
if (view == "play" and ss[state.GAME] is None) or (view == "result" and ss[state.SUMMARY] is None):
    view = ss[state.VIEW] = "menu"          # nothing to show (for example after the code was reloaded)

theme.inject_css(full_bleed=view == "play")

SCREENS = {
    "menu": menu.render_title,
    "missions": menu.render_missions,
    "build": build.render_rule,
    "play": play.render,
    # a Build run has its own results screen (engineering measures, no score)
    "result": build.render_result if isinstance(ss[state.SUMMARY], game.BuildSummary) else result.render,
    "compare": compare.render,
    "validation": validation.render,
    "model": model.render,
}
# Each screen draws inside a container keyed by the screen's name, so switching screens replaces the whole
# previous screen at once instead of leaving its elements on the page until the new screen overwrites them.
with st.container(key=f"view-{view}"):
    SCREENS[view]()
