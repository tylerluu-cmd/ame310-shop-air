"""Running statistics of one run, accumulated slice by slice from consecutive engine states.

Everything the objectives and the scorecard need is accumulated here, never read back from the plotted
history, so the results do not depend on how often the interface samples the run. Each update receives the
state before and after one engine slice (`plant.advance`) with the controls that were held during it.

Switch events. The compressor stops and starts mid-slice, and the extremes of a run sit exactly there: the
hottest tank air and the highest pressure at a cut-out, the lowest pressure at a restart. So for every switch
event inside a slice the state at that instant is re-integrated from the slice start (`probe` states) and
sampled along with the two ends. Between events the compressor and the tool are both fixed (the session also
cuts its slices at every tool-schedule change), so the sampled extremes do not depend on the step size.

Settled pressure: the pressure the tank contents would have at room temperature, P_set = m*R*T_room/V (ideal
gas, Borgnakke & Sonntag 10e Sec. 2.8 Eq. 2.9, PV = mRT, with m and V fixed while the tank cools).
Usable air: the mass above the tool's required pressure once cooled, max(0, P_set - P_tool)*V/(R*T_room).
Pressure swing: highest minus lowest tank pressure sampled while the tool is open, i.e. the supply pressure
the tool actually sees. It does not depend on any switch setting, so the switch band cannot hide part of it.

Isentropic-compressor benchmark (the "e_isen" of the energy score): an isentropic compressor with perfect
aftercooling delivering the same air, each kilogram against the pressure it is stored at,
    dW_isen = dm_in * w_s(P_ref),   w_s(P) = cp*T1*((P/P1)^((k-1)/k) - 1),   P_ref = min(P_set, P),
where w_s is the isentropic steady-flow work per kg (costs.isentropic_work_per_kg: Borgnakke & Sonntag 10e
Sec. 4.3 Eq. 4.13, Sec. 3.11 Eq. 3.44 and Sec. 6.6 Eq. 6.23), so W_isen / W_c is a game rule analogous to the
compressor efficiency of Sec. 7.5 Eq. 7.28 over the whole run. For a one-stage plant it cannot exceed eta,
because the benchmark pressure min(P_set, P) is never above the tank pressure P that the compressor works
against. (A Build-mode plant with two stages and an intercooler can exceed eta: the benchmark is one adiabatic
stage, and cooling the air between two stages lowers the work, as the engine's two-stage results show.) It is
integrated between sampled states as the exact mean of w_s over a pressure that varies linearly between them.
That is exact in the common case: with constant flows the mass, and so the settled pressure, rises linearly in
time, so the result does not drift with the step size. It is not linear while the tool is starved (its flow
then falls with pressure) or the tank is colder than the room; the drift there stays below 0.1 % even for 30 s
steps. P_ref is the settled pressure,
except that a tank colder than the room (a heavy draw expands the remaining gas) is charged no more than the
pressure the real machine actually worked against, so for one stage W_isen / W_c never exceeds eta. A
hot tank is still penalised: the real machine works against P > P_set. This benchmark replaces the
proposal's "ideal (eta_c = 1) compressor" against the actual tank pressure, which would reward a hot fill.
"""
from dataclasses import asdict, dataclass, field

from .costs import SERVICE_PRESSURE, isentropic_work_per_kg
from .plant import Controls, State, advance, stage_discharge_temperatures, supply_pressure, tools
from .properties import CP, K, R, pressure


def settled_pressure(m, c: Controls):
    """Pressure (kPa) of mass m once cooled to room temperature in the tank volume."""
    return m * R * c.T_amb / c.V


def peak_running_pressure(s0: State, s1: State, c: Controls):
    """Highest tank pressure the compressor discharged into during the slice, or None if it never ran.

    The end-of-slice snapshot cannot be used: in auto mode the compressor often stops mid-slice exactly at
    P_high, and the snapshot then shows it off. Discharge temperature rises with pressure, so this is also
    the instant of the hottest discharge.
    """
    events = [e for t, e in s1.switch_log[len(s0.switch_log):]]
    if not (s0.comp_on or s1.comp_on or events):
        return None
    P0, P1 = pressure(s0.m, s0.T, c.V), pressure(s1.m, s1.T, c.V)
    peak = max(P0 if s0.comp_on else 0.0, P1 if s1.comp_on else 0.0)
    if "off" in events:      # auto: stopped by the switch at P_high; manual: stopped at the slice start
        peak = max(peak, c.P_high if (c.run and c.auto) else P0)
    return max(peak, c.P_amb)


