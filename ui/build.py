"""Build mode's own screens: the rule before the build, and the results after the run.

The plant itself is assembled and run on the live scene (ui/play.py with a game.BuildSession; the parts it sells
are ui/build_parts.py's). This module draws the two screens around it:

    render_rule()     "Build" from the menu: the player picks the rule, one of the preset budgets
                      (catalog.BUILD_BUDGETS), an amount of their own (within catalog.BUILD_BUDGET_RANGE) or no
                      limit, and goes to the shop floor. A plan already being built is kept.
    render_result()   after End run or the time limit: the run's engineering measures (game.build_measures, in
                      BuildSummary.measures), what the player's choices changed against the standard plant run
                      the same way (game.compare_to_standard) and against their previous Build run
                      (game.compare_builds), and the way onward: build again, keep the run, open Compare.

Nothing physical is computed here: every number comes from the BuildSummary or from those two functions; this
module only formats it. There is no pass or fail in Build mode, so the results show no score and no stars.
"""
import streamlit as st

from airlab import alarms, catalog, costs, game
from airlab.catalog import Plan

from . import instruments, state, theme
from .theme import BG, COOL, DANGER, RULE, SURFACE, TEXT, TEXT_DIM, WARN, esc

CUSTOM = "build_custom"          # session_state: the amount of the player's own budget, $
CUSTOM_DEFAULT = 3000.0
CUSTOM_STEPS = (-500.0, -100.0, 100.0, 500.0)
COMPARED = "build_compared"      # session_state: {run_id: (standard comparison, previous comparison, error)}
KEPT = "build_kept"              # session_state: run_ids kept for the Compare screen

