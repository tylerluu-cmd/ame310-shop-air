"""Equipment catalog: what the player can buy before a run, and what each purchase means to the engine.

A Build is one option from each of five slots. It converts to engine Controls (mass flow, isentropic
efficiency, aftercooler setting, tank volume and heat-loss UA) and has a purchase price in dollars. Missions
and free play use a Build. Build mode uses a Plan (end of this module): the same five choices plus a second
compression stage with an intercooler, a second tank, a pressure regulator and one to three tools.

Direction of each option against the mission metrics (from engine sweeps, 900 kPa cut-out, 20 C room):
    compressor size   bigger fills faster and keeps up with the tool; costs more and short-cycles a small
                      tank. Energy per kg is almost independent of size.
    compressor grade  higher eta cuts the work per kg (about 266 -> 181 kJ/kg from 0.60 to 0.88) and the
                      discharge temperature, so a higher cut-out pressure stays under the discharge limit.
    aftercooler       cooler inlet air stores more mass at the same cut-out pressure and sags less. With no
                      cooler the tank reaches pressure sooner but settles far lower.
    tank              bigger stores more air and starts the compressor less often, but fills slower.
    wall              (assumed U values, see below) In this lumped model insulation is not an upgrade for
                      storage. Filling 200 L to 800 kPa at 4.5 g/s, eta 0.80, standard aftercooler: insulated
                      259 s, 1.41 kg in the tank in total (1.17 kg stored above the starting 0.24 kg),
                      settles to 592 kPa; bare 327 s, 1.71 kg (1.47 stored), 721 kPa; finned 347 s, 1.80 kg
                      (1.56 stored), 759 kPa. The insulated tank reaches pressure 21 % sooner but holds 18 %
                      less air in total (21 % less stored), because the air stays hot and its extra pressure
                      disappears as it cools.

Modelling assumptions behind the wall result. The tank is the proposal's single gas node (uniform state, as
in the transient-flow assumptions of Borgnakke & Sonntag 10e Sec. 4.6). It loses heat to the room at a rate
proportional to the temperature difference, Q_loss = UA*(T - T_room), with an assumed overall coefficient U
per wall option (U_WALL below). This heat-loss rate is a MODELLING ASSUMPTION of the project, not course
theory; as a pointer only, the textbook gives the same form in Sec. 3.6 (Eq. 3.24, p. 76). The wall's own
heat capacity is neglected for every wall option (the "insulated" option is described as a plastic-lined
composite receiver). This is a limit of the model: it cannot represent a steel shell's heat capacity, which
may be large next to the air's. A 3 mm steel shell on the 200 L tank has a mass of about 50 kg and a heat
capacity m*c of about 23 kJ/K (304 stainless steel, 7820 kg/m3 and 0.46 kJ/kg-K, Borgnakke & Sonntag 10e
Table A.3), about seventeen times the m*cv of the 1.9 kg of air it holds at 800 kPa and 20 C. How much a
wall's heat capacity would change any wall option's results is outside what this model can say.
"""
import math
from dataclasses import asdict, dataclass, fields, replace
from itertools import product

from .errors import InvalidOption
from .plant import Controls

# --------------------------------------------------------------------------- tank heat-loss model
# MODELLING ASSUMPTION: the tank loses heat to the room at a rate proportional to the temperature difference,
# with an assumed overall coefficient U for the whole wall: Q_loss = U * A * (T - T_room) = UA * (T - T_room).
# (Pointer only: the textbook gives this form in Sec. 3.6, Eq. 3.24, p. 76.) The value of U for each wall
# option is chosen for the game (stated, not derived from any correlation). The wall's own heat capacity is
# neglected (see the module docstring). The tank is a closed cylinder with length = 3 x diameter, so A
# follows from V.
TANK_ASPECT = 3.0          # length / diameter


def tank_area(V):
    """Outside surface (m2) of a closed cylinder of volume V (m3) with length = TANK_ASPECT x diameter."""
    D = (4.0 * V / (math.pi * TANK_ASPECT)) ** (1.0 / 3.0)
    return math.pi * D * D * (TANK_ASPECT + 0.5)


