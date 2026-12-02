"""Game session: the object the interface drives, and headless runs for tests, comparisons and the report.

A Session has four phases:
    build                choose equipment against the mission budget and set the starting operator controls
    running              step() advances the plant; operator controls stay live, equipment is locked
    awaiting_prediction  (Predict the Sag) the compressor has cut out and the run waits for submit_prediction()
    finished             finish() returns the RunSummary with its scorecard

Equipment (tank volume, wall, compressor size and grade, aftercooler) cannot change during a run: changing V
would jump the pressure at constant mass and break the conservation check, so it needs reset(). Each step()
call is split into engine slices at every tool-schedule change, so the physics does not depend on the step
size the interface uses; the mission's end condition (target pressure or mass, compressor cut-out) is
located inside a slice by bisection, and stats.RunStats samples the state at every switch event inside a
slice, so the extremes the objectives judge (hottest air, lowest pressure) are step-size independent too.

A run is "completed" when the mission's end condition is reached (time limit, target pressure or mass, or
the prediction submitted after the cut-out). finish() before that abandons the run: every objective still
pending fails and the scorecard gives no overall score and 0 stars. Free play has no end condition and is
always complete.

Public API (every invalid player action raises a GameError subclass)
    new_free_play(build=None, time_limit=3600, schedule=None, initial_P=None, T_room=None, P_room=None) -> Session
    new_mission(key, build=None) -> Session
    Session.set_option(slot, key) / set_build(build)      build phase only
    Session.set_controls(**changes)    mode, P_low, P_high, aftercooler, tool_open, tool_demand, P_tool;
                                       build and running phases only
    Session.start(); Session.step(dt_sim) -> view dict; Session.view() -> view dict
    Session.submit_prediction(P_kPa); Session.finish() -> RunSummary; Session.reset()
    Session.completed (bool), Session.end_reason (why the run ended: the mission's end ("pressure",
    "mass", "cutout"), "time" when the clock ran out, None while it runs or after an abandoned run),
    Session.history (dict of lists, HISTORY_KEYS)
    simulate(build, mission_or_scenario, operator_script=None, dt=5.0, prediction=None, label=None) -> RunSummary
    compare(run_a, run_b) -> list of metric dicts
    Session.view() also gives "layout", "rated" and "live" (plant_view): the plant as parts, in every mode.

Build mode (catalog.Plan: one or two stages, intercooler, aftercooler, one or two tanks, regulator, 1-3 tools)
    new_build(plan=None, budget=None, time_limit=3600, T_room=None, P_room=None, initial_P=None) -> BuildSession
    BuildSession.set_option(part, value) / set_plan(plan) / set_budget(budget) / set_conditions(...)
    BuildSession.set_controls(**changes)   mode, P_low, P_high, aftercooler, intercooler, tools_open, P_reg
    BuildSession.set_tool(index, open); start, step, view, finish -> BuildSummary, reset as above
    simulate_build(plan, script=None, budget=None, time_limit=3600, ..., dt=5.0, label=None) -> BuildSummary
    compare_builds(run_a, run_b) -> dict(parts, metrics); standard_run(run); compare_to_standard(run)
"""
import math
import numbers
from dataclasses import asdict, dataclass, replace

from . import alarms as alarm_rules
from . import catalog, costs, missions
from .catalog import Build, Plan
# The player-error classes live in errors.py (catalog.Plan raises them too); game re-exports them, so the
# interface keeps catching game.GameError and its subclasses.
from .errors import EquipmentLocked, GameError, InvalidControl, InvalidOption, OverBudget, WrongPhase  # noqa: F401
from .missions import Mission, evaluate_objectives
from .plant import Controls, advance, balances, initial_state, snapshot, tools
from .properties import CP, CV, pressure
from .scoring import Scorecard, build_scorecard
from .stats import BuildStats, RunStats, settled_pressure
from .tank import tank_rates


# --------------------------------------------------------------------------- operator-control limits
P_LOW_MIN = 150.0          # kPa abs: the switch cannot be set to start the compressor nearer to atmosphere
BAND_MIN = 20.0            # kPa: smallest P_high - P_low a mechanical pressure switch holds
P_HIGH_MAX = missions.P_HIGH_MAX   # kPa abs: P_high stays 50 kPa below the relief setting
TOOL_DEMAND_MAX = 0.010    # kg/s (about 18 CFM)
TOOL_P_RANGE = (200.0, 900.0)   # kPa abs, allowed tool requirement in free play
REGULATOR_P_RANGE = (200.0, 900.0)   # kPa abs, Build mode: allowed regulator set pressure
FREE_PLAY_BUILD = Build(grade="g80")   # free play's starting equipment: holds its 800 kPa cut-out under 320 C
DEFAULT_ROOM_T, DEFAULT_ROOM_P = Controls().T_amb, Controls().P_amb   # K, kPa: the missions' room
ROOM_T_RANGE = (273.15, 313.15)  # K, room (intake) temperatures free play accepts: 0 to 40 C
ROOM_P_RANGE = (80.0, 105.0)     # kPa abs, room (intake) pressures free play accepts
NUMERIC_CONTROLS = ("P_low", "P_high", "tool_demand", "P_tool")

CONTROL_TO_GROUP = dict(mode="mode", P_low="switch", P_high="switch", aftercooler="aftercooler",
                        tool_open="tool", tool_demand="tool", P_tool="tool_pressure")
EQUIPMENT_FIELDS = set(catalog.SLOTS) | {"V", "UA", "mdot_c", "eta_c", "T3_set", "cooler_on"}

# History: a row is kept only if it is at least _dt_record after the previous kept row (the newest row is
# always the current state). When MAX_HISTORY is passed, every other row is dropped and _dt_record doubles,
# so the spacing stays uniform over the whole run instead of thinning the oldest part again on every pass.
MAX_HISTORY = 4000
SUMMARY_HISTORY = 600      # samples stored in a RunSummary
HISTORY_KEYS = ("t", "P", "T", "m", "comp_on", "W_c", "T2", "T3", "Q_ac", "Q_loss", "mdot_c", "mdot_tool",
                "P_settled")
COOLING_TIME_CONSTANTS = 6.0   # Predict the Sag fast-forward: the remaining sag is e^-6 = 0.25 % of the total
COOLING_CHUNKS = 60
# The warning log (first seen, how long, how often) is timed on sub-slices of at most this length, so the
# times on the scorecard do not depend on how far the interface steps the plant at a time.
ALARM_LOG_RESOLUTION = 0.5     # s
ALARM_LOG_MAX_SUBSLICES = 240
# Warnings that only exist while the tool is open: dropped from the live warnings once the valve is closed
# (the log keeps their history).
TOOL_ALARMS = {"tool_starved", "reserve_low"}


def _is_number(x) -> bool:
    """A finite real number (bool is not accepted as one)."""
    return isinstance(x, numbers.Real) and not isinstance(x, bool) and math.isfinite(x)


def _f(x):
    """Plain float for the JSON view (None and booleans pass through)."""
    if x is None or isinstance(x, bool):
        return x
    x = float(x)
    return x if math.isfinite(x) else None


def _check_conditions(mission: Mission):
    """The run length, room and starting pressure a session accepts (free play and Build mode set them)."""
    if not (_is_number(mission.time_limit) and mission.time_limit > 0.0):
        raise InvalidControl("The time limit must be a positive number of seconds.")
    if mission.T_room is not None and not (_is_number(mission.T_room)
                                           and ROOM_T_RANGE[0] <= mission.T_room <= ROOM_T_RANGE[1]):
        raise InvalidControl(f"The room temperature must be between {ROOM_T_RANGE[0] - 273.15:.0f} and "
                             f"{ROOM_T_RANGE[1] - 273.15:.0f}°C.")
    if mission.P_room is not None and not (_is_number(mission.P_room)
                                           and ROOM_P_RANGE[0] <= mission.P_room <= ROOM_P_RANGE[1]):
        raise InvalidControl(f"The room pressure must be between {ROOM_P_RANGE[0]:.0f} and "
                             f"{ROOM_P_RANGE[1]:.0f} kPa.")
    P_amb = Controls().P_amb if mission.P_room is None else mission.P_room
    P_relief = Controls().P_relief
    if mission.initial_P is not None and not (_is_number(mission.initial_P)
                                              and P_amb <= mission.initial_P <= P_relief):
        raise InvalidControl(f"The starting pressure must be between {P_amb:.1f} and {P_relief:.0f} kPa.")


