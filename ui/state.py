"""The st.session_state contract shared by every screen.

Each browser tab has its own Streamlit session, so two players never share a game; a browser refresh
starts a new session at the title screen.

Keys (use the constants and helpers below rather than the raw strings)
    VIEW        "view"         current screen, one of VIEWS. Change it with go(view); app.py routes on it.
    GAME        "game"         the airlab.game.Session being played (None until a mission, free play or a Build
                               starts); a game.BuildSession in Build mode.
    SUMMARY     "summary"      the RunSummary of the run just finished (shown by the scorecard screen), or the
                               game.BuildSummary of a Build run (shown by the Build results screen).
    SAVED_RUNS  "saved_runs"   list of runs saved for comparison, oldest first. Each entry is
                               RunSummary.as_dict() (JSON-serialisable, accepted by airlab.game.compare) with
                               "label" filled in and an extra "saved_id" (int, unique in the session).
                               Written by the scorecard's "Save for comparison" (save_run); read it with
                               saved_runs(). The Compare screen reads this list.
    SUMMARY_SAVED "summary_saved"  True once the current SUMMARY has been saved (the scorecard's button state).
    BEST_STARS  "best_stars"   {mission key: most stars earned in this browser session}, for mission select.
    BUILD_RUNS  "build_runs"   finished Build runs of this browser session, oldest first, each
                               BuildSummary.as_dict() plus "run_id" (int): the Build results screen compares a
                               run with the one before it (airlab.game.compare_builds).
    SPEED       "speed"        simulated seconds per wall-clock second on the live screen (one of SPEEDS).
    PAUSED      "paused"       True while the live run is paused.
The live screen keeps a few private keys of its own (prefixed "play_", see ui/play.py).
"""
import streamlit as st

VIEWS = ("menu", "missions", "build", "play", "result", "compare", "validation", "model")
SPEEDS = (1, 5, 10, 20, 60)
DEFAULT_SPEED = 10         # a 6-12 minute mission plays in about 36-72 s

VIEW, GAME, SUMMARY, SAVED_RUNS, BEST_STARS = "view", "game", "summary", "saved_runs", "best_stars"
SUMMARY_SAVED, SPEED, PAUSED, BUILD_RUNS = "summary_saved", "speed", "paused", "build_runs"


def init() -> None:
    """Create every key with its default (safe to call on every run)."""
    ss = st.session_state
    ss.setdefault(VIEW, "menu")
    ss.setdefault(GAME, None)
    ss.setdefault(SUMMARY, None)
    ss.setdefault(SUMMARY_SAVED, False)
    ss.setdefault(SAVED_RUNS, [])
    ss.setdefault(BEST_STARS, {})
    ss.setdefault(SPEED, DEFAULT_SPEED)
    ss.setdefault(PAUSED, False)
    ss.setdefault(BUILD_RUNS, [])


def go(view: str) -> None:
    """Switch screens. Use it as a button's on_click callback (Streamlit reruns afterwards), or call
    st.rerun() yourself after it from a script body."""
    if view not in VIEWS:
        raise ValueError(f"Unknown view {view!r}; choose from {VIEWS}")
    st.session_state[VIEW] = view


def saved_runs() -> list:
    """The runs saved for comparison (list of RunSummary dicts, oldest first)."""
    return st.session_state.setdefault(SAVED_RUNS, [])


def save_run(summary, label: str) -> dict:
    """Store a finished run for the Compare screen and return the stored dict."""
    runs = saved_runs()
    record = summary.as_dict() if hasattr(summary, "as_dict") else dict(summary)
    record["label"] = label
    record["saved_id"] = 1 + max((r.get("saved_id", 0) for r in runs), default=0)
    runs.append(record)
    return record


def record_stars(mission_key: str, stars: int) -> None:
    """Remember the best star count for a mission in this browser session."""
    best = st.session_state.setdefault(BEST_STARS, {})
    best[mission_key] = max(int(stars), best.get(mission_key, 0))


def record_build_run(summary) -> dict:
    """Keep a finished Build run (a game.BuildSummary) for the results screen; returns the stored dict."""
    runs = st.session_state.setdefault(BUILD_RUNS, [])
    record = summary.as_dict()
    record["run_id"] = 1 + max((r["run_id"] for r in runs), default=0)
    runs.append(record)
    return record