# The style of changes_html, shared with the Compare screen, which shows the same comparison.
_CHANGES_RULES = """
.bd-note { font-size:16px; line-height:1.45; font-weight:500; max-width:80ch; margin:16px 0 0; color:{TEXT_DIM}; }
.bd-pairs { display:grid; grid-template-columns:repeat(auto-fill,minmax(380px,1fr)); gap:30px 48px; }
.bd-pair h4 { margin:0 0 10px !important; padding:0 !important; font-size:19px !important; font-weight:800 !important; }
.bd-pair .row { display:flex; gap:12px; align-items:baseline; flex-wrap:nowrap; white-space:nowrap; }
.bd-pair .v { font-weight:900; font-stretch:85%; font-size:36px; line-height:1; }
.bd-pair .v.was { color:{TEXT_DIM}; font-size:26px; }
.bd-pair .arrow { font-size:24px; font-weight:800; color:{TEXT_DIM}; }
.bd-pair .d { display:block; font-size:16px; font-weight:700; margin-top:8px; color:{TEXT_DIM}; }
.bd-parts { list-style:none; padding:0 !important; margin:0 0 30px !important; }
.bd-parts li { font-size:18px; font-weight:600; line-height:1.4; margin:0 0 8px !important; padding:0 !important; }
.bd-parts li span { color:{TEXT_DIM}; font-weight:500; }
.bd-rest { display:grid; grid-template-columns:minmax(260px,2fr) 1fr 1fr 1fr; column-gap:22px; row-gap:2px;
  font-size:17px; max-width:1100px; margin-top:26px; }
.bd-rest span { padding:6px 0; }
.bd-rest .hd { font-size:15px; font-weight:700; color:{TEXT_DIM}; }
.bd-rest .lab { font-weight:600; }
.bd-rest .v { font-weight:800; white-space:nowrap; }
.bd-rest .d { font-weight:600; white-space:nowrap; color:{TEXT_DIM}; }
"""
_PAGE_RULES = """
.bd-lead { font-size:19px; font-weight:500; line-height:1.4; max-width:70ch; margin:-12px 0 26px; color:{TEXT_DIM}; }
.bd-tile { border-radius:26px; padding:20px 22px 22px; height:136px; box-sizing:border-box; display:flex;
  flex-direction:column; background:{SURFACE}; color:{TEXT}; transition:transform .1s ease; }
.bd-tile .n { font-weight:900; font-stretch:82%; font-size:clamp(44px,4.6vw,66px); line-height:.9; white-space:nowrap; }
.bd-tile .c { font-size:17px; font-weight:600; line-height:1.35; margin-top:auto; padding-top:6px; color:{TEXT_DIM}; }
.bd-tile.ink { background:{TEXT}; color:{BG}; }
.bd-tile.ink .c { color:{BG}; }
/* Each tile's real button carries no look of its own: its ::after is stretched over the whole tile. The
   wrappers between the tile and the button are made static, so the tile is the containing block and a click
   anywhere on the tile presses the button (the pattern of the mission stations, ui/menu.py). */
div[class*="st-key-bd-rule-"] { position:relative; }
div[class*="st-key-bd-rule-"] div[class*="st-key-bd-go-"], div[class*="st-key-bd-rule-"] div[class*="st-key-bd-btn-"],
div[class*="st-key-bd-rule-"] [data-testid="stButton"],
div[class*="st-key-bd-rule-"] [data-testid="stButton"] > * { position:static !important; }
div[class*="st-key-bd-rule-"] div[class*="st-key-bd-go-"] { height:0; overflow:visible; gap:0; margin:0; }
div[class*="st-key-bd-rule-"] [data-testid="stButton"] button { position:static !important; height:0; min-height:0;
  padding:0; font-size:0; background:transparent !important; color:transparent; cursor:pointer; }
div[class*="st-key-bd-rule-"] [data-testid="stButton"] button p { font-size:0; }
div[class*="st-key-bd-rule-"] [data-testid="stButton"] button::after { content:""; position:absolute; inset:0;
  border-radius:26px; z-index:3; cursor:pointer; }
div[class*="st-key-bd-rule-"]:hover .bd-tile { transform:translateY(-3px); }
div[class*="st-key-bd-rule-"]:has(button:focus-visible) .bd-tile { outline:3px solid {COOL}; outline-offset:4px; }
div[class*="st-key-bd-own"] { margin-top:4px; }
div[class*="st-key-bd-own"] [data-testid="stHorizontalBlock"] { gap:12px; align-items:center; flex-wrap:wrap; }
div[class*="st-key-bd-own"] [data-testid="stColumn"] { width:auto !important; flex:0 0 auto !important; min-width:0; }
.bd-own-n { font-weight:900; font-stretch:82%; font-size:56px; line-height:1; min-width:4.2ch; text-align:center; }
.bd-h { font-size:30px; font-weight:900; font-stretch:90%; margin:44px 0 16px; }
.bd-std { font-size:18px; font-weight:600; line-height:1.45; max-width:76ch; margin:30px 0 0; }
.bd-top { margin:14px 0 6px; }
.bd-plan { font-size:21px; font-weight:700; margin:0; max-width:80ch; line-height:1.35; color:{TEXT_DIM}; }
.bd-head { font-weight:900; font-stretch:85%; font-size:clamp(52px,6.4vw,96px); line-height:.9; margin:8px 0 14px; }
.bd-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(270px,1fr)); gap:34px 48px; }
.bd-grid .sa-num small { white-space:nowrap; }
.bd-tools { display:grid; grid-template-columns:repeat(auto-fill,minmax(330px,1fr)); gap:26px 48px; margin-top:8px; }
.bd-tool h4 { margin:0 0 6px !important; padding:0 !important; font-size:21px !important; font-weight:800 !important; }
.bd-tool p { margin:0; font-size:17px; line-height:1.45; font-weight:500; color:{TEXT_DIM}; }
.bd-tool p b { color:{TEXT}; font-weight:800; }
.bd-money { display:flex; gap:54px; flex-wrap:wrap; align-items:flex-end; }
.bd-money.top { align-items:flex-start; }
.bd-alarm { font-size:17px; line-height:1.4; margin:0 0 12px; }
.bd-alarm b { font-weight:800; color:{WARN}; }
.bd-alarm.limit b { color:{DANGER}; }
div[class*="st-key-bd-actions"] [data-testid="stHorizontalBlock"] { gap:16px; flex-wrap:wrap; }
div[class*="st-key-bd-actions"] [data-testid="stColumn"] { width:auto !important; flex:0 0 auto !important; min-width:0; }
div[class*="st-key-sa-instruments"] { margin-top:64px; }
"""


