"""Annual greenhouse-gas balance.

The whole MRV product rests on one accounting identity, per reporting year:

    reported CO2e  −  computed CO2e  ≈ 0

``reported`` is the number the operator put in the monitoring export (what was
filed). ``computed`` is what the activity, flare and vent rows add up to, in
each species, converted with the configured global warming potentials:

    computed = (Σ CH4) × GWP_CH4 + (Σ CO2) + (Σ N2O) × GWP_N2O

The remainder is GHG the inventory claims but the activity data does not
support — or the reverse. The rules turn a large remainder into an unaccounted
finding; the numbers here stay pure arithmetic so the rules and the report can
never disagree about what the balance was.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from haql_qc.loader import Row

from . import ingest as _ing
from .domain import factors as _f

# A balance gap is material once it exceeds this share of the reported total.
UNACCOUNTED_TOLERANCE_FRACTION = _f.UNACCOUNTED_TOLERANCE_FRACTION


@dataclass(frozen=True)
class YearEmissions:
    year: int
    activity_ch4_mt: float
    activity_co2_mt: float
    flare_ch4_mt: float
    flare_co2_mt: float
    vent_ch4_mt: float
    vent_co2_mt: float
    reported_mt_co2e: float
    verified_mt_co2e: float
    gwp_ch4: float
    gwp_n2o: float
    n2o_mt: float = 0.0

    @property
    def ch4_mt(self) -> float:
        return self.activity_ch4_mt + self.flare_ch4_mt + self.vent_ch4_mt

    @property
    def co2_mt(self) -> float:
        return self.activity_co2_mt + self.flare_co2_mt + self.vent_co2_mt

    @property
    def computed_mt_co2e(self) -> float:
        return self.ch4_mt * self.gwp_ch4 + self.co2_mt + self.n2o_mt * self.gwp_n2o

    @property
    def unaccounted_mt_co2e(self) -> float:
        """Reported minus computed CO2e. Positive means the inventory claims
        more than the activity supports."""
        return self.reported_mt_co2e - self.computed_mt_co2e

    @property
    def tolerance_mt_co2e(self) -> float:
        return UNACCOUNTED_TOLERANCE_FRACTION * max(
            abs(self.reported_mt_co2e), abs(self.computed_mt_co2e)
        )


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def activity_ch4_mt(
    row: Row,
    *,
    value_column: str = _ing.ACTIVITY_VALUE,
    ef_column: str = _ing.ACTIVITY_CH4_EF,
    control_column: str = _ing.ACTIVITY_CONTROL,
) -> float:
    a = row.num(value_column)
    ef = row.num(ef_column)
    if a is None or ef is None:
        return 0.0
    control = row.num(control_column)
    control = 0.0 if control is None else _clamp01(control)
    return a * ef * (1.0 - control)


def activity_co2_mt(
    row: Row,
    *,
    value_column: str = _ing.ACTIVITY_VALUE,
    ef_column: str = _ing.ACTIVITY_CO2_EF,
) -> float:
    a = row.num(value_column)
    ef = row.num(ef_column)
    if a is None or ef is None:
        return 0.0
    return a * ef


def flare_co2_mt(
    row: Row,
    *,
    volume_column: str = _ing.FLARE_VOLUME,
    hv_column: str = _ing.FLARE_HV,
) -> float:
    v = row.num(volume_column)
    hv = row.num(hv_column)
    if v is None or hv is None:
        return 0.0
    energy_mmbtu = v * hv / 1_000_000.0
    return energy_mmbtu * _f.FLARE_CO2_KG_PER_MMBTU / 1000.0


def flare_ch4_mt(
    row: Row,
    *,
    volume_column: str = _ing.FLARE_VOLUME,
    efficiency_column: str = _ing.FLARE_EFFICIENCY,
) -> float:
    v = row.num(volume_column)
    if v is None:
        return 0.0
    eff = row.num(efficiency_column)
    eff = _f.COMBUSTION_EFFICIENCY_DEFAULT if eff is None else _clamp01(eff)
    return v * (1.0 - eff) * _f.FUEL_GAS_CH4_FRACTION * _f.CH4_KG_PER_SCF / 1000.0


def vent_ch4_mt(
    row: Row,
    *,
    volume_column: str = _ing.VENT_VOLUME,
    fraction_column: str = _ing.VENT_CH4_FRACTION,
) -> float:
    v = row.num(volume_column)
    f = row.num(fraction_column)
    if v is None or f is None:
        return 0.0
    return v * f * _f.CH4_KG_PER_SCF / 1000.0


def vent_co2_mt(
    row: Row,
    *,
    volume_column: str = _ing.VENT_VOLUME,
    fraction_column: str = _ing.VENT_CO2_FRACTION,
) -> float:
    v = row.num(volume_column)
    f = row.num(fraction_column)
    if v is None or f is None:
        return 0.0
    return v * f * _f.CO2_KG_PER_SCF / 1000.0


def _species_by_year(
    rows: list[Row], fn, date_column: str
) -> dict[int, float]:
    out: dict[int, float] = {}
    for r in rows:
        y = _ing.year_of_date(r, date_column)
        if y is None:
            continue
        out[y] = out.get(y, 0.0) + fn(r)
    return out


def annual_emissions(
    activity_rows: list[Row],
    flare_rows: list[Row],
    vent_rows: list[Row],
    monitoring_rows: list[Row],
    gwp: dict[str, float],
    *,
    gwp_set: Optional[str] = None,
) -> dict[int, YearEmissions]:
    """Per-year species totals, reported total and the computed CO2e."""
    act_ch4 = _species_by_year(activity_rows, activity_ch4_mt, _ing.ACTIVITY_MONTH)
    act_co2 = _species_by_year(activity_rows, activity_co2_mt, _ing.ACTIVITY_MONTH)
    fl_ch4 = _species_by_year(flare_rows, flare_ch4_mt, _ing.FLARE_MONTH)
    fl_co2 = _species_by_year(flare_rows, flare_co2_mt, _ing.FLARE_MONTH)
    ve_ch4 = _species_by_year(vent_rows, vent_ch4_mt, _ing.VENT_MONTH)
    ve_co2 = _species_by_year(vent_rows, vent_co2_mt, _ing.VENT_MONTH)

    reported = _ing.sum_by_int(
        monitoring_rows, _ing.MONITORING_YEAR, _ing.MONITORING_REPORTED
    )
    has_verified = any(
        _ing.MONITORING_VERIFIED in r.raw for r in monitoring_rows
    ) and any(
        r.num(_ing.MONITORING_VERIFIED) is not None for r in monitoring_rows
    )
    verified = (
        _ing.sum_by_int(
            monitoring_rows, _ing.MONITORING_YEAR, _ing.MONITORING_VERIFIED
        )
        if has_verified else dict(reported)
    )

    gwp_ch4 = float(gwp.get("ch4", 0.0))
    gwp_n2o = float(gwp.get("n2o", 0.0))

    years = sorted(
        set(act_ch4) | set(act_co2) | set(fl_ch4) | set(fl_co2)
        | set(ve_ch4) | set(ve_co2) | set(reported)
    )
    out: dict[int, YearEmissions] = {}
    for y in years:
        out[y] = YearEmissions(
            year=y,
            activity_ch4_mt=act_ch4.get(y, 0.0),
            activity_co2_mt=act_co2.get(y, 0.0),
            flare_ch4_mt=fl_ch4.get(y, 0.0),
            flare_co2_mt=fl_co2.get(y, 0.0),
            vent_ch4_mt=ve_ch4.get(y, 0.0),
            vent_co2_mt=ve_co2.get(y, 0.0),
            reported_mt_co2e=reported.get(y, 0.0),
            verified_mt_co2e=verified.get(y, reported.get(y, 0.0)),
            gwp_ch4=gwp_ch4,
            gwp_n2o=gwp_n2o,
        )
    return out


def format_balance(e: YearEmissions) -> str:
    return (
        f"{e.year}: ch4 {e.ch4_mt:,.3f} · co2 {e.co2_mt:,.3f} "
        f"· computed {e.computed_mt_co2e:,.1f} · reported "
        f"{e.reported_mt_co2e:,.1f} · unaccounted "
        f"{e.unaccounted_mt_co2e:,.1f} t CO2e"
    )