def _check_switch(op):
    """Check the mode, aftercooler and pressure-switch settings of a complete operator dict (numbers already
    converted to float)."""
    if op["mode"] not in ("auto", "on", "off"):
        raise InvalidControl("mode must be 'auto', 'on' or 'off'.")
    if op["aftercooler"] not in ("on", "bypass"):
        raise InvalidControl("aftercooler must be 'on' or 'bypass'.")
    if op["P_low"] < P_LOW_MIN:
        raise InvalidControl(f"P_low must be at least {P_LOW_MIN:.0f} kPa.")
    if op["P_high"] < op["P_low"] + BAND_MIN:
        raise InvalidControl(f"P_high must be at least {BAND_MIN:.0f} kPa above P_low.")
    if op["P_high"] > P_HIGH_MAX:
        raise InvalidControl(f"P_high must be at most {P_HIGH_MAX:.0f} kPa (relief valve "
                             f"{missions.P_RELIEF:.0f} kPa).")


def plant_view(plan: Plan, tool_ratings: list, c: Controls, q: dict) -> dict:
    """The plant as parts, for drawing it: view keys "layout", "rated" and "live".

    layout  what is fitted, in the order of the air's path: numbered state points (1 = intake, then one point
            per device exit, the tank, and the regulator exit when fitted) and the devices between them, each
            marked "steady" (steady-state, steady-flow device) or "transient" (the tank, a control volume
            whose mass and energy change). Numbers are given only to points that exist in this plant.
    rated   each part's catalog attributes and price: compressor delivery (kg/s), isentropic efficiency,
            stages; cooler exit settings (K); each tank's volume (m3), wall, U (kW/m2-K), area (m2) and UA
            (kW/K) and their totals; each tool's demand (kg/s) and minimum pressure (kPa); the relief valve.
    live    the state at every point (P kPa, T K, T_C, mdot kg/s) and each device's rate: shaft power W (kW)
            of each stage, heat out Q (kW) of each cooler and of the tank, the regulator's inlet and outlet
            pressures, and each tool's flow and supply pressure.
    """
    two = plan.stages == 2
    roles = [("intake", "Intake, room air")]
    if two:
        roles.append(("stage_1_out", "Stage 1 discharge"))
        if plan.has_intercooler:
            roles.append(("intercooler_out", "Intercooler exit"))
        roles.append(("stage_2_out", "Stage 2 discharge"))
    else:
        roles.append(("compressor_out", "Compressor discharge"))
    if plan.has_cooler:
        roles.append(("aftercooler_out", "Aftercooler exit"))
    roles.append(("tank", "Tank"))
    if plan.regulator:
        roles.append(("regulator_out", "Regulator exit"))
    pid = {role: str(i) for i, (role, _) in enumerate(roles, start=1)}
    points = [dict(id=pid[role], role=role, label=label) for role, label in roles]

    devices, last = [], pid["intake"]

    def device(dev_id, kind, label, flow, outlet_role):
        nonlocal last
        devices.append(dict(id=dev_id, kind=kind, label=label, flow=flow, inlet=last, outlet=pid[outlet_role]))
        last = pid[outlet_role]

    if two:
        device("stage_1", "compressor", "Compressor, stage 1", "steady", "stage_1_out")
        if plan.has_intercooler:
            device("intercooler", "cooler", "Intercooler", "steady", "intercooler_out")
        device("stage_2", "compressor", "Compressor, stage 2", "steady", "stage_2_out")
    else:
        device("stage_1", "compressor", "Compressor", "steady", "compressor_out")
    if plan.has_cooler:
        device("aftercooler", "cooler", "Aftercooler", "steady", "aftercooler_out")
    device("tank", "tank", "Receiver tank" if len(plan.tanks) == 1 else "Receiver tanks", "transient", "tank")
    if plan.regulator:
        device("regulator", "regulator", "Pressure regulator", "steady", "regulator_out")
    for i, t in enumerate(tool_ratings, start=1):
        devices.append(dict(id=f"tool_{i}", kind="tool", label=t["name"], flow="sink", inlet=last, outlet=None))
    devices.append(dict(id="relief", kind="relief", label="Relief valve", flow="sink", inlet=pid["tank"],
                        outlet=None))

    # rated attributes from the catalog
    parts = {p["part"]: p for p in plan.parts()}
    size, grade = catalog.option("size", plan.size), catalog.option("grade", plan.grade)
    cooler = lambda opt: None if opt.key == "none" else dict(key=opt.key, name=opt.name, price=opt.price,
                                                             T_set=_f(dict(opt.params).get("T3_set",
                                                                      dict(opt.params).get("T_ic_set"))))
    ic_opt = next((o for o in catalog.INTERCOOLER_OPTIONS if o.key == plan.intercooler), None)
    tanks = []
    for i, ((tank_key, wall_key), V, UA) in enumerate(zip(plan.tanks, plan.tank_volumes(), plan.tank_UAs()), 1):
        tank, wall = catalog.option("tank", tank_key), catalog.option("wall", wall_key)
        tanks.append(dict(key=tank_key, name=tank.name, V=_f(V), wall=wall_key, wall_name=wall.name,
                          U=_f(dict(wall.params)["U"]), area=_f(catalog.tank_area(V)), UA=_f(UA),
                          price=tank.price + wall.price))
    rated = dict(
        compressor=dict(size=plan.size, name=size.name, grade=plan.grade, grade_name=grade.name,
                        mdot=_f(dict(size.params)["mdot_c"]), eta=_f(dict(grade.params)["eta_c"]),
                        stages=plan.stages,
                        price=size.price + grade.price + (parts["second_stage"]["price"] if two else 0.0)),
        intercooler=cooler(ic_opt) if two and ic_opt else None,
        aftercooler=cooler(catalog.option("cooler", plan.aftercooler)),
        tanks=tanks, tank_total=dict(V=_f(sum(plan.tank_volumes())), UA=_f(sum(plan.tank_UAs()))),
        regulator=dict(price=catalog.REGULATOR_PRICE) if plan.regulator else None,
        tools=[dict(index=i, key=t["key"], name=t["name"], demand=_f(t["demand"]), P_min=_f(t["P_min"]),
                    price=_f(t["price"])) for i, t in enumerate(tool_ratings, start=1)],
        relief=dict(P_set=_f(c.P_relief), capacity=_f(c.relief_capacity)),
    )

    # live values at every point and for every device
    P, T = q["P"], q["T"]
    P2 = max(P, c.P_amb)
    st = q["stages"]
    at = lambda P_, T_, mdot: dict(P=_f(P_), T=_f(T_), T_C=_f(T_ - 273.15), mdot=_f(mdot))
    mdot_c, mdot_tools = q["mdot_c"], q["mdot_tool"]
    values = dict(intake=at(c.P_amb, c.T_amb, mdot_c), tank=at(P, T, mdot_tools),
                  regulator_out=at(q["P_supply"], T, mdot_tools), aftercooler_out=at(P2, q["T3"], mdot_c))
    if two:
        values.update(stage_1_out=at(st[0]["P_out"], st[0]["T_out"], mdot_c),
                      intercooler_out=at(st[1]["P_in"], st[1]["T_in"], mdot_c),
                      stage_2_out=at(P2, q["T2"], mdot_c))
    else:
        values["compressor_out"] = at(P2, q["T2"], mdot_c)
    dev = {f"stage_{i}": dict(W=_f(x["W"]), P_in=_f(x["P_in"]), P_out=_f(x["P_out"]), ratio=_f(x["P_out"] / x["P_in"]),
                              T_in=_f(x["T_in"]), T_s=_f(x["T_s"]), T_out=_f(x["T_out"]), running=bool(q["comp_on"]))
           for i, x in enumerate(st, start=1)}
    if two and plan.has_intercooler:
        dev["intercooler"] = dict(Q=_f(q["Q_ic"]), on=bool(c.intercooler_on), T_set=_f(c.T_ic_set))
    if plan.has_cooler:
        dev["aftercooler"] = dict(Q=_f(q["Q_ac"]), on=bool(c.cooler_on), T_set=_f(c.T3_set))
    dev["tank"] = dict(P=_f(P), T=_f(T), m=_f(q["m"]), Q_loss=_f(q["Q_loss"]), mdot_in=_f(mdot_c),
                       mdot_out=_f(mdot_tools + q["mdot_relief"]))
    if plan.regulator:
        dev["regulator"] = dict(P_set=_f(c.P_reg), P_in=_f(P), P_out=_f(q["P_supply"]), regulating=P > c.P_reg,
                                mdot=_f(mdot_tools))
    for i, ((open_, demand, P_min), flow, starved) in enumerate(zip(tools(c), q["mdot_tools"], q["starved_tools"]),
                                                                start=1):
        dev[f"tool_{i}"] = dict(open=bool(open_), demand=_f(demand), flow=_f(flow), P_supply=_f(q["P_supply"]),
                                P_min=_f(P_min), starved=bool(starved))
    dev["relief"] = dict(open=q["mdot_relief"] > 0.0, flow=_f(q["mdot_relief"]), P_set=_f(c.P_relief))
    live = dict(points={pid[role]: values[role] for role, _ in roles}, devices=dev)
    return dict(layout=dict(stages=plan.stages, intercooler=plan.intercooler if two else None,
                            aftercooler=plan.aftercooler if plan.has_cooler else None,
                            tanks=[dict(key=t, wall=w) for t, w in plan.tanks], regulator=plan.regulator,
                            tools=[dict(index=i, key=t["key"], name=t["name"]) for i, t in
                                   enumerate(tool_ratings, start=1)],
                            points=points, devices=devices),
                rated=rated, live=live)