U_WALL = {                 # assumed overall coefficient U per wall option, kW/m2-K
    "bare": 6.0e-3,        # 6.0 W/m2-K
    "insulated": 0.62687e-3,   # 0.63 W/m2-K
    "finned": 13.636e-3,   # 13.6 W/m2-K
}


# --------------------------------------------------------------------------- the catalog
@dataclass(frozen=True)
class Option:
    """One purchasable choice. `params` are the engine settings it fixes, as (name, value) pairs."""
    key: str
    name: str
    price: float           # $
    params: tuple
    note: str

    def as_dict(self):
        return dict(key=self.key, name=self.name, price=self.price, params=dict(self.params), note=self.note)


SLOTS = ("size", "grade", "cooler", "tank", "wall")
SLOT_NAMES = dict(size="Compressor size", grade="Compressor grade", cooler="Aftercooler", tank="Receiver tank",
                  wall="Tank wall")

# Prices are assumed game prices (a game rule), chosen to make the trade-offs; they are not market data.
FREE_AIR_DENSITY = 1.204   # kg/m3, air at 20 C and 101.325 kPa, for the free-air delivery in CFM
CFM_PER_M3_S = 60.0 / 0.3048 ** 3   # ft3/min in one m3/s


def size_name(mdot) -> str:
    """A compressor size's name: its delivery in g/s and the same flow as free air in CFM, e.g.
    "3.0 g/s (5.3 CFM)". No motor rating is given: the model computes the shaft power, which depends on the
    grade and the discharge pressure."""
    return f"{mdot * 1e3:.1f} g/s ({mdot / FREE_AIR_DENSITY * CFM_PER_M3_S:.1f} CFM)"


CATALOG = {
    "size": (
        Option("s2", size_name(0.0020), 350.0, (("mdot_c", 0.0020),), "Hobby pump"),
        Option("s3", size_name(0.0030), 550.0, (("mdot_c", 0.0030),), "Small shop"),
        Option("s45", size_name(0.0045), 850.0, (("mdot_c", 0.0045),), "Busy shop"),
        Option("s6", size_name(0.0060), 1200.0, (("mdot_c", 0.0060),), "Production"),
    ),
    "grade": (     # added to the size price: better valves, cooling and rings raise the isentropic efficiency
        Option("g60", "Economy, eta 0.60", 0.0, (("eta_c", 0.60),), "Oil-free, direct drive"),
        Option("g70", "Standard, eta 0.70", 150.0, (("eta_c", 0.70),), "Oil-lubricated, belt drive"),
        Option("g80", "Industrial, eta 0.80", 350.0, (("eta_c", 0.80),), "Cast-iron, low-speed"),
        Option("g88", "Premium, eta 0.88", 700.0, (("eta_c", 0.88),), "Best single-stage on the market"),
    ),
    "cooler": (    # the exit setting is never below the 20 C room: an air-cooled cooler cannot go below it
        Option("none", "None", 0.0, (("cooler_on", False), ("T3_set", 293.15)), "Discharge goes straight in"),
        Option("std", "Standard, exit 50 C", 200.0, (("cooler_on", True), ("T3_set", 323.15)),
               "Finned tube, natural draft"),
        Option("hp", "High-performance, exit 25 C", 500.0, (("cooler_on", True), ("T3_set", 298.15)),
               "Fan-forced, 5 K approach"),
    ),
    "tank": (
        Option("t100", "100 L", 200.0, (("V", 0.100),), "Portable"),
        Option("t200", "200 L", 350.0, (("V", 0.200),), "Garage"),
        Option("t300", "300 L", 500.0, (("V", 0.300),), "Shop"),
        Option("t500", "500 L", 800.0, (("V", 0.500),), "Industrial receiver"),
    ),
    "wall": (      # UA = U x tank area, so it grows with tank size
        Option("bare", "Bare steel", 0.0, (("U", U_WALL["bare"]),), f"{U_WALL['bare'] * 1e3:.1f} W/m2-K"),
        Option("insulated", "Insulated composite", 150.0, (("U", U_WALL["insulated"]),),
               f"Plastic-lined, low thermal mass; {U_WALL['insulated'] * 1e3:.2f} W/m2-K: holds heat"),
        Option("finned", "Finned, fan-cooled", 300.0, (("U", U_WALL["finned"]),),
               f"{U_WALL['finned'] * 1e3:.1f} W/m2-K: sheds heat"),
    ),
}


