"""CLI: haql-emission — emissions MRV packager.

Accountant mode — ``haql-emission demo_emission/``. A directory, the standard
file names from the README, and a printed emissions-pack summary.

Engineer mode — ``haql-emission -i dir --no-open --fail-on high``. Explicit
flags, batch-friendly outputs (emissions-pack.json / emissions-pack.html /
allowance-position.csv), no prompts.

Shared command surface (single command, no git-style subcommands except
``demo``): run, ``demo``, ``--list-rules``, ``--version``,
``--license-status``. Exit 3 when a distribution build requires a license and
none is satisfied; the free evaluation tier runs unlicensed.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import webbrowser
from datetime import date, datetime, timezone
from pathlib import Path

from haql_qc._version import RULESET_VERSION as QC_RULESET_VERSION
from haql_qc.loader import LoadError as QCLoadError
from haql_qc.schema import AuditReport

from . import __version__
from ._version import RULESET_VERSION
from .demo import write_demo
from .emissionpack import (
    ALLOWANCES_FILENAME,
    HTML_FILENAME,
    JSON_FILENAME,
    allowances_csv_for,
    build_emission_pack,
    to_json,
)
from .htmlreport import render_html
from .ingest import (
    DEFAULT_FILE_NAMES,
    EmissionData,
    load_config,
    load_or_empty,
    reporting_year,
)

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2
EXIT_NO_LICENSE = 3


def _fail(prog: str, msg: str, code: int = EXIT_USAGE) -> int:
    print(f"{prog}: {msg}", file=sys.stderr)
    return code


def _attest_pack(pack_path, sign_key) -> int:
    """Sign an existing emissions-pack.json; writes <pack>.attest.json."""
    from haql_qc import attest

    try:
        seed = attest.resolve_sign_key(sign_key, "HAQL_ATTEST_SIGN_KEY")
        out = attest.attest_file(pack_path, seed, product="haql-emission")
    except (attest.AttestError, ValueError) as e:
        return _fail("haql-emission", str(e))
    import json as _json

    att = _json.loads(out.read_text(encoding="utf-8"))
    print(f"attestation -> {out} (signed by key {att['public_key_sha256']})")
    return 0


def _verify_attestation(path, trust_key) -> int:
    import json as _json

    from haql_qc import attest

    try:
        result = attest.verify(path, trust_key_hash=trust_key)
    except (attest.AttestError, ValueError) as e:
        return _fail("haql-emission", str(e))
    print(_json.dumps(result.summary(), indent=2, sort_keys=True))
    return 0 if result.valid else EXIT_FINDINGS


def _write_inspection_bundle(
    bundle_path: str, members: list[Path], *, tool_version: str
) -> int:
    from haql_qc import bundle

    try:
        out = bundle.build_bundle(
            bundle_path,
            members,
            product="haql-emission",
            tool_version=tool_version,
            ruleset_version=RULESET_VERSION,
        )
    except (OSError, ValueError) as e:
        return _fail("haql-emission", f"cannot build inspection bundle: {e}")
    print(f"inspection bundle -> {out}")
    return 0


def _check_license(
    licensing,
    explicit=None,
    *,
    force_noninteractive: bool = False,
    device_id: str | None = None,
) -> tuple[bool, str]:
    """One-off "paste your key" activation on a terminal, else silent.

    Mirrors the other haql tools exactly: a first-run interactive user gets the
    prompt; a valid pasted key is saved for the next run; Enter continues in
    free evaluation mode. Never prompts when stdin is not a terminal, nor
    under ``--non-interactive``.
    """
    result = licensing.check(explicit, product="emission", device_id=device_id)
    if result.valid or force_noninteractive or not sys.stdin.isatty():
        return result.valid, result.reason

    print(
        "haql-emission: no valid license found ({reason}).\n"
        "Paste your license key (HAQL2.<payload>.<signature>), or press "
        "Enter to continue in free evaluation mode: ".format(reason=result.reason),
        end="",
        flush=True,
    )
    try:
        pasted = input()
    except (EOFError, KeyboardInterrupt):
        pasted = ""
    token = (pasted or "").strip()
    if not token:
        print("(free evaluation mode)", flush=True)
        return False, "no license entered; continuing in evaluation mode"

    verified = licensing.verify_token(
        token, product="emission", device_id=device_id
    )
    if not verified.valid:
        print(f"haql-emission: entered license rejected: {verified.reason}",
              flush=True)
        return False, f"entered license rejected: {verified.reason}"

    saved = licensing.save_license_token(token)
    if saved is not None:
        print(f"License saved to {saved}.", flush=True)
    return True, "license activated for this run"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dir_sha256(directory: Path) -> str:
    """Multi-file fingerprint: sha256 of the sorted "filename:hex" lines."""
    h = hashlib.sha256()
    for name in sorted(DEFAULT_FILE_NAMES.values()):
        p = directory / name
        if p.is_file():
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            h.update(f"{name}:{digest}\n".encode("ascii"))
    return h.hexdigest()


def _load_facility(directory: Path) -> EmissionData:
    return EmissionData(
        activity=load_or_empty(
            "activity", directory / DEFAULT_FILE_NAMES["activity"]),
        flare=load_or_empty("flare", directory / DEFAULT_FILE_NAMES["flare"]),
        vent=load_or_empty("vent", directory / DEFAULT_FILE_NAMES["vent"]),
        monitoring=load_or_empty(
            "monitoring", directory / DEFAULT_FILE_NAMES["monitoring"]),
        config=load_config(directory / DEFAULT_FILE_NAMES["config"]),
    )


def _cmd_run(args, today: date) -> int:
    directory = Path(args.input)
    if not directory.exists():
        return _fail(args.prog, f"input directory not found: {directory}")
    if not directory.is_dir():
        return _fail(args.prog, f"input is not a directory: {directory}")

    try:
        data = _load_facility(directory)
    except QCLoadError as e:
        return _fail(args.prog, f"failed to read inputs: {e}")
    except Exception as e:  # noqa: BLE001
        return _fail(args.prog, f"failed to read inputs: {e}")

    from .rules import EM_RULES, _build_context, run_all

    if args.rules:
        unknown = [r for r in args.rules if r not in EM_RULES]
        if unknown:
            return _fail(args.prog,
                         f"unknown rule(s): {unknown}; EM rules: "
                         f"{sorted(EM_RULES)}")

    yr = reporting_year(data.config)

    audit = AuditReport(
        tool="haql-emission",
        tool_version=__version__,
        input_path=str(directory.resolve()),
        input_sha256=_dir_sha256(directory),
        run_started=_now(),
        ruleset_version=RULESET_VERSION,
    )
    audit.rows_read = data.total_rows()
    audit.wells_seen = len(data.entity_ids())
    audit.config["qc_ruleset_version"] = QC_RULESET_VERSION
    audit.config["reporting_year"] = yr
    if args.rules:
        audit.config["selected_rules"] = args.rules

    issues = run_all(data, rule_ids=args.rules)
    audit.extend(issues)
    audit.run_finished = _now()

    try:
        from haql_qc import licensing as qc_lic

        lic = qc_lic.check(None, product="emission")
        if lic.license is not None:
            audit.config["license"] = {
                "company": lic.license.company,
                "tier": lic.license.tier,
                "seats": lic.license.seats,
                "expires": lic.license.expires,
                "valid": lic.valid,
            }
    except Exception:  # noqa: BLE001 - licensing must never break a pack
        pass

    ctx = _build_context(data)
    pack = build_emission_pack(
        data, audit, ctx.emissions, ctx.combustion, ctx.coverage, ctx.allowances
    )

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / JSON_FILENAME).write_text(to_json(pack), encoding="utf-8")
    (out / ALLOWANCES_FILENAME).write_text(
        allowances_csv_for(ctx.allowances), encoding="utf-8")

    html_path: Path | None = None
    if not args.no_html:
        html_path = out / HTML_FILENAME
        html_path.write_text(render_html(pack), encoding="utf-8")

    # A signed pack plus an inspection bundle is what makes the package
    # regulator-proof: the pack binds the numbers to the operator's key
    # offline, and the bundle wraps pack + allowances + html for forwarding.
    rc_run = 0
    if args.attest is not None:
        rc_run = _attest_pack(out / JSON_FILENAME, args.sign_key)
    if rc_run == 0 and args.bundle:
        members = [out / JSON_FILENAME, out / ALLOWANCES_FILENAME]
        if args.attest is not None:
            from haql_qc import attest as _attest

            att = _attest.default_attestation_path(out / JSON_FILENAME)
            if not att.exists():
                rc_run = _fail(args.prog, "attestation missing; cannot bundle")
            else:
                members.append(att)
        if html_path is not None:
            members.append(html_path)
        if rc_run == 0:
            rc_run = _write_inspection_bundle(
                args.bundle, members, tool_version=__version__
            )
    if rc_run:
        return rc_run

    s = audit.summary()
    sev = s["by_severity"]
    al = pack["allowances"]
    print(f"rows={s['rows_read']} entities={s['wells_seen']} "
          f"issues={s['issue_count']}")
    print(
        "  critical={critical} high={high} medium={medium} low={low} "
        "info={info}".format(**sev)
    )
    if al.get("applicable"):
        print(f"  allowance position {al['total_position_mt']:,.1f} t CO2e · "
              f"penalty exposure €{al['total_penalty_eur']:,.0f}")
    else:
        print(f"  allowance position not applicable to scheme "
              f"{data.config.get('scheme') or 'unspecified'}")
    print(f"  fingerprint sha256={audit.input_sha256[:16]}…")
    if html_path:
        print(f"  emissions pack  -> {html_path}")
    print(f"  emissions-pack.json -> {out / JSON_FILENAME}")
    print(f"  allowance-position.csv -> {out / ALLOWANCES_FILENAME}")

    if html_path and args.open:
        try:
            webbrowser.open(html_path.resolve().as_uri())
        except Exception:  # noqa: BLE001
            pass

    if args.fail_on != "never":
        order = ["critical", "high", "medium", "low", "info"]
        for lvl in order[: order.index(args.fail_on) + 1]:
            if sev.get(lvl, 0) > 0:
                return EXIT_FINDINGS
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    prog = "haql-emission"
    p = argparse.ArgumentParser(
        prog=prog,
        description="Emissions MRV packager: activity-to-inventory mass "
                    "balance, flare and vent quantification, reporting "
                    "coverage and EU ETS allowance position from activity, "
                    "flare, vent and monitoring exports.",
    )
    p.add_argument("path", nargs="?",
                   help="facility directory (accountant mode: reads the "
                        "standard csv/json file names, opens the page)")
    p.add_argument("-i", "--input",
                   help="facility directory when no positional path is used")
    p.add_argument("--out-dir", "-o", default=".",
                   help="directory for emissions-pack.json / "
                        "emissions-pack.html / allowance-position.csv "
                        "(default current dir)")
    p.add_argument("--no-html", action="store_true",
                   help="skip writing the HTML emissions pack page")
    p.add_argument("--open", action="store_true", default=True,
                   help="open the emissions pack page in the browser (default)")
    p.add_argument("--no-open", dest="open", action="store_false",
                   help="do not open the browser")
    p.add_argument("--rule", "-R", action="append", dest="rules",
                   help="run only this emission rule (repeatable)")
    p.add_argument("--fail-on",
                   choices=["critical", "high", "medium", "low", "info",
                            "never"],
                   default="never",
                   help="exit 1 when any finding is at least this severity")
    p.add_argument("--non-interactive", action="store_true",
                   help="no prompts; implies --no-open")
    p.add_argument("--list-rules", action="store_true",
                   help="print the emission ruleset and exit")
    p.add_argument("--license-file",
                   help=("path to a signed HAQL2 license. Defaults to "
                         "$HAQL_LICENSE_FILE, then $HAQL_LICENSE, then "
                         "~/.config/haql/license.key."))
    p.add_argument("--license-device-id",
                   help="32-hex device id to present for a node-locked license")
    p.add_argument("--require-license", action="store_true",
                   help=("refuse to run without a valid license. Exit code 3. "
                         "Off by default for the free evaluation tier."))
    p.add_argument("--license-status", action="store_true",
                   help="print license status as JSON and exit (exit 3 if not "
                        "valid)")
    p.add_argument("--version", action="version",
                   version=f"%(prog)s {__version__} (ruleset {RULESET_VERSION})")
    p.add_argument("--generate-keypair", action="store_true",
                   help="generate a fresh attestation signing keypair and exit.")
    p.add_argument("--attest", nargs="?", const="", metavar="PACK.json",
                   help="attest an emissions pack. With a run, signs the pack "
                        "just written. Without input, signs the file given as "
                        "the argument. Requires --sign-key or "
                        "$HAQL_ATTEST_SIGN_KEY.")
    p.add_argument("--sign-key", metavar="FILE",
                   help="path to the 64-hex Ed25519 signing seed for --attest")
    p.add_argument("--verify", metavar="ATTESTATION",
                   help="verify an attestation file and exit. Exit 0 when "
                        "valid, 1 when tampered or the trust key does not "
                        "match.")
    p.add_argument("--trust-key-hash", metavar="SHA256",
                   help="require the attestation to be signed by this "
                        "public-key SHA-256 (optional; passed to --verify)")
    p.add_argument("--bundle", metavar="BUNDLE.zip",
                   help="after the run, wrap emissions-pack.json (+ "
                        "attestation), allowance-position.csv and the HTML "
                        "pack in a deterministic inspection bundle")
    argv = list(sys.argv[1:] if argv is None else argv)
    args = p.parse_args(argv)
    args.prog = prog

    if args.license_status:
        import json as _json

        from haql_qc import licensing

        result = licensing.check(
            args.license_file, product="emission",
            device_id=args.license_device_id
        )
        print(_json.dumps(result.summary(), indent=2, sort_keys=True))
        return 0 if result.valid else EXIT_NO_LICENSE

    if args.list_rules:
        from .rules import EM_RULE_META, EM_RULES

        print(f"haql-emission {__version__} · emission ruleset {RULESET_VERSION}")
        print("source-table qc rules (from haql-qc) inherit ruleset "
              f"{QC_RULESET_VERSION}\n")
        for rid in sorted(EM_RULES):
            m = EM_RULE_META[rid]
            print(f"{rid:<44} [{m['default_severity']:<8}] {m['description']}")
        return 0

    if args.non_interactive:
        args.open = False

    if args.generate_keypair:
        from haql_qc import attest

        kp = attest.generate_keypair()
        print(f"seed (64 hex, keep private): {kp['seed']}")
        print(f"public key: {kp['public_key']}")
        print(
            "public_key_sha256 (publish this to verifiers): "
            f"{kp['public_key_sha256']}"
        )
        return 0

    if args.verify:
        return _verify_attestation(args.verify, args.trust_key_hash)

    # standalone attest: --attest without a run signs an existing pack
    if args.attest is not None and not args.input and not args.path:
        if args.attest:
            target = Path(args.attest)
        else:
            target = Path(args.out_dir) / JSON_FILENAME
        rc = _attest_pack(target, args.sign_key)
        if rc == 0 and args.bundle:
            rc = _write_inspection_bundle(
                args.bundle, [target], tool_version=__version__
            )
        return rc

    if args.require_license:
        from haql_qc import licensing

        valid, _reason = _check_license(
            licensing,
            args.license_file,
            force_noninteractive=args.non_interactive,
            device_id=args.license_device_id,
        )
        if not valid:
            r = licensing.check(
                args.license_file, product="emission",
                device_id=args.license_device_id,
            )
            return _fail(
                prog,
                f"license required and not satisfied: {r.reason}. "
                f"Set $HAQL_LICENSE, or pass --license-file. "
                f"Searched: {[str(p) for p in licensing.DEFAULT_LICENSE_PATHS]}.",
                code=EXIT_NO_LICENSE,
            )

    if not args.input and not args.path:
        p.print_usage()
        return _fail(prog, "one of a path or --input is required "
                          "(or run 'haql-emission demo')")
    if args.input and args.path:
        return _fail(prog, "give --input OR a positional path, not both")

    effective_input = args.input or args.path
    assert effective_input
    if effective_input in ("demo", "--demo"):
        out = write_demo("demo_emission")
        print(f"wrote synthetic facility -> {out}")
        print("then: haql-emission demo_emission")
        return 0

    from haql_qc import licensing as _activation

    _valid, _reason = _check_license(
        _activation,
        args.license_file,
        force_noninteractive=args.non_interactive,
        device_id=args.license_device_id,
    )
    del _reason

    args.input = effective_input
    return _cmd_run(args, date.today())


if __name__ == "__main__":
    raise SystemExit(main())