def _styled(rules: str) -> str:
    """A <style> element from rules written with palette names in braces ({TEXT}, {SURFACE}, ...)."""
    for name, value in dict(TEXT=TEXT, TEXT_DIM=TEXT_DIM, BG=BG, SURFACE=SURFACE, COOL=COOL, DANGER=DANGER,
                            WARN=WARN, RULE=RULE).items():
        rules = rules.replace("{" + name + "}", value)
    return f"<style>{rules}</style>"


CHANGES_CSS = _styled(_CHANGES_RULES)
_CSS = _styled(_PAGE_RULES + _CHANGES_RULES)


# --------------------------------------------------------------------------- plans in words
def tanks_words(tanks) -> str:
    """'200 L bare steel + 100 L finned, fan-cooled' for a plan's tank list."""
    return " + ".join(f"{catalog.option('tank', t).name} {catalog.option('wall', w).name.lower()}" for t, w in tanks)


def _lower_first(name: str) -> str:
    """'Standard (exit 50°C)' -> 'standard (exit 50°C)' (only the first letter, so units keep their case)."""
    return name[:1].lower() + name[1:]


def _upper_first(name: str) -> str:
    """'run A' -> 'Run A' (only the first letter, unlike str.capitalize)."""
    return name[:1].upper() + name[1:]


def plan_words(plan: Plan) -> str:
    """The whole plan in one line, along the air's path."""
    size, grade = catalog.option("size", plan.size), catalog.option("grade", plan.grade)
    parts = [f"{size.name.split(' (')[0]} compressor, {theme.nice_name(grade.name)}"]
    if plan.stages == 2:
        ic = next(o for o in catalog.INTERCOOLER_OPTIONS if o.key == plan.intercooler)
        parts.append("two stages, " + ("no intercooler" if ic.key == "none" else
                                       f"{_lower_first(theme.nice_name(ic.name))} intercooler"))
    ac = catalog.option("cooler", plan.aftercooler)
    parts.append("no aftercooler" if ac.key == "none" else f"{_lower_first(theme.nice_name(ac.name))} aftercooler")
    parts.append(tanks_words(plan.tanks))
    if plan.regulator:
        parts.append("regulator")
    parts.append(", ".join(t.name.lower() for t in plan.tool_types()))
    return "; ".join(parts)


def budget_words(budget) -> str:
    return "no budget limit" if budget is None else f"{theme.fmt_money(budget)} budget"


# --------------------------------------------------------------------------- the rule screen
def _current_plan():
    """The plan the player is building now (kept when they come back to change the rule), else None."""
    g = st.session_state.get(state.GAME)
    return g.build if isinstance(g, game.BuildSession) and g.phase == "build" else None


def _go_build(budget) -> None:
    """Button callback: a Build session under `budget` ($ or None), on the plan being built or the standard
    plant, then the live screen."""
    from . import play                    # play imports this module for its "rule" event
    ss = st.session_state
    old = ss.get(state.GAME)
    keep = isinstance(old, game.BuildSession) and old.phase == "build"
    session = game.new_build(old.build if keep else None, budget,
                             **({} if not keep else dict(time_limit=old.mission.time_limit, T_room=old.mission.T_room,
                                                          P_room=old.mission.P_room,
                                                          initial_P=old.mission.initial_P)))
    if keep:
        session.set_controls(**old.operator)
    ss[state.GAME] = session
    ss[state.SUMMARY] = None
    play.prepare(session)
    state.go("play")


def _step_custom(delta: float) -> None:
    lo, hi = catalog.BUILD_BUDGET_RANGE
    ss = st.session_state
    ss[CUSTOM] = min(hi, max(lo, ss.get(CUSTOM, CUSTOM_DEFAULT) + delta))


def _rule_tile(key: str, number: str, caption: str, budget, primary=False) -> None:
    with st.container(key=f"bd-rule-{key}"):
        st.html(f'<div class="bd-tile{" ink" if primary else ""}"><span class="n">{esc(number)}</span>'
                f'<span class="c">{esc(caption)}</span></div>')
        with st.container(key=f"bd-go-{key}"):
            st.button(f"Build with {number}" if budget is not None else "Build with no limit",
                      key=f"bd-btn-{key}", on_click=_go_build, args=(budget,))