def probe_states(s0: State, s1: State, c: Controls) -> list:
    """States at the switch events strictly inside the slice, re-integrated from s0 (time order)."""
    times = sorted({t for t, _ in s1.switch_log[len(s0.switch_log):] if s0.t + 1e-9 < t < s1.t - 1e-9})
    return [advance(s0, c, t - s0.t) for t in times]


def _reference_pressure(s: State, c: Controls):
    """P_ref = min(settled, actual) pressure of the benchmark compressor (see the module docstring)."""
    return min(settled_pressure(s.m, c), pressure(s.m, s.T, c.V))


def mean_isentropic_work(Pa, Pb, T1, P1):
    """Mean of w_s(P) = cp*T1*((P/P1)^a - 1), a = (k-1)/k, over a pressure varying linearly from Pa to Pb:
    the integral of P^a is P^(a+1)/(a+1), divided by the pressure range. kJ/kg."""
    Pa, Pb = max(Pa, P1), max(Pb, P1)
    if abs(Pb - Pa) <= 1e-9 * Pa:
        return isentropic_work_per_kg(Pa, T1, P1)
    a = (K - 1.0) / K
    mean_ratio = (Pb ** (a + 1.0) - Pa ** (a + 1.0)) / ((a + 1.0) * (Pb - Pa) * P1 ** a)
    return CP * T1 * (mean_ratio - 1.0)


