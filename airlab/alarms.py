"""Immediate warnings, evaluated after every engine slice.

Each alarm names the plant part it belongs to so the interface can pin it on the diagram. Alarms are judged
from the change between two consecutive engine states (starts, vented mass, starved time), not only from the
end-of-slice snapshot, so an event that starts and ends inside one slice is still reported.

Two levels. A "limit" alarm means an operating limit is being exceeded now. Most missions that can reach one
have an objective on the same quantity with the same limit, but not all: Cheapest Air, for example, has no
cycling objective, so a short_cycle alarm there does not by itself fail the run. A "forecast" alarm
(cannot_keep_up, reserve_low) predicts a shortfall from the present trend; it is advice to act, and a mission
may legitimately be won while one shows (a large tank can carry a small compressor through a 10-minute job
that it could not sustain all day).

The limit values are game rules (stated assumptions), not thermodynamic theory. Limits and why each one can
be both reached and avoided with purchasable equipment:

    short_cycle    a restart less than SHORT_CYCLE_MIN_INTERVAL after the previous start, i.e. more than
                   3600/360 = 10 starts per hour, the game's assumed limit for a small compressor motor.
                   The missions' cycling objectives use the same 10 starts/h limit (stats.peak_start_rate).
                   Reached (tests/test_alarms.py, Keep the Tool Running schedule): 6 g/s, eta 0.80, 100 L,
                   760-810 kPa band. Avoided: the same compressor on a 500 L tank with a 660-820 kPa band.
    tool_starved   the tool is open and the tank is below the tool's required pressure. Reached: the
                   cheapest build (2 g/s) against the 4.0 g/s average demand. Avoided: 4.5 g/s, 200 L.
    cannot_keep_up the compressor is undersized: the tool's SUSTAINED demand exceeds the compressor's rated
                   delivery. Sustained demand is the tool schedule's time average when a schedule drives the
                   tool, and the set demand while the operator holds the valve open, so a burst the compressor
                   can make up on average is not flagged. The value is the time the stored air above the tool's
                   pressure lasts against the average deficit. Same reach/avoid pair as tool_starved.
    reserve_low    the tank is being drawn down right now: the compressor runs for the whole slice, the tool's
                   instantaneous demand exceeds the delivery, and at the present rate of fall the tank reaches
                   the tool's pressure within RESERVE_HORIZON and before the current burst ends (when a schedule
                   says when that is). Once the tank is at or below the tool's pressure there is nothing left to
                   forecast and tool_starved reports it instead. Reached: the cheapest build under the Keep the
                   Tool Running schedule. Avoided: the reference build (200 L buffers each burst).
    hot_discharge  compressor discharge above DISCHARGE_T_LIMIT. The discharge temperature is that of the
                   adiabatic compressor model: T2s/T1 = (P2/P1)^((k-1)/k) (Borgnakke & Sonntag 10e Sec. 6.6
                   Eq. 6.23) and T2 = T1 + (T2s - T1)/eta from the compressor efficiency (Sec. 7.5 Eq. 7.28)
                   with constant cp (Sec. 3.11 Eq. 3.44). A real machine with cylinder cooling runs cooler than
                   this adiabatic estimate, so 320 C is an assumed game limit on the model's prediction, not
                   an equipment rating. In the missions' room (20 C, 101.325 kPa) the highest cut-out that keeps
                   the discharge under 320 C is about 540 / 670 / 820 / 960 kPa for eta = 0.60 / 0.70 / 0.80
                   / 0.88 (a warmer or thinner free-play room changes these): the cut-out pressure and the
                   compressor grade are the player's levers. Reached: economy grade at 900 kPa. Avoided:
                   industrial grade at 800 kPa.
    relief_open    the relief valve is venting. Reached: compressor in manual ON with the tool closed.
                   Avoided: pressure switch in auto (P_high is always below the relief setting).
    over_budget    the equipment bought costs more than the mission budget. Reached: best of everything.
                   Avoided: any reference build.

Build mode (catalog.Plan) adds parts, and the alarms follow them without changing anything above for a
one-stage, one-tool plant:
    hot_discharge_2  the second compression stage's discharge above the same DISCHARGE_T_LIMIT (hot_discharge
                     then refers to the first stage, whose discharge pipe leads to the intercooler).
    tool_starved_2,  tool 2 or tool 3 open below its own minimum pressure (tool_starved is tool 1). With a
    tool_starved_3   regulator every tool is judged against the regulator's outlet pressure.
cannot_keep_up and reserve_low compare the delivery with the total flow the open tools draw when the tank can
supply them, and judge the reserve against the highest minimum pressure among them (the tank must stay above it
for every open tool). With a regulator the tools see at most its set pressure, so each draws the tool rule's flow
at that pressure (less than its rated demand when the set pressure is below its minimum), and the tank only has
to stay above the lower of the set pressure and that highest minimum.
"""
import math
from dataclasses import asdict, dataclass

