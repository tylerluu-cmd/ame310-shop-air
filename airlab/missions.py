"""Missions: engineering objectives, budgets, tool-demand schedules and the controls each one unlocks.

A mission is pure data. game.Session runs it: the player buys equipment inside the budget, the run starts,
the schedule drives the tool, and each objective is a named pass/fail test on a physical quantity from
stats.RunStats, evaluated live. The targets are tuned (by engine sweeps over the whole catalog) so that the
cheapest build fails, buying the best of everything exceeds the budget, the reference build in
REFERENCE_SOLUTIONS passes with 2 stars, and the build in THREE_STAR_SOLUTIONS earns 3 stars;
tests/test_missions.py checks all of these. Objectives, budgets and scoring references are game rules,
stated as such; the physics they judge comes from the engine.
"""
import math
from dataclasses import dataclass, field

from .catalog import Build

# Operator controls that a mission can unlock (equipment is always chosen in the build phase).
CONTROL_GROUPS = ("mode", "switch", "aftercooler", "tool", "tool_pressure")
EPS = 1e-6     # s, time tolerance at schedule breakpoints
P_RELIEF = 1100.0          # kPa abs, the relief-valve setting of every plant (plant.Controls default)
P_HIGH_MAX = P_RELIEF - 50.0   # kPa abs, highest cut-out the switch accepts (50 kPa below the relief valve)


@dataclass(frozen=True)
class ToolSchedule:
    """Piecewise-constant tool demand: `events` are (time s, valve open, demand kg/s), sorted by time.

    With `period` set, the pattern repeats every `period` seconds after `start`. The session splits its
    steps at every change, so the demand switches at the same instant whatever the step size.
    """
    events: tuple
    period: float = None
    start: float = 0.0

    @classmethod
    def cycle(cls, on, off, demand, start=0.0):
        """Tool open for `on` s, closed for `off` s, repeating from `start`."""
        return cls(events=((0.0, True, demand), (on, False, 0.0)), period=on + off, start=start)

    def _base(self, t):
        """Absolute start time of the repetition containing t (a time within EPS of a breakpoint counts as
        on it, so floating-point round-off never leaves a sliver of the old setting)."""
        if not self.period:
            return self.start
        return self.start + math.floor((t - self.start + EPS) / self.period) * self.period

    def at(self, t):
        """(open, demand) at time t."""
        state = (False, 0.0)
        if t < self.start - EPS:
            return state
        base = self._base(t)
        for te, open_, demand in self.events:
            if base + te <= t + EPS:
                state = (open_, demand)
        return state

    def next_change(self, t):
        """First time more than EPS after t at which the demand changes (inf if never)."""
        if t < self.start - EPS:
            return self.start
        base = self._base(t)
        for b in ((base, base + self.period) if self.period else (base,)):
            for te, _, _ in self.events:
                if b + te > t + EPS:
                    return b + te
        return math.inf

    def average_demand(self):
        """Time-averaged demand over one period, kg/s (for the mission brief)."""
        if not self.period:
            return self.events[-1][2] if self.events[-1][1] else 0.0
        times = [e[0] for e in self.events] + [self.period]
        return sum((times[i + 1] - times[i]) * (d if o else 0.0)
                   for i, (_, o, d) in enumerate(self.events)) / self.period


@dataclass(frozen=True)
class Objective:
    """A pass/fail test: RunStats.<metric> <sense> target.

    ">=" objectives pass once the value reaches the target (or, with final=True, only when checked at the
    end). "<=" objectives fail the moment the value exceeds the target and pass at the end of the run if
    they never did; a "<=" metric that is still None at the end (a target never reached) fails.
    """
    id: str
    label: str
    metric: str
    sense: str
    target: float
    unit: str
    live: str = None         # RunStats attribute shown as progress while `metric` is still None
    final: bool = False
    tolerance: float = 1e-9  # slack on the comparison, in the objective's unit


