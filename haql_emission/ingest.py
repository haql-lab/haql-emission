"""Load the four emissions input exports and the facility JSON into Rows.

Rows come from the shared haql-qc loader, so every file keeps the same shape a
production export would: raw strings beside parsed values, a 1-indexed source
line, and an entity identifier (source, flare or vent id). A missing optional
file is NOT an error here — the caller loads an empty table and the emission
rules turn the gap into a finding (EM001 no activity, EM002 no monitoring). A
missing required column or a missing config file is, because nothing can be
computed from it.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from haql_qc.loader import LoadError, Row, is_null, normalise_date, parse_number

# --------------------------------------------------------------------------
# Column contracts (documented in the README input table).
# --------------------------------------------------------------------------

ACTIVITY_REQUIRED = (
    "SOURCE_ID", "MONTH", "ACTIVITY", "ACTIVITY_UNIT",
    "CH4_EMISSION_FACTOR_T", "CO2_EMISSION_FACTOR_T",
)
FLARE_REQUIRED = (
    "FLARE_ID", "MONTH", "VOLUME_FLARED_SCF", "HEATING_VALUE_BTU_SCF",
    "COMBUSTION_EFFICIENCY",
)
VENT_REQUIRED = (
    "VENT_ID", "MONTH", "VOLUME_VENTED_SCF", "CH4_FRACTION", "CO2_FRACTION",
)
MONITORING_REQUIRED = (
    "REPORTING_YEAR", "QUARTER", "METHOD", "REPORTED_MT_CO2E",
)

ACTIVITY_MONTH = "MONTH"
ACTIVITY_VALUE = "ACTIVITY"
ACTIVITY_UNIT = "ACTIVITY_UNIT"
ACTIVITY_CH4_EF = "CH4_EMISSION_FACTOR_T"
ACTIVITY_CO2_EF = "CO2_EMISSION_FACTOR_T"
ACTIVITY_CONTROL = "CONTROL_EFFICIENCY"
ACTIVITY_SOURCE = "SOURCE_ID"
ACTIVITY_CATEGORY = "SOURCE_CATEGORY"

FLARE_MONTH = "MONTH"
FLARE_VOLUME = "VOLUME_FLARED_SCF"
FLARE_HV = "HEATING_VALUE_BTU_SCF"
FLARE_EFFICIENCY = "COMBUSTION_EFFICIENCY"
FLARE_ID = "FLARE_ID"

VENT_MONTH = "MONTH"
VENT_VOLUME = "VOLUME_VENTED_SCF"
VENT_CH4_FRACTION = "CH4_FRACTION"
VENT_CO2_FRACTION = "CO2_FRACTION"
VENT_ID = "VENT_ID"

MONITORING_YEAR = "REPORTING_YEAR"
MONITORING_QUARTER = "QUARTER"
MONITORING_METHOD = "METHOD"
MONITORING_REPORTED = "REPORTED_MT_CO2E"
MONITORING_VERIFIED = "VERIFIED_MT_CO2E"

DEFAULT_FILE_NAMES = {
    "activity": "activity.csv",
    "flare": "flare.csv",
    "vent": "vent.csv",
    "monitoring": "monitoring.csv",
    "config": "config.json",
}


def _require_columns(path: str, columns: list[str], required: tuple[str, ...]) -> None:
    missing = [c for c in required if c not in columns]
    if missing:
        raise LoadError(
            f"{path}: missing required column(s) {missing}; found {columns}"
        )


def load_csv(
    path: str | Path,
    *,
    well_column: Optional[str] = None,
    date_column: Optional[str] = None,
    required: tuple[str, ...] = (),
) -> tuple[list[Row], list[str]]:
    """Read one CSV into Rows, mirroring the haql-qc loader's parsing: raw
    strings kept beside parsed floats, dates normalised when a date column is
    named, numeric cells parsed with the shared parser."""
    path = Path(path)
    if not path.exists():
        raise LoadError(f"input not found: {path}")
    if not path.is_file():
        raise LoadError(f"not a regular file: {path}")

    rows: list[Row] = []
    memo: dict[str, tuple[Optional[float], bool]] = {}
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise LoadError(f"empty file, no header: {path}")
        columns = [c.strip() for c in reader.fieldnames]
        reader.fieldnames = columns
        _require_columns(str(path), columns, required)
        for line, raw in enumerate(reader, start=2):
            cleaned_raw: dict[str, str] = {}
            for k, v in raw.items():
                if k is None:
                    continue
                cleaned_raw[k] = v if isinstance(v, str) else (
                    "" if v is None else str(v)
                )
            well = (
                cleaned_raw.get(well_column, "").strip()
                if well_column else ""
            ) or None
            dval = cleaned_raw.get(date_column, "") if date_column else ""
            d = normalise_date(dval)
            row = Row(line=line, raw=cleaned_raw, well_id=well, date=d)
            for k, v in cleaned_raw.items():
                if k in (well_column or (), date_column or ()):
                    continue
                entry = memo.get(v)
                if entry is None:
                    parsed = parse_number(v)
                    entry = (parsed, is_null(v)) if parsed is None else (parsed, False)
                    memo[v] = entry
                row.values[k] = entry[0]
            rows.append(row)
    return rows, columns


def load_activity(path: str | Path) -> InputTable:
    rows, columns = load_csv(
        path, well_column=ACTIVITY_SOURCE, date_column=ACTIVITY_MONTH,
        required=ACTIVITY_REQUIRED,
    )
    return InputTable(rows=rows, columns=columns)


def load_flare(path: str | Path) -> InputTable:
    rows, columns = load_csv(
        path, well_column=FLARE_ID, date_column=FLARE_MONTH,
        required=FLARE_REQUIRED,
    )
    return InputTable(rows=rows, columns=columns)


def load_vent(path: str | Path) -> InputTable:
    rows, columns = load_csv(
        path, well_column=VENT_ID, date_column=VENT_MONTH,
        required=VENT_REQUIRED,
    )
    return InputTable(rows=rows, columns=columns)


def load_monitoring(path: str | Path) -> InputTable:
    rows, columns = load_csv(path, required=MONITORING_REQUIRED)
    return InputTable(rows=rows, columns=columns)


def load_or_empty(kind: str, path: str | Path) -> InputTable:
    """Load one optional CSV, returning an empty table when the file is absent.

    Only the "file missing" case is swallowed. A file present but malformed
    (missing required columns, unreadable) still raises, because that is a
    different defect from a gap.
    """
    p = Path(path)
    if not p.exists():
        return InputTable(rows=[], columns=list(_REQUIRED_MAP[kind]))
    fn = _LOADERS[kind]
    return fn(p)


def load_config(path: str | Path) -> dict[str, Any]:
    """Load the facility JSON. Must be a JSON object."""
    path = Path(path)
    if not path.exists():
        raise LoadError(f"config not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LoadError(f"config is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise LoadError("config must be a JSON object")
    return raw


# --------------------------------------------------------------------------
# The assembled facility dataset
# --------------------------------------------------------------------------


@dataclass
class InputTable:
    """One input table: parsed Rows plus the header columns it was built from."""

    rows: list[Row]
    columns: list[str]


@dataclass
class EmissionData:
    activity: InputTable
    flare: InputTable
    vent: InputTable
    monitoring: InputTable
    config: dict[str, Any] = field(default_factory=dict)

    def total_rows(self) -> int:
        return (
            len(self.activity.rows) + len(self.flare.rows)
            + len(self.vent.rows) + len(self.monitoring.rows)
        )

    def entity_ids(self) -> set[str]:
        out: set[str] = set()
        for table in (self.activity, self.flare, self.vent):
            for r in table.rows:
                if r.well_id:
                    out.add(r.well_id)
        return out


_REQUIRED_MAP = {
    "activity": ACTIVITY_REQUIRED,
    "flare": FLARE_REQUIRED,
    "vent": VENT_REQUIRED,
    "monitoring": MONITORING_REQUIRED,
}
_LOADERS = {
    "activity": load_activity,
    "flare": load_flare,
    "vent": load_vent,
    "monitoring": load_monitoring,
}


# --------------------------------------------------------------------------
# Row helpers used by the calculators and the rules
# --------------------------------------------------------------------------


def reporting_year(config: dict[str, Any]) -> Optional[int]:
    value = config.get("reporting_year")
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def year_of_date(row: Row, column: str) -> Optional[int]:
    d = row.date
    if not d:
        return None
    try:
        return int(d[:4])
    except ValueError:
        return None


def month_of_date(row: Row, column: str) -> Optional[int]:
    d = row.date
    if not d:
        return None
    try:
        return int(d[5:7])
    except (ValueError, IndexError):
        return None


def int_of(row: Row, column: str) -> Optional[int]:
    v = row.num(column)
    if v is None:
        return None
    return int(v)


def text(row: Row, column: str) -> str:
    return (row.text(column) or "").strip()


def sum_by_year(
    rows: list[Row], date_column: str, value_column: str
) -> dict[int, float]:
    """Sum ``value_column`` by calendar year, skipping rows without a usable
    date or value."""
    out: dict[int, float] = {}
    for r in rows:
        y = year_of_date(r, date_column)
        v = r.num(value_column)
        if y is None or v is None:
            continue
        out[y] = out.get(y, 0.0) + v
    return out


def sum_by_int(
    rows: list[Row], key_column: str, value_column: str
) -> dict[int, float]:
    """Sum ``value_column`` grouped by an integer key column (e.g. a reporting
    year or quarter)."""
    out: dict[int, float] = {}
    for r in rows:
        k = int_of(r, key_column)
        v = r.num(value_column)
        if k is None or v is None:
            continue
        out[k] = out.get(k, 0.0) + v
    return out


def quarters_for(
    rows: list[Row], year_column: str, quarter_column: str, year: int
) -> set[int]:
    """Quarter numbers present for one reporting year."""
    out: set[int] = set()
    for r in rows:
        if int_of(r, year_column) == year:
            q = int_of(r, quarter_column)
            if q is not None:
                out.add(q)
    return out


def months_for(rows: list[Row], year: int) -> set[int]:
    """Month numbers present for one calendar year, from the row date."""
    out: set[int] = set()
    for r in rows:
        if year_of_date(r, "") == year:
            m = month_of_date(r, "")
            if m is not None:
                out.add(m)
    return out