def render_rule() -> None:
    """The Build screen: choose the budget rule, then build on the shop floor."""
    ss = st.session_state
    st.html(_CSS)
    theme.back_to_menu("build-back")
    keep = _current_plan()
    theme.page_header("Build", "Pick the rule, then put your plant together on the shop floor and run it.")
    std = catalog.STANDARD_PLAN
    start_words = (f"You keep the plant you were building ({theme.fmt_money(keep.price())})." if keep is not None
                   else f"You start from the standard plant, {theme.fmt_money(std.price())}: "
                        f"{plan_words(std)}.")
    st.html(f'<p class="bd-lead">{esc(start_words)} A budget caps what the plant may cost.</p>')
    start_price = (keep or std).price()
    cols = st.columns(len(catalog.BUILD_BUDGETS) + 1, gap="medium")
    for col, budget in zip(cols, catalog.BUILD_BUDGETS):
        with col:
            fits = "fits" if start_price <= budget else "does not fit"
            _rule_tile(f"{budget:.0f}", theme.fmt_money(budget), f"budget: your {theme.fmt_money(start_price)} "
                       f"plant {fits}", budget)
    with cols[-1]:
        _rule_tile("none", "No limit", "fit any plant", None, primary=True)

    lo, hi = catalog.BUILD_BUDGET_RANGE
    own = ss.setdefault(CUSTOM, CUSTOM_DEFAULT)
    st.html(f'<h2 class="bd-h">Your own amount</h2><p class="bd-note" style="margin-top:-6px">Any budget from '
            f'{theme.fmt_money(lo)} to {theme.fmt_money(hi)}, in steps of $100.</p>')
    with st.container(key="bd-own"):
        cols = st.columns(len(CUSTOM_STEPS) + 2)
        for i, step in enumerate(CUSTOM_STEPS[:2]):
            with cols[i]:
                theme.button(f"−{theme.fmt_money(-step)}", key=f"bd-own-{i}", tone="cream", on_click=_step_custom,
                             args=(step,), disabled=own + step < lo)
        with cols[2]:
            st.html(f'<div class="bd-own-n">{esc(theme.fmt_money(own))}</div>')
        for i, step in enumerate(CUSTOM_STEPS[2:], start=2):
            with cols[i + 1]:
                theme.button(f"+{theme.fmt_money(step)}", key=f"bd-own-{i}", tone="cream", on_click=_step_custom,
                             args=(step,), disabled=own + step > hi)
        with cols[-1]:
            theme.button(f"Build with {theme.fmt_money(own)}", key="bd-own-go", tone="ink", on_click=_go_build,
                         args=(own,))
    st.html('<p class="bd-std">On the floor, click a part to change it and a dashed outline to add one: a second '
            'compression stage with an intercooler, an aftercooler, a second tank, a regulator, up to three tools. '
            'The price is checked against the budget before the run can start.</p>'
            '<p class="bd-note">Prices, tool demands and budgets are game rules, not market data.</p>')


# --------------------------------------------------------------------------- formatting the measures
def fmt(x, unit: str) -> str:
    """A Build measure in its engine unit, for the player (temperatures in °C, fractions in %)."""
    if x is None:
        return "-"
    if unit == "K":
        return theme.fmt_celsius(x)
    if unit == "-":
        return f"{x * 100:.0f} %" if abs(x) >= 1e-12 or x == 0 else "0 %"
    if unit == "s":
        return f"{x:,.0f} s"
    if unit == "kJ/kg":
        return f"{x:,.1f} kJ/kg"
    if unit == "kJ":
        return f"{x:,.0f} kJ"
    if unit == "kg":
        return f"{x:,.2f} kg"
    if unit == "$":
        return theme.fmt_money(x)
    if unit == "":
        return f"{x:,.0f}"
    return theme.fmt_quantity(x, unit)


_DECIMALS = {"s": 0, "kJ/kg": 1, "kJ": 0, "kg": 2, "$": 0, "": 0}     # as fmt() prints each unit


def _shown(x: float, unit: str) -> float:
    """x rounded as fmt() shows it (°C for K, whole percent for fractions), so that a difference taken between
    two shown values agrees with the arithmetic a reader does on them."""
    if unit == "K":
        return round(x - 273.15)
    if unit == "-":
        return round(x * 100.0)
    if unit.startswith("$"):
        return round(x)
    return round(x, _DECIMALS.get(unit, theme.UNIT_DECIMALS.get(unit, 0)))


