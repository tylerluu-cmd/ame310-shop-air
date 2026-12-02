"""airlab: thermodynamic engine for the AME 310 compressed-air virtual lab.

Nothing in this package imports the user interface. Units everywhere: kPa (absolute), K, kg, m3, s, kJ, kW.

Modules
    properties   air as an ideal gas with constant specific heats
    compressor   steady-flow adiabatic compressor with an isentropic efficiency (one per stage)
    aftercooler  steady-flow cooler between the compressor and the tank (also the intercooler)
    tank         transient mass and energy balances for the rigid tank
    plant        couples the devices, pressure switch, regulator, tools and relief valve; time stepping
    validation   quantitative checks against closed-form answers

Game layer (built on the engine above; still no interface code)
    catalog      equipment options with prices; a Build (missions) or Plan (Build mode) converts to
                 engine Controls
    costs        electricity and annualised total operating cost
    stats        running statistics of a run (settled pressure, benchmark work, starts, swing)
    alarms       immediate warnings pinned to plant parts
    missions     the five missions, tool schedules, objectives and reference solutions
    scoring      the engineering scorecard
    game         the Session the interface drives (BuildSession for Build mode), headless simulate(),
                 simulate_build(), compare() and compare_builds()
    errors       the invalid-action errors (GameError and its subclasses)
"""
