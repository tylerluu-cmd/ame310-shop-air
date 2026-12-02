"""Seven investigations of the Shop Air plant (four on the base plant, one with its own stated conditions, two on
the Build-mode parts), plus validation, a steady-flow vs transient study and the base plant's histories.

Run from AME-310/project/app:   python -m investigations.run

Every number comes from the airlab engine at run time. The package writes investigations/results.json and
the figures in investigations/figures/. It only reads airlab; nothing in airlab imports it.

Modules
    common              the fixed base plant, the fill helper, closed-form bounds, JSON and figure helpers
    fill_rate           1. compressor mass flow against fill time, tank temperature and settled pressure
    efficiency          2. isentropic efficiency against discharge temperature, work per kg and yearly cost
    aftercooler_exit    3. aftercooler exit temperature against the mass stored at the same cut-out pressure
    heat_loss           4. tank heat loss from insulated to isothermal
    switch_band         5. pressure-switch band and tank size under a tool duty cycle
    two_stage           6. one compression stage against two stages with an intercooler (Build mode)
    receiver_regulator  7. a second receiver and a pressure regulator under a burst duty (Build mode)
    steady_transient    Part F comparison: steady-flow devices against the transient tank
    base_history        temperature, mass and energy-balance histories of the base plant (the Part F run)
    checks              validation tables (original and Build mode), closed-form figure, conservation residuals
    run                 runs everything and writes the outputs
"""