def evaluate_objective(obj: Objective, stats, finished: bool) -> dict:
    """Status of one objective: 'pending', 'passed' or 'failed', with its value and a 0-1 progress.

    "live" is True while the value shown is the objective's running stand-in (obj.live, for example the
    settled pressure of the tank as it is now) because the judged quantity does not exist yet.

    `finished` means the mission's end condition was reached, so a "<=" limit that was never broken has held
    for the whole run. evaluate_objectives handles a run that was stopped before that point.
    """
    value = getattr(stats, obj.metric)
    shown = value if value is not None or obj.live is None else getattr(stats, obj.live)
    if obj.sense == "<=":
        if obj.metric == "t_target" and value is None and stats.t > obj.target:
            status = "failed"
        elif value is not None and value > obj.target + obj.tolerance:
            status = "failed"
        elif finished:
            status = "passed" if value is not None else "failed"
        else:
            status = "pending"
        progress = (shown / obj.target) if (shown is not None and obj.target > 0) else 0.0
    else:
        if value is not None and value >= obj.target - obj.tolerance and (finished or not obj.final):
            status = "passed"
        elif finished:
            status = "failed"
        else:
            status = "pending"
        progress = (shown / obj.target) if (shown is not None and obj.target > 0) else 0.0
    return dict(id=obj.id, label=obj.label, metric=obj.metric, sense=obj.sense, target=obj.target, unit=obj.unit,
                value=None if shown is None else float(shown), live=value is None and shown is not None,
                status=status,
                progress=float(max(0.0, min(progress, 1.0))))


def evaluate_objectives(objectives, stats, finished: bool, completed: bool) -> list:
    """Every objective of a run. `finished`: the run is over; `completed`: it reached the mission's end
    condition. A run finished early (abandoned) is judged as still running and every objective that is
    still pending fails, so stopping early can never pass a "<=" limit that the rest of the run might break.
    """
    out = [evaluate_objective(o, stats, finished and completed) for o in objectives]
    if finished and not completed:
        for r in out:
            if r["status"] == "pending":
                r["status"] = "failed"
    return out


@dataclass(frozen=True)
class Mission:
    """Everything that defines a mission. Pressures kPa abs, times s, money $."""
    key: str
    title: str
    brief: str
    budget: float                      # None: no limit (free play)
    time_limit: float                  # simulated s (cooling in Predict the Sag is not counted)
    objectives: tuple
    unlocked: frozenset                # subset of CONTROL_GROUPS
    end: str = "time"                  # "time" | "pressure" | "mass" | "cutout"
    end_target: float = None           # kPa for "pressure", kg stored for "mass"
    schedule: ToolSchedule = None
    starting_build: Build = None       # equipment already owned (spend counts only changes)
    locked_slots: frozenset = frozenset()
    initial_P: float = None            # kPa, tank at room temperature (None: atmospheric)
    operator: dict = field(default_factory=dict)   # starting operator settings
    P_tool: float = 620.0              # kPa the tool needs (about 75 psig)
    weights: dict = field(default_factory=dict)    # scorecard criterion -> weight
    fill_target: float = None          # s, reference for the fill-time sub-score
    cost_reference: float = None       # $/yr, reference for the operating-cost sub-score
    hide_settled: bool = False         # keep the settled pressure off the screen until the run is finished
    free: bool = False
    T_room: float = None               # K, intake and room air (None: the engine default, 20 C)
    P_room: float = None               # kPa abs, intake and room air (None: the engine default, 101.325 kPa)

    @property
    def swing_reference(self) -> float:
        """kPa, the stability reference: the window between the tool's pressure and the highest cut-out."""
        return P_HIGH_MAX - self.P_tool

    def summary(self) -> dict:
        return dict(key=self.key, title=self.title, brief=self.brief, budget=self.budget,
                    time_limit=self.time_limit, end=self.end, end_target=self.end_target,
                    unlocked=sorted(self.unlocked), locked_slots=sorted(self.locked_slots), P_tool=self.P_tool,
                    starting_build=None if self.starting_build is None else self.starting_build.as_dict(),
                    average_tool_demand=None if self.schedule is None else self.schedule.average_demand(),
                    hide_settled=self.hide_settled, swing_reference=self.swing_reference,
                    T_room=self.T_room, P_room=self.P_room,
                    objectives=[dict(id=o.id, label=o.label, target=o.target, unit=o.unit, sense=o.sense)
                                for o in self.objectives])