@dataclass
class RunSummary:
    """A finished run, storable (as_dict is JSON-serialisable) and comparable with compare()."""
    label: str
    mission: dict
    build: dict
    build_price: float
    spend: float
    duration: float
    scorecard: Scorecard
    stats: dict
    final: dict
    alarm_log: list
    history: dict

    def as_dict(self) -> dict:
        return asdict(self)


class Session:
    """One play session: a mission (or free play), its build, and the run."""
    STATS = RunStats           # the statistics kept for the run (BuildSession keeps BuildStats)

    def __init__(self, mission: Mission, build: Build = None):
        _check_conditions(mission)
        self.mission = mission
        self.owned = mission.starting_build
        self.build = build or mission.starting_build or (FREE_PLAY_BUILD if mission.free else Build())
        for slot in mission.locked_slots:
            if getattr(self.build, slot) != getattr(self.owned, slot):
                raise EquipmentLocked(f"{mission.title} fixes the {catalog.SLOT_NAMES[slot].lower()}")
        self.operator = dict(mode="auto", P_low=700.0, P_high=900.0, aftercooler="on", tool_open=False,
                             tool_demand=0.002, P_tool=mission.P_tool)
        self.operator.update(mission.operator)
        self.phase = "build"
        self._clear_run()

    # ------------------------------------------------------------------ build phase
    @property
    def spend(self) -> float:
        return catalog.spend(self.build, self.owned)

    @property
    def budget(self):
        return self.mission.budget

    @property
    def over_budget(self) -> bool:
        return self.budget is not None and self.spend > self.budget + 1e-9

    def set_option(self, slot, key):
        """Choose one catalog option. Only in the build phase, and not in a slot the mission fixes."""
        if self.phase != "build":
            raise EquipmentLocked("Equipment is locked while the plant runs; reset to change it.")
        if slot not in catalog.SLOTS:
            raise InvalidOption(f"Unknown equipment slot {slot!r}; choose from {list(catalog.SLOTS)}.")
        if slot in self.mission.locked_slots:
            raise EquipmentLocked(f"{self.mission.title} fixes the {catalog.SLOT_NAMES[slot].lower()}.")
        try:
            catalog.option(slot, key)
        except KeyError as e:
            raise InvalidOption(e.args[0]) from None
        self.build = self.build.with_option(slot, key)

    def set_build(self, build):
        """Choose a whole build (a Build or its as_dict()), slot by slot through set_option."""
        if isinstance(build, dict):
            if set(build) != set(catalog.SLOTS):
                raise InvalidOption(f"A build needs exactly the slots {list(catalog.SLOTS)}.")
            try:
                build = Build(**build)
            except KeyError as e:
                raise InvalidOption(e.args[0]) from None
        if not isinstance(build, Build):
            raise InvalidOption("set_build needs a catalog Build or a dict of slot -> option key.")
        for slot in catalog.SLOTS:
            if getattr(build, slot) != getattr(self.build, slot):
                self.set_option(slot, getattr(build, slot))

    # ------------------------------------------------------------------ operator controls
    def set_controls(self, **changes):
        """Change operator controls; they take effect at the next step. Validated as a whole."""
        if self.phase not in ("build", "running"):
            raise WrongPhase("The run is over: operator controls no longer have any effect.")
        new = dict(self.operator)
        for name, value in changes.items():
            if name in EQUIPMENT_FIELDS:
                raise EquipmentLocked(f"{name} is equipment: choose it in the build phase (reset to change it).")
            if name not in CONTROL_TO_GROUP:
                raise InvalidControl(f"Unknown control {name!r}.")
            if CONTROL_TO_GROUP[name] not in self.mission.unlocked:
                raise InvalidControl(f"{self.mission.title} does not let you change {name}.")
            new[name] = value
        self._validate(new)
        self.operator = new

    def _validate(self, op):
        """Check a complete set of operator settings; numeric ones are converted to float in place."""
        for name in NUMERIC_CONTROLS:            # NaN would pass every range test below, so reject it first
            if not _is_number(op[name]):
                raise InvalidControl(f"{name} must be a finite number.")
            op[name] = float(op[name])
        _check_switch(op)
        if not 0.0 <= op["tool_demand"] <= TOOL_DEMAND_MAX:
            raise InvalidControl(f"Tool demand must be between 0 and {TOOL_DEMAND_MAX * 1000:.0f} g/s.")
        if not TOOL_P_RANGE[0] <= op["P_tool"] <= TOOL_P_RANGE[1]:
            raise InvalidControl(f"Tool pressure must be between {TOOL_P_RANGE[0]:.0f} and "
                                 f"{TOOL_P_RANGE[1]:.0f} kPa.")
        if not isinstance(op["tool_open"], bool):
            raise InvalidControl("tool_open must be True or False.")

    @property
    def _scheduled(self) -> bool:
        """True when the mission's schedule, not the operator, drives the tool."""
        return self.mission.schedule is not None and "tool" not in self.mission.unlocked

    def _tool_at(self, t):
        if self._scheduled:
            return self.mission.schedule.at(t)
        return self.operator["tool_open"], self.operator["tool_demand"]

    def _sustained_demand(self, t):
        """kg/s the tool needs on average: the schedule's time average once it has begun, else the demand
        the operator holds open (for the cannot_keep_up alarm)."""
        if self._scheduled:
            sched = self.mission.schedule
            return sched.average_demand() if t >= sched.start - missions.EPS else 0.0
        return self.operator["tool_demand"] if self.operator["tool_open"] else 0.0

    def _controls(self, t) -> Controls:
        """Engine Controls at time t: equipment from the build, operator settings, the tool schedule."""
        op = self.operator
        tool_open, demand = self._tool_at(t)
        base = Controls(run=op["mode"] != "off", auto=op["mode"] == "auto", P_low=op["P_low"],
                        P_high=op["P_high"], tool_open=tool_open, mdot_tool=demand, P_tool=op["P_tool"])
        m = self.mission
        if m.T_room is not None:
            base = replace(base, T_amb=m.T_room)
        if m.P_room is not None:
            base = replace(base, P_amb=m.P_room)
        c = self.build.controls(base)
        # an air-cooled aftercooler cannot cool the air below the room air it blows through (a stated
        # modelling assumption; it only matters in a free-play room warmer than the cooler's setting)
        return replace(c, cooler_on=self.build.has_cooler and op["aftercooler"] == "on",
                       T3_set=max(c.T3_set, c.T_amb))

    def _next_change(self, t):
        return self.mission.schedule.next_change(t) if self._scheduled else math.inf

    # ------------------------------------------------------------------ run
    def _clear_run(self):
        self.state = None
        self.stats = None
        self.history = {k: [] for k in HISTORY_KEYS}
        self.alarm_log = {}
        self.active_alarms = []
        self.completed = self.mission.free
        self.end_reason = None
        self._dt_record = 0.0
        self._summary = None
        self._c = None

    def start(self):
        if self.phase != "build":
            raise WrongPhase("The run has already started; reset first.")
        if self.over_budget:
            raise OverBudget(f"The equipment costs ${self.spend:,.0f} against a budget of ${self.budget:,.0f}.")
        c = self._controls(0.0)
        self.state = initial_state(c, P0=self.mission.initial_P)
        self.stats = self.STATS.start(self.state, c)
        self._c = c
        self.phase = "running"
        self._record()

    def reset(self):
        """Back to the build phase with the same equipment and operator settings."""
        self.phase = "build"
        self._clear_run()

    def step(self, dt_sim) -> dict:
        """Advance the run by dt_sim simulated seconds (stops early at the mission's end) and return view()."""
        if self.phase != "running" or not _is_number(dt_sim) or dt_sim <= 0.0:
            return self.view()                   # nothing advances, so alarms and history stay as they are
        t_stop = min(self.state.t + float(dt_sim), self.mission.time_limit)
        if t_stop <= self.state.t + 1e-9:
            return self.view()
        seen = {}
        while self.phase == "running" and self.state.t < t_stop - 1e-9:
            t = self.state.t
            c = self._controls(t)
            s0 = self.state
            s1 = advance(s0, c, min(t_stop, self._next_change(t)) - t)
            if s1.t <= s0.t:
                raise RuntimeError(f"No progress at t = {t!r} s")    # guards the loop against stalling
            s1, ended = self._locate_end(s0, s1, c)
            self._absorb(s0, s1, c, seen)
            if ended:
                self._end(ended)
        if self.phase == "running" and self.state.t >= self.mission.time_limit - 1e-9:
            self._end("time")
        self.active_alarms = list(self._live_alarms(seen).values())
        self._record()
        return self.view()

    def _live_alarms(self, seen) -> dict:
        """The warnings to show now: those that only exist while the tool is open go once its valve closes."""
        if not self._c.tool_open:
            seen = {k: a for k, a in seen.items() if k not in TOOL_ALARMS}
        return seen

    def _alarms(self, s0, s1, c):
        return alarm_rules.evaluate(s0, s1, c, self.spend, self.budget, self._sustained_demand(s0.t),
                                    self._next_change(s0.t))

    def _absorb(self, s0, s1, c, seen):
        """Accumulate statistics and alarms for one engine slice.

        The live warnings (`seen`) are judged over the whole slice. When any fired and the slice is longer
        than ALARM_LOG_RESOLUTION, the log is kept from sub-slices of the same stretch (the engine re-run from
        s0 in short pieces, used for timing only), so its first-seen times and durations are the same at any
        game speed to within ALARM_LOG_RESOLUTION."""
        self.stats.update(s0, s1, c)
        found = self._alarms(s0, s1, c)
        for a in found:
            seen[a.id] = a
        pieces = [(s0, s1, found)]
        if found and s1.t - s0.t > ALARM_LOG_RESOLUTION:
            n = min(ALARM_LOG_MAX_SUBSLICES, math.ceil((s1.t - s0.t) / ALARM_LOG_RESOLUTION))
            h, a0, pieces = (s1.t - s0.t) / n, s0, []
            for _ in range(n):
                b = advance(a0, c, h)
                pieces.append((a0, b, self._alarms(a0, b, c)))
                a0 = b
        for p0, p1, alarms in pieces:
            self._log_alarms(p0, p1, alarms)
        self.state, self._c = s1, c

    def _log_alarms(self, s0, s1, found):
        """Add the alarms active from s0 to s1 to the warning log."""
        dt = s1.t - s0.t
        for a in found:
            entry = self.alarm_log.get(a.id)
            if entry is None:
                entry = self.alarm_log[a.id] = dict(id=a.id, title=a.title, part=a.part, level=a.level,
                                                    first_seen=s0.t,
                                                    last_seen=s1.t, duration=0.0, occurrences=1, worst=a.value)
            elif entry["last_seen"] < s0.t - 1e-9:
                entry["occurrences"] += 1
            entry["last_seen"], entry["duration"] = s1.t, entry["duration"] + dt
            worse = min if a.id in alarm_rules.LOWER_IS_WORSE else max
            entry["worst"] = worse(entry["worst"], a.value)

    def _locate_end(self, s0, s1, c):
        """If the mission's end condition is met inside the slice, return the state at that instant."""
        m = self.mission
        if m.end in ("pressure", "mass"):
            reached = ((lambda s: pressure(s.m, s.T, c.V) >= m.end_target) if m.end == "pressure"
                       else (lambda s: s.m - self.stats.m0 >= m.end_target))
            if not reached(s1):
                return s1, None
            lo, hi, best = 0.0, s1.t - s0.t, s1
            for _ in range(40):                       # bisection on the crossing time, to 1 microsecond
                mid = 0.5 * (lo + hi)
                s_mid = advance(s0, c, mid)
                if reached(s_mid):
                    hi, best = mid, s_mid
                else:
                    lo = mid
                if hi - lo < 1e-6:
                    break
            return best, m.end
        if m.end == "cutout":
            offs = [t for t, e in s1.switch_log[len(s0.switch_log):] if e == "off"]
            if offs and c.auto and c.run:
                cut = advance(s0, c, offs[0] - s0.t)
                if cut.comp_on:     # landed on the switch instant just before the switch flipped: 1 us later
                    cut = advance(s0, c, offs[0] - s0.t + 1e-6)
                return cut, "cutout"
        return s1, None

    def _end(self, why):
        st, s, c = self.stats, self.state, self._c
        self.end_reason = why
        if why in ("pressure", "mass"):
            st.t_target = s.t
            st.P_settled_target = st.P_settled
            st.usable_target = st.usable_air
            self.phase, self.completed = "finished", True
        elif why == "cutout":
            st.P_cut, st.T_cut = pressure(s.m, s.T, c.V), s.T
            self.phase = "awaiting_prediction"
        else:
            self.phase, self.completed = "finished", True

    def submit_prediction(self, P_predicted):
        """Predict the Sag: record the player's settled-pressure prediction, then fast-forward the cooling with
        the compressor held off (otherwise the switch would restart it at P_low)."""
        if self.phase != "awaiting_prediction":
            raise WrongPhase("No prediction is being asked for.")
        if not _is_number(P_predicted) or P_predicted <= 0.0:
            raise InvalidControl("The prediction must be a positive pressure in kPa.")
        st = self.stats
        st.P_predicted = float(P_predicted)
        c = replace(self._c, run=False, tool_open=False)
        st.P_settled_true = settled_pressure(self.state.m, c)
        # time constant of the closed tank cooling at constant volume: m*cv*dT/dt = -UA*(T - T_room), the
        # rate form of the energy equation (Borgnakke & Sonntag 10e Sec. 4.2 Eq. 4.4) with the project's
        # assumed heat-loss rate UA*(T - T_room) (a modelling assumption, see catalog.py), so T - T_room
        # decays as exp(-t/tau)
        tau = self.state.m * CV / max(c.UA, 1e-9)       # s
        dt = COOLING_TIME_CONSTANTS * tau / COOLING_CHUNKS
        seen = {}
        for _ in range(COOLING_CHUNKS):
            s0 = self.state
            self._absorb(s0, advance(s0, c, dt), c, seen)
            self._record()
        self.active_alarms = list(seen.values())
        self.phase, self.completed = "finished", True
        self._reveal_settled()
        return self.view()

    # ------------------------------------------------------------------ history and view
    @property
    def _settled_hidden(self) -> bool:
        """Predict the Sag: the settled pressure is the answer, so it stays hidden until the run is over."""
        return self.mission.hide_settled and self.phase != "finished"

    def _record(self):
        """Add the current state to the history (see MAX_HISTORY for the uniform thinning)."""
        c, s = self._c, self.state
        q = snapshot(s, c)
        row = dict(t=s.t, P=q["P"], T=s.T, m=s.m, comp_on=float(q["comp_on"]), W_c=q["W_c"], T2=q["T2"],
                   T3=q["T3"], Q_ac=q["Q_ac"], Q_loss=q["Q_loss"], mdot_c=q["mdot_c"], mdot_tool=q["mdot_tool"],
                   P_settled=None if self._settled_hidden else settled_pressure(s.m, c))
        h = self.history
        if len(h["t"]) >= 2 and s.t - h["t"][-2] < self._dt_record:
            for k in HISTORY_KEYS:               # too close to the last kept row: replace the newest row
                h[k][-1] = _f(row[k])
        else:
            for k in HISTORY_KEYS:
                h[k].append(_f(row[k]))
        if len(h["t"]) > MAX_HISTORY:
            for k in HISTORY_KEYS:
                h[k] = h[k][:-1:2] + [h[k][-1]]
            self._dt_record = (h["t"][-1] - h["t"][0]) / (len(h["t"]) - 1)   # the spacing after thinning

    def _reveal_settled(self):
        """Fill in the hidden settled-pressure column once the answer may be shown."""
        c = self._c
        self.history["P_settled"] = [settled_pressure(m, c) for m in self.history["m"]]

    def objectives(self) -> list:
        if self.stats is None:
            return [dict(id=o.id, label=o.label, metric=o.metric, sense=o.sense, target=o.target, unit=o.unit,
                         value=None, status="pending", progress=0.0) for o in self.mission.objectives]
        return evaluate_objectives(self.mission.objectives, self.stats, self.phase == "finished",
                                   self.completed)

    def _end_view(self, c) -> dict:
        """Why the run ended, and how far it got towards the mission's end target ("value" is the tank pressure
        in kPa for a pressure target, the stored mass in kg for a mass target, None otherwise)."""
        m, s = self.mission, self.state
        value = None
        if s is not None and m.end == "pressure":
            value = _f(pressure(s.m, s.T, c.V))
        elif s is not None and m.end == "mass":
            value = _f(s.m - self.stats.m0)
        return dict(reason=self.end_reason, goal=m.end, target=_f(m.end_target), value=value)

    def view(self) -> dict:
        """Everything the screen shows for this instant, as plain JSON-serialisable values.

        Units: kPa abs, K (with _C copies in Celsius), kg, kg/s, kW, kJ, $, s.
        """
        if self.state is None:                       # build phase: preview the starting tank
            c = self._controls(0.0)
            s = initial_state(c, P0=self.mission.initial_P)
        else:
            c, s = self._c, self.state
        q = snapshot(s, c)
        C = lambda T: _f(T - 273.15)
        st = self.stats
        alarms = (self.active_alarms if self.state is not None
                  else [a for a in [alarm_rules.over_budget(self.spend, self.budget)] if a is not None])
        bal = balances(s, c)
        m_out = q["mdot_tool"] + q["mdot_relief"]
        dm_dt, dT_dt = tank_rates(s.m, s.T, q["mdot_c"], q["T3"], m_out, -q["Q_loss"])
        W_total = st.W_c if st else 0.0
        eff = st.effectiveness if st else None
        annual = costs.annual_cost(self.build.price(), eff if eff else c.eta_c)
        P_settled = None if self._settled_hidden else _f(settled_pressure(s.m, c))
        return dict(
            phase=self.phase,
            awaiting_prediction=self.phase == "awaiting_prediction",
            completed=self.completed,
            end=self._end_view(c),
            mission=self.mission.summary(),
            clock=dict(t=_f(s.t), time_limit=_f(self.mission.time_limit),
                       remaining=_f(max(0.0, self.mission.time_limit - s.t))),
            room=dict(P=_f(c.P_amb), T=_f(c.T_amb), T_C=C(c.T_amb)),
            states={"1": dict(P=_f(c.P_amb), T=_f(c.T_amb), T_C=C(c.T_amb)),
                    "2": dict(P=_f(max(q["P"], c.P_amb)), T=_f(q["T2"]), T_C=C(q["T2"]), T2s=_f(q["T2s"])),
                    "3": dict(P=_f(max(q["P"], c.P_amb)), T=_f(q["T3"]), T_C=C(q["T3"]))},
            compressor=dict(on=bool(q["comp_on"]), mode=self.operator["mode"], mdot=_f(q["mdot_c"]),
                            mdot_rated=_f(c.mdot_c), eta=_f(c.eta_c), W=_f(q["W_c"]), starts=s.starts),
            aftercooler=dict(fitted=self.build.has_cooler, on=bool(c.cooler_on), T_set=_f(c.T3_set),
                             Q=_f(q["Q_ac"])),
            tank=dict(P=_f(q["P"]), T=_f(s.T), T_C=C(s.T), m=_f(s.m), V=_f(c.V), UA=_f(c.UA),
                      Q_loss=_f(q["Q_loss"]), P_settled=P_settled, P_relief=_f(c.P_relief)),
            tool=dict(open=bool(c.tool_open), demand=_f(c.mdot_tool), flow=_f(q["mdot_tool"]),
                      P_required=_f(c.P_tool), starved=bool(q["tool_starved"]),
                      scheduled=self.mission.schedule is not None and "tool" not in self.mission.unlocked),
            relief=dict(open=q["mdot_relief"] > 0.0, flow=_f(q["mdot_relief"])),
            flows=dict(intake=_f(q["mdot_c"]), discharge=_f(q["mdot_c"]), to_tank=_f(q["mdot_c"]),
                       to_tool=_f(q["mdot_tool"]), relief=_f(q["mdot_relief"])),
            switch=dict(P_low=_f(c.P_low), P_high=_f(c.P_high), mode=self.operator["mode"]),
            operator={k: _f(v) if k in NUMERIC_CONTROLS else v for k, v in self.operator.items()},
            unlocked=sorted(self.mission.unlocked),
            limits=dict(T2_max=_f(alarm_rules.DISCHARGE_T_LIMIT), T2_max_C=C(alarm_rules.DISCHARGE_T_LIMIT),
                        starts_per_h=_f(alarm_rules.SHORT_CYCLE_MAX_RATE), P_tool=_f(c.P_tool),
                        P_relief=_f(c.P_relief), P_low_min=P_LOW_MIN, P_high_max=P_HIGH_MAX, band_min=BAND_MIN,
                        tool_demand_max=TOOL_DEMAND_MAX, tool_P_range=list(TOOL_P_RANGE),
                        reserve_horizon=_f(alarm_rules.RESERVE_HORIZON), P_reg_range=list(REGULATOR_P_RANGE)),
            alarms=[a.as_dict() for a in alarms],
            alarm_log=[dict(v) for v in self.alarm_log.values()],
            objectives=self.objectives(),
            money=dict(spend=_f(self.spend), budget=_f(self.budget), over_budget=self.over_budget,
                       build_price=_f(self.build.price()), run_electricity=_f(costs.electricity_cost(W_total)),
                       annual_total=_f(annual["total"]), annual_electricity=_f(annual["electricity"]),
                       annual_capital=_f(annual["capital"])),
            totals=dict(W_c=_f(s.W_c), Q_ac=_f(s.Q_ac), Q_loss=_f(s.Q_loss), m_in=_f(s.m_in), m_tool=_f(s.m_tool),
                        m_relief=_f(s.m_relief), E_out=_f(s.E_out), dU=_f(bal["dU"]), E_in=_f(bal["E_in"])),
            # the tank's energy equation at this instant (airlab.tank): dU/dt = H_in - H_out - Q_loss, with
            # dU/dt = d(m cv T)/dt and enthalpies h = cp T (the engine's reference, airlab.properties)
            rates=dict(dm_dt=_f(dm_dt), dU_dt=_f(CV * (s.T * dm_dt + s.m * dT_dt)),
                       H_in=_f(q["mdot_c"] * CP * q["T3"]), H_out=_f(m_out * CP * s.T), Q_loss=_f(q["Q_loss"]),
                       m_in=_f(q["mdot_c"]), m_out=_f(m_out)),
            balances=dict(mass_res=_f(bal["mass_res"]), energy_res=_f(bal["energy_res"]),
                          mass_rel=_f(bal["mass_rel"]), energy_rel=_f(bal["energy_rel"])),
            build=dict(self.build.as_dict(), **{k: _f(v) if not isinstance(v, (dict, bool)) else v
                                                for k, v in self.build.describe().items()}),
            prediction=None if st is None else dict(P_cut=_f(st.P_cut), T_cut=_f(st.T_cut),
                                                    predicted=_f(st.P_predicted), actual=_f(st.P_settled_true)),
            **plant_view(self._plan(), self._tool_ratings(), c, q),
        )

    # ------------------------------------------------------------------ the plant as parts
    def _plan(self) -> Plan:
        """The equipment as a catalog.Plan (a mission's Build is one stage, one tank)."""
        return Plan.from_build(self.build)

    def _tool_ratings(self) -> list:
        """Rated attributes of each tool: the mission's air tool, whose demand is the schedule's demand while
        open (or the operator's setting) and whose minimum pressure is the mission's. It is not bought."""
        if self._scheduled:
            demand = max((d for _, o, d in self.mission.schedule.events if o), default=0.0)
        else:
            demand = self.operator["tool_demand"]
        return [dict(key="tool", name="Air tool", demand=demand, P_min=self.operator["P_tool"], price=None)]

    # ------------------------------------------------------------------ results
    def finish(self) -> RunSummary:
        """End the run now (if still running) and return its summary with the scorecard."""
        if self.phase == "build":
            raise WrongPhase("The run has not started.")
        if self._summary is not None:
            return self._summary
        self.phase = "finished"
        if self.mission.hide_settled:
            self._reveal_settled()
        st, s, c = self.stats, self.state, self._c
        annual = costs.annual_cost(self.build.price(), st.effectiveness or c.eta_c)
        card = build_scorecard(st, self.mission, annual, self.objectives(), balances(s, c), self.completed)
        n = len(self.history["t"])
        stride = max(1, math.ceil(n / SUMMARY_HISTORY))
        hist = {k: v[::stride] + ([v[-1]] if (n - 1) % stride else []) for k, v in self.history.items()}
        final = dict(P=pressure(s.m, s.T, c.V), T=s.T, m=s.m, P_settled=settled_pressure(s.m, c), t=s.t)
        self._summary = RunSummary(label="", mission=self.mission.summary(), build=self.build.as_dict(),
                                   build_price=self.build.price(), spend=self.spend, duration=s.t,
                                   scorecard=card, stats=st.as_dict(), final=final,
                                   alarm_log=[dict(v) for v in self.alarm_log.values()], history=hist)
        return self._summary