def option(slot, key) -> Option:
    """Look up one option; raises KeyError with the valid keys if it does not exist."""
    for o in CATALOG[slot]:
        if o.key == key:
            return o
    raise KeyError(f"{slot} has no option {key!r}; choose from {[o.key for o in CATALOG[slot]]}")


@dataclass(frozen=True)
class Build:
    """The chosen equipment: one option key per slot. Frozen, so a changed build is a new object."""
    size: str = "s3"
    grade: str = "g70"
    cooler: str = "std"
    tank: str = "t200"
    wall: str = "bare"

    def __post_init__(self):
        for slot in SLOTS:
            option(slot, getattr(self, slot))          # validates every key

    def options(self) -> dict:
        return {slot: option(slot, getattr(self, slot)) for slot in SLOTS}

    def price(self) -> float:
        """Catalog value of the whole build, $."""
        return sum(o.price for o in self.options().values())

    def with_option(self, slot, key) -> "Build":
        return replace(self, **{slot: key})

    def controls(self, base: Controls = None) -> Controls:
        """Engine Controls with this equipment fitted; every non-equipment setting comes from `base`."""
        p = {}
        for o in self.options().values():
            p.update(dict(o.params))
        U = p.pop("U")
        p["UA"] = U * tank_area(p["V"])
        return replace(base or Controls(), **p)

    @property
    def has_cooler(self) -> bool:
        return self.cooler != "none"

    def as_dict(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, d) -> "Build":
        return cls(**{slot: d[slot] for slot in SLOTS})

    def describe(self) -> dict:
        """Human-readable names per slot plus the derived engine numbers, for the build screen."""
        c = self.controls()
        return dict(names={slot: o.name for slot, o in self.options().items()}, price=self.price(),
                    mdot_c=c.mdot_c, eta_c=c.eta_c, cooler_on=c.cooler_on, T3_set=c.T3_set, V=c.V, UA=c.UA)


def spend(build: Build, owned: Build = None) -> float:
    """Money the player pays for `build`: every slot that differs from the equipment already owned costs the
    new option's full catalog price (no trade-in credit). With nothing owned this is the build price."""
    if owned is None:
        return build.price()
    return sum(o.price for slot, o in build.options().items() if getattr(owned, slot) != o.key)


def cheapest_build() -> Build:
    return Build(**{slot: min(CATALOG[slot], key=lambda o: o.price).key for slot in SLOTS})


def best_build() -> Build:
    """The most expensive option in every slot ("buy the best of everything")."""
    return Build(**{slot: max(CATALOG[slot], key=lambda o: o.price).key for slot in SLOTS})


def all_builds():
    """Every combination in the catalog (4 x 4 x 3 x 4 x 3 = 576)."""
    for keys in product(*[[o.key for o in CATALOG[s]] for s in SLOTS]):
        yield Build(*keys)


# --------------------------------------------------------------------------- Build mode
# Parts that only Build mode offers. Their prices, and each tool's demand and minimum pressure, are GAME RULES
# (assumed values chosen for the trade-offs), like every price above; they are not market or manufacturer data.
STAGE_OPTIONS = (
    Option("one", "One stage", 0.0, (("stages", 1),), "Single-stage compressor"),
    Option("two", "Two stages", 450.0, (("stages", 2),),
           "A second stage on the same delivery; equal pressure ratios (a design rule)"),
)
INTERCOOLER_OPTIONS = (    # the same heat exchanger as the aftercooler, between the two stages
    Option("none", "None", 0.0, (("intercooler_on", False), ("T_ic_set", 293.15)),
           "Stage 1 discharges straight into stage 2"),
    Option("std", "Standard, exit 50 C", 150.0, (("intercooler_on", True), ("T_ic_set", 323.15)),
           "Finned tube, natural draft"),
    Option("hp", "High-performance, exit 25 C", 350.0, (("intercooler_on", True), ("T_ic_set", 298.15)),
           "Fan-forced, 5 K approach"),
)
REGULATOR_PRICE = 120.0    # $, diaphragm pressure regulator with its own gauge


