"""Steady-state, steady-flow compressor (states 1 -> 2).

Adiabatic, negligible KE and PE changes. The isentropic exit temperature comes from T2s/T1 = (P2/P1)^((k-1)/k)
and the actual exit from the isentropic efficiency eta = (h2s - h1)/(h2 - h1). The first law for one stream
then gives the shaft power: W_in = mdot*(h2 - h1) = mdot*cp*(T2 - T1).
"""
from .properties import CP, K


def compressor(P1, T1, P2, mdot, eta):
    """Return (T2s, T2, W_in): isentropic and actual exit temperature (K) and shaft power in (kW)."""
    ratio = max(P2 / P1, 1.0)                 # the compressor never expands the air
    T2s = T1 * ratio ** ((K - 1.0) / K)
    T2 = T1 + (T2s - T1) / eta
    return T2s, T2, mdot * CP * (T2 - T1)
