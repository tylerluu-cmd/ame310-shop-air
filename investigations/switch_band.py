"""Investigation 5: pressure-switch band and tank size under a tool duty cycle.

The tool runs the Keep Running mission's duty cycle (missions.KEEP_RUNNING.schedule) for two simulated
hours. The cut-out pressure is held and the cut-in pressure lowered to widen the band, for each catalog tank.
Each run goes through the game layer (a free-play Session with that schedule), so the starts per hour, the
lowest pressure the tool sees and the shaft work are the same numbers the game scores.

Hand argument for the cycle. Using the average tool demand mdot_t, the compressor (mdot_c) raises the stored
mass by dm = dP*V/(R*T) in t_on = dm/(mdot_c - mdot_t) and the tool removes it in t_off = dm/mdot_t; the
starts per hour are 3600/(t_on + t_off), proportional to 1/(V*dP). That is the isothermal-tank limit. In an
insulated tank the pressure moves faster, because incoming hot air raises the temperature and outgoing air
expands the gas left behind: dP/dt = k*R/V*(mdot_in*T_in - mdot_out*T) (tank equations with Q = 0). The
simulated bare tank lies between the two limits in most cases; cross_check.outside lists the others and the
caveat explains them.
"""
from dataclasses import replace

from airlab import alarms, catalog, game, missions
from airlab.compressor import compressor
from airlab.properties import CP, K, R
from airlab.stats import mean_isentropic_work

from .common import TANK_MARKERS, TANK_RAMP, HOT, describe, end_label, figure, log_ticks, rel, save

BUILD = missions.REFERENCE_SOLUTIONS["keep_running"]["build"]   # s45 / g80 / std / t200 / bare
P_HIGH = missions.REFERENCE_SOLUTIONS["keep_running"]["operator"]["P_high"]
BANDS = (20.0, 40.0, 60.0, 80.0, 100.0, 120.0, 150.0, 180.0)      # kPa, P_high - P_low
DURATION = 7200.0      # s, long enough for several cycles even with the 500 L tank and the widest band
STEP = 300.0           # s per Session.step call; the session cuts its own slices at every schedule change