@dataclass(frozen=True)
class ToolType:
    """A tool the player can buy. It draws `demand` at or above `P_min` (the tool flow rule, plant.tool_rule)."""
    key: str
    name: str
    price: float           # $
    demand: float          # kg/s
    P_min: float           # kPa abs
    note: str

    def as_dict(self):
        return asdict(self)


TOOLS = (
    ToolType("impact_wrench", "Impact wrench", 150.0, 0.0020, 620.0, "The free-play tool: 2.0 g/s at 620 kPa"),
    ToolType("air_ratchet", "Air ratchet", 90.0, 0.0012, 620.0, "Light duty: 1.2 g/s at 620 kPa"),
    ToolType("blow_gun", "Blow gun", 25.0, 0.0015, 300.0, "Low pressure: 1.5 g/s at 300 kPa"),
    ToolType("spray_gun", "Spray gun", 220.0, 0.0030, 400.0, "3.0 g/s at 400 kPa; pairs with a regulator"),
    ToolType("die_grinder", "Die grinder", 180.0, 0.0060, 620.0,
             "The Keep the Tool Running grinder: 6.0 g/s at 620 kPa"),
)
MAX_TANKS = 2
MAX_TOOLS = 3
BUILD_BUDGETS = (1500.0, 2500.0, 4000.0)   # $, the preset budgets offered (game rule); None means unlimited
BUILD_BUDGET_RANGE = (500.0, 20000.0)      # $, a custom budget must lie in this range


def tool_type(key) -> ToolType:
    """Look up one tool; raises KeyError if it does not exist."""
    for t in TOOLS:
        if t.key == key:
            return t
    raise KeyError(key)


def _find(options, key):
    return next((o for o in options if o.key == key), None)


