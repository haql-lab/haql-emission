"""EU ETS allowance position.

Under the EU ETS a covered installation must surrender one allowance per tonne
of verified CO2e. The arithmetic is a single subtraction:

    position = surrendered − verified

A negative position is a deficit: allowances are owed, and every owed tonne
carries the excess-emissions penalty (€100/t under Directive 2003/87/EC
Art. 16(3)) on top of the obligation to buy the missing allowances. The
GHGRP side of the tool has no analogue — this schedule is only meaningful for
ETS-covered facilities, but it is computed whenever monitoring rows exist so
the pack is uniform.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

from .domain.factors import DEFAULT_PENALTY_RATE_EUR_PER_T
from .emissions import YearEmissions


@dataclass(frozen=True)
class AllowanceEntry:
    year: int
    verified_mt: float
    surrendered_mt: float
    position_mt: float
    penalty_eur: float


@dataclass
class AllowanceSchedule:
    penalty_rate: float = DEFAULT_PENALTY_RATE_EUR_PER_T
    entries: list[AllowanceEntry] = field(default_factory=list)

    @property
    def total_verified_mt(self) -> float:
        return sum(e.verified_mt for e in self.entries)

    @property
    def total_surrendered_mt(self) -> float:
        return sum(e.surrendered_mt for e in self.entries)

    @property
    def total_position_mt(self) -> float:
        return sum(e.position_mt for e in self.entries)

    @property
    def total_penalty_eur(self) -> float:
        return sum(e.penalty_eur for e in self.entries)


def scheme_is_ets(config: dict) -> bool:
    """True when the configured reporting scheme is an emissions-trading scheme.

    Allowance surrender and excess-emissions penalties are EU ETS concepts.
    A GHGRP facility has no allowance position, so treating its verified
    emissions as an un-surrendered deficit would be a false critical finding.
    """
    scheme = str(config.get("scheme") or "").strip().lower()
    if scheme:
        return "ets" in scheme
    # Backward-compatible inference for configs written before `scheme` was
    # documented: only an explicit surrender quantity marks an ETS pack.
    return config.get("allowances_surrendered") is not None


def _float_or_none(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compute_allowances(
    emissions: dict[int, YearEmissions],
    config: dict,
) -> AllowanceSchedule:
    """Per-year allowance position from verified emissions and config surrender.

    ``config["allowances_surrendered"]`` is the annual surrender total and is
    applied to the configured reporting year; any other year with verified
    emissions and no recorded surrender shows the full verified quantity as a
    deficit, which is the conservative reading.
    """
    rate = _float_or_none(config.get("penalty_rate_eur_per_t"))
    schedule = AllowanceSchedule(
        penalty_rate=rate if rate is not None
        else DEFAULT_PENALTY_RATE_EUR_PER_T
    )
    reporting = config.get("reporting_year")
    try:
        reporting_year = int(reporting) if reporting is not None else None
    except (TypeError, ValueError):
        reporting_year = None
    surrendered_total = _float_or_none(config.get("allowances_surrendered"))

    for year in sorted(emissions):
        e = emissions[year]
        verified = e.verified_mt_co2e
        if verified <= 0:
            continue
        surrendered = 0.0
        if surrendered_total is not None and (
            reporting_year is None or year == reporting_year
        ):
            surrendered = surrendered_total
        position = surrendered - verified
        penalty = max(0.0, -position) * schedule.penalty_rate
        schedule.entries.append(AllowanceEntry(
            year=year,
            verified_mt=verified,
            surrendered_mt=surrendered,
            position_mt=position,
            penalty_eur=penalty,
        ))
    return schedule


def allowances_csv(schedule: AllowanceSchedule) -> str:
    """Render the allowance position as allowance-position.csv."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "year", "verified_mt_co2e", "surrendered_mt_co2e", "position_mt_co2e",
        "penalty_eur",
    ])
    for e in schedule.entries:
        writer.writerow([
            e.year, f"{e.verified_mt:.2f}", f"{e.surrendered_mt:.2f}",
            f"{e.position_mt:.2f}", f"{e.penalty_eur:.2f}",
        ])
    return buf.getvalue()