from .missions import STARVED_TOLERANCE
from .plant import Controls, State, stage_discharge_temperatures, supply_pressure, tool_rule, tools
from .properties import mass, pressure
from .stats import peak_running_pressure

PARTS = ("compressor", "discharge_pipe", "tank", "tool", "plant", "stage_2_discharge", "tool_2", "tool_3")

SHORT_CYCLE_MIN_INTERVAL = 360.0   # s between compressor starts (10 starts per hour)
SHORT_CYCLE_MAX_RATE = 3600.0 / SHORT_CYCLE_MIN_INTERVAL   # starts per hour
DISCHARGE_T_LIMIT = 593.15         # K (320°C), on the adiabatic discharge temperature
RESERVE_HORIZON = 60.0             # s: warn when the falling tank would reach the tool's pressure this soon
LOWER_IS_WORSE = {"cannot_keep_up", "reserve_low"}   # alarms whose value (time left) gets worse as it falls
FORECASTS = {"cannot_keep_up", "reserve_low"}        # level "forecast"; every other alarm is level "limit"
ALARM_IDS = ("short_cycle", "tool_starved", "cannot_keep_up", "reserve_low", "hot_discharge", "relief_open",
             "over_budget", "hot_discharge_2", "tool_starved_2", "tool_starved_3")


@dataclass(frozen=True)
class Alarm:
    id: str                # one of ALARM_IDS
    title: str
    message: str           # one sentence with the live number and the limit
    part: str              # one of PARTS
    value: float
    limit: float
    unit: str

    @property
    def level(self) -> str:
        return "forecast" if self.id in FORECASTS else "limit"

    def as_dict(self):
        return dict(asdict(self), level=self.level)


def _seconds(t):
    """A time left in words: whole seconds, or "under 1 s" so that a forecast never reads "0 s"."""
    return "under 1 s" if t < 1.0 else f"about {t:.0f} s"


def _short_cycle(s1: State):
    starts = [t for t, e in s1.switch_log if e == "on"]
    if len(starts) < 2:
        return None
    gap = starts[-1] - starts[-2]
    if gap >= SHORT_CYCLE_MIN_INTERVAL or s1.t - starts[-1] >= SHORT_CYCLE_MIN_INTERVAL:
        return None          # cycling slower than the limit, or the projection is stale
    rate = 3600.0 / max(gap, 1e-9)
    return Alarm("short_cycle", "Short-cycling",
                 f"The compressor restarted {gap:.0f} s after its last start, a rate of {rate:.0f} starts per "
                 f"hour against a limit of {SHORT_CYCLE_MAX_RATE:.0f}; widen the switch band or add storage.",
                 "compressor", rate, SHORT_CYCLE_MAX_RATE, "starts/h")


