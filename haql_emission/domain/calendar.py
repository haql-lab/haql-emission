"""Emissions reporting deadlines.

Two regimes, two calendars:

* US GHG Reporting Program (40 CFR part 98 §98.36) — an annual report for the
  reporting year is due by March 31 of the following year.
* EU ETS (Directive 2003/87/EC Art. 12 and 15) — verified annual emissions are
  declared by March 31 and allowances for the previous year are surrendered by
  September 30.
* EU MRV for imported energy (Regulation (EU) 2023/956 CBAM and the EUMR
  reporting duty) — the annual embedded-emissions declaration follows the
  same March 31 cadence.

The calendar only answers "when is a thing due"; whether a filing is late is a
rule's decision on top of these dates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

SOURCE = "40 CFR §98.36 · EU ETS Directive 2003/87/EC · EU MRV/CBAM declaration"

# (month, day) of each annual deadline.
GHGRP_DUE_MONTH_DAY = (3, 31)
ETS_VERIFY_DUE_MONTH_DAY = (3, 31)
ETS_SURRENDER_DUE_MONTH_DAY = (9, 30)
EUMR_DUE_MONTH_DAY = (3, 31)


@dataclass(frozen=True)
class Deadline:
    """A single computed deadline anchoring a reporting year."""

    label: str
    reporting_year: int
    due: date
    note: str

    def days_remaining(self, today: Optional[date] = None) -> int:
        return (self.due - (today or date.today())).days


def _annual(label: str, reporting_year: int, month_day: tuple[int, int],
            note: str) -> Deadline:
    month, day = month_day
    return Deadline(
        label=label,
        reporting_year=reporting_year,
        due=date(reporting_year + 1, month, day),
        note=note,
    )


def ghgrp_due(reporting_year: int) -> Deadline:
    """The GHGRP annual report deadline for a reporting year."""
    return _annual(
        "GHGRP", reporting_year, GHGRP_DUE_MONTH_DAY,
        "40 CFR §98.36: annual GHG report due March 31 following the "
        "reporting year",
    )


def ets_verify_due(reporting_year: int) -> Deadline:
    """The EU ETS verified-emissions declaration deadline."""
    return _annual(
        "EU-ETS-VERIFY", reporting_year, ETS_VERIFY_DUE_MONTH_DAY,
        "EU ETS Directive 2003/87/EC Art. 15: verified annual emissions "
        "declared by March 31",
    )


def ets_surrender_due(reporting_year: int) -> Deadline:
    """The EU ETS allowance-surrender deadline."""
    return _annual(
        "EU-ETS-SURRENDER", reporting_year, ETS_SURRENDER_DUE_MONTH_DAY,
        "EU ETS Directive 2003/87/EC Art. 12(3): allowances for the previous "
        "year surrendered by September 30",
    )


def eumr_declaration_due(reporting_year: int) -> Deadline:
    """The EU MRV / CBAM embedded-emissions declaration deadline."""
    return _annual(
        "EUMR", reporting_year, EUMR_DUE_MONTH_DAY,
        "EU MRV / CBAM: annual embedded-emissions declaration due March 31",
    )
