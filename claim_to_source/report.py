"""Rendering a report a person can act on.

Two rules shape the layout.

* Every accusation shows the sentence from the source that it rests on, immediately under
  the accusation. A reader who disagrees can see what the tool saw.
* Every claim lists the checks that could not run and why. "No findings" without that list
  reads as "this claim is fine", which is a different statement.
"""

from __future__ import annotations

import json
from typing import List

from .check import ArticleReport, ClaimResult
from .verdict import OMISSION_TEXT, REASON_TEXT, Severity, Status

COLOURS = {
    Status.SUPPORTED: "\033[32m",
    Status.NOT_SUPPORTED: "\033[31m",
    Status.NOT_CHECKED: "\033[33m",
}
RESET = "\033[0m"

FOOTER = (
    "NOT SUPPORTED is a statement about the article. NOT CHECKED is a statement about "
    "this tool: it means the check did not happen, not that the claim is wrong."
)


def _wrap(text: str, width: int, indent: str) -> List[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(indent + cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(indent + cur)
    return lines


def render_claim(result: ClaimResult, colour: bool, width: int = 92) -> str:
    v = result.verdict
    tag = f"[{v.status.value}]"
    if colour:
        tag = f"{COLOURS[v.status]}{tag}{RESET}"
    out = [f"{tag} {result.claim.id}  {v.reason}  confidence {v.confidence:.2f}"]
    out += _wrap(f'claim: "{result.claim.text}"', width, "    ")
    if result.profile:
        rec = result.profile.record
        out.append(f"    source: {rec.title}")
        out.append(
            f"            {rec.journal} {rec.year} · {result.profile.design} · {rec.url}"
        )
    elif result.claim.citation:
        out.append(f"    source: {result.claim.citation.url} (not read)")
    else:
        out.append("    source: none cited")
    out += _wrap(f"why: {v.explanation}", width, "    ")
    if v.source_quote:
        out += _wrap(f'source says: "{v.source_quote}"', width, "    ")
    for f in v.findings:
        if f.code == v.reason:
            continue
        label = "also" if f.severity is Severity.OMISSION else "and"
        out += _wrap(f"{label}: {f.code}: {f.detail}", width, "    ")
        if f.source_quote and f.severity is Severity.MISREPRESENTATION:
            out += _wrap(f'source says: "{f.source_quote}"', width, "      ")
    out += _wrap(f"confidence basis: {v.confidence_basis}", width, "    ")
    if result.coverage and result.coverage.skipped:
        skipped = "; ".join(f"{c} ({w})" for c, w in result.coverage.skipped)
        out += _wrap(f"not checked here: {skipped}", width, "    ")
    return "\n".join(out)


def render(report: ArticleReport, colour: bool = True, quiet: bool = False) -> str:
    lines = [f"claim-to-source: {report.article.title}"]
    if report.article.source_path:
        lines.append(f"  {report.article.source_path}")
    lines.append(f"  support backend: {report.backend}")
    lines.append("")
    for r in report.results:
        if quiet and r.verdict.status is Status.SUPPORTED:
            continue
        lines.append(render_claim(r, colour))
        lines.append("")
    s = report.summary
    lines.append(
        f"{s.total} claims: {s.supported} supported, {s.not_supported} not supported, "
        f"{s.not_checked} not checked, {s.omissions} omission(s) noted"
    )
    lines.append(FOOTER)
    return "\n".join(lines)


def render_json(reports: List[ArticleReport], extra: dict = None) -> str:
    payload = {
        "tool": "claim-to-source",
        "reports": [r.to_dict() for r in reports],
        "reason_text": REASON_TEXT,
        "omission_text": OMISSION_TEXT,
    }
    if extra:
        payload.update(extra)
    return json.dumps(payload, indent=2, sort_keys=False, ensure_ascii=False)