# --------------------------------------------------------------------------- the five missions
# Numbers below come from sweeps of every catalog build through game.simulate (20 C room, 620 kPa tool).
# Stars (scoring.STAR_THRESHOLDS): 1 for passing, 2 at an overall score of 65, 3 at 80. Each mission's
# cost_reference (and fill_target) is a tuning constant of the scoring, not a physical quantity: it is set so
# that a sound passing build earns 2 stars and only the best trade-off reaches 3 (the census of every
# in-budget build against an operator grid of switch bands, aftercooler on/bypass and manual modes is quoted
# per mission). The objectives, not the score, decide pass or fail.

# Discharge limit shared by every mission that can exceed it: the same 320 C model limit as the hot_discharge
# alarm (alarms.DISCHARGE_T_LIMIT), so a run that passes its objectives never shows that alarm.
DISCHARGE = Objective("discharge", "Discharge temperature <= 320°C", "T2_max", "<=", 593.15, "K")

# Shop Ready. In this lumped model (no wall heat capacity, see catalog.py) an insulated tank reaches 800 kPa
# hot and settles near 590 kPa, so it fails. Reaching 800 kPa needs eta >= 0.80 (discharge limit), and 6 min
# needs 4.5 g/s or more on 200 L (300 L takes 370-530 s). The trade-off is how to make a 200 L tank settle
# high enough: a finned wall with the standard cooler (s45/g80/std/t200/finned, $2050, settles 759 kPa) or a
# bare tank with the high-performance cooler (s45/g80/hp/t200/bare, $2050, 737 kPa), a 6 g/s pump on the
# finned tank for speed ($2400, 256 s), or the premium grade for energy ($2400). The bare tank with the
# standard cooler settles 721 kPa and fails. Census: 6 passing builds; the fast 6 g/s finned build is the only
# 3-star one (81.4: its fill score outweighs its higher operating cost), the others score 75-78 (2 stars).
SHOP_READY = Mission(
    key="shop_ready", title="Shop Ready",
    brief="Bring an empty receiver to 800 kPa within 6 minutes without overheating the compressor discharge, "
          "and make sure it still holds at least 735 kPa and 0.27 kg of usable air once it cools to the room.",
    budget=2400.0, time_limit=360.0, end="pressure", end_target=800.0,
    objectives=(
        Objective("reach", "Reach 800 kPa within 360 s", "t_target", "<=", 360.0, "s", live="t"),
        Objective("settled", "Settled pressure at 800 kPa >= 735 kPa", "P_settled_target", ">=", 735.0, "kPa",
                  live="P_settled"),
        Objective("usable", "Usable air (above 620 kPa when cool) >= 0.27 kg", "usable_target", ">=", 0.27,
                  "kg", live="usable_air"),
        DISCHARGE,
    ),
    unlocked=frozenset({"mode", "switch", "aftercooler"}),
    operator=dict(P_low=700.0, P_high=850.0),
    weights=dict(fill=0.4, energy=0.3, cost=0.3), fill_target=360.0, cost_reference=820.0,
)

# Cheapest Air. Storing 2.0 kg takes 942 kPa (settled) in 200 L, 662 kPa in 300 L and 438 kPa in 500 L, and
# the work falls with the storage pressure, so the 310 kJ limit is met by any 500 L plant of eta 0.70 or
# better (281 kJ at eta 0.70) and by a 300 L tank only with the premium grade (about 304 kJ). The two compete
# on price: a 500 L tank with a cheap grade, or a 300 L tank with the premium grade, which scores higher on
# energy. 12 minutes needs at least 3 g/s; 2 g/s stores only 1.44 kg. Census: 13 passing builds; only the
# premium-grade 300 L build earns 3 stars (81.4); the 500 L builds score 66-78 (2 stars).
CHEAPEST_AIR = Mission(
    key="cheapest_air", title="Cheapest Air",
    brief="Store 2.0 kg of air in the receiver within 12 minutes using no more than 310 kJ of compressor work, "
          "without overheating the compressor discharge.",
    budget=2000.0, time_limit=720.0, end="mass", end_target=2.0,
    objectives=(
        Objective("stored", "Store 2.0 kg within 12 min", "stored_mass", ">=", 2.0, "kg"),
        Objective("energy", "Compressor work <= 310 kJ", "W_c", "<=", 310.0, "kJ"),
        DISCHARGE,
    ),
    unlocked=frozenset({"mode", "switch", "aftercooler"}),
    operator=dict(P_low=900.0, P_high=1000.0),
    weights=dict(fill=0.2, energy=0.5, cost=0.3), fill_target=720.0, cost_reference=750.0,
)