def open_demand(c: Controls):
    """What the open tools draw while the tank can supply them (kg/s), and the lowest tank pressure that keeps
    that supply (kPa abs).

    Without a regulator this is the total demand of the open tools and the highest minimum pressure among them;
    the original one-tool plant keeps its own rule (the set demand while the valve is open, and the tool's
    pressure). With a regulator the tools never see more than the set pressure P_reg, so each draws the tool
    rule's flow at P_reg, and that supply holds while the tank stays at or above min(P_reg, highest minimum)."""
    if not c.extra_tools and math.isinf(c.P_reg):
        return (c.mdot_tool if c.tool_open else 0.0), c.P_tool
    open_tools = [(o, d, P_min) for o, d, P_min in tools(c) if o and d > 0.0]
    draw = sum(tool_rule(c.P_reg, o, d, P_min, c.P_amb) for o, d, P_min in open_tools)
    return draw, min(c.P_reg, max((P_min for _, _, P_min in open_tools), default=c.P_tool))


def _tool_starved(s0: State, s1: State, c: Controls):
    P = supply_pressure(pressure(s1.m, s1.T, c.V), c)
    # the same tolerance as the missions' "tool never starved" objective (missions.STARVED_TOLERANCE) and
    # 1e-6 kPa on the snapshot, so a compressor restart exactly at the tool's pressure is not reported
    starved_more = s1.t_starved > s0.t_starved + STARVED_TOLERANCE
    if not (c.tool_open and c.mdot_tool > 0.0) or (not starved_more and P >= c.P_tool - 1e-6):
        return None
    where = "Tank" if math.isinf(c.P_reg) else "Supply"
    return Alarm("tool_starved", "Tool starved",
                 f"{where} pressure {P:.0f} kPa is below the {c.P_tool:.0f} kPa the tool needs, so the tool is "
                 f"losing power.", "tool", P, c.P_tool, "kPa")


def _extra_tool_starved(s0: State, s1: State, c: Controls, i):
    """Tool i (2 or 3) open below its own minimum pressure; the same tests as tool_starved."""
    open_, demand, P_min = c.extra_tools[i - 2]
    P = supply_pressure(pressure(s1.m, s1.T, c.V), c)
    key = f"t_starved_{i}"
    starved_more = getattr(s1, key) > getattr(s0, key) + STARVED_TOLERANCE
    if not (open_ and demand > 0.0) or (not starved_more and P >= P_min - 1e-6):
        return None
    return Alarm(f"tool_starved_{i}", f"Tool {i} starved",
                 f"The pressure at tool {i} is {P:.0f} kPa, below the {P_min:.0f} kPa it needs, so it is losing "
                 f"power.", f"tool_{i}", P, P_min, "kPa")


def _level_name(c: Controls, P_need):
    """The tank pressure the reserve is measured above, in words: the tool's pressure, or the regulator's set
    pressure when that is the lower one."""
    return f"the regulator's {P_need:.0f} kPa" if P_need == c.P_reg else f"the tool's {P_need:.0f} kPa"


def _cannot_keep_up(s1: State, c: Controls, sustained_demand):
    deficit = sustained_demand - c.mdot_c
    if not (c.run and deficit > 1e-9):
        return None
    P_need = open_demand(c)[1]
    reserve = max(0.0, s1.m - mass(P_need, s1.T, c.V))          # kg above the tool's pressure, at this T
    t_left = reserve / deficit
    who = "The open tools need" if c.extra_tools else "The tool needs"
    supply = (f"{who} {sustained_demand * 1000:.1f} g/s on average but the compressor delivers only "
              f"{c.mdot_c * 1000:.1f} g/s; ")
    level = _level_name(c, P_need)
    if reserve > 0.0:
        outlook = f"the air stored above {level} lasts {_seconds(t_left)} at that deficit."
    else:
        outlook = f"the tank is already below {level}."
    return Alarm("cannot_keep_up", "Compressor cannot keep up", supply + outlook, "compressor", t_left, 0.0, "s")


