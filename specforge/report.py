"""Render the validation evidence into REPORT.md."""
from __future__ import annotations

import json
from pathlib import Path


def render(evidence_dir, usage: dict | None = None) -> str:
    rows = [json.loads(p.read_text()) for p in sorted(Path(evidence_dir).glob("*.json"))]
    out = ["# SpecForge validation report", ""]
    out += ["| task | subsystem | f2p | p2p | nop | oracle | mutation | harbor | blind-solve | status |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "local_validation" not in r:
            out.append(f"| {r['slug']} | | | | | | | | | rejected: {r.get('rejected_because', '?')[:60]} |")
            continue
        lv, m, t = r["local_validation"], r["mutation"], r["tests"]
        h = r.get("harbor_validation")
        b = r.get("blind_solve")
        score = f"{m['killed']}/{m['valid']}" if m["valid"] else "n/a"
        out.append(f"| {r['slug']} | {r.get('idea', {}).get('subsystem', '') or ''} | {t['fail_to_pass']} | {t['pass_to_pass']} "
                   f"| {lv['nop']} | {lv['oracle']} | {score} | {('ok' if h['ok'] else 'FAIL') if h else '-'} "
                   f"| {(str(b['full_passes']) + '/' + str(b['trials']) + ' (' + str(b['difficulty']) + ')') if b else '-'} "
                   f"| {'accepted' if r.get('accepted') else 'not accepted'} |")
    out += ["", "## Surviving mutants (behaviour the tests do not pin down)", ""]
    for r in rows:
        for s in r.get("mutation", {}).get("survivors", []):
            out.append(f"- `{r['slug']}` line {s['line']} [{s['operator']}]: `{s['original'].strip()}` -> `{s['mutated'].strip()}`")
    out += ["", "## Audit and hardening", ""]
    for r in rows:
        a, mb = r.get("audit"), r.get("mutation_before_hardening")
        if a:
            out.append(f"- `{r['slug']}`: removed {len(a['removed_unspecified'])} unspecified test(s); "
                       f"{len(a['uncovered_requirements'])} uncovered requirement(s); mutation before hardening: "
                       f"{mb['killed']}/{mb['valid']}" if mb else f"- `{r['slug']}`: audit recorded")
    if usage:
        out += ["", "## Model usage", "", f"`{usage}`"]
    return "\n".join(out) + "\n"
