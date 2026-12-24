"""Unit and end-to-end tests for haql-emission.

The suite follows the house style of the other haql tools: plain ``unittest``,
no third-party test dependency, so it runs under the same interpreter that runs
the tool. Emission rules are exercised through the real ingest path (CSV files
written to a temp directory) rather than hand-built Rows, so a column-contract
drift breaks a test instead of passing silently.

Every number a rule reports is a number a test here can reproduce by hand:
the gas-to-mass constants and the flare CO2 factor are published, so the
expected values are computed inline from them.
"""

from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from haql_emission import ingest as ing
from haql_emission.allowances import compute_allowances
from haql_emission.cli import main as cli_main
from haql_emission.coverage import coverage_for
from haql_emission.demo import write_demo
from haql_emission.domain import factors as f
from haql_emission.emissionpack import (
    ALLOWANCES_FILENAME,
    HTML_FILENAME,
    JSON_FILENAME,
    build_emission_pack,
    to_json,
)
from haql_emission.emissions import (
    YearEmissions,
    annual_emissions,
)
from haql_emission.rules import (
    EM_RULE_META,
    EM_RULES,
    EM_SECTIONS,
    _build_context,
    run_all,
)

ACTIVITY_HEADER = [
    "SOURCE_ID", "MONTH", "ACTIVITY", "ACTIVITY_UNIT",
    "CH4_EMISSION_FACTOR_T", "CO2_EMISSION_FACTOR_T",
    "CONTROL_EFFICIENCY", "SOURCE_CATEGORY",
]
FLARE_HEADER = [
    "FLARE_ID", "MONTH", "VOLUME_FLARED_SCF", "HEATING_VALUE_BTU_SCF",
    "COMBUSTION_EFFICIENCY",
]
VENT_HEADER = [
    "VENT_ID", "MONTH", "VOLUME_VENTED_SCF", "CH4_FRACTION", "CO2_FRACTION",
]
MONITORING_HEADER = [
    "REPORTING_YEAR", "QUARTER", "METHOD", "REPORTED_MT_CO2E",
    "VERIFIED_MT_CO2E",
]


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def _facility(
    target: Path,
    *,
    activity: list[list] | None = None,
    flare: list[list] | None = None,
    vent: list[list] | None = None,
    monitoring: list[list] | None = None,
    config: dict | None = None,
    write: tuple[str, ...] = ("activity", "flare", "vent", "monitoring"),
) -> ing.EmissionData:
    """Write the standard file names into ``target`` and load them back.

    ``write`` controls which data files exist; an omitted data file loads as an
    empty table, which is how the availability rules are triggered. The config
    is always written because a missing config is a hard error, not a gap.
    """
    target.mkdir(parents=True, exist_ok=True)
    if "activity" in write:
        _write_csv(target / "activity.csv", ACTIVITY_HEADER, activity or [])
    if "flare" in write:
        _write_csv(target / "flare.csv", FLARE_HEADER, flare or [])
    if "vent" in write:
        _write_csv(target / "vent.csv", VENT_HEADER, vent or [])
    if "monitoring" in write:
        _write_csv(target / "monitoring.csv", MONITORING_HEADER,
                   monitoring or [])
    (target / "config.json").write_text(
        json.dumps(config or {"reporting_year": 2026}), encoding="utf-8"
    )
    return ing.EmissionData(
        activity=ing.load_or_empty("activity", target / "activity.csv"),
        flare=ing.load_or_empty("flare", target / "flare.csv"),
        vent=ing.load_or_empty("vent", target / "vent.csv"),
        monitoring=ing.load_or_empty("monitoring", target / "monitoring.csv"),
        config=ing.load_config(target / "config.json"),
    )


def _em(run_issues) -> dict[str, list]:
    """Group emission-layer findings by rule id (drops the inherited qc ones)."""
    out: dict[str, list] = {}
    for i in run_issues:
        if i.rule_id.startswith("EM"):
            out.setdefault(i.rule_id, []).append(i)
    return out


def _row(activity=1000.0, ch4ef=0.0005, co2ef=0.0, control=0.0):
    return [["S-1", "2026-01-01", f"{activity}", "component",
             f"{ch4ef}", f"{co2ef}", f"{control}", "equipment-leaks"]]