# The tool must never be starved: the same test as the tool_starved alarm. A compressor that restarts exactly
# at the tool's pressure (P_low = P_tool) leaves 1e-9 to 1e-7 s of "starved" time from the solver's event
# location, which would make the result depend on the step size, so STARVED_TOLERANCE (far below anything a
# tool could feel) is allowed here and in alarms.py.
STARVED_TOLERANCE = 1e-3   # s
SUPPLIED = Objective("supplied", "Tool never starved (tank >= 620 kPa while it runs)", "t_starved", "<=", 0.0,
                     "s", tolerance=STARVED_TOLERANCE)
# No short-cycling: the same 10 starts per hour as the short_cycle alarm (alarms.SHORT_CYCLE_MAX_RATE).
CYCLING = Objective("cycling", "No short-cycling: <= 10 starts per hour", "peak_start_rate", "<=", 10.0,
                    "starts/h")
# Game rule: the tank air sent to the tool must not exceed 60 C (an assumed tool rating).
TOOL_AIR = Objective("tool_air", "Tank air <= 60°C", "T_max", "<=", 333.15, "K")

# Keep the Tool Running. Average demand 4.0 g/s. A 2 g/s compressor runs out of stored air; 3 g/s cannot
# sustain the demand (the cannot_keep_up forecast shows) but a 500 L tank carries it through the 10 minutes,
# a legitimate strategy for a job of fixed length. Hot uncooled air holds the pressure up (P = mRT/V) but fails
# the 60 C tool-air limit on small tanks. A cut-out near 800 kPa needs eta >= 0.80 for the discharge limit, and
# 100 L restarts faster than 10 per hour except with a wide high band. Census: 10 passing builds: 3 g/s on
# 500 L, eta 0.80 with no cooler ($1700) or with the standard cooler ($1900, best bypassed), or eta 0.88 with no
# cooler ($2050); 4.5 g/s eta 0.80 with the standard cooler on 200 L ($1750), 300 L ($1900) or an insulated
# 300 L ($2050); eta 0.88 with the standard cooler on 200 L ($2100) or 100 L ($1950); the high-performance
# cooler or a finned wall on 200 L ($2050). The two 3 g/s 500 L builds without a cooler earn 3 stars (best
# 81.9). That pump never reaches its cut-out (it delivers less than the 4.0 g/s average), so the switch
# setting hardly matters for them: auto with any band, or manual ON, is the same operation of an undersized
# pump running flat out, and the 500 L of storage carries it through. A finer search found the 4.5 g/s 300 L
# build just reaching 80.2 around a 700/780 kPa band, and the cooler-bypassed 3 g/s 500 L build reaches
# 79.98. The other passing builds score 65-77. The stored 3-star solution is that 4.5 g/s 300 L build, because
# it sustains the average demand; the 3 g/s 500 L builds win only because the job lasts 10 minutes.
KEEP_RUNNING = Mission(
    key="keep_running", title="Keep the Tool Running",
    brief="A die grinder draws 6.0 g/s for 40 s of every minute. For 10 minutes keep it above 620 kPa with air "
          "no hotter than 60°C, with no short-cycling, no hot discharge and no venting.",
    budget=2100.0, time_limit=600.0, end="time",
    objectives=(
        SUPPLIED,
        CYCLING,
        TOOL_AIR,
        # these two close the "leave the compressor in manual ON" loophole (one start, but the tank
        # climbs until the discharge overheats or the relief valve vents)
        DISCHARGE,
        Objective("relief", "Relief valve never vents", "m_relief", "<=", 0.0, "kg"),
    ),
    unlocked=frozenset({"mode", "switch", "aftercooler"}),
    schedule=ToolSchedule.cycle(on=40.0, off=20.0, demand=0.0060, start=5.0),
    initial_P=700.0, operator=dict(P_low=700.0, P_high=900.0),
    weights=dict(stability=0.5, energy=0.2, cost=0.3), cost_reference=720.0,
)