def _run(tank_key, band):
    build = BUILD.with_option("tank", tank_key)
    sched = missions.KEEP_RUNNING.schedule
    s = game.new_free_play(build, time_limit=DURATION, schedule=sched, initial_P=P_HIGH)
    s.set_controls(mode="auto", P_low=P_HIGH - band, P_high=P_HIGH)
    s.start()
    while s.phase == "running":
        s.step(STEP)
    st, c = s.stats, s.build.controls()      # the equipment; room air is the engine default
    ons = [t for t, e in s.state.switch_log if e == "on"]
    mean_rate = 3600.0 * (len(ons) - 1) / (ons[-1] - ons[0]) if len(ons) >= 2 else 0.0
    T_hist = s.history["T"]
    T_mean = sum(T_hist) / len(T_hist)
    # hand values
    mdot_t, mdot_c, V, Tr = sched.average_demand(), c.mdot_c, c.V, c.T_amb
    T3 = min(c.T3_set, compressor(c.P_amb, Tr, P_HIGH - band, mdot_c, c.eta_c)[1])
    dm = band * V / (R * Tr)
    iso_rate = 3600.0 / (dm / (mdot_c - mdot_t) + dm / mdot_t)
    up = K * R / V * (mdot_c * T3 - mdot_t * T_mean)            # kPa/s, insulated tank, compressor on
    down = K * R / V * (mdot_t * T_mean)                        # kPa/s, insulated tank, compressor off
    ins_rate = 3600.0 / (band / up + band / down)
    on_burst, burst = sched.events[0][2], sched.events[1][0]   # demand (kg/s) and length (s) of one burst
    excess = (on_burst - mdot_c) * burst                        # kg the tank loses over one burst while running
    quiet = sched.period - burst                                # s between bursts, tool closed
    w_hand = mean_isentropic_work(P_HIGH - band, P_HIGH, Tr, c.P_amb) / c.eta_c
    # equivalent delivery pressure: the constant pressure at which this compressor needs the run's work per kg,
    # from w = cp*T1*((P/P1)^((k-1)/k) - 1)/eta solved for P
    P_eq = c.P_amb * (1.0 + st.energy_per_kg * c.eta_c / (CP * Tr)) ** (K / (K - 1.0))
    return dict(
        tank=tank_key, V_m3=V, UA_kW_per_K=c.UA, band_kPa=band, P_low_kPa=P_HIGH - band, P_high_kPa=P_HIGH,
        starts=st.starts, mean_starts_per_h=mean_rate, peak_starts_per_h=st.peak_start_rate,
        P_min_tool_kPa=st.P_min_tool, P_max_tool_kPa=st.P_max_tool, t_starved_s=st.t_starved,
        supplied_fraction=st.supplied_fraction, W_c_kJ=st.W_c, m_in_kg=st.m_in, m_tool_kg=st.m_tool,
        work_per_kg_kJ_per_kg=st.energy_per_kg, equivalent_delivery_pressure_kPa=P_eq, T_max_K=st.T_max,
        T2_max_K=st.T2_max, T_mean_K=T_mean,
        hand=dict(isothermal_starts_per_h=iso_rate, insulated_starts_per_h=ins_rate,
                  burst_drawdown_isothermal_kPa=excess * R * Tr / V,
                  burst_drawdown_insulated_kPa=K * excess * R * T_mean / V,
                  quiet_gap_rise_isothermal_kPa=mdot_c * quiet * R * Tr / V,
                  max_starts_per_h_one_per_tool_cycle=3600.0 / sched.period,
                  work_per_kg_kJ_per_kg=w_hand))