def fmt_diff(row: dict) -> str:
    """b − a of a compare_builds metric with its sign (temperature differences in °C, fractions in points),
    taken between the values as they are shown: $774 → $756 reads −$18, not the −$17 of the unrounded
    773.57 → 756.43."""
    if row["diff"] is None:
        return "-"
    unit = row["unit"]
    if fmt(row["a"], unit) == fmt(row["b"], unit):
        return "same"
    d = _shown(row["b"], unit) - _shown(row["a"], unit)      # °C for K, percentage points for fractions
    sign = "+" if d > 0 else "−"
    if unit == "K":
        body = f"{abs(d):,.0f}°C"
    elif unit == "-":
        body = f"{abs(d):.0f} points"
    else:
        body = fmt(abs(d), unit)
    rel = row.get("rel")
    extra = f" ({'+' if rel > 0 else '−'}{abs(rel) * 100:.0f} %)" if rel is not None and unit != "-" and \
        abs(rel) >= 0.005 else ""
    return f"{sign}{body}{extra}"


RESIDUALS = ("mass_residual_rel", "energy_residual_rel")


def _metric_value(row: dict, side: str) -> str:
    v = row[side]
    if v is None and row["key"] != "t_first_cutout":
        return "none"                    # the plant has no such part (a second stage)
    if row["key"] in RESIDUALS:
        return theme.fmt_sci(v)
    if row["key"] == "t_first_cutout" and v is None:
        return "never"
    return esc(fmt(v, row["unit"]))


# --------------------------------------------------------------------------- the results screen
def _numbers_html(m: dict) -> str:
    """The run's headline measures as big numbers (BuildSummary.measures)."""
    big = theme.big_number
    cut = m["t_first_cutout"]
    cells = [big(f"{cut:,.0f}" if cut is not None else "never", "s" if cut is not None else "",
                 "until the switch first stopped the compressor" if cut is not None
                 else "the switch never stopped the compressor", size=60),
             big(f"{m['energy_per_kg']:,.1f}" if m["energy_per_kg"] is not None else "-", "kJ/kg",
                 "shaft work per kg the compressor delivered", size=60)]
    for i, T in enumerate(m["T2_max_stages"], start=1):
        stage = f"stage {i}" if len(m["T2_max_stages"]) > 1 else "the compressor"
        hot = T > alarms.DISCHARGE_T_LIMIT
        cells.append(big(theme.fmt_celsius(T), "", f"hottest discharge of {stage}"
                         + (f", over the {theme.fmt_celsius(alarms.DISCHARGE_T_LIMIT)} limit" if hot else ""),
                         size=60, color=DANGER if hot else TEXT))
    if m["P_min_supply"] is not None:
        cells.append(big(f"{m['P_min_supply']:,.0f}", "kPa", "lowest pressure at the tools while one was open",
                         size=60))
        cells.append(big(fmt(m["supplied_fraction"], "-"), "", "of the tools' open time at their pressure", size=60))
    else:
        cells.append(big("-", "", "no tool was opened, so the pressure at the tools was not measured", size=60))
    cells.append(big(f"{m['starts']:,d}", "", "compressor start" if m["starts"] == 1 else "compressor starts",
                     size=60))
    return f'<div class="bd-grid">{"".join(cells)}</div>'


def _tools_html(m: dict) -> str:
    rows = []
    for t in m["tools"]:
        P = "never opened" if t["P_min_supply"] is None else f"lowest pressure while open <b>{t['P_min_supply']:,.0f} kPa</b>"
        rows.append(f'<div class="bd-tool"><h4>Tool {t["index"]}: {esc(t["name"])}</h4>'
                    f'<p>needs {t["demand"] * 1000:.1f} g/s at {t["P_min"]:,.0f} kPa</p>'
                    f'<p>open <b>{theme.fmt_clock(t["t_open"])}</b>, starved <b>{theme.fmt_clock(t["t_starved"])}</b>, '
                    f'used <b>{t["m_used"]:,.2f} kg</b></p><p>{P}</p></div>')
    return f'<div class="bd-tools">{"".join(rows)}</div>'


