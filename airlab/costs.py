"""Money: purchase price, the electricity a run used, and an annualised total operating cost.

Everything in this module except isentropic_work_per_kg is a game rule or a modelling assumption, not
thermodynamic theory: the prices, the electricity price, the motor efficiency, the yearly duty and the
straight-line spreading of the purchase price over a stated service life are chosen numbers.

A single simulated run uses only cents of electricity, so a run cannot rank equipment by cost on its own.
The annual cost therefore scales the run's measured compression performance up to a stated yearly duty
and adds the purchase price spread evenly over the service life (game rule):

    annual electricity ($/yr) = M_year * w_service / effectiveness / (3600 * MOTOR_EFFICIENCY) * PRICE
    annual capital     ($/yr) = price / SERVICE_LIFE

w_service is the isentropic work per kg to compress room air to SERVICE_PRESSURE (see
isentropic_work_per_kg for the textbook equations). The effectiveness is measured in the run (see
stats.RunStats.effectiveness): the work an isentropic compressor would need to deliver the same air to the
pressure it holds once cooled to room temperature (or to the actual pressure if that is lower), divided by
the actual shaft work. It falls with a low isentropic efficiency AND with a hot tank, whose extra pressure
the compressor works against but which disappears as the tank cools. (Raw kJ per kg delivered would instead
reward a hot fill, because a hot tank reaches cut-out with less air in it at the same average pressure ratio.)

With these numbers, and taking the effectiveness equal to eta, the grade's share of the annual cost
(electricity plus the grade upgrade's price over the service life) is 371.7 / 340.1 / 328.8 / 353.5 $/yr for
eta 0.60 / 0.70 / 0.80 / 0.88. The standard grade saves $32/yr over the economy grade, the industrial grade
saves a further $11/yr, and the premium grade costs $25/yr more than the industrial one. The industrial-grade
margin is thin: a measured effectiveness of 0.77 instead of 0.80 (a hot fill) costs 339.7 $/yr, within $0.5
of the standard grade.
So cost and energy pull against each other. The energy score always prefers the premium grade, and the cost
score prefers the industrial grade or below.
"""
from .properties import CP, K, P_ATM

# Assumed values (game rules, not course material)
ELECTRICITY_PRICE = 0.20     # $/kWh, assumed commercial electricity price
MOTOR_EFFICIENCY = 0.85      # shaft work out / electrical energy in (assumed: induction motor, belt drive)
ANNUAL_HOURS = 2000.0        # h/yr, one 8-hour shift on 250 working days
SHOP_AIR_DEMAND = 0.0020     # kg/s, the shop's average compressed-air use over those hours (~3.5 CFM)
SERVICE_PRESSURE = 800.0     # kPa abs, typical mean storage pressure of a 700-900 kPa switch band
SERVICE_LIFE = 7.0           # years over which the purchase price is spread (straight line, no interest)
T_ROOM = 293.15              # K, intake air for the annual duty (same as the engine default)


def isentropic_work_per_kg(P, T1=T_ROOM, P1=P_ATM):
    """Isentropic steady-flow work (kJ/kg) to compress air from P1, T1 to P: w = cp*T1*((P/P1)^((k-1)/k) - 1).

    Borgnakke & Sonntag 10e: adiabatic single-flow steady state with no KE or PE change, Sec. 4.3 Eq. 4.13
    (q + h_i = h_e + w, w = work out), gives the work input w_in = -w = h_e - h_i; constant specific heat,
    Sec. 3.11 Eq. 3.44, gives h_e - h_i = cp*(T_e - T_i); and the isentropic ideal-gas relation with constant
    specific heats, Sec. 6.6 Eq. 6.23, gives T_e/T_i = (P_e/P_i)^((k-1)/k).
    """
    return CP * T1 * ((max(P, P1) / P1) ** ((K - 1.0) / K) - 1.0)


def electricity_cost(W_c):
    """Cost ($) of W_c kJ of compressor shaft work, through the motor."""
    return W_c / 3600.0 / MOTOR_EFFICIENCY * ELECTRICITY_PRICE


def annual_cost(price, effectiveness):
    """Annualised total operating cost of a plant, $/yr, with its parts.

    price          catalog value of the equipment, $
    effectiveness  measured compression effectiveness (0-1]; the caller passes the compressor's isentropic
                   efficiency when the run delivered no air to measure it from
    """
    air = SHOP_AIR_DEMAND * ANNUAL_HOURS * 3600.0                                 # kg/yr
    shaft = air * isentropic_work_per_kg(SERVICE_PRESSURE) / effectiveness       # kJ/yr
    kWh = shaft / 3600.0 / MOTOR_EFFICIENCY
    electricity = kWh * ELECTRICITY_PRICE
    capital = price / SERVICE_LIFE
    return dict(electricity=electricity, capital=capital, total=electricity + capital, kWh=kWh, air_kg=air,
                effectiveness=effectiveness)


ASSUMPTIONS = dict(electricity_price=ELECTRICITY_PRICE, motor_efficiency=MOTOR_EFFICIENCY,
                   annual_hours=ANNUAL_HOURS, shop_air_demand=SHOP_AIR_DEMAND, service_pressure=SERVICE_PRESSURE,
                   service_life=SERVICE_LIFE)