# --------------------------------------------------------------------------- Build mode
BUILD_OPERATOR = dict(mode="auto", P_low=700.0, P_high=800.0, aftercooler="on", intercooler="on", P_reg=620.0)
BUILD_CONTROLS = ("mode", "P_low", "P_high", "aftercooler", "intercooler", "tools_open", "P_reg")
BUILD_NUMERIC = ("P_low", "P_high", "P_reg")
_UNSET = object()


def _as_plan(plan) -> Plan:
    if plan is None:
        return catalog.STANDARD_PLAN
    if isinstance(plan, dict):
        return Plan.from_dict(plan)
    if not isinstance(plan, Plan):
        raise InvalidOption("Build mode needs a catalog.Plan or its as_dict().")
    return plan


def _check_budget(budget):
    """None (unlimited) or a dollar amount in catalog.BUILD_BUDGET_RANGE, as a float."""
    if budget is None:
        return None
    lo, hi = catalog.BUILD_BUDGET_RANGE
    if not (_is_number(budget) and lo <= budget <= hi):
        raise InvalidControl(f"A budget is unlimited or between ${lo:,.0f} and ${hi:,.0f}.")
    return float(budget)


@dataclass
class BuildSummary(RunSummary):
    """A finished Build-mode run: the RunSummary fields (`build` holds the plan's as_dict()) plus the plan, the
    budget rule, the engineering measures (build_measures), the operator script that reproduces the run and
    the run conditions, so compare_to_standard can replay the same operation on the standard plant."""
    plan: dict
    budget: float              # $, None = unlimited
    measures: dict
    script: list               # [(t s, operator changes)], the first entry is the whole operator at t = 0
    conditions: dict           # time_limit (s), T_room (K), P_room (kPa), initial_P (kPa); None = default