# Fix the Plant. The preset (the "aftercooler off, small tank, narrow band" plant) runs eta 0.70 at 880 kPa
# (discharge about 378 C), has its aftercooler bypassed (tank air above 60 C) and a 60 kPa band on a 100 L tank
# (21 starts in its 10 minutes, about twice a minute, peaking near 210 starts per hour). Free fixes: turn the
# aftercooler on and widen the band. They are not enough: eta 0.70 stays under the discharge limit only below
# about 670 kPa, which leaves too narrow a band above the tool's 620 kPa, and after each cut-out the hot air
# cools and shortens the off-time, so even a wide band on 100 or 200 L restarts faster than 10 per hour. The
# average demand is 2.0 g/s. Repairs that pass inside $1000 (sweep of every build): the cheapest and best-
# scoring is to replace the pump with a 2 g/s industrial unit ($700) that matches the average demand and runs
# almost continuously on the owned 100 L tank, so it hardly cycles; also the industrial grade with a 300 L tank
# ($850), and 2 g/s pumps on finned, insulated or 200 L tanks. Running near full duty is how a correctly sized
# compressor behaves, so it is an intended answer. Census: 9 passing builds; 3 stars only for the 2 g/s
# industrial pump with the standard cooler on the owned 100 L tank (bare or finned) with the cut-in at 700-760
# kPa (best 83.0, near the discharge limit because the tank starts at 820 kPa); the other repairs score 66-77 (2
# stars).
FIX_THE_PLANT = Mission(
    key="fix_the_plant", title="Fix the Plant",
    brief="This shop's plant overheats, short-cycles and sends hot air to the tools. With a $1,000 repair "
          "budget, make it run 10 minutes of tool work cleanly.",
    budget=1000.0, time_limit=600.0, end="time",
    objectives=(SUPPLIED, CYCLING, DISCHARGE, TOOL_AIR),
    unlocked=frozenset({"mode", "switch", "aftercooler"}),
    schedule=ToolSchedule.cycle(on=30.0, off=30.0, demand=0.0040, start=5.0),
    starting_build=Build(size="s45", grade="g70", cooler="std", tank="t100", wall="bare"),
    initial_P=820.0, operator=dict(P_low=820.0, P_high=880.0, aftercooler="bypass"),
    weights=dict(stability=0.4, energy=0.3, cost=0.3), cost_reference=750.0,
)

# Predict the Sag. All equipment is fixed; the player sets the cut-out pressure and predicts. In this lumped
# model the insulated tank keeps nearly all the compression heat (no wall heat capacity), so the sag is
# large: a prediction of "no sag" misses by far more than the 10 % tolerance at any cut-out, and so does a
# guess "a little below the cut-out". The tolerance is relative to the sag, so a low cut-out with a small
# sag is no easier. The isochoric answer P_cut*T_room/T_cut is exact because m and V do not change while the
# tank cools (ideal gas, Borgnakke & Sonntag 10e Sec. 2.8 Eq. 2.9: P/T = mR/V stays constant). Stars: the
# plant is fixed, so the score is set by the prediction. An exact prediction scores 81.7-82.5 (3 stars, by
# cut-out); 3 stars need an error within about 2.5-3.6 % of the sag, and a prediction that only just meets
# the 10 % objective scores about 75 (2 stars). The standard grade (eta 0.70) stays under the discharge
# limit only below about 670 kPa, so the cut-out is also a choice (the default 650 kPa cut-out leaves the tank
# air at 224 C, and it sags 267 kPa as it cools).
PREDICT_THE_SAG = Mission(
    key="predict_sag", title="Predict the Sag",
    brief="Fill the insulated tank with no aftercooler until the compressor cuts out (without overheating its "
          "discharge), then predict the pressure it will settle to once the air has cooled to the room.",
    budget=0.0, time_limit=720.0, end="cutout",
    objectives=(
        Objective("prediction", "Prediction error within 10 % of the sag", "prediction_error_pct", "<=",
                  10.0, "%"),
        DISCHARGE,
    ),
    hide_settled=True,
    unlocked=frozenset({"switch"}),
    starting_build=Build(size="s3", grade="g70", cooler="none", tank="t200", wall="insulated"),
    locked_slots=frozenset({"size", "grade", "cooler", "tank", "wall"}),
    operator=dict(P_low=450.0, P_high=650.0),
    weights=dict(prediction=0.7, energy=0.15, cost=0.15), cost_reference=420.0,
)

