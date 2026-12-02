"""The live game screen, shared by missions, free play and Build mode.

The whole screen is ONE custom component (ui/scene.html, scene.css, scene.js, loaded as strings into
st.components.v2.component with isolated styles). It draws the plant on the shop floor, the HUD, the pop-out
controls, the warnings and the end-of-run banner. Python owns the airlab.game.Session; the scene only draws
what Session.view() says and sends the player's actions back.

Timing. The scene is the clock: it asks for the next step (a "tick" trigger, which re-runs only the _live
fragment) TICK seconds after the previous answer arrived, and never while one is outstanding (it asks again
only when an answer looks lost: after a second, or three times the slowest recent answer if that is longer,
backing off after each unanswered retry; a new tick interrupts a fragment run still working, so a fixed
one-second retry froze a slow plant's screen, see ui/scene.js). Each run advances the session by the wall-clock time since the previous
run times the speed multiplier (simulated seconds per real second), at most MAX_WALL_STEP of wall time, then
sends the new snapshot as the component's `data`. About once a second the same tick also redraws the
instruments below (one keyed rerun of both fragments, see _on_tick). So no request is driven by a timer on
the server: the next tick waits for the previous answer, and a lost answer is asked for again. Timers
(st.fragment(run_every=...)) did interrupt each other: with two players on one server, a 0.2 s timer on the
scene froze both screens for 12 of 120 seconds (up to 11 s at a time), and with three players the 1 s
instruments timer alone still froze them for up to 3 s; with the single clock the same measurements show no
frozen second. A slow server now only lowers the update rate. The scene tweens between snapshots on its own
animation frames, so the motion is smooth although Python speaks a few times a second. The component has a fixed key, so its DOM survives every tick; only
`data` changes.

Player actions come back through a durable outbox (the component state value "events": a list of numbered
events). _on_events applies every event newer than the last one acknowledged and echoes that id back as
data["ack"], so the scene can drop it. One-shot triggers would lose clicks while the fragment is ticking.

Build mode (airlab.game.BuildSession) plays on the same screen. In its build phase the scene shows the plant
with an add point at every empty position, and its pop-outs sell the parts that ui.build_parts.shop lists;
the scene's "plan" events go to ui.build_parts.apply. The rule (a budget or none) was chosen on the Build
screen (ui/build.py) before the session was made; the scene's "rule" event goes back there.

Below the scene, in its own fragment, ui.instruments.render(session) draws the plots about once a second.
Full app reruns happen only when the screen changes (to the scorecard or the menu), because a full rerun can
occasionally remount the scene.
"""
import math
import time
from pathlib import Path

import streamlit as st
from streamlit.errors import StreamlitAPIException

from airlab import catalog, game
from airlab.properties import K

from . import build_parts, instruments, state, theme

TICK = 0.2                 # s from one answer to the next tick request (at most 5 updates per second)
INSTRUMENT_TICK = 1.0      # s between instrument redraws
MAX_WALL_STEP = 1.0        # s: a stalled browser tab never advances the plant by more than this much wall time
TRACE_POINTS = 160         # samples of the pressure trace drawn on the floor
REPLAY_POINTS = 60         # samples of the cooling replay in Predict the Sag

# The run's starting conditions in free play and Build mode, offered in the scene's Conditions pop-out before
# the run (Part F of the prompt: initial tank conditions and operating duration). The choices are this screen's; airlab.game.Session checks that a
# starting pressure lies between the room's pressure and the relief setting.
START_PRESSURES = (300.0, 500.0, 700.0, 900.0)   # kPa, offered besides an empty tank (room pressure)
RUN_LENGTHS = (600.0, 1800.0, 3600.0)            # s
# The room (intake) air, Part F's inlet temperature and pressure, offered in the same pop-out. The
# engine's default room (20 C, 101.325 kPa) is one of each; airlab.game.Session checks the ranges. Rooms
# no colder than 20 C keep the How it works page's ideal-gas statement ("at room temperature or above") true.
ROOM_TEMPS = (293.15, 303.15, 313.15)                      # K: 20, 30, 40 C
ROOM_PRESSURES = (85.0, 95.0, game.DEFAULT_ROOM_P)         # kPa abs

# Which equipment slots each clickable part of the scene sells.
PART_SLOTS = dict(compressor=("size", "grade"), aftercooler=("cooler",), tank=("tank", "wall"))

_HERE = Path(__file__).parent
SCENE = st.components.v2.component(
    "shop_air_scene",
    html=(_HERE / "scene.html").read_text(encoding="utf-8"),
    css=theme.palette_css_vars(".stage") + (_HERE / "scene.css").read_text(encoding="utf-8"),
    js=theme.palette_js((_HERE / "scene.js").read_text(encoding="utf-8")),
    isolate_styles=True,
)

