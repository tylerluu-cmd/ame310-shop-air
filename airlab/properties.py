"""Air properties: ideal gas, constant specific heats (Borgnakke 10e Table A.5, 25 C).

With constant specific heats and u = 0 at 0 K, u = cv*T and h = cp*T. The same reference is used for the
tank and for every stream, so the energy balance closes exactly.
"""

R = 0.287            # kJ/kg-K
CP = 1.004           # kJ/kg-K
CV = CP - R          # kJ/kg-K
K = CP / CV          # specific-heat ratio, 1.400
P_ATM = 101.325      # kPa


def pressure(m, T, V):
    """Ideal-gas pressure of mass m (kg) at T (K) in volume V (m3), kPa."""
    return m * R * T / V


def mass(P, T, V):
    """Ideal-gas mass (kg) at P (kPa), T (K) in volume V (m3)."""
    return P * V / (R * T)