MISSIONS = {m.key: m for m in (SHOP_READY, CHEAPEST_AIR, KEEP_RUNNING, FIX_THE_PLANT, PREDICT_THE_SAG)}


def free_play(time_limit=3600.0, schedule: ToolSchedule = None, initial_P=None, T_room=None, P_room=None) -> Mission:
    """Free play: every control unlocked, no budget, no objectives; costs and the scorecard still computed.

    With a `schedule` the schedule drives the tool and the tool controls are not offered. Fill time is the
    time to reach costs.SERVICE_PRESSURE (800 kPa) whatever the switch setting, against a 500 s reference
    (the default build takes 507 s). The starting pressure, time limit and room conditions (intake air,
    Part F's inlet pressure and temperature) are checked by game.Session. The switch starts at 700/800 kPa:
    with free play's default build (game.FREE_PLAY_BUILD, eta 0.80) the discharge then stays under
    the 320 C model limit, so an untouched run breaks no limit.
    """
    groups = set(CONTROL_GROUPS) - ({"tool"} if schedule is not None else set())
    return Mission(key="free_play", title="Free play", brief="Run the plant any way you like.", budget=None,
                   time_limit=time_limit, objectives=(), unlocked=frozenset(groups), schedule=schedule,
                   initial_P=initial_P, weights=dict(fill=0.25, energy=0.25, stability=0.25, cost=0.25),
                   fill_target=500.0, cost_reference=650.0, free=True, operator=dict(P_low=700.0, P_high=800.0),
                   T_room=T_room, P_room=P_room)


def build_mode(budget=None, time_limit=3600.0, initial_P=None, T_room=None, P_room=None) -> Mission:
    """Build mode: the player assembles a plant (catalog.Plan) within `budget` ($, None = unlimited) and runs
    it. There are no objectives, so nothing passes or fails; the scorecard is computed with free play's
    weights and references, and the results screen reports engineering measures (game.build_measures). The
    tools' demands and pressures come from the tool catalog, so only their triggers are operator controls."""
    fp = free_play(time_limit, None, initial_P, T_room, P_room)
    return Mission(key="build", title="Build", brief="Put a plant together from the parts on the floor and see what it does.",
                   budget=budget, time_limit=time_limit, objectives=(),
                   unlocked=frozenset(CONTROL_GROUPS) - {"tool_pressure"}, initial_P=initial_P, weights=fp.weights,
                   fill_target=fp.fill_target, cost_reference=fp.cost_reference, free=True,
                   operator=dict(fp.operator), T_room=T_room, P_room=P_room)


def get(key) -> Mission:
    if key == "free_play":
        return free_play()
    return MISSIONS[key]


# --------------------------------------------------------------------------- reference solutions
def isochoric_prediction(view):
    """The physics answer for Predict the Sag, from what the screen shows at cut-out: mass and volume are
    fixed while the tank cools, so by the ideal-gas law (Borgnakke & Sonntag 10e Sec. 2.8 Eq. 2.9, PV = mRT)
    P/T is constant and P_settled = P_cut * T_room / T_cut."""
    p = view["prediction"]
    return p["P_cut"] * view["room"]["T"] / p["T_cut"]