@dataclass
class RunStats:
    """Accumulated quantities of a run. Pressures kPa, temperatures K, masses kg, energies kJ, times s."""
    V: float
    T_amb: float
    P_tool: float
    m0: float
    m: float
    P0: float                          # tank pressure at the start of the run
    t: float = 0.0
    # copied from the engine state (its own integrated totals)
    W_c: float = 0.0
    Q_ac: float = 0.0
    Q_loss: float = 0.0
    m_in: float = 0.0
    m_tool: float = 0.0
    m_relief: float = 0.0
    starts: int = 0
    t_starved: float = 0.0
    # accumulated here
    W_isen: float = 0.0                # isentropic-compressor benchmark work, kJ
    t_tool_open: float = 0.0
    P_min_tool: float = None           # lowest and highest pressure seen while the tool was open
    P_max_tool: float = None
    T_max: float = 0.0                 # hottest tank air
    T2_max: float = 0.0                # hottest compressor discharge
    t_service: float = None            # first time the tank reached costs.SERVICE_PRESSURE (free-play fill)
    t_first_cutout: float = None
    last_start: float = None
    min_start_gap: float = None        # shortest time between two compressor starts
    # latched when the mission's end condition is met (Shop Ready, Cheapest Air)
    t_target: float = None
    P_settled_target: float = None
    usable_target: float = None
    # Predict the Sag
    P_cut: float = None
    T_cut: float = None
    P_predicted: float = None
    P_settled_true: float = None

    @classmethod
    def start(cls, s: State, c: Controls) -> "RunStats":
        P = pressure(s.m, s.T, c.V)
        st = cls(V=c.V, T_amb=c.T_amb, P_tool=c.P_tool, m0=s.m, m=s.m, P0=P, t=s.t, T_max=s.T)
        if P >= SERVICE_PRESSURE - 1e-6:
            st.t_service = s.t
        return st

    def update(self, s0: State, s1: State, c: Controls):
        """Absorb one engine slice from s0 to s1 under controls c."""
        dt = s1.t - s0.t
        self.t, self.m, self.P_tool = s1.t, s1.m, c.P_tool
        for k in ("W_c", "Q_ac", "Q_loss", "m_in", "m_tool", "m_relief", "starts", "t_starved"):
            setattr(self, k, getattr(s1, k))
        points = [s0] + probe_states(s0, s1, c) + [s1]

        # benchmark work between consecutive sampled states (the compressor is on or off throughout each)
        for a, b in zip(points, points[1:]):
            dm_in = b.m_in - a.m_in
            if dm_in > 0.0:
                Pa, Pb = _reference_pressure(a, c), _reference_pressure(b, c)
                self.W_isen += dm_in * mean_isentropic_work(Pa, Pb, c.T_amb, c.P_amb)

        tool_on = any(open_ and demand > 0.0 for open_, demand, _ in tools(c))   # any tool drawing air
        if tool_on:
            self.t_tool_open += dt
        for s in points:
            P = pressure(s.m, s.T, c.V)
            self.T_max = max(self.T_max, s.T)
            if tool_on:
                self.P_min_tool = P if self.P_min_tool is None else min(self.P_min_tool, P)
                self.P_max_tool = P if self.P_max_tool is None else max(self.P_max_tool, P)
        if self.t_service is None:
            self._locate_service(points, c)

        peak = peak_running_pressure(s0, s1, c)
        stage_T = None if peak is None else stage_discharge_temperatures(peak, c)
        if stage_T is not None:
            self.T2_max = max(self.T2_max, *stage_T)
        events = s1.switch_log[len(s0.switch_log):]
        if self.t_first_cutout is None:
            offs = [t for t, e in events if e == "off"]
            if offs and c.auto:
                self.t_first_cutout = offs[0]
        for t_on in [t for t, e in events if e == "on"]:
            if self.last_start is not None:
                gap = t_on - self.last_start
                self.min_start_gap = gap if self.min_start_gap is None else min(self.min_start_gap, gap)
            self.last_start = t_on
        self._absorb_points(points, stage_T, c, dt)

    def _absorb_points(self, points, stage_T, c: Controls, dt):
        """Hook for BuildStats: the sampled states of the slice, each stage's hottest discharge in it (None
        if the compressor never ran) and the controls. The missions' statistics need nothing more."""

    def _locate_service(self, points, c: Controls):
        """Latch t_service: bisect the first crossing of SERVICE_PRESSURE between two sampled states."""
        for a, b in zip(points, points[1:]):
            if pressure(b.m, b.T, c.V) < SERVICE_PRESSURE - 1e-6:     # a cut-out at 800 kPa counts
                continue
            lo, hi = 0.0, b.t - a.t
            while hi - lo > 1e-4:                     # 0.1 ms is far below any score resolution
                mid = 0.5 * (lo + hi)
                s = advance(a, c, mid)
                if pressure(s.m, s.T, c.V) >= SERVICE_PRESSURE - 1e-6:
                    hi = mid
                else:
                    lo = mid
            self.t_service = a.t + hi
            return

    # ------------------------------------------------------------------ derived quantities
    @property
    def stored_mass(self):
        """kg added to the tank since the start of the run."""
        return self.m - self.m0

    @property
    def P_settled(self):
        return self.m * R * self.T_amb / self.V

    @property
    def usable_air(self):
        """kg above the tool's pressure once cooled; 0 when the settled pressure is below it."""
        return max(0.0, (self.P_settled - self.P_tool) * self.V / (R * self.T_amb))

    @property
    def pressure_swing(self):
        """Peak-to-peak tank pressure while the tool was open, kPa (None if it never opened)."""
        if self.P_max_tool is None:
            return None
        return self.P_max_tool - self.P_min_tool

    @property
    def energy_per_kg(self):
        """Shaft work per kg of air delivered by the compressor, kJ/kg (None before any delivery)."""
        return self.W_c / self.m_in if self.m_in > 0.0 else None

    @property
    def isentropic_per_kg(self):
        """Benchmark work per kg delivered, kJ/kg."""
        return self.W_isen / self.m_in if self.m_in > 0.0 else None

    @property
    def effectiveness(self):
        """Benchmark work / actual shaft work (None before any delivery); not above eta for one stage."""
        return self.W_isen / self.W_c if self.W_c > 0.0 else None

    @property
    def peak_start_rate(self):
        """Fastest compressor cycling seen, starts per hour (3600 / shortest gap; 0 with under two starts)."""
        return 3600.0 / self.min_start_gap if self.min_start_gap else 0.0

    @property
    def supplied_fraction(self):
        """Fraction of the tool-open time with the tank at or above the tool's required pressure."""
        if self.t_tool_open <= 0.0:
            return None
        return max(0.0, 1.0 - self.t_starved / self.t_tool_open)

    @property
    def prediction_error(self):
        if self.P_predicted is None or self.P_settled_true is None:
            return None
        return abs(self.P_predicted - self.P_settled_true)

    @property
    def sag(self):
        if self.P_cut is None or self.P_settled_true is None:
            return None
        return self.P_cut - self.P_settled_true

    @property
    def prediction_error_pct(self):
        """Prediction error as a percentage of the actual sag (the scale of the effect being predicted)."""
        err, sag = self.prediction_error, self.sag
        if err is None or sag is None:
            return None
        return 100.0 * err / max(sag, 1e-9)

    DERIVED = ("stored_mass", "P_settled", "usable_air", "pressure_swing", "energy_per_kg", "isentropic_per_kg",
               "effectiveness", "peak_start_rate", "supplied_fraction", "prediction_error", "sag",
               "prediction_error_pct")

    def as_dict(self) -> dict:
        d = asdict(self)
        for k in self.DERIVED:
            d[k] = getattr(self, k)
        return d