class BuildSession(Session):
    """A Build-mode session: the player's own plant (catalog.Plan) under a budget rule, with the same life cycle
    as free play: build phase (set_option / set_plan / set_budget / set_conditions / set_controls), start,
    step, view, finish, reset.

    Operator controls (set_controls): mode, P_low, P_high, aftercooler and intercooler ("on" or "bypass"),
    tools_open (one bool per tool, its trigger) and P_reg (kPa abs, the regulator's set pressure; it has no
    effect without a regulator). The tools' demands and minimum pressures come from the tool catalog.
    """
    STATS = BuildStats

    def __init__(self, plan=None, budget=None, time_limit=3600.0, T_room=None, P_room=None, initial_P=None):
        plan, budget = _as_plan(plan), _check_budget(budget)
        super().__init__(missions.build_mode(budget, time_limit, initial_P, T_room, P_room), plan)
        self.operator = dict(BUILD_OPERATOR, tools_open=[False] * len(plan.tools))
        self.script = []

    # ------------------------------------------------------------------ build phase
    def _require_build_phase(self):
        if self.phase != "build":
            raise EquipmentLocked("Equipment is locked while the plant runs; reset to change it.")

    def set_option(self, part, value):
        """Change one part of the plan (a catalog.Plan field: size, grade, stages, intercooler, aftercooler,
        tanks, regulator, tools). Build phase only."""
        self._require_build_phase()
        self.set_plan(self.build.with_option(part, value))

    def set_plan(self, plan):
        """Choose a whole plan (a Plan or its as_dict()). The tool triggers keep their state by position."""
        self._require_build_phase()
        plan = _as_plan(plan)
        opened = self.operator["tools_open"]
        self.build = plan
        self.operator["tools_open"] = [opened[i] if i < len(opened) else False for i in range(len(plan.tools))]

    def set_budget(self, budget):
        """The budget rule: a dollar amount (presets catalog.BUILD_BUDGETS, or a custom amount in
        catalog.BUILD_BUDGET_RANGE) or None for unlimited. Build phase only."""
        self._require_build_phase()
        self.mission = replace(self.mission, budget=_check_budget(budget))

    def set_conditions(self, time_limit=_UNSET, T_room=_UNSET, P_room=_UNSET, initial_P=_UNSET):
        """Run length (s), room temperature (K) and pressure (kPa) and starting tank pressure (kPa); None keeps
        the default, an omitted argument keeps the present value. Checked like free play. Build phase only."""
        if self.phase != "build":
            raise WrongPhase("Starting conditions are set before the run.")
        m = self.mission
        keep = lambda new, old: old if new is _UNSET else new
        mission = missions.build_mode(m.budget, keep(time_limit, m.time_limit), keep(initial_P, m.initial_P),
                                      keep(T_room, m.T_room), keep(P_room, m.P_room))
        _check_conditions(mission)
        self.mission = mission

    # ------------------------------------------------------------------ operator controls
    def set_controls(self, **changes):
        if self.phase not in ("build", "running"):
            raise WrongPhase("The run is over: operator controls no longer have any effect.")
        new = dict(self.operator)
        for name, value in changes.items():
            if name not in BUILD_CONTROLS:     # "aftercooler" and "intercooler" are both: here the on/bypass valve
                if name in EQUIPMENT_FIELDS or name in Plan.__dataclass_fields__:
                    raise EquipmentLocked(f"{name} is equipment: choose it in the build phase (reset to change it).")
                raise InvalidControl(f"Unknown control {name!r}; Build mode has {list(BUILD_CONTROLS)}.")
            new[name] = value
        self._validate(new)
        self.operator = new
        if self.phase == "running":
            self.script.append((self.state.t, _copy_controls(changes)))

    def set_tool(self, index, open_):
        """Pull (True) or release (False) the trigger of tool `index` (1, 2 or 3)."""
        n = len(self.build.tools)
        if not (isinstance(index, int) and not isinstance(index, bool) and 1 <= index <= n):
            raise InvalidControl(f"There is no tool {index!r}; this plant has {n}.")
        opened = list(self.operator["tools_open"])
        opened[index - 1] = open_
        self.set_controls(tools_open=opened)

    def _validate(self, op):
        for name in BUILD_NUMERIC:
            if not _is_number(op[name]):
                raise InvalidControl(f"{name} must be a finite number.")
            op[name] = float(op[name])
        _check_switch(op)
        if op["intercooler"] not in ("on", "bypass"):
            raise InvalidControl("intercooler must be 'on' or 'bypass'.")
        if not REGULATOR_P_RANGE[0] <= op["P_reg"] <= REGULATOR_P_RANGE[1]:
            raise InvalidControl(f"The regulator setting must be between {REGULATOR_P_RANGE[0]:.0f} and "
                                 f"{REGULATOR_P_RANGE[1]:.0f} kPa.")
        opened = op["tools_open"]
        if not (isinstance(opened, (list, tuple)) and len(opened) == len(self.build.tools)
                and all(isinstance(o, bool) for o in opened)):
            raise InvalidControl(f"tools_open needs one True or False per tool ({len(self.build.tools)}).")
        op["tools_open"] = list(opened)

    def _controls(self, t) -> Controls:
        op, m, plan = self.operator, self.mission, self.build
        base = Controls(run=op["mode"] != "off", auto=op["mode"] == "auto", P_low=op["P_low"], P_high=op["P_high"])
        if m.T_room is not None:
            base = replace(base, T_amb=m.T_room)
        if m.P_room is not None:
            base = replace(base, P_amb=m.P_room)
        c = plan.controls(base, tools_open=op["tools_open"])
        # an air-cooled cooler cannot cool the air below the room air it blows through (as in missions)
        return replace(c, cooler_on=plan.has_cooler and op["aftercooler"] == "on", T3_set=max(c.T3_set, c.T_amb),
                       intercooler_on=plan.has_intercooler and op["intercooler"] == "on",
                       T_ic_set=max(c.T_ic_set, c.T_amb), P_reg=op["P_reg"] if plan.regulator else math.inf)

    def _sustained_demand(self, t):
        """What the tools whose triggers are held draw while the tank can supply them (for the cannot_keep_up
        alarm): their demand, or less when a regulator is set below a tool's minimum (alarms.open_demand)."""
        return alarm_rules.open_demand(self._controls(t))[0]

    def _live_alarms(self, seen) -> dict:
        """A tool's starved warning goes once its trigger is released; reserve_low once every tool is closed."""
        opened = [o for o, _, _ in tools(self._c)]
        drop = {("tool_starved" if i == 1 else f"tool_starved_{i}") for i, o in enumerate(opened, 1) if not o}
        if not any(opened):
            drop.add("reserve_low")
        return {k: a for k, a in seen.items() if k not in drop}

    def _plan(self) -> Plan:
        return self.build

    def _tool_ratings(self) -> list:
        return [dict(key=t.key, name=t.name, demand=t.demand, P_min=t.P_min, price=t.price)
                for t in self.build.tool_types()]

    # ------------------------------------------------------------------ run
    def start(self):
        super().start()
        self.script = [(0.0, _copy_controls(self.operator))]

    def reset(self):
        super().reset()
        self.script = []

    def finish(self) -> BuildSummary:
        """End the run now (if still running) and return its BuildSummary."""
        if isinstance(self._summary, BuildSummary):
            return self._summary
        base = super().finish()
        m = self.mission
        self._summary = BuildSummary(**{f: getattr(base, f) for f in RunSummary.__dataclass_fields__},
                                     plan=self.build.as_dict(), budget=self.budget, measures=build_measures(self),
                                     script=[(t, _copy_controls(ch)) for t, ch in self.script],
                                     conditions=dict(time_limit=m.time_limit, T_room=m.T_room, P_room=m.P_room,
                                                     initial_P=m.initial_P))
        return self._summary