def _money_html(m: dict) -> str:
    from .result import _whole_dollars           # the scorecard's rounding rule for the yearly split
    elec, equip = _whole_dollars(m["annual_total"], (m["annual_electricity"], m["annual_equipment"]))
    budget = "no budget limit" if m["budget"] is None else f"of a {theme.fmt_money(m['budget'])} budget"
    cells = [theme.big_number(theme.fmt_money(m["price"]), "", f"equipment, {budget}", size=56),
             theme.big_number(theme.fmt_money(m["annual_total"]), "/yr", "yearly cost", size=56),
             theme.big_number(theme.fmt_money(equip), "/yr", "of it paying for the equipment", size=40),
             theme.big_number(theme.fmt_money(elec), "/yr", "of it electricity", size=40),
             theme.big_number(theme.fmt_money(m["run_electricity"], cents=True) if m["run_electricity"] >= 0.005
                              else "under 1 cent", "", "of electricity this run", size=40)]
    k = costs.ASSUMPTIONS
    note = (f"Game rules for the yearly cost, not thermodynamics: {k['shop_air_demand'] * 1000:.1f} g/s of shop air "
            f"at {k['service_pressure']:.0f} kPa for {k['annual_hours']:,.0f} hours a year at the compression "
            f"effectiveness measured in this run, electricity at ${k['electricity_price']:.2f}/kWh through a motor "
            f"of efficiency {k['motor_efficiency']:.2f}, and the plant's price spread over {k['service_life']:.0f} "
            f"years. The two yearly parts are rounded to the dollar so that they add up to the total.")
    return f'<div class="bd-money">{"".join(cells)}</div><p class="bd-note">{esc(note)}</p>'


def _warnings_html(m: dict) -> str:
    if not m["warnings"]:
        return '<p class="bd-alarm">None. The plant stayed inside every limit.</p>'
    out = []
    for a in sorted(m["warnings"], key=lambda e: e["first_seen"]):
        title = a["title"]
        if a["id"] == "tool_starved" and len(m["tools"]) > 1:      # named as the live scene names it
            title = "Tool 1 starved"
        times = "once" if a["occurrences"] == 1 else f'{a["occurrences"]} times'
        out.append(f'<p class="bd-alarm {a["level"]}"><b>{esc(title)}</b> '
                   f'({"limit" if a["level"] == "limit" else "forecast"}), first at {theme.fmt_clock(a["first_seen"])}, '
                   f'{times}, {theme.fmt_clock(a["duration"])} in total.</p>')
    return "".join(out)


def _balance_html(m: dict) -> str:
    def line(rel):
        return "balances exactly" if rel == 0 else f"balances to {theme.fmt_sci(rel)} of what moved"
    return ('<div class="bd-money top"><div>'
            + theme.big_number("Mass", "", line(m["mass_residual_rel"]), size=44, label_html=True)
            + f'<p class="bd-note">Residual {theme.fmt_sci(m["mass_residual"])} kg.</p></div><div>'
            + theme.big_number("Energy", "", line(m["energy_residual_rel"]), size=44, label_html=True)
            + f'<p class="bd-note">Residual {theme.fmt_sci(m["energy_residual"])} kJ: work and enthalpy in, minus '
              'the change in internal energy, the heat removed by the coolers, the heat lost from the tank and the '
              'enthalpy carried out.</p></div></div>')


# The measures shown big when two runs are compared, in this order (keys of game.BUILD_METRICS).
PAIRS = ("t_first_cutout", "energy_per_kg", "T2_max_1", "T2_max_2", "P_min_supply", "t_starved", "starts",
         "annual_total")
PART_NAMES = dict(size="compressor", grade="grade", stages="stages", intercooler="intercooler",
                  aftercooler="aftercooler", tanks="tanks", regulator="regulator", tools="tools")


def _part_value(part: str, value) -> str:
    if value is None:
        return "none"
    if part == "size":
        return catalog.option("size", value).name.split(" (")[0]
    if part == "grade":
        return theme.nice_name(catalog.option("grade", value).name)
    if part == "stages":
        return "one" if value == 1 else "two"
    if part == "intercooler":
        return theme.nice_name(next(o.name for o in catalog.INTERCOOLER_OPTIONS if o.key == value))
    if part == "aftercooler":
        return theme.nice_name(catalog.option("cooler", value).name)
    if part == "tanks":
        return tanks_words(value)
    if part == "regulator":
        return "fitted" if value else "none"
    return ", ".join(catalog.tool_type(k).name for k in value)