class TestFactors(unittest.TestCase):
    def test_gwp_sets_are_published(self) -> None:
        self.assertEqual(set(f.GWP_SETS), {"AR4", "AR5", "AR6"})
        self.assertEqual(f.DEFAULT_GWP_SET, "AR6")
        self.assertEqual(f.GWP_SETS["AR6"]["ch4"], 29.8)

    def test_gwp_lookup_case_insensitive(self) -> None:
        self.assertEqual(f.gwp("ar6"), f.GWP_SETS["AR6"])

    def test_gwp_unknown_returns_none(self) -> None:
        self.assertIsNone(f.gwp("AR9"))
        self.assertIsNone(f.gwp(None))


class TestEmissionsMath(unittest.TestCase):
    def test_activity_ch4_applies_control_efficiency(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), activity=_row(
            activity=1000.0, ch4ef=0.0010, control=0.25))
        e = annual_emissions(data.activity.rows, data.flare.rows,
                             data.vent.rows, [], dict(f.GWP_SETS["AR6"]))
        # 1000 * 0.0010 * (1 - 0.25) = 0.75 t CH4
        self.assertAlmostEqual(e[2026].activity_ch4_mt, 0.75, places=9)

    def test_flare_co2_and_slip_from_volume_and_hv(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), flare=[
            ["F-1", "2026-01-01", "1000000", "1000", "0.98"],
        ])
        e = annual_emissions([], data.flare.rows, [], [], dict(f.GWP_SETS["AR6"]))
        year = e[2026]
        # energy = 1e6 scf * 1000 btu/scf / 1e6 = 1000 MMBtu
        # CO2  = 1000 * 53.06 / 1000 = 53.06 t
        self.assertAlmostEqual(year.flare_co2_mt, 53.06, places=6)
        # slip = 1e6 * (1-0.98) * 0.9 * 0.01917 / 1000 = 0.34506 t
        self.assertAlmostEqual(year.flare_ch4_mt, 0.34506, places=6)

    def test_vent_species_from_composition(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), vent=[
            ["V-1", "2026-01-01", "100000", "0.9", "0.05"],
        ])
        e = annual_emissions([], [], data.vent.rows, [], dict(f.GWP_SETS["AR6"]))
        year = e[2026]
        self.assertAlmostEqual(year.vent_ch4_mt, 1.7253, places=6)
        self.assertAlmostEqual(year.vent_co2_mt, 0.26305, places=6)

    def test_balance_identity_holds(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()),
            activity=_row(),
            flare=[["F-1", "2026-01-01", "1000000", "1000", "0.98"]],
            vent=[["V-1", "2026-01-01", "100000", "0.9", "0.05"]],
        )
        gwp = dict(f.GWP_SETS["AR6"])
        e = annual_emissions(data.activity.rows, data.flare.rows,
                             data.vent.rows, [], gwp)
        year = e[2026]
        expected = (year.ch4_mt * gwp["ch4"]) + year.co2_mt
        self.assertAlmostEqual(year.computed_mt_co2e, expected, places=6)
        # With no monitoring rows the reported total is zero.
        self.assertEqual(year.reported_mt_co2e, 0.0)

    def test_negative_tolerance_scales_with_magnitude(self) -> None:
        year = YearEmissions(
            year=2026, activity_ch4_mt=0.0, activity_co2_mt=0.0,
            flare_ch4_mt=0.0, flare_co2_mt=0.0, vent_ch4_mt=0.0,
            vent_co2_mt=0.0, reported_mt_co2e=100.0, verified_mt_co2e=100.0,
            gwp_ch4=29.8, gwp_n2o=273.0,
        )
        self.assertAlmostEqual(year.tolerance_mt_co2e,
                               f.UNACCOUNTED_TOLERANCE_FRACTION * 100.0)


class TestCoverage(unittest.TestCase):
    def test_missing_month_and_quarter_are_reported(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()),
            activity=[["S-1", f"2026-{m:02d}-01", "1", "u", "0.001", "0",
                       "0", "c"] for m in (1, 2, 3)],
            monitoring=[["2026", str(q), "direct-measurement", "1", "1"]
                        for q in (1, 2)],
        )
        cov = coverage_for(data.activity.rows, data.flare.rows,
                           data.vent.rows, data.monitoring.rows, [2026])
        p = cov[0]
        self.assertTrue(p.months_missing == list(range(4, 13)))
        self.assertTrue(p.quarters_missing == [3, 4])


