"""Domain constants for emissions accounting.

Everything here is a published value or a physical constant, transcribed once
and re-reviewed: global warming potentials by IPCC assessment report, the
standard volumes that convert a gas stream to mass, the EPA default flared-gas
CO2 factor, and the EU ETS excess-emissions penalty. Nothing here is a
recommendation; the module is deliberately a column of numbers with a source.
"""

from __future__ import annotations

from typing import Optional

# --------------------------------------------------------------------------
# Global warming potentials (100-year), per IPCC assessment report.
# AR6 fossil-methane value (29.8) is used rather than the biogenic 27.0
# because the sources here are fossil (oil and gas systems).
# --------------------------------------------------------------------------

GWP_SETS: dict[str, dict[str, float]] = {
    "AR4": {"ch4": 25.0, "n2o": 298.0},
    "AR5": {"ch4": 28.0, "n2o": 265.0},
    "AR6": {"ch4": 29.8, "n2o": 273.0},
}
GWP_SOURCE = "IPCC AR4/AR5/AR6 100-yr GWP (fossil CH4)"
DEFAULT_GWP_SET = "AR6"

# --------------------------------------------------------------------------
# Gas-to-mass conversions at standard conditions.
# One standard cubic foot of methane and of carbon dioxide, in kilograms.
# Derived from molar volume 379.5 scf/lbmol and molar mass 16.04 / 44.01 g/mol.
# --------------------------------------------------------------------------

CH4_KG_PER_SCF = 0.01917
CO2_KG_PER_SCF = 0.05261
GAS_CONVERSION_SOURCE = "molar volume 379.5 scf/lbmol; CH4 16.04, CO2 44.01 g/mol"

# --------------------------------------------------------------------------
# Flaring.
# --------------------------------------------------------------------------

# EPA default CO2 emission factor for combustion of natural gas (Subpart W /
# Subpart C), kg CO2 per MMBtu of higher heating value.
FLARE_CO2_KG_PER_MMBTU = 53.06
FLARE_SOURCE = "EPA 40 CFR part 98 subpart C default HHV CO2 factor, natural gas"

# Assumed methane content of the flared fuel gas, for the uncombusted slip.
FUEL_GAS_CH4_FRACTION = 0.9

# A flare combustion efficiency is only credible inside this band; EPA and the
# EU MRV both assume near-complete combustion.
COMBUSTION_EFFICIENCY_MIN = 0.6
COMBUSTION_EFFICIENCY_MAX = 1.0
COMBUSTION_EFFICIENCY_DEFAULT = 0.98

# --------------------------------------------------------------------------
# EU ETS compliance.
# Excess-emissions penalty per tonne CO2e (Directive 2003/87/EC Art. 16(3)).
# --------------------------------------------------------------------------

DEFAULT_PENALTY_RATE_EUR_PER_T = 100.0
PENALTY_SOURCE = "EU ETS Directive 2003/87/EC Art. 16(3) excess-emissions penalty"

# A balance gap is material once it exceeds this share of the reported total.
UNACCOUNTED_TOLERANCE_FRACTION = 0.05

# A reported-vs-verified inventory gap is material above this share.
INVENTORY_MISMATCH_TOLERANCE_FRACTION = 0.02


def gwp(set_name: Optional[str]) -> Optional[dict[str, float]]:
    """The GWP set named by ``set_name``, or ``None`` when unknown.

    Returning ``None`` rather than a default is deliberate: a scheme that
    requires AR6 must be told the set was not recognised, not silently given
    another one.
    """
    if not set_name:
        return None
    return GWP_SETS.get(str(set_name).strip().upper())
