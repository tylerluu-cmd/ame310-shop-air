"""The scorecard: the end of a run shown as a full-screen game result.

Everything on this screen is read from the RunSummary that airlab.game.Session.finish() returned
(st.session_state["summary"]): the stars and overall score (none for a failed run), the objectives, each
scoring criterion with its physical quantity, its reference and its 0-100 sub-score (airlab/scoring.py), the cost breakdown
(airlab/costs.py), the mass and energy conservation residuals (airlab/plant.balances) and the warnings that
occurred. Nothing is recomputed here.

Actions: Retry (same equipment and settings, straight back into the run), Change equipment (back to the
build), Next mission or Menu, and Save for comparison (ui.state.save_run, read by the Compare screen). Retry,
the next mission and the menu come again at the foot of the page, under the plots.
"""
import streamlit as st

from airlab import catalog, costs, game, missions

from . import instruments, play, state, theme
from .theme import BG, DANGER, OK, RULE, TEXT, TEXT_DIM, WARN, esc

# How each criterion's reference is described next to its quantity (the references are defined in
# airlab/scoring.py: a fill-time target, the isentropic-compressor benchmark, the operating window between the
# tool's pressure and the highest cut-out, the mission's reference operating cost, and the sag itself).
REFERENCE_WORDS = dict(fill="target", energy="isentropic compressor", stability="operating window",
                       cost="mission reference", prediction="the sag was")
NOT_APPLIED = dict(fill="this run has no fill target", stability="the tool never ran",
                   energy="no air was delivered", prediction="no prediction was made", cost="")
FREE_FILL_NOT_APPLIED = f"the tank started at or above {costs.SERVICE_PRESSURE:.0f} kPa, so there was nothing to fill"

_CSS = """<style>
.sc-top { margin:18px 0 8px; }
.sc-mission { font-size:22px; font-weight:700; margin:0; max-width:70ch; color:var(--sa-dim); }
.sc-head { font-weight:900; font-stretch:85%; font-size:clamp(56px,7vw,104px); line-height:.9; margin:6px 0 18px; }
.sc-line { display:flex; align-items:center; gap:36px; flex-wrap:wrap; }
.sc-stars { display:flex; gap:10px; }
.sc-why { font-size:18px; font-weight:500; line-height:1.4; max-width:60ch; margin:14px 0 0; color:var(--sa-dim); }
.sc-overall { display:flex; align-items:baseline; gap:18px; }
.sc-overall .sa-num { font-size:clamp(90px,10vw,150px); }
.sc-overall .sa-cap { font-size:18px; max-width:26ch; margin:0; }
.sc-h { font-size:30px; font-weight:900; font-stretch:90%; margin:54px 0 18px; }
.sc-crit { display:grid; grid-template-columns:repeat(auto-fill,minmax(520px,1fr)); gap:34px 56px; }
.sc-row { display:flex; gap:26px; align-items:flex-start; }
.sc-score { flex:none; width:112px; display:flex; align-items:flex-start; justify-content:flex-end;
  font-weight:900; font-stretch:85%; font-size:72px; line-height:.85; color:var(--sa-text); }
.sc-score.wide { font-size:60px; font-stretch:75%; }
.sc-row h4 { margin:2px 0 4px !important; padding:0 !important; font-size:21px !important; font-weight:800 !important;
  line-height:1.15; }
.sc-row p { margin:0; font-size:17px; line-height:1.4; font-weight:500; color:var(--sa-dim); }
.sc-row .q { font-size:26px; font-weight:800; line-height:1.1; margin:4px 0 6px; }
.sc-row .f { font-size:16px; margin-top:4px; }
.sc-skip { font-size:16px; font-weight:500; margin-top:22px; color:var(--sa-dim); }
.sc-obj { list-style:none; padding:0; margin:0; }
.sc-obj li { display:flex; gap:14px; align-items:baseline; font-size:19px; font-weight:600; margin:0 0 12px; }
.sc-obj li img { flex:none; transform:translateY(4px); }
.sc-obj li b { font-weight:800; white-space:nowrap; }
.sc-obj li em { font-style:normal; font-weight:600; font-size:16px; color:var(--sa-dim); }
.sc-obj li.failed { color:%(danger)s; }
.sc-money { display:flex; gap:56px; flex-wrap:wrap; align-items:flex-end; }
.sc-note { font-size:15px; line-height:1.45; font-weight:500; max-width:78ch; margin:18px 0 0; color:var(--sa-dim); }
.sc-cols { display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:20px 64px; }
.sc-alarm { font-size:17px; line-height:1.4; margin:0 0 12px; }
.sc-alarm b { font-weight:800; color:%(warn)s; }
.sc-alarm.limit b { color:%(danger)s; }
div[class*="st-key-sc-actions"] [data-testid="stHorizontalBlock"] { gap:16px; flex-wrap:wrap; }
div[class*="st-key-sc-actions"] [data-testid="stColumn"] { width:auto !important; flex:0 0 auto !important; min-width:0; }
div[class*="st-key-sa-instruments"] { margin-top:64px; }
</style>""".replace("%(danger)s", DANGER).replace("%(warn)s", WARN)