def _copy_controls(changes) -> dict:
    return {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in changes.items()}


def build_measures(session: BuildSession) -> dict:
    """The engineering measures of a Build-mode run (no pass or fail). Units: s, kJ/kg, K, kPa abs, kg, $, $/yr.

    t_first_cutout       first time the pressure switch stopped the compressor (None if it never did)
    energy_per_kg        shaft work per kg delivered by the compressor (None before any delivery)
    T2_max_stages        hottest discharge of each compression stage
    P_min_supply, P_max_supply, swing   lowest and highest pressure at the tools while any tool was open, and
                         the difference; supplied_fraction: share of the tools' open time at or above their
                         minimum pressure
    tools                per tool: name, demand, P_min, open and starved time, air used, lowest supply pressure
    annual_equipment, annual_electricity, annual_total   yearly cost (costs.annual_cost, game rules)
    warnings             the warning log (id, title, level, first seen, duration, occurrences)
    mass_residual_rel, energy_residual_rel   conservation residuals relative to the amounts that moved
    """
    st, s, c, plan = session.stats, session.state, session._c, session.build
    annual = costs.annual_cost(plan.price(), st.effectiveness or c.eta_c)
    bal = balances(s, c)
    kinds = plan.tool_types()
    tool_rows = [dict(index=i + 1, key=k.key, name=k.name, demand=k.demand, P_min=k.P_min,
                      t_open=st.tool_open_time[i], t_starved=st.tool_starved_time[i], m_used=st.tool_used[i],
                      P_min_supply=st.P_min_supply[i]) for i, k in enumerate(kinds)]
    return dict(
        duration=s.t, t_first_cutout=st.t_first_cutout, t_service=st.t_service, energy_per_kg=st.energy_per_kg,
        effectiveness=st.effectiveness, W_c=st.W_c, m_in=st.m_in, m_tools=st.m_tool, m_relief=st.m_relief,
        Q_ac=st.Q_ac, Q_ic=s.Q_ic, Q_loss=st.Q_loss, T2_max_stages=list(st.T2_max_stages), T_max=st.T_max,
        P_min_tank=st.P_min_tool, P_min_supply=st.P_min_supply_any, P_max_supply=st.P_max_supply_any,
        swing=st.pressure_swing, supplied_fraction=st.supplied_fraction, tools=tool_rows,
        t_starved_total=sum(st.tool_starved_time), starts=st.starts, peak_start_rate=st.peak_start_rate,
        price=plan.price(), spend=session.spend, budget=session.budget, over_budget=session.over_budget,
        annual_equipment=annual["capital"], annual_electricity=annual["electricity"], annual_total=annual["total"],
        run_electricity=costs.electricity_cost(st.W_c),
        warnings=[dict(id=a["id"], title=a["title"], level=a["level"], first_seen=a["first_seen"],
                       duration=a["duration"], occurrences=a["occurrences"]) for a in session.alarm_log.values()],
        mass_residual_rel=bal["mass_rel"], energy_residual_rel=bal["energy_rel"],
        mass_residual=bal["mass_res"], energy_residual=bal["energy_res"])


