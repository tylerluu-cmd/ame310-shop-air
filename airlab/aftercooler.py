"""Steady-state, steady-flow aftercooler (states 2 -> 3).

No work, negligible pressure drop. First law for one stream: Q_out = mdot*(h2 - h3) = mdot*cp*(T2 - T3).
The cooler can only cool, so T3 is never above T2.
"""
from .properties import CP


def aftercooler(T2, mdot, on, T3_set):
    """Return (T3, Q_out): exit temperature (K) and heat removed (kW)."""
    T3 = min(T2, T3_set) if on else T2
    return T3, mdot * CP * (T2 - T3)