def _icon(status: str) -> str:
    """Objective status: an OK disc with a tick (passed), a DANGER disc with a cross (failed), a RULE disc
    with a dash (not finished) or an open ring (pending). Marks are BG on the coloured discs (AA contrast)."""
    if status == "unfinished":
        svg = (f'<svg viewBox="0 0 18 18"><circle cx="9" cy="9" r="9" fill="{RULE}"/>'
               f'<path d="M5 9h8" stroke="{TEXT}" stroke-width="2.6" stroke-linecap="round"/></svg>')
        return theme.svg_image(svg, 22, 22, alt="not finished")
    fill = {"passed": OK, "failed": DANGER}.get(status)
    if fill is None:
        svg = (f'<svg viewBox="0 0 18 18"><circle cx="9" cy="9" r="7.3" fill="none" stroke="{TEXT_DIM}" '
               f'stroke-width="3"/></svg>')
    else:
        mark = (f'<path d="M5 9.5l3 3l5-6" fill="none" stroke="{BG}" stroke-width="2.4" stroke-linecap="round" '
                'stroke-linejoin="round"/>' if status == "passed" else
                f'<path d="M6 6l6 6M12 6l-6 6" stroke="{BG}" stroke-width="2.4" stroke-linecap="round"/>')
        svg = f'<svg viewBox="0 0 18 18"><circle cx="9" cy="9" r="9" fill="{fill}"/>{mark}</svg>'
    return theme.svg_image(svg, 22, 22, alt=status)


def _headline(card: dict, free: bool):
    """The result in a few words, and the rule behind it when the run is not ranked (airlab/scoring.py)."""
    if free:
        return "Run finished", ""
    if not card["completed"]:
        return "Run abandoned", ("The run ended before the mission did, so every objective still open counts as "
                                 "failed. An abandoned run gets no overall score and no stars.")
    if not card["passed"]:
        return "Objectives missed", ("A run that misses an objective gets no overall score and no stars, so it "
                                     "never ranks above a plant that does the job. The criteria below still "
                                     "show how each part of the run rated.")
    return {1: "One star", 2: "Two stars", 3: "Three stars"}[card["stars"]], ""


def _equipment_line(build) -> str:
    """The build in words, e.g. "4.5 g/s (7.9 CFM) compressor, Industrial (η 0.80) grade, ..."."""
    o = {slot: theme.nice_name(opt.name) for slot, opt in build.options().items()}
    cooler = f"{o['cooler']} aftercooler" if build.has_cooler else "no aftercooler"
    return f"{o['size']} compressor, {o['grade']} grade, {cooler}, {o['tank']} tank, {o['wall'].lower()} wall"


def _room_words(mission: dict) -> str:
    """', room 30°C and 95 kPa' when a free-play run used a room other than the missions' (else '')."""
    T, P = mission.get("T_room"), mission.get("P_room")
    if T is None and P is None:
        return ""
    T = game.DEFAULT_ROOM_T if T is None else T
    P = game.DEFAULT_ROOM_P if P is None else P
    return f", room {T - 273.15:.0f}°C and {P:g} kPa"