def _dollar_split(rows: dict) -> dict:
    """The rows with each side's yearly equipment and electricity replaced by the whole-dollar split that the
    Money block shows (result._whole_dollars), so that the two parts add up to the yearly total on both sides.
    Display only: the measures themselves are not changed."""
    from .result import _whole_dollars
    keys = ("annual_electricity", "annual_equipment")
    if "annual_total" not in rows or any(k not in rows for k in keys):
        return rows
    rows = {k: dict(r) for k, r in rows.items()}
    for side in ("a", "b"):
        total, parts = rows["annual_total"][side], [rows[k][side] for k in keys]
        if total is None or None in parts:
            continue
        for k, whole in zip(keys, _whole_dollars(total, parts)):
            rows[k][side] = float(whole)
    for k in keys:
        r = rows[k]
        if r["a"] is not None and r["b"] is not None:
            r["diff"] = r["b"] - r["a"]
            r["rel"] = r["diff"] / abs(r["a"]) if r["a"] else None
    return rows


def changes_html(cmp: dict, a_name: str, b_name: str) -> str:
    """One compare_builds result: the parts that differ, the headline measures as pairs, every other measure
    that differs as a short list. a is the reference run, b this run (diff = b − a)."""
    parts = "".join(f'<li>{esc(PART_NAMES[p["part"]].capitalize())}: <span>{esc(_part_value(p["part"], p["a"]))}'
                    f'</span> → {esc(_part_value(p["part"], p["b"]))}</li>' for p in cmp["parts"])
    parts_html = (f'<ul class="bd-parts">{parts}</ul>' if parts else
                  f'<p class="bd-note" style="margin:0 0 24px">Same plant as the {esc(a_name)}; the runs differ only in '
                  f'how they were operated or in their conditions.</p>')
    rows = _dollar_split({r["key"]: r for r in cmp["metrics"]})
    pairs = []
    for key in PAIRS:
        r = rows.get(key)
        if r is None or (r["a"] is None and r["b"] is None):
            continue
        pairs.append(f'<div class="bd-pair"><h4>{esc(r["label"])}</h4><div class="row">'
                     f'<span class="v was">{_metric_value(r, "a")}</span><span class="arrow">→</span>'
                     f'<span class="v">{_metric_value(r, "b")}</span></div>'
                     + (f'<span class="d">{esc(a_name)} → {esc(b_name)}: {esc(fmt_diff(r))}</span>'
                        if r["diff"] is not None else "") + '</div>')
    rest = [r for k, r in rows.items() if k not in PAIRS and _metric_value(r, "a") != _metric_value(r, "b")]
    rest_html = ""
    if rest:
        cells = [f'<span class="hd"></span><span class="hd">{esc(_upper_first(a_name))}</span>'
                 f'<span class="hd">{esc(_upper_first(b_name))}</span><span class="hd">Change</span>']
        for r in rest:
            cells.append(f'<span class="lab">{esc(r["label"])}</span><span class="v">{_metric_value(r, "a")}</span>'
                         f'<span class="v">{_metric_value(r, "b")}</span>'
                         f'<span class="d">{"-" if r["key"] in RESIDUALS else esc(fmt_diff(r))}</span>')
        rest_html = f'<div class="bd-rest">{"".join(cells)}</div>'
    return parts_html + f'<div class="bd-pairs">{"".join(pairs)}</div>' + rest_html


def _comparisons(run: dict, previous):
    """compare_to_standard and compare_builds for a stored run, computed once per run (the standard plant is
    simulated for the whole run, a few seconds)."""
    done = st.session_state.setdefault(COMPARED, {})
    if run["run_id"] not in done:
        std = prev = err = None
        try:
            std = game.compare_to_standard(run)
            prev = game.compare_builds(previous, run) if previous is not None else None
        except game.GameError as e:
            err = str(e)
        done[run["run_id"]] = (std, prev, err)
    return done[run["run_id"]]