# Private session_state keys of this screen (the public contract is in ui/state.py).
_ACK = "play_ack"          # id of the last scene event applied (never reset within a browser session)
_SEQ = "play_seq"          # counts plant advances; the scene uses it to time its tweening
_WALL = "play_last_wall"   # time.monotonic() of the last advance, None while not advancing
_MSG = "play_msg"          # {"id": n, "text": str}: a short message for the player (refused actions)
_GOTO = "play_goto"        # screen to switch to after the current fragment run ("result" or "menu")
_T_CUT = "play_t_cut"      # Predict the Sag: simulated time of the compressor cut-out
_INS_WALL = "play_ins_wall"  # time.monotonic() of the last instruments redraw
LIVE_KEY, INSTRUMENTS_KEY = "sa-live", "sa-instruments"     # fragment keys, for the keyed rerun in _on_tick


def prepare(session) -> None:
    """Reset this screen's per-run state for a new or reset session (call before going to "play")."""
    ss = st.session_state
    ss[_WALL] = None
    ss[_T_CUT] = None
    ss[_MSG] = None
    ss[_GOTO] = None
    ss[state.PAUSED] = False
    ss.setdefault(_ACK, 0)
    ss.setdefault(_SEQ, 0)


# --------------------------------------------------------------------------- what the scene is sent
def _shop(session) -> dict:
    """The catalog as the build pop-outs show it: per slot, each option with what choosing it costs.

    `cost` is what the option adds to the spend (0 for equipment already owned, see catalog.spend) and
    `spend_if` the total spend if it were chosen, both computed by airlab.catalog. A Build-mode plant
    (catalog.Plan) is chosen on the Build screen, so its pop-outs sell nothing: the shop is empty.
    """
    if not isinstance(session.build, catalog.Build):
        return {}
    owned = session.owned
    locked = set(session.mission.locked_slots)
    out = {}
    for slot in catalog.SLOTS:
        owned_key = getattr(owned, slot) if owned is not None else None
        options = []
        for o in catalog.CATALOG[slot]:
            options.append(dict(key=o.key, name=o.name, note=o.note, price=o.price,
                                owned=o.key == owned_key, cost=0.0 if o.key == owned_key else o.price,
                                spend_if=catalog.spend(session.build.with_option(slot, o.key), owned)))
        out[slot] = dict(name=catalog.SLOT_NAMES[slot], locked=slot in locked, current=getattr(session.build, slot),
                         options=options)
    return out


# Catalog facts the drawing needs, read from airlab (never typed in the scene): each tank option's volume and
# the catalog's length/diameter ratio, so the receivers are drawn in true proportion, and the ratio of
# specific heats, which sets where in the stroke the compressor's discharge valve opens in the animation.
ART = dict(volumes={o.key: dict(o.params)["V"] for o in catalog.CATALOG["tank"]}, tank_aspect=catalog.TANK_ASPECT,
           k=K)


def _start_conditions(session):
    """Free play and Build mode: the starting tank pressure, run length and room now set, and the choices
    offered."""
    if not session.mission.free:
        return None
    m, room = session.mission, session.view()["room"]
    return dict(initial_P=m.initial_P if m.initial_P is not None else room["P"], time_limit=m.time_limit,
                pressures=[room["P"], *START_PRESSURES], lengths=list(RUN_LENGTHS),
                T_room=room["T"], P_room=room["P"], room_temps=list(ROOM_TEMPS), room_pressures=list(ROOM_PRESSURES))


def _restart_free_play(session, change):
    """Free play with new starting conditions (a dict of initial_P, time_limit, T_room, P_room): a new session
    (the tank's starting state and the room belong to the mission), keeping the equipment and the operator
    settings chosen so far. A tank that started empty stays empty (at the new room pressure)."""
    ss = st.session_state
    m = session.mission
    keep = dict(initial_P=m.initial_P, time_limit=m.time_limit, T_room=m.T_room, P_room=m.P_room)
    keep.update({k: None if v is None else float(v) for k, v in change.items()})
    if keep["initial_P"] is not None and keep["P_room"] is not None and keep["initial_P"] < keep["P_room"]:
        keep["initial_P"] = None
    new = game.new_free_play(session.build, **keep)
    new.set_controls(**session.operator)
    ss[state.GAME] = new
    prepare(new)


