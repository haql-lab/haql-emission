"""Self-contained HTML render of the emissions pack.

One file, no assets, dark scheme, safe to email or to drop onto an air-gapped
machine. Mirrors the other haql tools' report page: same palette, same
diff-friendly tables.
"""

from __future__ import annotations

from html import escape as _esc
from typing import Any

_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
         background: #101418; color: #dfe6ec; margin: 2rem auto; max-width: 64rem;
         padding: 0 1rem; }}
  h1, h2 {{ color: #e9eef4; }}
  h2 {{ margin-top: 2.2rem; border-bottom: 1px solid #27313b; padding-bottom: .3rem; }}
  table {{ border-collapse: collapse; width: 100%; margin: .6rem 0 1.2rem;
          font-size: .85rem; }}
  th, td {{ border: 1px solid #27313b; padding: .3rem .5rem; text-align: left;
           vertical-align: top; }}
  th {{ background: #1b222a; color: #9fb3c1; font-weight: 600; }}
  .num {{ text-align: right; }}
  td.critical {{ color: #ff8a8a; }} td.high {{ color: #ffb36b; }}
  td.medium {{ color: #ffd479; }} td.low {{ color: #9fd67f; }}
  td.info {{ color: #8fc5ff; }}
  .muted {{ color: #70828f; }}
  .big {{ font-size: 1.3rem; }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def _esc_num(v: Any, nd: int = 3) -> str:
    if v is None:
        return "–"
    return f"{v:,.{nd}f}"


def _table(headers: list[str], rows: list[list[str]]) -> str:
    out = ["<table><thead><tr>"]
    out.extend(f"<th>{_esc(h)}</th>" for h in headers)
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>")
        out.extend(f"<td>{cell}</td>" for cell in row)
        out.append("</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def _clock(d) -> str:
    if not d:
        return "<span class='muted'>not set</span>"
    remaining = d.get("days_remaining")
    if isinstance(remaining, int) and remaining < 0:
        clock = "OVERDUE"
    elif remaining is None:
        clock = ""
    else:
        clock = f"{remaining} day(s)"
    return (f"<b>{_esc(str(d.get('due')))}</b>"
            f"<span class='muted'> · {_esc(str(d.get('label') or ''))} {clock}</span>")


def render_html(pack: dict[str, Any]) -> str:
    f = pack.get("facility", {})
    title = f"Emissions pack · {_esc(str(f.get('name') or 'facility'))}"
    if pack.get("tool_version"):
        title += f" · {_esc(str(pack['tool_version']))}"

    parts: list[str] = []
    parts.append(f"<h1>{_esc(str(f.get('name') or 'facility'))}</h1>")
    parts.append(
        "<p class='muted'>operator {op} · scheme {scheme} · sector {sector}"
        " · subpart {sub} · gwp {gwp} · reporting year {yr}</p>".format(
            op=_esc(str(f.get("operator") or "–")),
            scheme=_esc(str(f.get("scheme") or "–")),
            sector=_esc(str(f.get("sector") or "–")),
            sub=_esc(str(f.get("subpart") or "–")),
            gwp=_esc(str(f.get("gwp_set") or "–")),
            yr=_esc(str(pack.get("reporting_year") or "–")),
        )
    )

    rep = pack.get("reporting", {})
    parts.append("<h2>Reporting clock</h2>")
    parts.append(f"<p>GHGRP annual report due {_clock(rep.get('ghgrp'))}</p>")
    parts.append(f"<p>EU ETS verification due {_clock(rep.get('ets_verify'))}</p>")
    parts.append(f"<p>EU ETS surrender due {_clock(rep.get('ets_surrender'))}</p>")

    parts.append("<h2>Emissions balance</h2>")
    bal_rows = []
    for e in pack.get("emissions", []):
        bal_rows.append([
            str(e["year"]),
            _esc_num(e["ch4_mt"], 4), _esc_num(e["co2_mt"], 4),
            _esc_num(e["computed_mt_co2e"], 1),
            _esc_num(e["reported_mt_co2e"], 1),
            _esc_num(e["unaccounted_mt_co2e"], 1),
            _esc_num(e["tolerance_mt_co2e"], 1),
        ])
    parts.append(_table(
        ["year", "ch4 mt", "co2 mt", "computed tCO2e", "reported tCO2e",
         "unaccounted", "tol"],
        bal_rows,
    ))

    parts.append("<h2>Combustion &amp; venting</h2>")
    cb = pack.get("combustion", {})
    parts.append(
        f"<p class='big'>{_esc_num(cb.get('flared_co2_mt', 0))} t CO2 flared "
        f"<span class='muted'>across {cb.get('flares', 0)} flare rows · "
        f"{_esc_num(cb.get('flared_energy_mmbtu', 0))} MMBtu</span></p>")
    parts.append(
        f"<p class='big'>{_esc_num(cb.get('vented_ch4_mt', 0))} t CH4 vented "
        f"<span class='muted'>across {cb.get('vents', 0)} vent rows</span></p>")

    parts.append("<h2>Coverage</h2>")
    cov = pack.get("coverage", {})
    cov_rows = []
    for year, months in (cov.get("months") or {}).items():
        quarters = (cov.get("quarters") or {}).get(year, [])
        cov_rows.append([
            str(year),
            _esc(", ".join(str(m) for m in months) or "–"),
            _esc(", ".join(str(q) for q in quarters) or "–"),
        ])
    parts.append(_table(["year", "months present", "quarters present"], cov_rows))

    parts.append("<h2>Allowance position</h2>")
    al = pack.get("allowances", {})
    if not al.get("applicable"):
        parts.append("<p>Allowance surrender and excess-emissions penalties "
                     "apply to EU ETS schemes only; this pack's scheme is "
                     f"{_esc(str(pack.get('facility', {}).get('scheme') or 'unspecified'))}.</p>")
        al = {"entries": [], "total_position_mt": 0.0, "total_penalty_eur": 0.0,
              "penalty_rate_eur_per_t": 0.0}
    pos = al.get("total_position_mt", 0.0)
    pen = al.get("total_penalty_eur", 0.0)
    if pack.get("allowances", {}).get("applicable"):
        parts.append(
            f"<p class='big'>{_esc_num(pos, 1)} t CO2e position "
            f"<span class='muted'>· penalty exposure €{pen:,.0f} "
            f"@ €{_esc_num(al.get('penalty_rate_eur_per_t', 0), 0)}/t</span></p>")
    al_rows = []
    for e in al.get("entries", []):
        al_rows.append([
            str(e["year"]), _esc_num(e["verified_mt"], 1),
            _esc_num(e["surrendered_mt"], 1), _esc_num(e["position_mt"], 1),
            f"{e['penalty_eur']:,.0f}",
        ])
    parts.append(_table(
        ["year", "verified tCO2e", "surrendered", "position", "penalty €"],
        al_rows,
    ))

    parts.append("<h2>Findings</h2>")
    issue_rows: list[list[str]] = []
    for i in pack.get("issues", []):
        sev = str(i.get("severity", "info"))
        msg = str(i.get("message", ""))
        loc = [str(i.get("source_row", "0"))]
        if i.get("well_id"):
            loc.append(str(i["well_id"]))
        if i.get("date"):
            loc.append(str(i["date"]))
        issue_rows.append([
            _esc(str(i.get("rule_id", ""))),
            _esc(sev),
            _esc(msg),
            _esc(":".join(loc)),
        ])
    if issue_rows:
        parts.append(_table(["rule", "severity", "message", "at"], issue_rows))
    else:
        parts.append("<p class='muted'>no findings</p>")

    parts.append(f"<p class='muted'>ruleset {_esc(str(pack.get('ruleset_version')))}"
                 f" · {pack.get('issue_count', len(pack.get('issues', [])))} issues · "
                 f"generated {_esc(str(pack.get('generated')))}</p>")

    return _PAGE.format(title=title, body="\n".join(parts))