@dataclass
class BuildStats(RunStats):
    """RunStats of a Build-mode run, with each compression stage and each tool tracked separately.

    The tools see the supply pressure (after the regulator when one is fitted, otherwise the tank pressure), so
    the pressure swing is taken there, and the supplied fraction counts the open time of every tool:
    1 - (sum of starved times) / (sum of open times). Lists are indexed by stage or by tool, in plan order.
    """
    T2_max_stages: list = field(default_factory=list)     # K, hottest discharge of each stage
    tool_open_time: list = field(default_factory=list)    # s each tool was open
    tool_starved_time: list = field(default_factory=list)  # s each tool was open below its minimum pressure
    tool_used: list = field(default_factory=list)         # kg each tool used
    P_min_supply: list = field(default_factory=list)      # kPa, lowest pressure at each tool while it was open
    P_min_supply_any: float = None     # kPa, lowest and highest pressure at the tools while any tool was open
    P_max_supply_any: float = None

    @classmethod
    def start(cls, s: State, c: Controls) -> "BuildStats":
        st = super().start(s, c)
        n = len(tools(c))
        st.T2_max_stages = [0.0] * c.stages
        st.tool_open_time, st.tool_starved_time, st.tool_used = [0.0] * n, [0.0] * n, [0.0] * n
        st.P_min_supply = [None] * n
        return st

    def _absorb_points(self, points, stage_T, c: Controls, dt):
        if stage_T is not None:
            self.T2_max_stages = [max(a, b) for a, b in zip(self.T2_max_stages, stage_T)]
        s1 = points[-1]
        extra_used = [getattr(s1, f"m_tool_{i}") for i in range(2, len(self.tool_used) + 1)]
        self.tool_used = [s1.m_tool - sum(extra_used)] + extra_used
        self.tool_starved_time = [s1.t_starved] + [getattr(s1, f"t_starved_{i}")
                                                   for i in range(2, len(self.tool_used) + 1)]
        supply = [supply_pressure(pressure(s.m, s.T, c.V), c) for s in points]
        any_open = False
        for i, (open_, demand, _) in enumerate(tools(c)):
            if not (open_ and demand > 0.0):
                continue
            any_open = True
            self.tool_open_time[i] += dt
            low = min(supply)
            self.P_min_supply[i] = low if self.P_min_supply[i] is None else min(self.P_min_supply[i], low)
        if any_open:
            lo, hi = min(supply), max(supply)
            self.P_min_supply_any = lo if self.P_min_supply_any is None else min(self.P_min_supply_any, lo)
            self.P_max_supply_any = hi if self.P_max_supply_any is None else max(self.P_max_supply_any, hi)

    @property
    def pressure_swing(self):
        """Peak-to-peak pressure at the tools while any tool was open, kPa (None if none opened)."""
        if self.P_max_supply_any is None:
            return None
        return self.P_max_supply_any - self.P_min_supply_any

    @property
    def supplied_fraction(self):
        """Share of the tools' open time with each open tool at or above its minimum pressure."""
        t_open = sum(self.tool_open_time)
        if t_open <= 0.0:
            return None
        return max(0.0, 1.0 - sum(self.tool_starved_time) / t_open)