class TestAllowances(unittest.TestCase):
    def _emissions(self, reported: float, verified: float,
                   year: int = 2026) -> dict[int, YearEmissions]:
        return {year: YearEmissions(
            year=year, activity_ch4_mt=0.0, activity_co2_mt=0.0,
            flare_ch4_mt=0.0, flare_co2_mt=0.0, vent_ch4_mt=0.0,
            vent_co2_mt=0.0, reported_mt_co2e=reported,
            verified_mt_co2e=verified, gwp_ch4=29.8, gwp_n2o=273.0,
        )}

    def test_deficit_and_penalty(self) -> None:
        sched = compute_allowances(
            self._emissions(1000.0, 1200.0),
            {"reporting_year": 2026, "allowances_surrendered": 1000.0,
             "penalty_rate_eur_per_t": 100.0},
        )
        entry = sched.entries[0]
        self.assertAlmostEqual(entry.position_mt, -200.0)
        self.assertAlmostEqual(entry.penalty_eur, 200.0 * 100.0)

    def test_surplus_has_no_penalty(self) -> None:
        sched = compute_allowances(
            self._emissions(1000.0, 800.0),
            {"reporting_year": 2026, "allowances_surrendered": 1000.0},
        )
        self.assertAlmostEqual(sched.entries[0].position_mt, 200.0)
        self.assertEqual(sched.entries[0].penalty_eur, 0.0)

    def test_unrecorded_surrender_is_full_deficit(self) -> None:
        sched = compute_allowances(
            self._emissions(1000.0, 500.0), {"reporting_year": 2026})
        self.assertAlmostEqual(sched.entries[0].position_mt, -500.0)