# One winning setup per mission, inside its budget: the build, the operator settings applied at t = 0 and,
# for Predict the Sag, the prediction rule. tests/test_missions.py runs each through game.simulate and pins
# its score and stars.
REFERENCE_SOLUTIONS = {
    "shop_ready": dict(build=Build(size="s45", grade="g80", cooler="std", tank="t200", wall="finned"),
                       operator=dict(mode="auto", P_low=700.0, P_high=850.0)),
    "cheapest_air": dict(build=Build(size="s3", grade="g80", cooler="none", tank="t500", wall="bare"),
                         operator=dict(mode="auto", P_low=500.0, P_high=600.0)),
    "keep_running": dict(build=Build(size="s45", grade="g80", cooler="std", tank="t200", wall="bare"),
                         operator=dict(mode="auto", P_low=680.0, P_high=800.0)),
    "fix_the_plant": dict(build=Build(size="s45", grade="g80", cooler="std", tank="t300", wall="bare"),
                          operator=dict(mode="auto", P_low=650.0, P_high=800.0, aftercooler="on")),
    "predict_sag": dict(build=Build(size="s3", grade="g70", cooler="none", tank="t200", wall="insulated"),
                        operator=dict(P_low=450.0, P_high=650.0), prediction=isochoric_prediction),
}

# A second, different winning answer per equipment mission (each differs from the reference in the tank, the
# compressor or the aftercooler), showing that the missions are trade-offs with several solutions. Like the
# references these are sound, typical answers that earn 2 stars. The high-performance cooler lets a bare tank
# pass Shop Ready where the standard cooler fails.
ALTERNATIVE_SOLUTIONS = {
    "shop_ready": dict(build=Build(size="s45", grade="g80", cooler="hp", tank="t200", wall="bare"),
                       operator=dict(mode="auto", P_low=700.0, P_high=850.0)),
    "cheapest_air": dict(build=Build(size="s3", grade="g80", cooler="std", tank="t500", wall="bare"),
                         operator=dict(mode="auto", P_low=500.0, P_high=600.0)),
    "keep_running": dict(build=Build(size="s45", grade="g80", cooler="hp", tank="t200", wall="bare"),
                         operator=dict(mode="auto", P_low=710.0, P_high=790.0)),
    "fix_the_plant": dict(build=Build(size="s2", grade="g80", cooler="std", tank="t100", wall="insulated"),
                          operator=dict(mode="auto", P_low=680.0, P_high=760.0, aftercooler="on")),
}

# One 3-star setup per mission, inside its budget (tests/test_missions.py pins each at 3 stars). The scoring
# references (cost_reference) are tuned so that only a few builds reach 80 overall (see each mission's
# census note); the reference and alternative solutions above are sound, typical answers that earn 2 stars,
# except Predict the Sag, whose reference already makes the exact prediction. The premium grade decides
# Cheapest Air: it lets a 300 L tank pass where eta 0.80 fails, and tops the scores.
THREE_STAR_SOLUTIONS = {
    "shop_ready": dict(build=Build(size="s6", grade="g80", cooler="std", tank="t200", wall="finned"),
                       operator=dict(mode="auto", P_low=700.0, P_high=850.0)),
    "cheapest_air": dict(build=Build(size="s3", grade="g88", cooler="std", tank="t300", wall="bare"),
                         operator=dict(mode="auto", P_low=700.0, P_high=800.0)),
    "keep_running": dict(build=Build(size="s45", grade="g80", cooler="std", tank="t300", wall="bare"),
                         operator=dict(mode="auto", P_low=700.0, P_high=780.0)),
    "fix_the_plant": dict(build=Build(size="s2", grade="g80", cooler="std", tank="t100", wall="bare"),
                          operator=dict(mode="auto", P_low=720.0, P_high=840.0, aftercooler="on")),
    "predict_sag": dict(build=Build(size="s3", grade="g70", cooler="none", tank="t200", wall="insulated"),
                        operator=dict(P_low=450.0, P_high=650.0), prediction=isochoric_prediction),
}
