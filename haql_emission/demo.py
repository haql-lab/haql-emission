"""``haql-emission demo``: a synthetic facility to see the tool end to end.

The specimen is deliberately *imperfect*: it plants the gaps a first GHG
reporting season typically has (a missing activity month, a missing monitoring
quarter, a flare efficiency out of band, a vent composition that sums above
1.0, an allowance deficit) so the rules have something to say. The reported
inventory is generated from the activity rows themselves, so the mass balance
stays quiet — the faults are the loud part, not a phantom balance gap. Nothing
asserts a real operator or a real site: identifiers are synthetic and every
file is generated, so a demo cannot collide with a real reporting system.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from . import ingest as _ing
from .domain import factors as _f

YEAR = 2026
FACILITY_ID = "EM-DEMO-01"

ACTIVITY_VALUE = 1000.0
ACTIVITY_CH4_EF = 0.0005
ACTIVITY_CO2_EF = 0.0

FLARE_VOLUME = 1_000_000.0
FLARE_HV = 1000.0
FLARE_EFFICIENCY = 0.98
FLARE_BAD_EFFICIENCY = 0.50

VENT_VOLUME = 100_000.0
VENT_CH4_FRACTION = 0.9
VENT_CO2_FRACTION = 0.05
VENT_BAD_CH4_FRACTION = 0.7
VENT_BAD_CO2_FRACTION = 0.5

MISSING_ACTIVITY_MONTH = 7
BAD_FLARE_MONTH = 6
ZERO_FLARE_MONTH = 12
BAD_VENT_MONTH = 9

CONFIG = {
    "facility_name": "Demo Gas Gathering and Boosting Site",
    "operator": "Haql Demonstration Co (synthetic)",
    "jurisdiction": "EU-ETS",
    "scheme": "ets",
    "sector": "oil-gas",
    "subpart": "W",
    "reporting_year": YEAR,
    "gwp_set": "AR6",
}


def _months() -> list[int]:
    return [m for m in range(1, 13) if m != MISSING_ACTIVITY_MONTH]


def _write_sources(out: Path) -> None:
    with (out / "activity.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["SOURCE_ID", "MONTH", "ACTIVITY", "ACTIVITY_UNIT",
                    "CH4_EMISSION_FACTOR_T", "CO2_EMISSION_FACTOR_T",
                    "CONTROL_EFFICIENCY", "SOURCE_CATEGORY"])
        for m in _months():
            w.writerow([FACILITY_ID, f"{YEAR:04d}-{m:02d}-01",
                        f"{ACTIVITY_VALUE:.2f}", "component",
                        f"{ACTIVITY_CH4_EF:.6f}", f"{ACTIVITY_CO2_EF:.6f}",
                        "0.00", "equipment-leaks"])

    with (out / "flare.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["FLARE_ID", "MONTH", "VOLUME_FLARED_SCF",
                    "HEATING_VALUE_BTU_SCF", "COMBUSTION_EFFICIENCY"])
        for m in range(1, 13):
            eff = FLARE_BAD_EFFICIENCY if m == BAD_FLARE_MONTH else FLARE_EFFICIENCY
            volume = 0.0 if m == ZERO_FLARE_MONTH else FLARE_VOLUME
            w.writerow([f"{FACILITY_ID}-FLR", f"{YEAR:04d}-{m:02d}-01",
                        f"{volume:.2f}", f"{FLARE_HV:.2f}", f"{eff:.2f}"])

    with (out / "vent.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["VENT_ID", "MONTH", "VOLUME_VENTED_SCF",
                    "CH4_FRACTION", "CO2_FRACTION"])
        for m in range(1, 13):
            ch4 = VENT_BAD_CH4_FRACTION if m == BAD_VENT_MONTH else VENT_CH4_FRACTION
            co2 = VENT_BAD_CO2_FRACTION if m == BAD_VENT_MONTH else VENT_CO2_FRACTION
            w.writerow([f"{FACILITY_ID}-VNT", f"{YEAR:04d}-{m:02d}-01",
                        f"{VENT_VOLUME:.2f}", f"{ch4:.2f}", f"{co2:.2f}"])


def write_demo(target: str | Path | None = None) -> Path:
    """Write the four CSVs and config.json into ``target`` (default
    ``demo_emission/``), returning the directory."""
    out = Path(target or "demo_emission")
    out.mkdir(parents=True, exist_ok=True)

    _write_sources(out)

    activity = _ing.load_activity(out / "activity.csv")
    flare = _ing.load_flare(out / "flare.csv")
    vent = _ing.load_vent(out / "vent.csv")
    gwp = dict(_f.GWP_SETS[_f.DEFAULT_GWP_SET])
    from .emissions import annual_emissions

    emissions = annual_emissions(
        activity.rows, flare.rows, vent.rows, [], gwp,
    )
    computed = 0.0
    for e in emissions.values():
        computed += e.computed_mt_co2e
    per_quarter = computed / 3.0
    verified = computed

    with (out / "monitoring.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["REPORTING_YEAR", "QUARTER", "METHOD",
                    "REPORTED_MT_CO2E", "VERIFIED_MT_CO2E"])
        for q in (1, 2, 3):
            w.writerow([str(YEAR), str(q), "direct-measurement",
                        f"{per_quarter:.3f}", f"{per_quarter:.3f}"])

    config = dict(CONFIG)
    config["allowances_surrendered"] = round(verified * 0.9, 3)
    (out / "config.json").write_text(
        json.dumps(config, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return out