@dataclass(frozen=True)
class Plan:
    """A Build-mode plant, described along the air's path. Frozen, so a changed plan is a new object.

    size, grade      compressor delivery and isentropic efficiency (CATALOG "size" and "grade" keys)
    stages           1 or 2
    intercooler      None with one stage; with two stages "none", "std" or "hp" (INTERCOOLER_OPTIONS)
    aftercooler      "none", "std" or "hp" (CATALOG "cooler" keys)
    tanks            one or two (tank key, wall key) pairs (CATALOG "tank" and "wall" keys)
    regulator        True to fit a pressure regulator ahead of the tools
    tools            one to three TOOLS keys (the same tool may be bought more than once)

    The defaults are STANDARD_PLAN, the free-play plant (game.FREE_PLAY_BUILD) with one impact wrench.
    Invalid choices raise errors.InvalidOption with a message the player can read.
    """
    size: str = "s3"
    grade: str = "g80"
    stages: int = 1
    intercooler: str = None
    aftercooler: str = "std"
    tanks: tuple = (("t200", "bare"),)
    regulator: bool = False
    tools: tuple = ("impact_wrench",)

    def __post_init__(self):
        if isinstance(self.tanks, (list, tuple)):        # JSON gives lists; store tuples so the plan stays hashable
            object.__setattr__(self, "tanks", tuple(tuple(t) if isinstance(t, (list, tuple)) else t
                                                    for t in self.tanks))
        if isinstance(self.tools, list):
            object.__setattr__(self, "tools", tuple(self.tools))
        problem = self._problem()
        if problem:
            raise InvalidOption(problem)

    def _problem(self):
        """The first reason this plan cannot be built, in words, or None."""
        for slot, label, options in (("size", "compressor size", CATALOG["size"]),
                                     ("grade", "compressor grade", CATALOG["grade"]),
                                     ("aftercooler", "aftercooler", CATALOG["cooler"])):
            if _find(options, getattr(self, slot)) is None:
                return f"Unknown {label} {getattr(self, slot)!r}; choose from {[o.key for o in options]}."
        if isinstance(self.stages, bool) or self.stages not in (1, 2):
            return "The compressor has one or two stages."
        keys = [o.key for o in INTERCOOLER_OPTIONS]
        if self.stages == 1 and self.intercooler is not None:
            return "An intercooler sits between two stages; a one-stage compressor has none (use None)."
        if self.stages == 2 and self.intercooler not in keys:
            return f"Two stages need an intercooler choice: one of {keys} ('none' runs them without one)."
        if not isinstance(self.tanks, tuple) or not 1 <= len(self.tanks) <= MAX_TANKS:
            return f"Fit one or {MAX_TANKS} receiver tanks."
        for tank in self.tanks:
            if not (isinstance(tank, tuple) and len(tank) == 2):
                return "Each tank is a (size, wall) pair, for example ('t200', 'bare')."
            if _find(CATALOG["tank"], tank[0]) is None:
                return f"Unknown tank {tank[0]!r}; choose from {[o.key for o in CATALOG['tank']]}."
            if _find(CATALOG["wall"], tank[1]) is None:
                return f"Unknown tank wall {tank[1]!r}; choose from {[o.key for o in CATALOG['wall']]}."
        if not isinstance(self.regulator, bool):
            return "The regulator is either fitted (True) or not (False)."
        if not isinstance(self.tools, tuple) or not 1 <= len(self.tools) <= MAX_TOOLS:
            return f"Choose one to {MAX_TOOLS} tools."
        for key in self.tools:
            if _find(TOOLS, key) is None:
                return f"Unknown tool {key!r}; choose from {[t.key for t in TOOLS]}."
        return None

    # ------------------------------------------------------------------ parts and prices
    def parts(self) -> list:
        """Every purchase on the plan as dict(part, key, name, price), in the order of the air's path."""
        size, grade = option("size", self.size), option("grade", self.grade)
        out = [dict(part="compressor", key=size.key, name=size.name, price=size.price),
               dict(part="grade", key=grade.key, name=grade.name, price=grade.price)]
        if self.stages == 2:
            two, ic = _find(STAGE_OPTIONS, "two"), _find(INTERCOOLER_OPTIONS, self.intercooler)
            out += [dict(part="second_stage", key=two.key, name=two.name, price=two.price),
                    dict(part="intercooler", key=ic.key, name=ic.name, price=ic.price)]
        ac = option("cooler", self.aftercooler)
        out.append(dict(part="aftercooler", key=ac.key, name=ac.name, price=ac.price))
        for i, (tank, wall) in enumerate(self.tanks, start=1):
            t, w = option("tank", tank), option("wall", wall)
            out += [dict(part=f"tank_{i}", key=t.key, name=t.name, price=t.price),
                    dict(part=f"wall_{i}", key=w.key, name=w.name, price=w.price)]
        if self.regulator:
            out.append(dict(part="regulator", key="regulator", name="Pressure regulator", price=REGULATOR_PRICE))
        for i, t in enumerate(self.tool_types(), start=1):
            out.append(dict(part=f"tool_{i}", key=t.key, name=t.name, price=t.price))
        return out

    def price(self) -> float:
        """Catalog value of the whole plant, $."""
        return sum(p["price"] for p in self.parts())

    @property
    def has_cooler(self) -> bool:
        return self.aftercooler != "none"

    @property
    def has_intercooler(self) -> bool:
        return self.stages == 2 and self.intercooler != "none"

    def tool_types(self) -> list:
        return [tool_type(k) for k in self.tools]

    def tank_volumes(self) -> list:
        """Volume of each tank, m3."""
        return [dict(option("tank", t).params)["V"] for t, _ in self.tanks]

    def tank_UAs(self) -> list:
        """Wall UA of each tank, kW/K: the wall's assumed U times that tank's own outside area."""
        return [dict(option("wall", w).params)["U"] * tank_area(V)
                for (_, w), V in zip(self.tanks, self.tank_volumes())]

    # ------------------------------------------------------------------ engine
    def controls(self, base: Controls = None, tools_open=None) -> Controls:
        """Engine Controls with this plant fitted; every operating setting comes from `base`.

        Two tanks become one control volume with the summed volume and the summed wall UA (they are joined by
        a short pipe of large bore, so they share one pressure and temperature: a modelling assumption).
        Tool 1 uses the original tool fields; tools 2 and 3 go to extra_tools. `tools_open` gives each
        tool's trigger (default: all closed). The regulator's set pressure is an operating setting, so it is
        not set here (base.P_reg).
        """
        base = base or Controls()
        tools_open = list(tools_open) if tools_open is not None else [False] * len(self.tools)
        ac = dict(option("cooler", self.aftercooler).params)
        ic = dict(_find(INTERCOOLER_OPTIONS, self.intercooler).params) if self.stages == 2 else {}
        kinds = self.tool_types()
        return replace(base, mdot_c=dict(option("size", self.size).params)["mdot_c"],
                       eta_c=dict(option("grade", self.grade).params)["eta_c"], cooler_on=ac["cooler_on"],
                       T3_set=ac["T3_set"], V=sum(self.tank_volumes()), UA=sum(self.tank_UAs()),
                       stages=self.stages, intercooler_on=ic.get("intercooler_on", False),
                       T_ic_set=ic.get("T_ic_set", base.T_ic_set),
                       tool_open=bool(tools_open[0]), mdot_tool=kinds[0].demand, P_tool=kinds[0].P_min,
                       extra_tools=tuple((bool(o), t.demand, t.P_min) for o, t in zip(tools_open[1:], kinds[1:])))

    # ------------------------------------------------------------------ conversions
    def with_option(self, part, value) -> "Plan":
        """A copy with one field changed (validated). Changing to one stage drops the intercooler choice, and
        changing to two stages starts with 'none' when no intercooler was chosen."""
        names = [f.name for f in fields(self)]
        if part not in names:
            raise InvalidOption(f"A plan has no part {part!r}; choose from {names}.")
        changes = {part: value}
        if part == "stages" and value == 1:
            changes["intercooler"] = None
        elif part == "stages" and value == 2 and self.intercooler is None:
            changes["intercooler"] = "none"
        return replace(self, **changes)

    def as_dict(self) -> dict:
        return dict(size=self.size, grade=self.grade, stages=self.stages, intercooler=self.intercooler,
                    aftercooler=self.aftercooler, tanks=[list(t) for t in self.tanks], regulator=self.regulator,
                    tools=list(self.tools))

    @classmethod
    def from_dict(cls, d) -> "Plan":
        names = [f.name for f in fields(cls)]
        if not isinstance(d, dict) or set(d) - set(names):
            raise InvalidOption(f"A plan is a dict with some of the keys {names}.")
        return cls(**d)

    @classmethod
    def from_build(cls, build: Build, tools=("impact_wrench",)) -> "Plan":
        """The one-stage, one-tank plan with a mission Build's equipment."""
        return cls(size=build.size, grade=build.grade, aftercooler=build.cooler,
                   tanks=((build.tank, build.wall),), tools=tuple(tools))

    def describe(self) -> dict:
        """Names, price and the derived engine numbers, for the build screen (kg/s, -, K, m3, kW/K)."""
        c = self.controls()
        return dict(names={p["part"]: p["name"] for p in self.parts()}, price=self.price(), mdot_c=c.mdot_c,
                    eta_c=c.eta_c, cooler_on=c.cooler_on, T3_set=c.T3_set, V=c.V, UA=c.UA,
                    intercooler_on=c.intercooler_on, T_ic_set=c.T_ic_set if self.stages == 2 else None)


STANDARD_PLAN = Plan()     # the free-play plant (s3 / g80 / std / t200 / bare) with one impact wrench, $1,600


def standard_counterpart(plan: Plan) -> Plan:
    """The standard supply side (one stage, the standard compressor, aftercooler and tank, no regulator) feeding
    the same tools as `plan`, for "against the standard plant" comparisons."""
    return replace(STANDARD_PLAN, tools=plan.tools)
