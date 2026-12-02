"""Engineering scorecard for a finished run. Every number traces to a physical quantity.

Each criterion reports the raw quantity, the reference it is judged against, and a 0-100 sub-score:

    fill time      t_fill (s) against the mission target t_T:
                   S = ramp(t_fill, best = 0.5 t_T, worst = 2 t_T); meeting the target exactly gives 66.7.
                   Missions use their own end point (target pressure or mass). Free play uses the time to
                   reach costs.SERVICE_PRESSURE (800 kPa), a fixed pressure, so a tiny switch band that cuts
                   out early cannot score a fast "fill".
    energy         e = W_c / m_in (kJ of shaft work per kg delivered) against e_isen = W_isen / m_in, the work
                   of an isentropic compressor with perfect aftercooling delivering the same air to the
                   pressure it is stored at (stats.py). S = 100 * e_isen / e, a compression effectiveness
                   analogous to the compressor efficiency of Borgnakke & Sonntag 10e Sec. 7.5 Eq. 7.28
                   (isentropic work / actual work). For one stage it is never above the compressor's eta,
                   because the benchmark pressure is never above the tank pressure; a Build-mode plant with
                   two intercooled stages can exceed it (stats.py). It falls with a low eta and a hot tank.
    stability      f = fraction of tool-open time at or above the tool's pressure, and D = peak-to-peak tank
                   pressure while the tool is open (stats.pressure_swing, the supply the tool sees), judged
                   against the mission's operating window D_ref = P_HIGH_MAX - P_tool (1050 - 620 = 430 kPa):
                   the widest swing a switch can be set to between the tool's need and the relief margin.
                   S = 100 * f * max(0, 1 - D / D_ref). Neither D nor D_ref depends on a switch setting, so
                   no band (set at the end of the run, set wide, or set out of reach) can inflate the score:
                   a wide band is a large swing, and a narrow band trades swing for compressor starts.
                   In Build mode f and D are taken at the tools (after the regulator when one is fitted),
                   over every open tool (stats.BuildStats), so a regulator narrows D.
    operating cost C = annualised total operating cost ($/yr, costs.annual_cost: a game rule built from
                   assumed prices, not course theory) against the mission reference C_ref:
                   S = ramp(C, best = 0.5 C_ref, worst = 2 C_ref).
    prediction     (Predict the Sag only) error |P_pred - P_set| against the sag P_cut - P_set:
                   S = 100 * max(0, 1 - error / sag).

    ramp(x, best, worst) = 100 * clamp((worst - x) / (worst - best), 0, 1)

A criterion that does not apply to the run (no tool use, no fill target, a free-play tank that starts at or
above the service pressure) is reported with score None and left out; the performance score is the weighted
mean of the others with the mission's weights renormalised. Each criterion carries both its mission weight and
the weight actually applied (applied_weight: the renormalised share, 0 for a criterion left out), so a screen
never has to redo that arithmetic.

Each criterion's `formula` is the same rule in words, for the screen.

Overall score = the performance score, given only to a run that did the job: every objective passed and the
mission's end condition reached (free play has no objectives and always gets one). A run that failed an
objective or was abandoned has no overall score (None) and no stars, so a plant that breaks the mission's
limits can never rank above one that meets them, however well its criteria rate. Its criteria are still
reported, each with its own sub-score, to show what went well and what did not. This is a game rule.

The scoring formulas, weights and references are game rules: each one is an explicit function of a
physical quantity the engine computes, but none is thermodynamic theory.

Stars: 0 if any objective failed or the run was abandoned (finished before the mission's end condition);
otherwise 1, plus one at an overall score of STAR_THRESHOLDS[0] or more and another at STAR_THRESHOLDS[1] or
more.
"""
from dataclasses import asdict, dataclass, field

from .costs import SERVICE_PRESSURE

STAR_THRESHOLDS = (65.0, 80.0)
FILL_RULE = "full marks at half the target time, zero at twice it"


def ramp(x, best, worst):
    """100 at or better than `best`, 0 at or worse than `worst`, linear between (best < worst)."""
    return 100.0 * min(1.0, max(0.0, (worst - x) / (worst - best)))


def fill_score(t_fill, t_target):
    return ramp(t_fill, 0.5 * t_target, 2.0 * t_target)


def energy_score(e, e_isen):
    return 100.0 * min(1.0, max(0.0, e_isen / e))


def stability_score(supplied, swing, swing_reference):
    return 100.0 * min(1.0, max(0.0, supplied)) * max(0.0, 1.0 - max(0.0, swing) / swing_reference)


def cost_score(C, C_ref):
    return ramp(C, 0.5 * C_ref, 2.0 * C_ref)


def prediction_score(error, sag):
    return 100.0 * max(0.0, 1.0 - error / max(sag, 1e-9))