def _build_again() -> None:
    """A new Build session with the same plan, rule, conditions and operator settings, at its build phase."""
    from . import play
    ss = st.session_state
    old = ss[state.GAME]
    m = old.mission
    session = game.new_build(old.build, old.budget, time_limit=m.time_limit, T_room=m.T_room, P_room=m.P_room,
                             initial_P=m.initial_P)
    session.set_controls(**old.operator)
    ss[state.GAME] = session
    ss[state.SUMMARY] = None
    play.prepare(session)
    state.go("play")


def _keep(run: dict) -> None:
    n = 1 + max((r.get("saved_id", 0) for r in state.saved_runs()), default=0)
    plan = Plan.from_dict(run["plan"])
    record = state.save_run(dict(run), f"Run {n}: Build, {budget_words(run['budget'])}, {plan_words(plan)}")
    op = st.session_state[state.GAME].operator          # the switch band as it was set when the run ended
    record["operator"] = dict(P_low=float(op["P_low"]), P_high=float(op["P_high"]))
    st.session_state.setdefault(KEPT, set()).add(run["run_id"])


def _open_compare() -> None:
    st.session_state["cp-mode"] = "saved"
    state.go("compare")


def _actions(run: dict, key: str) -> None:
    kept = run["run_id"] in st.session_state.get(KEPT, set())
    with st.container(key=key):
        cols = st.columns(3)
        with cols[0]:
            theme.button("Build again", key=f"{key}-again", tone="ink", on_click=_build_again)
        with cols[1]:
            theme.button("Saved for comparison" if kept else "Save for comparison", key=f"{key}-keep", tone="cream",
                         on_click=_keep, args=(run,), disabled=kept)
        with cols[2]:
            theme.button("Open Compare", key=f"{key}-compare", tone="cream", on_click=_open_compare)


def render_result() -> None:
    """The results of the Build run in st.session_state["summary"] (app.py guarantees a BuildSummary)."""
    ss = st.session_state
    runs = ss[state.BUILD_RUNS]
    run = runs[-1]
    previous = runs[-2] if len(runs) > 1 else None
    m, plan = run["measures"], Plan.from_dict(run["plan"])
    st.html(_CSS)
    theme.back_to_menu("bd-result-back")
    cond = run["conditions"]
    room = "" if cond["T_room"] is None and cond["P_room"] is None else (
        f", room {(cond['T_room'] or game.DEFAULT_ROOM_T) - 273.15:.0f}°C and "
        f"{(cond['P_room'] or game.DEFAULT_ROOM_P):g} kPa")
    st.html(f'<div class="bd-top"><p class="bd-plan">Build, {esc(budget_words(run["budget"]))}: {esc(plan_words(plan))}'
            f'</p><h1 class="bd-head">{theme.fmt_clock(run["duration"])} of running</h1>'
            f'<p class="bd-note" style="margin-top:0">No mission, so nothing passes or fails: these are the plant\'s '
            f'engineering measures{esc(room)}.</p></div>')
    _actions(run, "bd-actions")

    st.html('<h2 class="bd-h">What the plant did</h2>' + _numbers_html(m)
            + '<h2 class="bd-h">At the tools</h2>' + _tools_html(m)
            + '<h2 class="bd-h">Money</h2>' + _money_html(m)
            + '<h2 class="bd-h">Warnings raised</h2>' + _warnings_html(m)
            + '<h2 class="bd-h">Conservation check</h2>' + _balance_html(m))

    std = catalog.standard_counterpart(plan)          # its supply side, in words without its tools
    st.html('<h2 class="bd-h">What your choices changed</h2><p class="bd-note" style="margin:-6px 0 22px">Against '
            f'the standard plant ({esc(plan_words(std).rsplit("; ", 1)[0])}) feeding your tools, operated exactly '
            'as you operated yours, for as long.</p>')
    with st.spinner("Running the standard plant the same way"):
        against_std, prev, err = _comparisons(run, previous)
    if err:
        st.html(f'<p class="bd-note">{esc(err)}</p>')
    if against_std is not None:
        st.html(changes_html(against_std, "standard plant", "your plant"))
    if prev is not None:
        st.html('<h2 class="bd-h">Against your previous build</h2>'
                + changes_html(prev, "previous build", "this build"))

    with st.container(key="sa-instruments"):
        instruments.render(ss[state.GAME])
    st.html('<h2 class="bd-h">What next</h2>')
    _actions(run, "bd-actions-foot")