def study() -> dict:
    tanks = [dict(key=o.key, name=o.name, price_usd=o.price, V_m3=dict(o.params)["V"])
             for o in catalog.CATALOG["tank"]]
    rows = [_run(t["key"], b) for t in tanks for b in BANDS]
    limit = alarms.SHORT_CYCLE_MAX_RATE
    P_tool = missions.KEEP_RUNNING.P_tool

    def ok(r):                              # no short-cycling and the tool never starved
        return r["peak_starts_per_h"] <= limit and r["t_starved_s"] <= missions.STARVED_TOLERANCE

    feasible = {t["key"]: [r["band_kPa"] for r in rows if r["tank"] == t["key"] and ok(r)] for t in tanks}
    between = [dict(tank=r["tank"], band_kPa=r["band_kPa"], simulated=r["mean_starts_per_h"],
                    isothermal=r["hand"]["isothermal_starts_per_h"], insulated=r["hand"]["insulated_starts_per_h"],
                    inside=r["hand"]["isothermal_starts_per_h"] <= r["mean_starts_per_h"] <=
                    r["hand"]["insulated_starts_per_h"]) for r in rows]
    energy = [dict(tank=r["tank"], band_kPa=r["band_kPa"], hand=r["hand"]["work_per_kg_kJ_per_kg"],
                   simulated=r["work_per_kg_kJ_per_kg"],
                   rel_diff=rel(r["hand"]["work_per_kg_kJ_per_kg"], r["work_per_kg_kJ_per_kg"])) for r in rows]
    drawdown = [dict(tank=r["tank"], band_kPa=r["band_kPa"], simulated_kPa=r["P_low_kPa"] - r["P_min_tool_kPa"],
                     hand_insulated_bound_kPa=r["hand"]["burst_drawdown_insulated_kPa"],
                     within_bound=r["P_low_kPa"] - r["P_min_tool_kPa"] <= r["hand"]["burst_drawdown_insulated_kPa"])
                for r in rows]
    pick = lambda t, b: next(r for r in rows if r["tank"] == t and r["band_kPa"] == b)
    sched = missions.KEEP_RUNNING.schedule
    c0 = BUILD.controls()
    used = describe(replace(c0, P_high=P_HIGH))
    used["P_low_kPa"] = "swept: P_high - band"

    return dict(
        title="Pressure-switch band and tank size under a tool duty cycle",
        question=("Under the same tool duty cycle, how do the pressure-switch band and the tank size set the "
                  "compressor starts per hour, the lowest pressure the tool sees and the work per kg of air?"),
        varied="switch band P_high - P_low (kPa) at a fixed cut-out, for each catalog tank size",
        fixed=dict(base=used, build=BUILD.as_dict(), P_high_kPa=P_HIGH,
                   tool_schedule=dict(burst_demand_kg_per_s=sched.events[0][2], burst_s=sched.events[1][0],
                                      period_s=sched.period, start_s=sched.start,
                                      average_demand_kg_per_s=sched.average_demand()),
                   compressor_mdot_kg_per_s=c0.mdot_c, duration_s=DURATION, start=f"tank at {P_HIGH:.0f} kPa, "
                   "room temperature, compressor off", short_cycle_limit_starts_per_h=limit,
                   tool_required_kPa=P_tool),
        swept_values=dict(bands_kPa=list(BANDS), tanks=tanks),
        series=rows,
        headline=dict(
            feasible_bands_kPa_by_tank=feasible,
            starts_per_h_200L_band_20_100_180=[pick("t200", b)["mean_starts_per_h"] for b in (20.0, 100.0, 180.0)],
            starts_per_h_band_100_by_tank={t["key"]: pick(t["key"], 100.0)["mean_starts_per_h"] for t in tanks},
            P_min_tool_band_180_by_tank_kPa={t["key"]: pick(t["key"], 180.0)["P_min_tool_kPa"] for t in tanks},
            work_per_kg_200L_band_20_180_kJ_per_kg=[pick("t200", b)["work_per_kg_kJ_per_kg"] for b in (20.0, 180.0)],
            short_cycle_limit_starts_per_h=limit, tool_required_kPa=P_tool,
            equivalent_delivery_pressure_band_20_by_tank_kPa={t["key"]: pick(t["key"], 20.0)[
                "equivalent_delivery_pressure_kPa"] for t in tanks}),
        trade_off=("A wider band and a bigger tank cut the starts per hour, and a wider band also lowers the "
                   "mean pressure the compressor works against, but the lowest pressure at the tool falls with "
                   "the cut-in setting: too narrow short-cycles the motor, too wide starves the tool. A bigger "
                   "tank widens the window that does neither, at a higher price."),
        cross_check=dict(
            starts_per_h_between_isothermal_and_insulated=between,
            inside_count=sum(b["inside"] for b in between), case_count=len(between),
            outside=[b for b in between if not b["inside"]],
            work_per_kg=energy,
            burst_drawdown=drawdown,
            hand_argument=("Starts per hour: 3600/(t_on + t_off) with t_on = dm/(mdot_c - mdot_t), "
                           "t_off = dm/mdot_t, "
                           "dm = dP*V/(R*T) (isothermal limit); insulated limit from dP/dt = k*R/V*(mdot_in*T_in - "
                           "mdot_out*T) with the run's mean tank temperature. Work per kg: mean of "
                           "cp*T1*((P/P1)^((k-1)/k) - 1)/eta over a pressure rising linearly from P_low to P_high. "
                           "Burst drawdown: the tank loses (burst demand - mdot_c)*burst length of air during one "
                           "burst even with the compressor running.")),
        caveat=("The hand model uses the average tool demand, which assumes the band holds many bursts' worth "
                "of air. Two things break it, and both show in the cases listed in cross_check.outside. "
                f"(1) The tank pressure falls mainly while a burst draws air, so the compressor restarts during a "
                f"burst and starts about once per {sched.period:.0f} s tool cycle at most "
                f"({3600.0 / sched.period:.0f} starts/h); the 100 L tank with a {BANDS[0]:.0f} kPa band sits at "
                "that cap instead of the higher hand value. (2) When the pressure rise in one quiet "
                "gap between bursts (hand.quiet_gap_rise_isothermal_kPa) is a large part of the band, the "
                "compressor reaches cut-out early in a quiet gap, so the run starts a little more often than "
                "the insulated-tank estimate. "
                f"The cycle is not periodic in the strict sense: the compressor's cycle beats against the "
                f"{sched.period:.0f} s tool cycle, so the gap between starts varies; mean_starts_per_h is the mean rate "
                "between the first and the last start of the run, and peak_starts_per_h (the game's short-cycle measure) is 3600 divided by the shortest "
                "gap. Work per kg: during a burst the tool takes more than the compressor delivers, so the tank "
                "keeps falling below the cut-in pressure while the compressor runs, and the smaller the tank the "
                "deeper it falls (burst_drawdown). The 100 L tank therefore delivers much of its air below the "
                "band, which is why it needs less work per kg than the larger tanks "
                "(equivalent_delivery_pressure_kPa) and why its curve is uneven: how much air goes in below the "
                "band depends on where the compressor cycle falls against the bursts."),
    )