def stars(overall, passed):
    """0 unless every objective passed; then 1 plus one per threshold reached."""
    return 0 if not passed or overall is None else 1 + sum(overall >= th for th in STAR_THRESHOLDS)


@dataclass
class Criterion:
    key: str
    label: str
    value: float           # the physical quantity
    unit: str
    reference: float       # what it is judged against
    score: float           # 0-100, None when the criterion does not apply
    weight: float          # the mission's weight
    formula: str           # the sub-score rule in words
    applied_weight: float = 0.0   # share of the performance score after renormalising (0 when left out)


@dataclass
class Scorecard:
    criteria: list
    overall: float         # the performance score if the run passed, None if it failed or was abandoned
    stars: int
    objectives: list       # evaluated objectives (missions.evaluate_objectives)
    passed: bool           # every objective passed (False for an abandoned run)
    completed: bool        # the mission's end condition was reached (always True in free play)
    balances: dict         # mass and energy conservation residuals (plant.balances)
    annual: dict           # costs.annual_cost breakdown
    quantities: dict = field(default_factory=dict)   # supporting raw numbers
    performance: float = 0.0   # weighted mean of the criteria, whether or not the run passed

    def criterion(self, key) -> Criterion:
        return next(c for c in self.criteria if c.key == key)

    def as_dict(self) -> dict:
        return asdict(self)


def _fill_criterion(stats, mission):
    if mission.free:
        if stats.P0 >= SERVICE_PRESSURE - 1e-6:        # already filled at the start: nothing to judge
            return Criterion("fill", "Fill time", None, "s", mission.fill_target, None,
                             mission.weights.get("fill", 0.0), FILL_RULE)
        t_fill = stats.t_service
    elif mission.end in ("pressure", "mass"):
        t_fill = stats.t_target
    else:
        return None
    s = 0.0 if t_fill is None else fill_score(t_fill, mission.fill_target)    # None: never reached
    return Criterion("fill", "Fill time", t_fill, "s", mission.fill_target, s, mission.weights.get("fill", 0.0),
                     FILL_RULE)


def build_scorecard(stats, mission, annual, objectives, balances, completed=True) -> Scorecard:
    """Assemble the scorecard from the run statistics; `annual` from costs.annual_cost."""
    w = mission.weights
    crit = []
    if mission.fill_target is not None:
        fill = _fill_criterion(stats, mission)
        if fill is not None:
            crit.append(fill)

    e, e_isen = stats.energy_per_kg, stats.isentropic_per_kg
    crit.append(Criterion("energy", "Energy per kg against an isentropic compressor", e, "kJ/kg", e_isen,
                          None if e is None else energy_score(e, e_isen), w.get("energy", 0.0),
                          "100 × isentropic work ÷ actual work"))

    f, D = stats.supplied_fraction, stats.pressure_swing
    crit.append(Criterion("stability", "Pressure stability", D, "kPa swing", mission.swing_reference,
                          None if f is None or D is None else stability_score(f, D, mission.swing_reference),
                          w.get("stability", 0.0),
                          "100 × share of tool time at its pressure × (1 − swing ÷ operating window)"))

    C = annual["total"]
    crit.append(Criterion("cost", "Total operating cost", C, "$/yr", mission.cost_reference,
                          cost_score(C, mission.cost_reference), w.get("cost", 0.0),
                          "full marks at half the reference cost, zero at twice it"))

    if mission.end == "cutout":
        err, sag = stats.prediction_error, stats.sag
        crit.append(Criterion("prediction", "Sag prediction error", err, "kPa", sag,
                              None if err is None else prediction_score(err, sag), w.get("prediction", 0.0),
                              "100 × (1 − error ÷ sag)"))

    used = [c for c in crit if c.score is not None and c.weight > 0.0]
    total_w = sum(c.weight for c in used)
    performance = sum(c.weight * c.score for c in used) / total_w if total_w > 0 else 0.0
    for c in used:
        c.applied_weight = c.weight / total_w
    passed = completed and all(o["status"] == "passed" for o in objectives)
    overall = performance if passed else None
    quantities = dict(W_c=stats.W_c, W_isen=stats.W_isen, m_in=stats.m_in,
                      m_tool=stats.m_tool, stored_mass=stats.stored_mass, P_settled=stats.P_settled,
                      usable_air=stats.usable_air, starts=stats.starts, peak_start_rate=stats.peak_start_rate,
                      t_starved=stats.t_starved, t_tool_open=stats.t_tool_open,
                      supplied_fraction=stats.supplied_fraction, P_min_tool=stats.P_min_tool,
                      pressure_swing=stats.pressure_swing, T2_max=stats.T2_max, T_max=stats.T_max,
                      effectiveness=stats.effectiveness)
    return Scorecard(criteria=crit, overall=overall, stars=stars(overall, passed), objectives=objectives,
                     passed=passed, completed=completed, balances=balances, annual=annual, quantities=quantities,
                     performance=performance)
