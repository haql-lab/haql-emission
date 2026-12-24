"""Emissions ruleset.

Two layers run over the same inputs:

1. **Foundation layer** — delegated to :func:`haql_qc.rules.run_all` over the
   activity, flare and vent tables (structural checks, numeric parsing, units).
   A volume that cannot be parsed is not ready to balance, so this always runs
   first.
2. **Emission layer** — the EM checks below. Where a rule reads a computed fact
   (an annual balance, the allowance position) it reads only the computed fact,
   so the finding and the number that produced it cannot drift apart. Where a
   rule names a row it is a *trace* (e.g. the offending flare row), not a fresh
   parse.

A rule NEVER edits data; it reports. IDs are permanent: adding a rule never
renumbers an existing one, because packs referencing them are already in other
people's hands.

Severity follows the consequence: a rule that can invalidate the report or
create a penalty exposure is HIGH or CRITICAL; a gap that only weakens the
record is MEDIUM; a paperwork smell is LOW/INFO.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

from haql_qc.rules import run_all as qc_run_all
from haql_qc.schema import Issue, Severity

from . import ingest as _ing
from .allowances import AllowanceSchedule
from .combustion import CombustionReport
from .coverage import CoverageReport, coverage_for
from .domain import factors as _f
from .emissions import (
    UNACCOUNTED_TOLERANCE_FRACTION,
    YearEmissions,
    annual_emissions,
)

_EM_AVAILABILITY = ("EM001", "EM002")
_EM_BALANCE = ("EM010", "EM011")
_EM_COMBUSTION = ("EM100", "EM101", "EM102", "EM110", "EM111", "EM112")
_EM_COVERAGE = ("EM200", "EM201")
_EM_COMPLIANCE = ("EM220", "EM230", "EM240")
_EM_ALLOWANCES = ("EM300", "EM301", "EM302")
EM_SECTIONS = {
    "availability": _EM_AVAILABILITY,
    "balance": _EM_BALANCE,
    "combustion": _EM_COMBUSTION,
    "coverage": _EM_COVERAGE,
    "compliance": _EM_COMPLIANCE,
    "allowances": _EM_ALLOWANCES,
}


@dataclass
class EmissionContext:
    """Everything the EM layer reads, all computed before any rule runs."""

    data: _ing.EmissionData
    emissions: dict[int, YearEmissions]
    combustion: CombustionReport
    coverage: CoverageReport
    allowances: AllowanceSchedule
    gwp: dict[str, float]
    gwp_set_name: str | None
    gwp_resolved: bool


EM_RULES: dict[str, Callable[[EmissionContext], Iterable[Issue]]] = {}
EM_RULE_META: dict[str, dict[str, str]] = {}


def em_rule(
    rule_id: str,
    *,
    description: str,
    default_severity: Severity,
) -> Callable[
    [Callable[[EmissionContext], Iterable[Issue]]],
    Callable[[EmissionContext], Iterable[Issue]],
]:
    def wrap(
        fn: Callable[[EmissionContext], Iterable[Issue]]
    ) -> Callable[[EmissionContext], Iterable[Issue]]:
        EM_RULES[rule_id] = fn
        EM_RULE_META[rule_id] = {
            "description": description,
            "default_severity": default_severity.value,
        }
        return fn
    return wrap


def _issue(
    rule_id: str,
    severity: Severity,
    message: str,
    *,
    source_row: int = 0,
    entity_id: str | None = None,
    date: str | None = None,
    column: str | None = None,
    observed: Any = None,
    expected: str | None = None,
    suggestion: str | None = None,
    context: dict[str, Any] | None = None,
) -> Issue:
    return Issue(
        rule_id=rule_id,
        well_id=entity_id,
        date=date,
        severity=severity,
        message=message,
        source_row=source_row,
        column=column,
        observed=observed,
        expected=expected,
        suggestion=suggestion,
        original_value=observed if observed is not None else "",
        context=context or {},
    )


def _unaccounted_finding(e: YearEmissions) -> Issue:
    tol = e.tolerance_mt_co2e
    return _issue(
        "EM010_UNACCOUNTED_EMISSIONS", Severity.HIGH,
        f"unaccounted GHG of {e.unaccounted_mt_co2e:,.1f} t CO2e exceeds the "
        f"{UNACCOUNTED_TOLERANCE_FRACTION:.0%} tolerance ({tol:,.1f} t) of the "
        f"reported total",
        date=str(e.year),
        observed=f"{e.unaccounted_mt_co2e:,.1f} t CO2e",
        expected="|reported − computed| ≤ 5% of the reported total",
        suggestion="reconcile the activity, flare and vent rows against the "
                   "reported inventory for the year",
        context={
            "year": e.year,
            "computed_mt_co2e": e.computed_mt_co2e,
            "reported_mt_co2e": e.reported_mt_co2e,
            "unaccounted_mt_co2e": e.unaccounted_mt_co2e,
            "tolerance_mt_co2e": tol,
            "ch4_mt": e.ch4_mt,
            "co2_mt": e.co2_mt,
        },
    )


# ---------------------------------------------------------------- availability

@em_rule("EM001_NO_ACTIVITY",
         description="No activity rows at all",
         default_severity=Severity.CRITICAL)
def em001_no_activity(ctx: EmissionContext) -> Iterable[Issue]:
    if not ctx.data.activity.rows:
        yield _issue("EM001_NO_ACTIVITY", Severity.CRITICAL,
                     "no activity rows; the emission balance cannot open",
                     expected="at least one row in activity.csv",
                     context={"required_column": _ing.ACTIVITY_VALUE})


@em_rule("EM002_NO_MONITORING",
         description="No monitoring rows at all",
         default_severity=Severity.HIGH)
def em002_no_monitoring(ctx: EmissionContext) -> Iterable[Issue]:
    if not ctx.data.monitoring.rows:
        yield _issue("EM002_NO_MONITORING", Severity.HIGH,
                     "no monitoring rows; the reported inventory cannot be "
                     "reconciled",
                     expected="monitoring.csv rows with REPORTING_YEAR, "
                              "QUARTER, REPORTED_MT_CO2E")


# -------------------------------------------------------------------- balance

@em_rule("EM010_UNACCOUNTED_EMISSIONS",
         description="Reported inventory differs from computed emissions "
                     "beyond the 5% tolerance",
         default_severity=Severity.HIGH)
def em010_unaccounted(ctx: EmissionContext) -> Iterable[Issue]:
    for e in ctx.emissions.values():
        if abs(e.unaccounted_mt_co2e) > e.tolerance_mt_co2e:
            yield _unaccounted_finding(e)


@em_rule("EM011_NEGATIVE_EMISSIONS",
         description="A computed species total is negative",
         default_severity=Severity.HIGH)
def em011_negative(ctx: EmissionContext) -> Iterable[Issue]:
    for e in ctx.emissions.values():
        for label, qty in (("CH4", e.ch4_mt), ("CO2", e.co2_mt)):
            if qty < 0:
                yield _issue("EM011_NEGATIVE_EMISSIONS", Severity.HIGH,
                             f"computed {label} is negative ({qty:,.3f} t)",
                             date=str(e.year),
                             observed=f"{qty:,.3f} t",
                             expected="non-negative species totals",
                             context={"year": e.year, label: qty})


# ----------------------------------------------------------------- combustion

@em_rule("EM100_FLARE_NO_HEATING_VALUE",
         description="Flare row without a heating value",
         default_severity=Severity.MEDIUM)
def em100_flare_no_hv(ctx: EmissionContext) -> Iterable[Issue]:
    if _ing.FLARE_HV not in ctx.data.flare.columns:
        return
    for r in ctx.data.flare.rows:
        if r.num(_ing.FLARE_HV) is None:
            yield _issue("EM100_FLARE_NO_HEATING_VALUE", Severity.MEDIUM,
                         "flare row carries no heating value; flared CO2 "
                         "cannot be computed",
                         source_row=r.line, entity_id=r.well_id, date=r.date,
                         column=_ing.FLARE_HV,
                         expected="a numeric HEATING_VALUE_BTU_SCF")


@em_rule("EM101_COMBUSTION_EFFICIENCY_RANGE",
         description="Flare combustion efficiency outside the credible band",
         default_severity=Severity.HIGH)
def em101_efficiency_range(ctx: EmissionContext) -> Iterable[Issue]:
    for r in ctx.data.flare.rows:
        eff = r.num(_ing.FLARE_EFFICIENCY)
        if eff is None:
            continue
        if _f.COMBUSTION_EFFICIENCY_MIN <= eff <= _f.COMBUSTION_EFFICIENCY_MAX:
            continue
        yield _issue("EM101_COMBUSTION_EFFICIENCY_RANGE", Severity.HIGH,
                     f"combustion efficiency {eff:.2f} is outside the credible "
                     f"band [{_f.COMBUSTION_EFFICIENCY_MIN:.2f}, "
                     f"{_f.COMBUSTION_EFFICIENCY_MAX:.2f}]",
                     source_row=r.line, entity_id=r.well_id, date=r.date,
                     column=_ing.FLARE_EFFICIENCY,
                     observed=eff,
                     expected="a combustion efficiency between 0.60 and 1.00",
                     suggestion="re-check the flare efficiency measurement or "
                                "record the default 0.98",
                     context={"min": _f.COMBUSTION_EFFICIENCY_MIN,
                              "max": _f.COMBUSTION_EFFICIENCY_MAX})


@em_rule("EM102_FLARE_VOLUME_ZERO",
         description="Flare row with zero volume but a recorded flare",
         default_severity=Severity.LOW)
def em102_flare_volume_zero(ctx: EmissionContext) -> Iterable[Issue]:
    for r in ctx.data.flare.rows:
        v = r.num(_ing.FLARE_VOLUME)
        if v is not None and v == 0:
            yield _issue("EM102_FLARE_VOLUME_ZERO", Severity.LOW,
                         "flare row records zero volume",
                         source_row=r.line, entity_id=r.well_id, date=r.date,
                         column=_ing.FLARE_VOLUME,
                         observed=0,
                         expected="either a positive flared volume or no row")


@em_rule("EM110_VENT_COMPOSITION_SUM",
         description="Vent stream composition sums above 1.0",
         default_severity=Severity.MEDIUM)
def em110_vent_composition_sum(ctx: EmissionContext) -> Iterable[Issue]:
    for r in ctx.data.vent.rows:
        ch4 = r.num(_ing.VENT_CH4_FRACTION)
        co2 = r.num(_ing.VENT_CO2_FRACTION)
        if ch4 is None or co2 is None:
            continue
        total = ch4 + co2
        if total > 1.0 + 1e-9:
            yield _issue("EM110_VENT_COMPOSITION_SUM", Severity.MEDIUM,
                         f"vent composition sums to {total:.3f} "
                         "(CH4 + CO2 > 1.0)",
                         source_row=r.line, entity_id=r.well_id, date=r.date,
                         column=_ing.VENT_CH4_FRACTION,
                         observed=round(total, 4),
                         expected="CH4_FRACTION + CO2_FRACTION ≤ 1.0",
                         suggestion="re-check the gas composition analysis",
                         context={"ch4_fraction": ch4, "co2_fraction": co2})


@em_rule("EM111_VENT_NO_COMPOSITION",
         description="Vent row with neither a CH4 nor a CO2 fraction",
         default_severity=Severity.LOW)
def em111_vent_no_composition(ctx: EmissionContext) -> Iterable[Issue]:
    for r in ctx.data.vent.rows:
        if r.num(_ing.VENT_CH4_FRACTION) is None and \
                r.num(_ing.VENT_CO2_FRACTION) is None:
            yield _issue("EM111_VENT_NO_COMPOSITION", Severity.LOW,
                         "vent row carries no gas composition",
                         source_row=r.line, entity_id=r.well_id, date=r.date,
                         expected="CH4_FRACTION and/or CO2_FRACTION")


@em_rule("EM112_CONTROL_EFFICIENCY_RANGE",
         description="Activity control efficiency outside [0, 1]",
         default_severity=Severity.MEDIUM)
def em112_control_range(ctx: EmissionContext) -> Iterable[Issue]:
    if _ing.ACTIVITY_CONTROL not in ctx.data.activity.columns:
        return
    for r in ctx.data.activity.rows:
        ctrl = r.num(_ing.ACTIVITY_CONTROL)
        if ctrl is None:
            continue
        if 0.0 <= ctrl <= 1.0:
            continue
        yield _issue("EM112_CONTROL_EFFICIENCY_RANGE", Severity.MEDIUM,
                     f"control efficiency {ctrl:.2f} is outside [0.00, 1.00]",
                     source_row=r.line, entity_id=r.well_id, date=r.date,
                     column=_ing.ACTIVITY_CONTROL,
                     observed=ctrl,
                     expected="a control efficiency between 0 and 1",
                     context={"column": _ing.ACTIVITY_CONTROL})


# ------------------------------------------------------------------- coverage

@em_rule("EM200_MONTH_COVERAGE",
         description="A reporting year is missing activity months",
         default_severity=Severity.MEDIUM)
def em200_month_coverage(ctx: EmissionContext) -> Iterable[Issue]:
    yr = _ing.reporting_year(ctx.data.config)
    if yr is None:
        return
    cov = ctx.coverage.for_year(yr)
    if cov is None:
        return
    for m in cov.months_missing:
        yield _issue("EM200_MONTH_COVERAGE", Severity.MEDIUM,
                     f"no activity record for {yr}-{m:02d}; the monthly "
                     "activity stream has a gap",
                     date=str(yr),
                     expected="activity evidence for each month 1-12",
                     suggestion="complete the activity.csv / flare.csv / "
                                "vent.csv rows for the missing month",
                     context={"year": yr, "month": m})


@em_rule("EM201_QUARTER_COVERAGE",
         description="A reporting year is missing monitoring quarters",
         default_severity=Severity.HIGH)
def em201_quarter_coverage(ctx: EmissionContext) -> Iterable[Issue]:
    yr = _ing.reporting_year(ctx.data.config)
    if yr is None:
        return
    cov = ctx.coverage.for_year(yr)
    if cov is None:
        return
    for q in cov.quarters_missing:
        yield _issue("EM201_QUARTER_COVERAGE", Severity.HIGH,
                     f"no monitoring record for {yr} Q{q}",
                     date=str(yr),
                     expected="monitoring evidence for each quarter 1-4",
                     suggestion="complete the monitoring.csv rows for the "
                                "missing quarter",
                     context={"year": yr, "quarter": q})


# ----------------------------------------------------------------- compliance

def _reporting_year(ctx: EmissionContext) -> int | None:
    return _ing.reporting_year(ctx.data.config)


@em_rule("EM220_REPORTING_DEADLINE",
         description="Annual report due and not filed",
         default_severity=Severity.MEDIUM)
def em220_reporting_deadline(ctx: EmissionContext) -> Iterable[Issue]:
    yr = _reporting_year(ctx)
    if yr is None:
        return
    from .domain.calendar import ghgrp_due
    d = ghgrp_due(yr)
    if d.days_remaining() >= 0:
        return

    # Public annual reports are filing evidence.  A historical reporting year
    # must not be labelled "not filed" merely because today's date is past the
    # deadline.  Without explicit evidence, report the missing filing proof
    # instead of asserting non-filing.
    filed = ctx.data.config.get("report_filed") is True
    filed_date = ctx.data.config.get("report_filed_date")
    if not filed and filed_date:
        try:
            from datetime import date as _date
            _date.fromisoformat(str(filed_date).strip())
            filed = True
        except (TypeError, ValueError):
            filed = False
    if filed:
        return

    scheme = str(ctx.data.config.get("scheme") or "").strip().lower()
    if "ghgrp" in scheme:
        label = "GHGRP annual report"
    elif "ets" in scheme:
        label = "EU ETS annual emissions report"
    else:
        label = "annual GHG report"
    yield _issue("EM220_REPORTING_DEADLINE", Severity.MEDIUM,
                 f"{label} for {yr} was due {d.due.isoformat()} and no "
                 "filing evidence is recorded in config",
                 date=str(yr),
                 expected="report_filed: true, or a valid report_filed_date "
                          "(ISO date), once the annual report has been filed",
                 suggestion="record the filing evidence in config.json or "
                            "remove the stale reporting year",
                 context={"deadline": d.due.isoformat(), "note": d.note})


@em_rule("EM230_GWP_SET_UNKNOWN",
         description="Configured GWP set is not recognised",
         default_severity=Severity.MEDIUM)
def em230_gwp_unknown(ctx: EmissionContext) -> Iterable[Issue]:
    if ctx.gwp_resolved:
        return
    yield _issue("EM230_GWP_SET_UNKNOWN", Severity.MEDIUM,
                 f"GWP set {ctx.gwp_set_name!r} is not recognised; computed "
                 f"CO2e used {_f.DEFAULT_GWP_SET} instead",
                 observed=ctx.gwp_set_name,
                 expected=f"one of {sorted(_f.GWP_SETS)}",
                 suggestion="record a known gwp_set in config.json",
                 context={"known_sets": sorted(_f.GWP_SETS),
                          "fallback": _f.DEFAULT_GWP_SET})


@em_rule("EM240_INVENTORY_MISMATCH",
         description="Reported and verified inventories disagree beyond 2%",
         default_severity=Severity.HIGH)
def em240_inventory_mismatch(ctx: EmissionContext) -> Iterable[Issue]:
    tol = _f.INVENTORY_MISMATCH_TOLERANCE_FRACTION
    for e in ctx.emissions.values():
        if e.reported_mt_co2e <= 0 and e.verified_mt_co2e <= 0:
            continue
        gap = abs(e.reported_mt_co2e - e.verified_mt_co2e)
        base = max(abs(e.reported_mt_co2e), abs(e.verified_mt_co2e))
        if base > 0 and gap > tol * base:
            yield _issue("EM240_INVENTORY_MISMATCH", Severity.HIGH,
                         f"reported {e.reported_mt_co2e:,.1f} and verified "
                         f"{e.verified_mt_co2e:,.1f} t CO2e differ by "
                         f"{gap:,.1f} t (>{tol:.0%})",
                         date=str(e.year),
                         observed=f"gap {gap:,.1f} t CO2e",
                         expected="reported and verified within 2%",
                         context={"year": e.year,
                                  "reported_mt_co2e": e.reported_mt_co2e,
                                  "verified_mt_co2e": e.verified_mt_co2e,
                                  "tolerance_fraction": tol})


# ----------------------------------------------------------------- allowances

@em_rule("EM300_ALLOWANCE_DEFICIT",
         description="Verified emissions exceed surrendered allowances",
         default_severity=Severity.CRITICAL)
def em300_allowance_deficit(ctx: EmissionContext) -> Iterable[Issue]:
    from .allowances import scheme_is_ets
    if not scheme_is_ets(ctx.data.config):
        return
    for e in ctx.allowances.entries:
        if e.position_mt < 0:
            yield _issue("EM300_ALLOWANCE_DEFICIT", Severity.CRITICAL,
                         f"allowance deficit of {abs(e.position_mt):,.1f} t "
                         f"CO2e for {e.year}: verified {e.verified_mt:,.1f} t "
                         f"exceeds surrendered {e.surrendered_mt:,.1f} t",
                         date=str(e.year),
                         observed=f"{e.position_mt:,.1f} t CO2e",
                         expected="surrendered ≥ verified",
                         suggestion="surrender the missing allowances, or "
                                    "correct the verified-emissions figure",
                         context={"year": e.year,
                                  "verified_mt": e.verified_mt,
                                  "surrendered_mt": e.surrendered_mt})


@em_rule("EM301_NO_ALLOWANCES_RECORDED",
         description="ETS scheme with verified emissions but no recorded "
                     "surrender",
         default_severity=Severity.MEDIUM)
def em301_no_allowances(ctx: EmissionContext) -> Iterable[Issue]:
    scheme = str(ctx.data.config.get("scheme") or "").lower()
    if "ets" not in scheme:
        return
    if ctx.data.config.get("allowances_surrendered") is not None:
        return
    if not ctx.allowances.entries:
        return
    yield _issue("EM301_NO_ALLOWANCES_RECORDED", Severity.MEDIUM,
                 "ETS scheme with verified emissions but no "
                 "allowances_surrendered recorded",
                 expected="config.allowances_surrendered for the reporting year",
                 suggestion="record the allowances surrendered in config.json")


@em_rule("EM302_PENALTY_EXPOSURE",
         description="Excess-emissions penalty exposure above zero",
         default_severity=Severity.HIGH)
def em302_penalty_exposure(ctx: EmissionContext) -> Iterable[Issue]:
    from .allowances import scheme_is_ets
    if not scheme_is_ets(ctx.data.config):
        return
    for e in ctx.allowances.entries:
        if e.penalty_eur > 0:
            yield _issue("EM302_PENALTY_EXPOSURE", Severity.HIGH,
                         f"excess-emissions penalty exposure of "
                         f"€{e.penalty_eur:,.0f} for {e.year}",
                         date=str(e.year),
                         observed=f"€{e.penalty_eur:,.2f}",
                         expected="no excess-emissions penalty",
                         context={"year": e.year,
                                  "penalty_eur": e.penalty_eur,
                                  "penalty_rate": ctx.allowances.penalty_rate})


# -------------------------------------------------------------------- drivers


def _build_context(data: _ing.EmissionData) -> EmissionContext:
    from .allowances import compute_allowances
    from .combustion import combustion_report

    name = data.config.get("gwp_set")
    resolved_gwp = _f.gwp(name)
    resolved = resolved_gwp is not None
    if not resolved:
        resolved_gwp = dict(_f.GWP_SETS[_f.DEFAULT_GWP_SET])

    emissions = annual_emissions(
        data.activity.rows, data.flare.rows, data.vent.rows,
        data.monitoring.rows, resolved_gwp,
    )
    years = sorted(emissions)
    if not years:
        yr = data.config.get("reporting_year")
        if yr is not None:
            try:
                years.append(int(yr))
            except (TypeError, ValueError):
                pass
    coverage = CoverageReport(coverage_for(
        data.activity.rows, data.flare.rows, data.vent.rows,
        data.monitoring.rows, years,
    ))
    combustion = combustion_report(data.flare.rows, data.vent.rows)
    from .allowances import AllowanceSchedule, scheme_is_ets
    allowances = (compute_allowances(emissions, data.config)
                  if scheme_is_ets(data.config) else AllowanceSchedule())

    return EmissionContext(
        data=data,
        emissions=emissions,
        combustion=combustion,
        coverage=coverage,
        allowances=allowances,
        gwp=resolved_gwp,
        gwp_set_name=name,
        gwp_resolved=resolved,
    )


def run_all(
    data: _ing.EmissionData,
    *,
    rule_ids: list[str] | None = None,
) -> list[Issue]:
    """Foundation QC over activity+flare+vent, then the emission layer."""
    issues: list[Issue] = []
    issues.extend(qc_run_all(data.activity.rows, data.activity.columns))
    issues.extend(qc_run_all(data.flare.rows, data.flare.columns))
    issues.extend(qc_run_all(data.vent.rows, data.vent.columns))

    ctx = _build_context(data)
    selected = rule_ids or list(EM_RULES)
    for rid in selected:
        fn = EM_RULES.get(rid)
        if fn is None:
            raise KeyError(f"unknown emission rule: {rid}")
        issues.extend(fn(ctx))
    return issues


__all__ = [
    "EmissionContext", "EM_RULES", "EM_RULE_META", "EM_SECTIONS", "em_rule",
    "run_all",
]