def _set_build_conditions(session, change):
    """Build mode: new starting conditions on the same session (game.BuildSession.set_conditions checks them).
    A tank that started empty stays empty (at the new room pressure)."""
    m = session.mission
    keep = dict(initial_P=m.initial_P, T_room=m.T_room, P_room=m.P_room)
    keep.update({k: None if v is None else float(v) for k, v in change.items()})
    P_room = keep["P_room"] if keep["P_room"] is not None else game.DEFAULT_ROOM_P
    if keep["initial_P"] is not None and keep["initial_P"] < P_room:
        keep["initial_P"] = None
    session.set_conditions(**keep)


def _thin(values, n):
    """Every k-th element so that at most about n remain, always keeping the last one."""
    stride = max(1, math.ceil(len(values) / n))
    out = values[::stride]
    if values and (len(values) - 1) % stride:
        out.append(values[-1])
    return out


def _trace(history) -> dict:
    return dict(t=_thin(history["t"], TRACE_POINTS), P=_thin(history["P"], TRACE_POINTS))


def _replay(session):
    """Predict the Sag, after the prediction: tank pressure, temperature and wall heat loss from the cut-out to
    the settled state (the fast-forwarded cooling that submit_prediction computed), for the scene to play
    back. All three come from the session's history, so the playback never shows a stale heat loss."""
    t_cut = st.session_state.get(_T_CUT)
    if t_cut is None or session.phase != "finished" or session.stats.P_predicted is None:
        return None
    h = session.history
    rows = [r for r in zip(h["t"], h["P"], h["T"], h["Q_loss"]) if r[0] >= t_cut - 1e-9]
    return [dict(t=t, P=P, T=T, Q_loss=Q) for t, P, T, Q in _thin(rows, REPLAY_POINTS)]


def _payload(session) -> dict:
    ss = st.session_state
    view = session.view()
    view.pop("alarm_log", None)            # the scorecard shows the log; the scene needs only active alarms
    return dict(
        seq=ss[_SEQ], ack=ss[_ACK], paused=bool(ss[state.PAUSED]), speed=ss[state.SPEED],
        speeds=list(state.SPEEDS), free=session.mission.free, v=view, shop=_shop(session),
        build=build_parts.shop(session), buildmode=isinstance(session, game.BuildSession),
        start=_start_conditions(session),
        part_slots={k: list(v) for k, v in PART_SLOTS.items()}, trace=_trace(session.history),
        replay=_replay(session), msg=ss[_MSG], tick_ms=TICK * 1000.0, art=ART,
        tick=(ss.get("scene") or {}).get("tick"),      # echoed, so every answer reaches the scene
    )


# --------------------------------------------------------------------------- player actions
def _say(text: str) -> None:
    ss = st.session_state
    ss[_MSG] = dict(id=(ss[_MSG] or {}).get("id", 0) + 1, text=text)


def _to_results(session) -> None:
    """Finish the run, keep its summary and stars, and switch to the scorecard after this fragment run."""
    ss = st.session_state
    summary = session.finish()
    ss[state.SUMMARY] = summary
    ss[state.SUMMARY_SAVED] = False
    if isinstance(session, game.BuildSession):
        state.record_build_run(summary)
    if not session.mission.free:
        state.record_stars(session.mission.key, summary.scorecard.stars)
    ss[_GOTO] = "result"


def _apply(session, kind, value) -> None:
    """One scene event. Invalid actions raise airlab.game.GameError, reported to the player."""
    ss = st.session_state
    if kind == "option":
        session.set_option(value["slot"], value["key"])
    elif kind == "plan":
        if session.phase != "build" or not isinstance(session, game.BuildSession):
            raise game.WrongPhase("The plant is built before the run; reset to change it.")
        build_parts.apply(session, value)
    elif kind == "rule":
        if not isinstance(session, game.BuildSession) or session.phase != "build":
            raise game.WrongPhase("The budget rule is chosen before the run.")
        ss[_GOTO] = "build"
    elif kind == "controls":
        session.set_controls(**value)
    elif kind == "start":
        session.start()
        ss[state.PAUSED], ss[_WALL] = False, None
    elif kind == "pause":
        ss[state.PAUSED] = bool(value)
    elif kind == "speed":
        if value not in state.SPEEDS:
            raise game.InvalidControl(f"Speed must be one of {state.SPEEDS}.")
        ss[state.SPEED] = value
    elif kind == "reset":
        session.reset()
        prepare(session)
    elif kind == "start_conditions":
        if not session.mission.free or session.phase != "build":
            raise game.WrongPhase("Starting conditions are set in free play, before the run.")
        if "time_limit" in value and value["time_limit"] not in RUN_LENGTHS:
            raise game.InvalidControl("Choose one of the run lengths offered.")
        offered = _start_conditions(session)
        if "initial_P" in value and value["initial_P"] not in offered["pressures"]:
            raise game.InvalidControl("Choose one of the starting pressures offered.")
        if "T_room" in value and value["T_room"] not in ROOM_TEMPS:
            raise game.InvalidControl("Choose one of the room temperatures offered.")
        if "P_room" in value and value["P_room"] not in ROOM_PRESSURES:
            raise game.InvalidControl("Choose one of the room pressures offered.")
        if set(value) - {"initial_P", "time_limit", "T_room", "P_room"}:
            raise game.InvalidControl("Unknown starting condition.")
        change = dict(value)
        if change.get("initial_P") == offered["pressures"][0]:
            change["initial_P"] = None                       # "Empty": the tank holds room air
        if isinstance(session, game.BuildSession):
            _set_build_conditions(session, change)
        else:
            _restart_free_play(session, change)
    elif kind == "predict":
        session.submit_prediction(value)
    elif kind in ("finish", "results"):
        if session.phase == "build":
            raise game.WrongPhase("The run has not started yet.")
        _to_results(session)
    elif kind == "menu":
        ss[_GOTO] = "menu"