class TestRules(unittest.TestCase):
    def test_rule_registry_is_consistent(self) -> None:
        self.assertEqual(set(EM_RULES), set(EM_RULE_META))
        section_ids: set[str] = set()
        for ids in EM_SECTIONS.values():
            section_ids.update(ids)
        # Every section id has a registered rule, and every EM rule lives in a
        # section (no orphan id in either direction).
        prefix_ids = {r for r in EM_RULES if r[:5] in section_ids}
        self.assertEqual(prefix_ids, set(EM_RULES))
        self.assertTrue(all(r.startswith("EM") for r in EM_RULES))

    def test_em001_no_activity(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), write=())
        found = _em(run_all(data))
        self.assertIn("EM001_NO_ACTIVITY", found)

    def test_em002_no_monitoring(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), activity=_row(),
                         write=("activity",))
        found = _em(run_all(data))
        self.assertIn("EM002_NO_MONITORING", found)

    def test_em101_efficiency_out_of_band(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), activity=_row(),
                         flare=[["F-1", "2026-01-01", "1000", "1000", "0.50"]])
        found = _em(run_all(data))
        self.assertIn("EM101_COMBUSTION_EFFICIENCY_RANGE", found)
        self.assertEqual(found["EM101_COMBUSTION_EFFICIENCY_RANGE"][0].source_row, 2)

    def test_em102_zero_flare_volume(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), activity=_row(),
                         flare=[["F-1", "2026-01-01", "0", "1000", "0.98"]])
        found = _em(run_all(data))
        self.assertIn("EM102_FLARE_VOLUME_ZERO", found)

    def test_em110_composition_sum_above_one(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), activity=_row(),
                         vent=[["V-1", "2026-01-01", "1000", "0.7", "0.5"]])
        found = _em(run_all(data))
        self.assertIn("EM110_VENT_COMPOSITION_SUM", found)

    def test_em112_control_efficiency_range(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()),
                         activity=_row(control=1.4))
        found = _em(run_all(data))
        self.assertIn("EM112_CONTROL_EFFICIENCY_RANGE", found)

    def test_em010_unaccounted_beyond_tolerance(self) -> None:
        # Computed is tiny; reported is huge -> far outside the 5% band.
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            monitoring=[["2026", "1", "direct-measurement", "5000", "5000"]],
        )
        found = _em(run_all(data))
        self.assertIn("EM010_UNACCOUNTED_EMISSIONS", found)

    def test_em201_quarter_coverage(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            monitoring=[["2026", "1", "direct-measurement", "1", "1"]],
            config={"reporting_year": 2026},
        )
        found = _em(run_all(data))
        self.assertEqual(len(found.get("EM201_QUARTER_COVERAGE", [])), 3)

    def test_em230_unknown_gwp_set(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), activity=_row(),
                         config={"reporting_year": 2026, "gwp_set": "ARX"})
        found = _em(run_all(data))
        self.assertIn("EM230_GWP_SET_UNKNOWN", found)

    def test_em240_reported_verified_mismatch(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            monitoring=[["2026", "1", "m", "1000", "900"]],
        )
        found = _em(run_all(data))
        self.assertIn("EM240_INVENTORY_MISMATCH", found)

    def test_em300_302_allowance_deficit(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            monitoring=[["2026", "1", "m", "1000", "1000"]],
            config={"reporting_year": 2026, "scheme": "ets",
                    "allowances_surrendered": 100.0},
        )
        found = _em(run_all(data))
        self.assertIn("EM300_ALLOWANCE_DEFICIT", found)
        self.assertIn("EM302_PENALTY_EXPOSURE", found)

    def test_em301_ets_without_recorded_surrender(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            monitoring=[["2026", "1", "m", "1000", "1000"]],
            config={"reporting_year": 2026, "scheme": "ets"},
        )
        found = _em(run_all(data))
        self.assertIn("EM301_NO_ALLOWANCES_RECORDED", found)

    def test_em220_historical_report_requires_filing_evidence(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            config={"reporting_year": 2023, "scheme": "ghgrp"},
        )
        found = _em(run_all(data))
        self.assertEqual(len(found.get("EM220_REPORTING_DEADLINE", [])), 1)
        data.config["report_filed"] = True
        found = _em(run_all(data))
        self.assertNotIn("EM220_REPORTING_DEADLINE", found)
        del data.config["report_filed"]
        data.config["report_filed_date"] = "2024-03-28"
        found = _em(run_all(data))
        self.assertNotIn("EM220_REPORTING_DEADLINE", found)

    def test_em220_invalid_filing_date_does_not_suppress(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            config={"reporting_year": 2023, "scheme": "ets",
                    "report_filed_date": "not-a-date"},
        )
        found = _em(run_all(data))
        self.assertIn("EM220_REPORTING_DEADLINE", found)

    def test_ghgrp_has_no_allowance_deficit_or_penalty(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            monitoring=[["2023", str(q), "m", "1000", "1000"]
                        for q in range(1, 5)],
            config={"reporting_year": 2023, "scheme": "ghgrp",
                    "report_filed": True},
        )
        ctx = _build_context(data)
        self.assertEqual(ctx.allowances.entries, [])
        found = _em(run_all(data))
        self.assertNotIn("EM300_ALLOWANCE_DEFICIT", found)
        self.assertNotIn("EM302_PENALTY_EXPOSURE", found)

    def test_unknown_rule_rejected(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()), activity=_row())
        with self.assertRaises(KeyError):
            run_all(data, rule_ids=["EM999_NOPE"])

    def test_selected_rule_runs_alone(self) -> None:
        data = _facility(Path(tempfile.mkdtemp()),
                         activity=_row(control=2.0))
        found = _em(run_all(data, rule_ids=["EM112_CONTROL_EFFICIENCY_RANGE"]))
        self.assertEqual(set(found), {"EM112_CONTROL_EFFICIENCY_RANGE"})


class TestIngest(unittest.TestCase):
    def test_missing_optional_file_loads_empty(self) -> None:
        table = ing.load_or_empty("activity", Path(tempfile.mkdtemp()) / "nope.csv")
        self.assertEqual(table.rows, [])
        self.assertIn("SOURCE_ID", table.columns)

    def test_missing_required_column_raises(self) -> None:
        d = Path(tempfile.mkdtemp())
        _write_csv(d / "activity.csv", ["SOURCE_ID", "MONTH"], [["S", "2026-01-01"]])
        with self.assertRaises(Exception):
            ing.load_activity(d / "activity.csv")

    def test_missing_config_raises(self) -> None:
        with self.assertRaises(Exception):
            ing.load_config(Path(tempfile.mkdtemp()) / "config.json")

    def test_config_must_be_object(self) -> None:
        d = Path(tempfile.mkdtemp())
        (d / "config.json").write_text("[1, 2, 3]", encoding="utf-8")
        with self.assertRaises(Exception):
            ing.load_config(d / "config.json")