# --------------------------------------------------------------------------- constructors and batch runs
def new_free_play(build: Build = None, time_limit=3600.0, schedule=None, initial_P=None, T_room=None,
                  P_room=None) -> Session:
    """Free play. `T_room` (K) and `P_room` (kPa) set the room and intake air; None keeps 20 C, 101.325 kPa."""
    return Session(missions.free_play(time_limit, schedule, initial_P, T_room, P_room), build)


def new_mission(key, build: Build = None) -> Session:
    if key != "free_play" and key not in missions.MISSIONS:
        raise InvalidOption(f"Unknown mission {key!r}; choose from {list(missions.MISSIONS)}.")
    return Session(missions.get(key), build)


def simulate(build, mission_or_scenario, operator_script=None, dt=5.0, prediction=None, label=None) -> RunSummary:
    """Run a whole mission or free-play scenario headless at full speed.

    build                Build, a Build dict, or None (the mission's starting equipment, else the default)
    mission_or_scenario  a mission key, a Mission (missions.free_play(...) for free play)
    operator_script      None; a dict of operator settings applied before the start; a list of
                         (t, settings) events (each applied at exactly time t); or a callable(view) -> settings
                         or None, called after every step
    prediction           Predict the Sag: a pressure in kPa or a callable(view) -> kPa
    """
    mission = missions.get(mission_or_scenario) if isinstance(mission_or_scenario, str) else mission_or_scenario
    if isinstance(build, dict):
        build = Build.from_dict(build)
    session = Session(mission, build)
    script, events = None, []
    if callable(operator_script):
        script = operator_script
    elif isinstance(operator_script, dict):
        events = [(0.0, operator_script)]
    elif operator_script:
        events = sorted(operator_script, key=lambda e: e[0])
    while events and events[0][0] <= 0.0:
        session.set_controls(**events.pop(0)[1])
    session.start()
    while session.phase in ("running", "awaiting_prediction"):
        if session.phase == "awaiting_prediction":
            if prediction is None:
                raise GameError("This mission needs a prediction.")
            session.submit_prediction(prediction(session.view()) if callable(prediction) else prediction)
            break
        t = session.state.t
        horizon = t + dt
        if events:
            horizon = min(horizon, events[0][0])
        view = session.step(horizon - t)
        if session.phase != "running":
            continue                             # finished, or waiting for the prediction
        while events and events[0][0] <= session.state.t + 1e-9:
            session.set_controls(**events.pop(0)[1])
        if script:
            changes = script(view)
            if changes:
                session.set_controls(**changes)
    summary = session.finish()
    summary.label = label or f"{mission.title}: {', '.join(build_names(session.build))}"
    return summary


def _tank_volume(run) -> float:
    """Total receiver volume (m3) of a finished run: a Build-mode plan, or a mission or free-play Build."""
    if "plan" in run:
        return sum(Plan.from_dict(run["plan"]).tank_volumes())
    return Build.from_dict(run["build"]).controls().V


def build_names(build: Build):
    return [o.name for o in build.options().values()]


