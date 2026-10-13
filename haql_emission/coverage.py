"""Reporting-period coverage.

A GHGRP report is annual and an ETS declaration is annual, but the underlying
activity data is kept month by month. The gap that hurts is a missing month in
the activity stream (equipment counts, vent volumes) or a missing quarter in
the monitoring stream — a hole the annual total quietly papers over. This
module only measures the coverage and surfaces the facts; whether a gap
matters is the rules' decision.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from haql_qc.loader import Row

from . import ingest as _ing


@dataclass(frozen=True)
class PeriodCoverage:
    year: int
    months: frozenset[int]
    quarters: frozenset[int]

    @property
    def months_missing(self) -> list[int]:
        return sorted(set(range(1, 13)) - self.months)

    @property
    def quarters_missing(self) -> list[int]:
        return sorted(set(range(1, 5)) - self.quarters)

    @property
    def month_complete(self) -> bool:
        return not self.months_missing

    @property
    def quarter_complete(self) -> bool:
        return not self.quarters_missing


@dataclass
class CoverageReport:
    coverage: list[PeriodCoverage] = field(default_factory=list)

    def for_year(self, year: int) -> PeriodCoverage | None:
        for c in self.coverage:
            if c.year == year:
                return c
        return None

    @property
    def complete(self) -> bool:
        return all(c.month_complete and c.quarter_complete for c in self.coverage)


def _months_for_year(rows: list[Row], year: int) -> set[int]:
    out: set[int] = set()
    for r in rows:
        if _ing.year_of_date(r, "") != year:
            continue
        m = _ing.month_of_date(r, "")
        if m is not None:
            out.add(m)
    return out


def coverage_for(
    activity_rows: list[Row],
    flare_rows: list[Row],
    vent_rows: list[Row],
    monitoring_rows: list[Row],
    years: list[int],
    *,
    monitoring_year: str = _ing.MONITORING_YEAR,
    monitoring_quarter: str = _ing.MONITORING_QUARTER,
) -> list[PeriodCoverage]:
    """Monthly activity coverage and quarterly monitoring coverage per year.

    A month counts as covered when *any* of activity, flare or vent has a row
    in it: the monthly record is the union of the source streams.
    """
    out: list[PeriodCoverage] = []
    for y in years:
        months = (
            _months_for_year(activity_rows, y)
            | _months_for_year(flare_rows, y)
            | _months_for_year(vent_rows, y)
        )
        quarters = _ing.quarters_for(
            monitoring_rows, monitoring_year, monitoring_quarter, y
        )
        out.append(PeriodCoverage(
            year=y,
            months=frozenset(months),
            quarters=frozenset(quarters),
        ))
    return out