def plot(res) -> str:
    rows, fx = res["series"], res["fixed"]
    tanks = res["swept_values"]["tanks"]
    fig, (a, b) = figure(3.8, 2, 1, sharex=True)
    for i, t in enumerate(tanks):
        rs = [r for r in rows if r["tank"] == t["key"]]
        x = [r["band_kPa"] for r in rs]
        kw = dict(color=TANK_RAMP[i], marker=TANK_MARKERS[i], ms=5)
        a.plot(x, [r["mean_starts_per_h"] for r in rs], **kw)
        b.plot(x, [r["P_min_tool_kPa"] for r in rs], **kw)
        end_label(a, x[-1], rs[-1]["mean_starts_per_h"], t["name"])
    x_end = max(r["band_kPa"] for r in rows) + 45          # right edge of the axes (set_xlim below)
    a.axhline(fx["short_cycle_limit_starts_per_h"], color=HOT, ls="--", lw=1.6)
    end_label(a, x_end, fx["short_cycle_limit_starts_per_h"],
              f"short-cycling limit, {fx['short_cycle_limit_starts_per_h']:.0f}/h",
              color=HOT, dx=-2, dy=-3, va="top", ha="right")
    a.set_yscale("log")
    log_ticks(a.yaxis, (1, 2, 5, 10, 20, 50, 100))
    a.set_ylabel("Starts per hour, first\nto last start (log)")
    ts = fx["tool_schedule"]
    a.set_title(f"Wider band, bigger tank: fewer starts\n(cut-out {fx['P_high_kPa']:.0f} kPa, compressor "
                f"{1000 * fx['compressor_mdot_kg_per_s']:.1f} g/s, tool {1000 * ts['burst_demand_kg_per_s']:.0f} g/s "
                f"for {ts['burst_s']:.0f} s of every {ts['period_s']:.0f} s)", fontsize=8.5)
    b.set_title("A wider band lowers the minimum the tool sees (markers as in the top panel)", fontsize=8.5)
    b.axhline(fx["tool_required_kPa"], color=HOT, ls="--", lw=1.6)
    end_label(b, rows[0]["band_kPa"], fx["tool_required_kPa"], f"tool needs {fx['tool_required_kPa']:.0f} kPa",
              dx=0, dy=-3, va="top")
    b.set_ylabel("Lowest pressure while\nthe tool runs (kPa abs)")
    b.set_xlabel("Switch band, cut-out minus cut-in (kPa)")
    b.set_xlim(0, x_end)
    return save(fig, "inv5_switch_band.png")