def _reserve_low(s0: State, s1: State, c: Controls, t_next_change):
    ran_all = s0.comp_on and s1.comp_on and len(s1.switch_log) == len(s0.switch_log)
    P0, P1 = pressure(s0.m, s0.T, c.V), pressure(s1.m, s1.T, c.V)
    dt = s1.t - s0.t
    demand, P_need = open_demand(c)
    if not (ran_all and demand > c.mdot_c and P1 < P0 and dt > 0.0):
        return None
    if P1 <= P_need:
        return None          # already below the tool's pressure: tool_starved reports it, nothing to forecast
    t_left = max(0.0, (P1 - P_need) / ((P0 - P1) / dt))     # at the present rate of fall
    if t_left > RESERVE_HORIZON or t_left >= t_next_change - s1.t:
        return None          # still buffered comfortably, or the burst ends before the tank runs short
    return Alarm("reserve_low", "Air reserve running low",
                 f"The {'open tools draw' if c.extra_tools else 'tool draws'} {demand * 1000:.1f} g/s "
                 f"against the compressor's {c.mdot_c * 1000:.1f} g/s; "
                 f"at this rate the tank falls to {_level_name(c, P_need)} in {_seconds(t_left)}.", "tank",
                 t_left, RESERVE_HORIZON, "s")


def _hot_discharge(s0: State, s1: State, c: Controls, stage=1):
    """hot_discharge for the first (or only) stage; hot_discharge_2 for the second stage (stage=2)."""
    peak = peak_running_pressure(s0, s1, c)
    if peak is None or stage > c.stages:
        return None
    T2 = stage_discharge_temperatures(peak, c)[stage - 1]
    if T2 <= DISCHARGE_T_LIMIT:
        return None
    if stage == 1:
        return Alarm("hot_discharge", "Discharge too hot",
                     f"Compressor discharge reached {T2 - 273.15:.0f}°C against a limit of "
                     f"{DISCHARGE_T_LIMIT - 273.15:.0f}°C; lower the cut-out pressure or use a more efficient "
                     f"compressor.", "discharge_pipe", T2, DISCHARGE_T_LIMIT, "K")
    return Alarm("hot_discharge_2", "Second-stage discharge too hot",
                 f"The second stage's discharge reached {T2 - 273.15:.0f}°C against a limit of "
                 f"{DISCHARGE_T_LIMIT - 273.15:.0f}°C; cool the air between the stages, lower the cut-out "
                 f"pressure or use a more efficient compressor.", "stage_2_discharge", T2, DISCHARGE_T_LIMIT, "K")


def _relief_open(s0: State, s1: State, c: Controls):
    vented = s1.m_relief - s0.m_relief
    if vented <= 1e-9:
        return None
    P = pressure(s1.m, s1.T, c.V)
    return Alarm("relief_open", "Relief valve open",
                 f"The relief valve vented {vented * 1000:.0f} g at {P:.0f} kPa (set at {c.P_relief:.0f} kPa); "
                 f"the compressor is pumping past the safe pressure.", "tank", P, c.P_relief, "kPa")


def over_budget(spend, budget):
    """The build-phase alarm: also shown before a run starts."""
    if budget is None or spend <= budget + 1e-9:
        return None
    return Alarm("over_budget", "Over budget",
                 f"The equipment costs ${spend:,.0f} against a budget of ${budget:,.0f}; drop or downgrade a "
                 f"purchase.", "plant", spend, budget, "$")


def evaluate(s0: State, s1: State, c: Controls, spend=0.0, budget=None, sustained_demand=0.0,
             t_next_change=math.inf) -> list:
    """All alarms active over the slice from s0 to s1.

    sustained_demand  kg/s the tool needs on average (schedule average, or the held demand; 0 if unused;
                      in Build mode the flow the open tools draw, open_demand)
    t_next_change     time of the next tool-schedule change (inf when no schedule drives the tool)
    """
    found = [_short_cycle(s1), _tool_starved(s0, s1, c), _cannot_keep_up(s1, c, sustained_demand),
             _reserve_low(s0, s1, c, t_next_change), _hot_discharge(s0, s1, c), _relief_open(s0, s1, c),
             over_budget(spend, budget), _hot_discharge(s0, s1, c, stage=2)]
    found += [_extra_tool_starved(s0, s1, c, i) for i in range(2, len(c.extra_tools) + 2)]
    return [a for a in found if a is not None]