# --------------------------------------------------------------------------- comparison
COMPARE_METRICS = (       # (key, label, unit, getter on a RunSummary dict)
    ("P_final", "Final tank pressure", "kPa", lambda r: r["final"]["P"]),
    ("V", "Tank volume", "L", lambda r: 1000.0 * _tank_volume(r)),
    ("T_final", "Final tank temperature", "K", lambda r: r["final"]["T"]),
    ("T_max", "Hottest tank air", "K", lambda r: r["stats"]["T_max"]),
    ("T2_max", "Hottest compressor discharge", "K", lambda r: r["stats"]["T2_max"]),
    ("m_final", "Air in tank", "kg", lambda r: r["final"]["m"]),
    ("P_settled", "Settled pressure", "kPa", lambda r: r["final"]["P_settled"]),
    ("m_in", "Air delivered by compressor", "kg", lambda r: r["stats"]["m_in"]),
    ("m_tool", "Air used by tool", "kg", lambda r: r["stats"]["m_tool"]),
    ("W_c", "Compressor work", "kJ", lambda r: r["stats"]["W_c"]),
    ("Q_ac", "Heat removed by aftercooler", "kJ", lambda r: r["stats"]["Q_ac"]),
    ("Q_loss", "Heat lost from tank", "kJ", lambda r: r["stats"]["Q_loss"]),
    ("energy_per_kg", "Work per kg delivered", "kJ/kg", lambda r: r["stats"]["energy_per_kg"]),
    ("effectiveness", "Compression effectiveness", "-", lambda r: r["stats"]["effectiveness"]),
    # the fill time the scorecard judged (None when it was never reached or does not apply), and separately
    # the time to the service pressure, so one row never mixes the two
    ("t_fill", "Fill time", "s", lambda r: next((c["value"] for c in r["scorecard"]["criteria"]
                                                 if c["key"] == "fill"), None)),
    ("t_service", f"Time to {costs.SERVICE_PRESSURE:.0f} kPa", "s", lambda r: r["stats"]["t_service"]),
    ("swing", "Pressure swing in service", "kPa", lambda r: r["stats"]["pressure_swing"]),
    ("P_min_tool", "Lowest pressure at the tool", "kPa", lambda r: r["stats"]["P_min_tool"]),
    ("starts", "Compressor starts", "", lambda r: r["stats"]["starts"]),
    ("t_starved", "Tool starved time", "s", lambda r: r["stats"]["t_starved"]),
    ("electricity", "Run electricity cost", "$", lambda r: costs.electricity_cost(r["stats"]["W_c"])),
    ("annual_cost", "Total operating cost", "$/yr", lambda r: r["scorecard"]["annual"]["total"]),
    ("build_price", "Equipment price", "$", lambda r: r["build_price"]),
    ("score", "Overall score", "/100", lambda r: r["scorecard"]["overall"]),
    ("stars", "Stars", "", lambda r: r["scorecard"]["stars"]),
)


def compare(run_a, run_b) -> list:
    """Metric-by-metric differences between two finished runs (RunSummary or its as_dict()): b - a."""
    a = run_a.as_dict() if isinstance(run_a, RunSummary) else run_a
    b = run_b.as_dict() if isinstance(run_b, RunSummary) else run_b
    out = []
    for key, label, unit, get in COMPARE_METRICS:
        va, vb = get(a), get(b)
        diff = None if va is None or vb is None else vb - va
        # no ratio for temperatures: the engine's kelvin ratio would read wrong beside Celsius values
        rel = None if diff is None or va == 0 or unit == "K" else diff / abs(va)
        out.append(dict(key=key, label=label, unit=unit, a=_f(va), b=_f(vb), diff=_f(diff), rel=_f(rel)))
    return out


# --------------------------------------------------------------------------- Build mode: runs and comparison
def new_build(plan=None, budget=None, time_limit=3600.0, T_room=None, P_room=None, initial_P=None) -> BuildSession:
    """Build mode. `plan`: a catalog.Plan or its as_dict() (None: catalog.STANDARD_PLAN); `budget`: $ or None
    for unlimited; the run length (s), room (K, kPa) and starting pressure (kPa) are checked as in free play."""
    return BuildSession(plan, budget, time_limit, T_room, P_room, initial_P)


def simulate_build(plan, script=None, budget=None, time_limit=3600.0, T_room=None, P_room=None, initial_P=None,
                   dt=5.0, label=None) -> BuildSummary:
    """Run a Build-mode plant headless. `script` is a list of (t, operator changes) events, each applied at
    exactly time t (those at t <= 0 before the start), as in BuildSummary.script."""
    session = new_build(plan, budget, time_limit, T_room, P_room, initial_P)
    events = sorted(script or [], key=lambda e: e[0])
    while events and events[0][0] <= 0.0:
        session.set_controls(**events.pop(0)[1])
    session.start()
    while session.phase == "running":
        t = session.state.t
        horizon = min(t + dt, events[0][0]) if events else t + dt
        session.step(horizon - t)
        while session.phase == "running" and events and events[0][0] <= session.state.t + 1e-9:
            session.set_controls(**events.pop(0)[1])
    summary = session.finish()
    summary.label = label or "Build: " + ", ".join(p["name"] for p in session.build.parts())
    return summary


# (key, label, unit, getter on BuildSummary.measures); a stage or tool the plant does not have gives None
BUILD_METRICS = (
    ("t_first_cutout", "Time to first cut-out", "s", lambda m: m["t_first_cutout"]),
    ("energy_per_kg", "Work per kg delivered", "kJ/kg", lambda m: m["energy_per_kg"]),
    ("T2_max_1", "Hottest discharge, stage 1", "K", lambda m: m["T2_max_stages"][0]),
    ("T2_max_2", "Hottest discharge, stage 2", "K",
     lambda m: m["T2_max_stages"][1] if len(m["T2_max_stages"]) > 1 else None),
    ("T_max", "Hottest tank air", "K", lambda m: m["T_max"]),
    ("P_min_supply", "Lowest pressure at the tools", "kPa", lambda m: m["P_min_supply"]),
    ("swing", "Pressure swing at the tools", "kPa", lambda m: m["swing"]),
    ("t_starved", "Tool starved time, all tools", "s", lambda m: m["t_starved_total"]),
    ("supplied_fraction", "Share of tool time at pressure", "-", lambda m: m["supplied_fraction"]),
    ("starts", "Compressor starts", "", lambda m: m["starts"]),
    ("m_in", "Air delivered by compressor", "kg", lambda m: m["m_in"]),
    ("W_c", "Compressor work", "kJ", lambda m: m["W_c"]),
    ("price", "Equipment price", "$", lambda m: m["price"]),
    ("annual_equipment", "Yearly cost: equipment", "$/yr", lambda m: m["annual_equipment"]),
    ("annual_electricity", "Yearly cost: electricity", "$/yr", lambda m: m["annual_electricity"]),
    ("annual_total", "Yearly cost: total", "$/yr", lambda m: m["annual_total"]),
    ("warnings", "Different warnings raised", "", lambda m: len(m["warnings"])),
    ("mass_residual_rel", "Mass residual (relative)", "-", lambda m: m["mass_residual_rel"]),
    ("energy_residual_rel", "Energy residual (relative)", "-", lambda m: m["energy_residual_rel"]),
)


def compare_builds(run_a, run_b) -> dict:
    """What changed from build run a to build run b (BuildSummary or its as_dict()).

    parts    the plan fields that differ: dict(part, a, b)
    metrics  every BUILD_METRICS measure as dict(key, label, unit, a, b, diff = b - a, rel = diff/|a|); diff and
             rel are None when either side lacks the measure, and rel is None for temperatures (kelvin ratio)
    """
    a = run_a.as_dict() if isinstance(run_a, RunSummary) else run_a
    b = run_b.as_dict() if isinstance(run_b, RunSummary) else run_b
    parts = [dict(part=k, a=a["plan"][k], b=b["plan"][k]) for k in a["plan"] if a["plan"][k] != b["plan"][k]]
    metrics = []
    for key, label, unit, get in BUILD_METRICS:
        va, vb = get(a["measures"]), get(b["measures"])
        diff = None if va is None or vb is None else vb - va
        rel = None if diff is None or va == 0 or unit == "K" else diff / abs(va)
        metrics.append(dict(key=key, label=label, unit=unit, a=_f(va), b=_f(vb), diff=_f(diff), rel=_f(rel)))
    return dict(parts=parts, metrics=metrics)


def standard_run(run, dt=5.0) -> BuildSummary:
    """The standard plant (catalog.standard_counterpart: the standard supply side with the same tools) operated
    exactly as `run` was: the same script of operator changes, conditions and run length, no budget."""
    d = run.as_dict() if isinstance(run, RunSummary) else run
    if not d["duration"] > 0.0:
        raise WrongPhase("The run must last some time before it can be compared.")
    plan = catalog.standard_counterpart(Plan.from_dict(d["plan"]))
    cond = dict(d["conditions"], time_limit=d["duration"])
    return simulate_build(plan, script=d["script"], dt=dt, label="Standard plant", **cond)


def compare_to_standard(run, dt=5.0) -> dict:
    """compare_builds(standard plant run the same way, run): what the player's choices changed (b - a)."""
    return compare_builds(standard_run(run, dt), run)