def _criterion_html(c: dict, ranked: bool) -> str:
    """One criterion: its sub-score, quantity, reference and the share of the score it carries. The share is
    the weight airlab.scoring actually applied (the mission's weights renormalised over the criteria that
    count), so the shares on the screen add up to 100 %."""
    score = round(c["score"])
    unit = c["unit"]
    value = "never reached" if c["value"] is None else theme.fmt_quantity(c["value"], unit)
    ref = theme.fmt_quantity(c["reference"], unit.replace(" swing", ""))
    wide = " wide" if score >= 100 else ""
    return (f'<div class="sc-row"><div class="sc-score{wide}">{score}</div><div>'
            f'<h4>{esc(c["label"])}</h4><div class="q">{esc(value)}</div>'
            f'<p>{REFERENCE_WORDS.get(c["key"], "reference")} {esc(ref)}; '
            f'{c["applied_weight"] * 100:.0f} % of the {"score" if ranked else "score a passing run gets"}</p>'
            f'<p class="f">{esc(c["formula"])}</p></div></div>')


def _within(o: dict) -> bool:
    """The objective's value was inside its target when the run stopped."""
    if o["value"] is None:
        return False
    return o["value"] <= o["target"] if o["sense"] == "<=" else o["value"] >= o["target"]


# Objectives judged on the run's extreme, so their value is labelled "peak" (as on the live screen)
PEAK_METRICS = {"T2_max", "T_max", "peak_start_rate"}


def _objectives_html(objectives: list, completed: bool, mission: dict) -> str:
    """One line per objective, its value right after the label. In an abandoned run a limit that still held
    when the run stopped is shown as not finished (a dash) rather than as broken: the game counts it as
    failed, because the rest of the run could have broken it. An objective measured at the mission's end
    point (for example the settled pressure at 800 kPa) has no value when the run never got there; the
    running stand-in the live screen showed is not presented as its result."""
    goal = {"pressure": f"the tank never reached {theme.fmt_kpa(mission.get('end_target'))}",
            "mass": f"the tank never stored {mission.get('end_target') or 0:.1f} kg"}.get(mission.get("end"),
                                                                                      "not measured")
    rows = []
    for o in objectives:
        status, note = o["status"], ""
        if o["value"] is None or o.get("live"):
            value, note = "", f"<em>not measured: {esc(goal)}</em>" if o.get("live") else ""
        elif o["unit"] == "K":
            value = theme.fmt_celsius(o["value"])
        else:
            value = theme.fmt_quantity(o["value"], o["unit"])
        if value and o["metric"] in PEAK_METRICS:
            value = "peak " + value
        label = o["label"].replace(">=", "≥").replace("<=", "≤")
        if not completed and status == "failed" and o["sense"] == "<=" and not o.get("live") and _within(o):
            status, note = "unfinished", "<em>held until the run stopped; counted as failed</em>"
        rows.append(f'<li class="{status}">{_icon(status)}<span>{esc(label)}</span><b>{esc(value)}</b>{note}</li>')
    return f'<ul class="sc-obj">{"".join(rows)}</ul>'