def _on_events() -> None:
    """The scene's outbox changed: apply, in order, every event not applied yet (ids are increasing)."""
    ss = st.session_state
    for ev in (ss["scene"] or {}).get("events") or []:
        if ev["id"] <= ss[_ACK]:
            continue
        ss[_ACK] = ev["id"]
        session = ss[state.GAME]          # read per event: new starting conditions replace the session
        if session is None:
            continue
        try:
            _apply(session, ev["kind"], ev.get("value"))
        except game.GameError as e:
            _say(str(e))
        except (TypeError, ValueError, KeyError):
            _say("That value was not understood.")


# --------------------------------------------------------------------------- the two fragments
def _advance(session) -> None:
    """Move the plant forward by (wall time since the last tick) x speed, while running and not paused."""
    ss = st.session_state
    now = time.monotonic()
    if session.phase != "running" or ss[state.PAUSED]:
        ss[_WALL] = None                   # resuming does not jump by the time spent paused
        return
    if ss[_WALL] is not None:
        dt_sim = ss[state.SPEED] * min(now - ss[_WALL], MAX_WALL_STEP)
        if dt_sim > 1e-3:
            session.step(dt_sim)
            ss[_SEQ] += 1
            if session.phase == "awaiting_prediction" and ss[_T_CUT] is None:
                ss[_T_CUT] = session.state.t
    ss[_WALL] = now


def _on_tick() -> None:
    """The scene asked for the next step. The _live fragment body does the work; about once every
    INSTRUMENT_TICK the instruments are redrawn in the same rerun (one keyed rerun of both fragments), so the
    two never run at the same time and no rerun request ever interrupts another (see the module docstring)."""
    ss = st.session_state
    now = time.monotonic()
    # A tick sent just before the screen changed can arrive after it: then these fragments no longer exist
    # and the interaction's default rerun is left alone.
    if ss[state.VIEW] != "play" or ss.get(_GOTO) or now - ss.get(_INS_WALL, 0.0) < INSTRUMENT_TICK:
        return
    ss[_INS_WALL] = now
    try:
        st.rerun([LIVE_KEY, INSTRUMENTS_KEY])
    except StreamlitAPIException:      # the fragments are not registered yet (the screen is still being drawn)
        pass


@st.fragment(key=LIVE_KEY)
def _live() -> None:
    ss = st.session_state
    target = ss.get(_GOTO)
    if target:
        ss[_GOTO] = None
        state.go(target)
        st.rerun(scope="app")
    session = ss[state.GAME]
    _advance(session)
    SCENE(key="scene", data=_payload(session), default={"events": []}, on_events_change=_on_events,
          on_tick_change=_on_tick)


@st.fragment(key=INSTRUMENTS_KEY)
def _instruments() -> None:
    instruments.render(st.session_state[state.GAME])


# Below the scene: a hairline rule (theme.RULE) across the page separates the game from the instruments,
# which get a gutter.
_BELOW_CSS = f"""<style>
.sa-divider {{ height:2px; background:{theme.RULE}; margin:0 56px; }}
div[class*="st-key-sa-play-instruments"] {{ padding:36px 56px 72px; }}
</style>"""


def render() -> None:
    """Draw the live screen for st.session_state["game"] (app.py guarantees it is set)."""
    _live()
    st.html(_BELOW_CSS + '<div class="sa-divider"></div>')
    with st.container(key="sa-play-instruments"):
        _instruments()
