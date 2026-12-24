# haql-emission

**Emissions MRV packager** for oil & gas operators — turns activity, flare,
vent, and monitoring exports into an auditable GHG inventory pack. Offline,
no AI, every finding traceable to the input row.

## What it checks

- **Activity-to-inventory mass balance** — does the reported inventory agree
  with the underlying activity data?
- **Flare and vent quantification** — independently recomputed from flow/
  volume inputs and standard emission factors
- **Reporting coverage** — which reporting obligations each monitored source
  satisfies (GHGRP-style premises)
- **EU ETS allowance position** — surrendered vs verified tonnes; deficits
  are priced at the Directive 2003/87/EC Art. 16(3) excess-emissions penalty
  (€100/t, configurable)

## Quick start

Accountant mode — run the built-in demo and print a summary:

```bash
haql-emission demo_emission/
```

Engineer mode — explicit flags, batch-friendly outputs:

```bash
haql-emission -i my_dir --no-open --fail-on high
```

Outputs: `emissions-pack.json`, `emissions-pack.html`, plus a printed summary.
Exit code is non-zero if findings at or above `--fail-on` severity exist, so
it drops straight into CI.

## Input files

Place these in the input directory (see `demo_emission/` for formats):

| File | Contents |
|------|----------|
| `activity.csv` | fuel / feedstock activity records |
| `flare.csv` | flare records (volumes, composition) |
| `vent.csv` | vent records |
| `monitoring.csv` | monitoring-period / verified-tonne records |
| `config.json` | scheme identifiers and site configuration |

## Configuration

`config.json` is a JSON object.  Common fields:

```json
{
  "facility_name": "Example Facility",
  "operator": "Example Operator",
  "scheme": "ets",                 // "ets" or "ghgrp"
  "jurisdiction": "EU-ETS",
  "sector": "power",
  "reporting_year": 2023,
  "gwp_set": "AR6",
  "report_filed": true,
  "allowances_surrendered": 228500
}
```

- `scheme` selects the compliance regime.  EU ETS allowance and penalty rules
  (`EM300`/`EM301`/`EM302`) run only for `ets` schemes; a GHGRP facility has no
  allowance position and reports "not applicable" instead of a deficit.
- `report_filed: true` (or a valid ISO `report_filed_date`) records that the
  annual report for the configured year has been submitted.  Without it, a
  reporting year whose March 31 deadline has passed produces `EM220` as an
  unverified filing, not a positive claim that the report was never filed.
- `allowances_surrendered` is the annual EU ETS surrender quantity for the
  reporting year.  `penalty_rate_eur_per_t` defaults to €100/t (Directive
  2003/87/EC Art. 16(3)).
- `gwp_set` is one of `AR4`, `AR5` or `AR6` (default `AR6`); AR4 is used for
  EPA GHGRP CO2e inventories.  An unrecognised value produces `EM230`.

## Install

```bash
pip install .
```

Requires Python ≥ 3.9, standard library only.

## Layout

- `haql_emission/` — CLI (`cli.py`, `__main__.py`), domain model, rules engine,
  allowance schedule, HTML report
- `demo_emission/` — demo dataset mirroring the expected file names
- `tests/` — unittest-based test suite

## Related projects

[Sibling tool](../haql-website/haql-emission.html) on the haql-lab site; pairs
with [haql-45q](../haql-45q) (carbon-credit MRV) and [haql-closeout](../haql-closeout).

## License

MIT. See [LICENSE](LICENSE).
