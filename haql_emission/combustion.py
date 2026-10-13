"""Combustion and venting quantification.

Flaring and venting are the two source categories where the reported number is
built from a volume and a factor rather than counted directly, so they are the
two where a wrong efficiency or composition silently moves the inventory. This
module computes the flared energy, the flared CO2 and the vented species, and
surfaces the combustion facts the rules need; it does not decide validity.
"""

from __future__ import annotations

from dataclasses import dataclass

from haql_qc.loader import Row

from . import ingest as _ing
from .domain import factors as _f


@dataclass
class CombustionReport:
    flares: int = 0
    vents: int = 0
    flared_energy_mmbtu: float = 0.0
    flared_co2_mt: float = 0.0
    flared_slip_ch4_mt: float = 0.0
    vented_ch4_mt: float = 0.0
    vented_co2_mt: float = 0.0

    @property
    def combustion_efficiency_default(self) -> float:
        return _f.COMBUSTION_EFFICIENCY_DEFAULT


def _flare_energy_mmbtu(row: Row) -> float:
    v = row.num(_ing.FLARE_VOLUME)
    hv = row.num(_ing.FLARE_HV)
    if v is None or hv is None:
        return 0.0
    return v * hv / 1_000_000.0


def combustion_report(
    flare_rows: list[Row], vent_rows: list[Row]
) -> CombustionReport:
    from .emissions import flare_ch4_mt, flare_co2_mt, vent_ch4_mt, vent_co2_mt

    rep = CombustionReport(flares=len(flare_rows), vents=len(vent_rows))
    for r in flare_rows:
        rep.flared_energy_mmbtu += _flare_energy_mmbtu(r)
        rep.flared_co2_mt += flare_co2_mt(r)
        rep.flared_slip_ch4_mt += flare_ch4_mt(r)
    for r in vent_rows:
        rep.vented_ch4_mt += vent_ch4_mt(r)
        rep.vented_co2_mt += vent_co2_mt(r)
    return rep
