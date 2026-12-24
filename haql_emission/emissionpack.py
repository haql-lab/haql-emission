"""The emissions pack payload: the facility, its numbers, and the same findings
that fed the audit — in one place.

Everything in the pack is derived from the inputs and the audit issues, so a
pack can only age, never desync: regenerate from the same directory and the
pack re-derives. The CLI writes the three outputs; this module only decides
*what an emissions pack is* and serialises it.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from haql_qc.schema import AuditReport

from . import __version__
from ._version import RULESET_VERSION
from .allowances import AllowanceSchedule, allowances_csv
from .combustion import CombustionReport
from .coverage import CoverageReport
from .domain.calendar import ets_surrender_due, ets_verify_due, ghgrp_due
from .emissions import YearEmissions
from .ingest import EmissionData, reporting_year

JSON_FILENAME = "emissions-pack.json"
HTML_FILENAME = "emissions-pack.html"
ALLOWANCES_FILENAME = "allowance-position.csv"


def _emission_row(e: YearEmissions) -> dict[str, Any]:
    return {
        "year": e.year,
        "ch4_mt": round(e.ch4_mt, 4),
        "co2_mt": round(e.co2_mt, 4),
        "n2o_mt": round(e.n2o_mt, 4),
        "computed_mt_co2e": round(e.computed_mt_co2e, 3),
        "reported_mt_co2e": round(e.reported_mt_co2e, 3),
        "verified_mt_co2e": round(e.verified_mt_co2e, 3),
        "unaccounted_mt_co2e": round(e.unaccounted_mt_co2e, 3),
        "tolerance_mt_co2e": round(e.tolerance_mt_co2e, 3),
        "gwp_ch4": e.gwp_ch4,
        "gwp_n2o": e.gwp_n2o,
    }


def build_emission_pack(
    data: EmissionData,
    audit: AuditReport,
    emissions: dict[int, YearEmissions],
    combustion: CombustionReport,
    coverage: CoverageReport,
    allowances: AllowanceSchedule,
) -> dict[str, Any]:
    """Assemble the pack as a plain dict, ready for JSON and for the HTML."""
    cfg = data.config
    yr = reporting_year(cfg)
    ghgrp = ghgrp_due(yr) if yr is not None else None
    verify = ets_verify_due(yr) if yr is not None else None
    surrender = ets_surrender_due(yr) if yr is not None else None

    def _deadline(d):
        return {
            "label": d.label,
            "due": d.due.isoformat(),
            "days_remaining": d.days_remaining(),
        } if d else None

    return {
        "tool": "haql-emission",
        "tool_version": __version__,
        "ruleset_version": RULESET_VERSION,
        "facility": {
            "name": cfg.get("facility_name"),
            "operator": cfg.get("operator"),
            "jurisdiction": cfg.get("jurisdiction"),
            "scheme": cfg.get("scheme"),
            "sector": cfg.get("sector"),
            "subpart": cfg.get("subpart"),
            "gwp_set": cfg.get("gwp_set"),
        },
        "reporting_year": yr,
        "reporting": {
            "ghgrp": _deadline(ghgrp),
            "ets_verify": _deadline(verify),
            "ets_surrender": _deadline(surrender),
        },
        "emissions": [
            _emission_row(e) for e in sorted(emissions.values(), key=lambda e: e.year)
        ],
        "combustion": {
            "flares": combustion.flares,
            "vents": combustion.vents,
            "flared_energy_mmbtu": round(combustion.flared_energy_mmbtu, 3),
            "flared_co2_mt": round(combustion.flared_co2_mt, 4),
            "flared_slip_ch4_mt": round(combustion.flared_slip_ch4_mt, 4),
            "vented_ch4_mt": round(combustion.vented_ch4_mt, 4),
            "vented_co2_mt": round(combustion.vented_co2_mt, 4),
        },
        "coverage": {
            "months": {
                str(c.year): sorted(c.months) for c in coverage.coverage
            },
            "quarters": {
                str(c.year): sorted(c.quarters) for c in coverage.coverage
            },
            "complete": coverage.complete,
        },
        "allowances": {
            "applicable": bool(allowances.entries),
            "penalty_rate_eur_per_t": allowances.penalty_rate,
            "entries": [
                {
                    "year": e.year,
                    "verified_mt": round(e.verified_mt, 3),
                    "surrendered_mt": round(e.surrendered_mt, 3),
                    "position_mt": round(e.position_mt, 3),
                    "penalty_eur": round(e.penalty_eur, 2),
                }
                for e in allowances.entries
            ],
            "total_verified_mt": round(allowances.total_verified_mt, 3),
            "total_surrendered_mt": round(allowances.total_surrendered_mt, 3),
            "total_position_mt": round(allowances.total_position_mt, 3),
            "total_penalty_eur": round(allowances.total_penalty_eur, 2),
        },
        "gwp": {
            "set": cfg.get("gwp_set"),
            "ch4": _gwp_value(emissions, "gwp_ch4"),
            "n2o": _gwp_value(emissions, "gwp_n2o"),
        },
        "summary": audit.summary(),
        "issues": [i.to_dict() for i in audit.issues],
        "generated": date.today().isoformat(),
    }


def _gwp_value(emissions: dict[int, YearEmissions], attr: str) -> float | None:
    for e in emissions.values():
        return getattr(e, attr)
    return None


def allowances_csv_for(schedule: AllowanceSchedule) -> str:
    return allowances_csv(schedule)


def to_json(pack: dict[str, Any]) -> str:
    return json.dumps(pack, indent=2, sort_keys=False, default=str)