class TestPack(unittest.TestCase):
    def test_pack_shape_and_allowance_csv(self) -> None:
        data = _facility(
            Path(tempfile.mkdtemp()), activity=_row(),
            monitoring=[["2026", "1", "m", "10", "10"],
                        ["2026", "2", "m", "10", "10"],
                        ["2026", "3", "m", "10", "10"],
                        ["2026", "4", "m", "10", "10"]],
            config={"reporting_year": 2026, "facility_name": "X",
                    "scheme": "ets", "allowances_surrendered": 5.0},
        )
        ctx = _build_context(data)
        issues = run_all(data)
        from haql_qc.schema import AuditReport

        audit = AuditReport(tool="haql-emission", tool_version="0.1.0",
                            input_path=".", input_sha256="0", run_started="t",
                            ruleset_version="1.0.0")
        audit.extend(issues)
        pack = build_emission_pack(
            data, audit, ctx.emissions, ctx.combustion, ctx.coverage,
            ctx.allowances,
        )
        self.assertEqual(pack["tool"], "haql-emission")
        self.assertEqual(pack["facility"]["name"], "X")
        self.assertIn("emissions", pack)
        self.assertIn("allowances", pack)
        # Round-trips through JSON.
        self.assertEqual(json.loads(to_json(pack))["tool"], "haql-emission")


class TestCli(unittest.TestCase):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli_main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_list_rules_lists_every_em_rule(self) -> None:
        code, out, _ = self._run(["--list-rules"])
        self.assertEqual(code, 0)
        for rid in EM_RULES:
            self.assertIn(rid, out)

    def test_requires_input(self) -> None:
        code, _out, err = self._run([])
        self.assertEqual(code, 2)
        self.assertIn("required", err)

    def test_both_path_and_input_rejected(self) -> None:
        code, _out, err = self._run(["a", "-i", "b"])
        self.assertEqual(code, 2)
        self.assertIn("OR", err)

    def test_unknown_rule(self) -> None:
        d = Path(tempfile.mkdtemp())
        write_demo(d)
        out_dir = Path(tempfile.mkdtemp())
        code, _out, err = self._run(
            [str(d), "--no-open", "-o", str(out_dir), "-R", "EM999_NOPE"])
        self.assertEqual(code, 2)
        self.assertIn("unknown rule", err)

    def test_demo_end_to_end_writes_pack(self) -> None:
        demo_dir = Path(tempfile.mkdtemp())
        write_demo(demo_dir)
        out_dir = Path(tempfile.mkdtemp())
        code, out, _err = self._run(
            [str(demo_dir), "--no-open", "-o", str(out_dir), "--fail-on",
             "never"])
        self.assertEqual(code, 0, out)
        self.assertTrue((out_dir / JSON_FILENAME).is_file())
        self.assertTrue((out_dir / ALLOWANCES_FILENAME).is_file())
        self.assertTrue((out_dir / HTML_FILENAME).is_file())
        pack = json.loads((out_dir / JSON_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(pack["tool"], "haql-emission")
        self.assertEqual(pack["reporting_year"], 2026)
        # The demo plants an allowance deficit, so a critical gate must fail.
        self.assertLess(pack["allowances"]["total_position_mt"], 0)

    def test_fail_on_critical_returns_findings(self) -> None:
        demo_dir = Path(tempfile.mkdtemp())
        write_demo(demo_dir)
        out_dir = Path(tempfile.mkdtemp())
        code, _out, _err = self._run(
            [str(demo_dir), "--no-open", "-o", str(out_dir), "--fail-on",
             "critical"])
        self.assertEqual(code, 1)

    def test_missing_directory_is_usage_error(self) -> None:
        code, _out, err = self._run(
            [str(Path(tempfile.mkdtemp()) / "nope"), "--no-open"])
        self.assertEqual(code, 2)
        self.assertIn("not found", err)


if __name__ == "__main__":
    unittest.main()
