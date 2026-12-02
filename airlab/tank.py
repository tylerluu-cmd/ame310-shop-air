"""Transient control volume: a rigid tank with uniform P and T.

    Mass:    dm/dt        = mdot_in - mdot_out
    Energy:  d(m*cv*T)/dt = mdot_in*cp*T_in - mdot_out*cp*T + Q_in

The inflow carries enthalpy at its own temperature; the outflow leaves at the tank temperature. Expanding
the left side of the energy equation and solving for dT/dt gives the form integrated here.
"""
from .properties import CP, CV


def tank_rates(m, T, mdot_in, T_in, mdot_out, Q_in):
    """Return (dm/dt, dT/dt) for the tank. Q_in is heat INTO the tank, kW."""
    dm = mdot_in - mdot_out
    dU = mdot_in * CP * T_in - mdot_out * CP * T + Q_in
    dT = (dU - CV * T * dm) / (m * CV)
    return dm, dT