def _whole_dollars(total: float, parts) -> list:
    """The parts of a total rounded to whole dollars so that they add up to the total as shown (largest
    remainder rounding: each part is off by less than a dollar, and the rounding is display only)."""
    floors = [int(p // 1) for p in parts]
    short = round(total) - sum(floors)
    order = sorted(range(len(parts)), key=lambda i: parts[i] - floors[i], reverse=True)
    for i in order[:max(0, short)]:
        floors[i] += 1
    return floors


def _money_html(summary: dict) -> str:
    a = summary["scorecard"]["annual"]
    electricity = costs.electricity_cost(summary["stats"]["W_c"])
    m = summary["mission"]
    fixed = set(m.get("locked_slots") or ()) == set(catalog.SLOTS)
    # The money spent in the run (summary["spend"]) is $0 when the mission fixes the whole plant, but the
    # yearly equipment charge is the plant's full price (summary["build_price"]) spread over its life, so a
    # fixed plant shows that price. A repair mission shows what the player spent; its yearly charge is also
    # the whole plant's price, which the note below says.
    if fixed:
        first = theme.big_number(theme.fmt_money(summary["build_price"]), "", "equipment, fixed by the mission",
                                 size=56)
    else:
        first = theme.big_number(theme.fmt_money(summary["spend"]), "",
                                 "repair spend" if m.get("starting_build") else "equipment", size=56)
    shown_elec, shown_capital = _whole_dollars(a["total"], (a["electricity"], a["capital"]))
    parts = [first,
             theme.big_number(theme.fmt_money(electricity, cents=True), "", "electricity this run", size=56),
             theme.big_number(theme.fmt_money(a["total"]), "/yr", "operating cost", size=56),
             theme.big_number(theme.fmt_money(shown_elec), "/yr", "of it electricity", size=40),
             theme.big_number(theme.fmt_money(shown_capital), "/yr", "of it paying for the equipment", size=40)]
    k = costs.ASSUMPTIONS
    note = (f"Game rules for the yearly cost, not thermodynamics: the plant serves "
            f"{k['shop_air_demand'] * 1000:.1f} g/s of shop air at {k['service_pressure']:.0f} kPa for "
            f"{k['annual_hours']:,.0f} hours a year, with the compression effectiveness measured in this run "
            f"({a['effectiveness']:.3f}); electricity costs ${k['electricity_price']:.2f}/kWh through a motor of "
            f"efficiency {k['motor_efficiency']:.2f}; the price of the whole plant "
            f"({theme.fmt_money(summary['build_price'])}) is spread evenly over {k['service_life']:.0f} years. "
            f"Electricity this run is the shaft work through the same motor at the same price. The two yearly "
            f"parts are rounded to the dollar so that they add up to the total.")
    return f'<div class="sc-money">{"".join(parts)}</div><p class="sc-note">{esc(note)}</p>'


def _balance_html(b: dict) -> str:
    """The residuals as plain statements, with the exact values small underneath."""
    def line(rel):
        return "balances exactly" if rel == 0 else f"balances to {theme.fmt_sci(rel)} of what moved"
    return ('<div class="sc-cols"><div>'
            + theme.big_number("Mass", "", line(b["mass_rel"]), size=44, label_html=True)
            + f'<p class="sc-note">Residual {theme.fmt_sci(b["mass_res"])} kg: change in stored mass minus '
              '(mass in minus mass out).</p></div><div>'
            + theme.big_number("Energy", "", line(b["energy_rel"]), size=44, label_html=True)
            + f'<p class="sc-note">Residual {theme.fmt_sci(b["energy_res"])} kJ: (work in + enthalpy in) minus '
              '(change in internal energy + heat out + enthalpy out).</p></div></div>')


def _alarms_html(log: list) -> str:
    if not log:
        return '<p class="sc-alarm">None. The plant stayed inside every limit.</p>'
    rows = []
    for a in sorted(log, key=lambda e: e["first_seen"]):
        kind = "limit" if a["level"] == "limit" else "forecast"
        times = "once" if a["occurrences"] == 1 else f'{a["occurrences"]} times'
        rows.append(f'<p class="sc-alarm {kind}"><b>{esc(a["title"])}</b> ({"limit" if kind == "limit" else "advice"}), '
                    f'first at {theme.fmt_clock(a["first_seen"])}, {times}, '
                    f'{theme.fmt_clock(a["duration"])} in total.</p>')
    return "".join(rows)


# --------------------------------------------------------------------------- actions
def _retry() -> None:
    session = st.session_state[state.GAME]
    session.reset()
    play.prepare(session)
    session.start()
    state.go("play")


def _change_equipment() -> None:
    session = st.session_state[state.GAME]
    session.reset()
    play.prepare(session)
    state.go("play")


def _next_mission(key: str) -> None:
    ss = st.session_state
    ss[state.GAME] = game.new_mission(key)
    ss[state.SUMMARY] = None
    play.prepare(ss[state.GAME])
    state.go("play")


def _save(label: str) -> None:
    ss = st.session_state
    record = state.save_run(ss[state.SUMMARY], label)
    op = ss[state.GAME].operator          # the switch band as it was set when the run ended
    record["operator"] = dict(P_low=float(op["P_low"]), P_high=float(op["P_high"]))
    ss[state.SUMMARY_SAVED] = True


def _next_key(key: str):
    keys = list(missions.MISSIONS)
    return keys[keys.index(key) + 1] if key in keys and keys.index(key) + 1 < len(keys) else None


def render() -> None:
    """Draw the scorecard for st.session_state["summary"] (app.py guarantees it is set)."""
    ss = st.session_state
    summary_obj, session = ss[state.SUMMARY], ss[state.GAME]
    summary = summary_obj.as_dict()
    card, mission = summary["scorecard"], summary["mission"]
    free = session.mission.free
    st.html(_CSS)
    theme.back_to_menu("result-back")

    equipment = _equipment_line(session.build) + _room_words(mission)
    stars = "" if free else f'<div class="sc-stars">{theme.stars_svg(card["stars"], 64)}</div>'
    head, why = _headline(card, free)
    why_html = f'<p class="sc-why">{esc(why)}</p>' if why else ""
    if card["overall"] is None:       # failed or abandoned: no overall score is shown (airlab/scoring.py)
        overall = ""
    else:
        overall = (f'<div class="sc-overall"><span class="sa-num">{card["overall"]:.0f}<small>/100</small></span>'
                   '<span class="sa-cap">overall score, the weighted mean of the criteria below</span></div>')
    st.html('<div class="sc-top">'
            f'<p class="sc-mission">{esc(mission["title"])}: {esc(equipment)}</p>'
            f'<h1 class="sc-head">{head}</h1>'
            f'<div class="sc-line">{stars}{overall}</div>'
            f'{why_html}</div>')

    with st.container(key="sc-actions"):
        cols = st.columns(4)
        with cols[0]:
            theme.button("Retry", key="sc-retry", tone="ink", on_click=_retry)
        with cols[1]:
            fixed = set(session.mission.locked_slots) == set(catalog.SLOTS)
            theme.button("Change settings" if fixed else "Change equipment", key="sc-change", tone="cream",
                         on_click=_change_equipment)
        with cols[2]:
            nxt = None if free else _next_key(mission["key"])
            if nxt:
                theme.button(f"Next: {missions.MISSIONS[nxt].title}", key="sc-next", tone="cream",
                             on_click=_next_mission, args=(nxt,))
            else:          # the cream Menu pill at the top already leads back to the title screen
                theme.button("Missions", key="sc-missions", tone="cream", on_click=state.go, args=("missions",))
        with cols[3]:
            n = 1 + max((r.get("saved_id", 0) for r in state.saved_runs()), default=0)
            op = session.operator
            result = "not ranked" if card["overall"] is None else f"{card['overall']:.0f}/100"
            label = (f"Run {n}: {result}, switch {op['P_low']:.0f} to {op['P_high']:.0f} kPa, "
                     f"{mission['title']}, {equipment}")
            saved = ss[state.SUMMARY_SAVED]
            theme.button("Saved for comparison" if saved else "Save for comparison", key="sc-save", tone="cream",
                         on_click=_save, args=(label,), disabled=saved)

    if card["objectives"]:          # first: whether the run did the job decides everything else
        st.html('<h2 class="sc-h">Objectives</h2>' + _objectives_html(card["objectives"], card["completed"], mission))
    used = [c for c in card["criteria"] if c["score"] is not None and c["weight"] > 0]
    skipped = [c for c in card["criteria"] if c["score"] is None and c["weight"] > 0]
    def why_not(c):
        return FREE_FILL_NOT_APPLIED if free and c["key"] == "fill" else NOT_APPLIED.get(c["key"], "")
    skip_html = "".join(f'<p class="sc-skip">{esc(c["label"])} does not count: {esc(why_not(c))}.</p>'
                        for c in skipped)
    title = "How it scored" if card["overall"] is not None else "How each criterion rated"
    st.html(f'<h2 class="sc-h">{title}</h2><div class="sc-crit">'
            + "".join(_criterion_html(c, card["overall"] is not None) for c in used) + "</div>" + skip_html)

    st.html('<h2 class="sc-h">Money</h2>' + _money_html(summary))
    st.html('<div class="sc-cols"><div><h2 class="sc-h">Conservation check</h2>' + _balance_html(card["balances"])
            + '</div><div><h2 class="sc-h">Warnings during the run</h2>' + _alarms_html(summary["alarm_log"])
            + "</div></div>")

    with st.container(key="sa-instruments"):
        instruments.render(session)

    # the way onward again at the foot of the page, for a player who has scrolled through the plots
    st.html('<h2 class="sc-h">What next</h2>')
    with st.container(key="sc-actions-foot"):
        cols = st.columns(3)
        with cols[0]:
            theme.button("Retry", key="sc-retry-foot", tone="ink", on_click=_retry)
        with cols[1]:
            if nxt:
                theme.button(f"Next: {missions.MISSIONS[nxt].title}", key="sc-next-foot", tone="cream",
                             on_click=_next_mission, args=(nxt,))
            else:
                theme.button("Missions", key="sc-missions-foot", tone="cream", on_click=state.go, args=("missions",))
        with cols[2]:
            theme.back_to_menu("result-back-foot")
