"""Render exact 7-section Review Dossiers and Collection Summary in clean Markdown."""

from __future__ import annotations

from paper_auditor.schemas import Citation, CollectionSummary, ReviewDossier, RunTelemetry


def _fmt_citation(c: Citation) -> str:
    if not c.verified:
        return f"_{c.location}_"
    parts = [f"`{c.paper_id}`", f"`{c.file}`", c.location]
    base = " | ".join(parts)
    if c.quote:
        short_q = c.quote.replace("\n", " ").strip()[:160]
        return f'[{base}] — *"{short_q}"*'
    return f"[{base}]"


def render_dossier_markdown(dossier: ReviewDossier) -> str:
    """Render a paper ReviewDossier with the exact 7 sections required by the hackathon rubric."""
    lines = [
        f"# Review Dossier: {dossier.paper_id}",
        f"**Title:** {dossier.title}",
        "",
        "## 1. Summary",
        dossier.summary,
        f"*(Word count: {dossier.summary_word_count} / 150 max)*",
        "",
        "## 2. Main Claims",
    ]
    if not dossier.main_claims:
        lines.append("1. No verifiable primary scientific claims could be extracted from the supplied PDF.")
    else:
        for mc in dossier.main_claims:
            quant = f" *(reported values: {', '.join(mc.quantitative_values[:5])})*" if mc.quantitative_values else ""
            lines.append(
                f"{mc.number}. {mc.claim}{quant} — Source: {_fmt_citation(mc.source_citation)}"
            )

    lines.extend(["", "## 3. Evidence Check"])
    for ev in dossier.evidence_check:
        lines.append(f"### Claim {ev.claim_number} — Verdict: **{ev.verdict}**")
        lines.append(f"- **Claim:** {ev.claim}")
        lines.append(f"- **Assessment:** {ev.rationale}")
        if ev.computed_vs_reported:
            lines.append("- **Computed vs. Reported:**")
            for cmp_line in ev.computed_vs_reported:
                lines.append(f"  - {cmp_line}")
        if ev.citations:
            lines.append("- **Verified Citations:**")
            for cite in ev.citations:
                lines.append(f"  - {_fmt_citation(cite)}")
        else:
            lines.append("- **Verified Citations:** None available in the supplied collection.")
        lines.append("")

    dc = dossier.data_and_code_check
    lines.extend(["## 4. Data and Code Check", "### Verified"])
    lines.extend([f"- {item}" for item in dc.verified] or ["- None."])
    lines.extend(["", "### Failed / Discrepancies"])
    lines.extend([f"- {item}" for item in dc.failed] or ["- None detected."])
    lines.extend(["", "### Could Not Be Run"])
    lines.extend([f"- {item}" for item in dc.could_not_run] or ["- None."])

    if dc.executed_scripts:
        lines.extend(["", "### Sandbox Execution Log"])
        lines.append("| Script | Origin | Status | Runtime (s) |")
        lines.append("|---|---|---|---:|")
        for s in dc.executed_scripts:
            lines.append(f"| `{s.script_name}` | `{s.origin}` | **{s.status}** | {s.runtime_seconds:.2f} |")

    rg = dossier.reporting_gaps
    lines.extend(["", "## 5. Reporting Gaps", "### Documented Problems"])
    lines.extend([f"- {item}" for item in rg.documented_problems] or ["- No documented errors identified."])
    lines.extend(["", "### Missing Information"])
    lines.extend([f"- {item}" for item in rg.missing_information] or ["- No major reporting omissions detected."])

    lines.extend(["", "## 6. Questions for the Authors"])
    if dossier.questions_for_authors:
        for idx, q in enumerate(dossier.questions_for_authors, start=1):
            lines.append(f"{idx}. {q}")
    else:
        lines.append("1. Please provide raw data and executable analysis code to allow full computational reproduction.")

    rec = dossier.recommendation
    lines.extend(
        [
            "",
            "## 7. Recommendation",
            f"- **Decision:** **{rec.decision}**",
            f"- **Confidence:** **{rec.confidence}**",
            f"- **Rationale:** {rec.rationale}",
            "",
            "---",
            (
                f"*Audit metadata: runtime={dossier.runtime_seconds:.2f}s · tokens={dossier.tokens_used} · "
                f"est_cost_usd=${dossier.estimated_cost_usd:.5f} · "
                f"citation_integrity={dossier.citation_integrity_rate * 100:.1f}% · "
                f"EVR={dossier.evidence_value_per_resource:.4f} · "
                f"unverified_citations_stripped={dossier.stripped_unverified_citations}*"
            ),
            "",
        ]
    )
    return "\n".join(lines)


def render_collection_summary_markdown(
    summary: CollectionSummary,
    telemetry: RunTelemetry,
) -> str:
    """Render COLLECTION_SUMMARY.md covering conflicts, shared data, further evidence, and telemetry."""
    fetch_status = (
        f"`ENABLED` ({telemetry.cited_resources_fetched} cited resource(s) fetched; Rule 5(a)(ii) compliant)"
        if telemetry.cited_resource_fetch_enabled
        else "`DISABLED` (local folder files only)"
    )
    lines = [
        f"# Collection Summary: {summary.collection_name}",
        "",
        f"- **Papers reviewed:** {summary.dossiers_completed} / {summary.total_papers}",
        "- **External web search / third-party assessments:** `DISABLED` (Specific Rule 5(b) firewall enforced)",
        f"- **Paper-cited public resource retrieval:** {fetch_status}",
        (
            f"- **Total runtime:** {telemetry.total_runtime_seconds:.2f}s | "
            f"**Tokens:** {telemetry.total_tokens} | **Estimated cost:** ${telemetry.estimated_cost_usd:.5f}"
        ),
        (
            f"- **Verified citations:** {telemetry.total_citations_verified} | "
            f"**Unverified citations stripped:** {telemetry.total_citations_stripped} | "
            f"**Citation Integrity Rate (CIR):** {telemetry.citation_integrity_rate * 100:.1f}%"
        ),
        (
            f"- **Evidence Value per Resource (EVR):** avg=`{telemetry.avg_evidence_value_per_resource:.4f}` | "
            f"collection=`{telemetry.collection_evr:.4f}`"
        ),
        "",
    ]
    if summary.overview_notes:
        lines.extend(["## Overview", summary.overview_notes, ""])

    lines.append("## 1. Conflicting Findings Across Papers")
    if not summary.conflicting_findings:
        lines.append("- No direct contradictory claims detected across papers in this collection.")
    else:
        for cf in summary.conflicting_findings:
            lines.append(f"### {cf.topic} (`{cf.paper_a}` vs. `{cf.paper_b}`)")
            lines.append(f"- {cf.description}")
            for cite in cf.citations:
                lines.append(f"  - {_fmt_citation(cite)}")
    lines.append("")

    lines.append("## 2. Studies That Share the Same Data")
    if not summary.shared_data_studies:
        lines.append("- No shared datasets, overlapping sample IDs, or identical data files detected across papers.")
    else:
        for sd in summary.shared_data_studies:
            lines.append(f"### {', '.join(sd.papers)} (`{sd.evidence_type}`)")
            lines.append(f"- {sd.details}")
            for cite in sd.citations:
                lines.append(f"  - {_fmt_citation(cite)}")
    lines.append("")

    lines.append("## 3. Further Evidence Needed")
    for idx, item in enumerate(summary.further_evidence_needed, start=1):
        lines.append(f"{idx}. {item}")

    lines.extend(
        [
            "",
            "## 4. Per-Paper Run Telemetry",
            "| Paper ID | Claims | Verdict Breakdown | Recommendation | EVR | Runtime (s) | Cost (USD) |",
            "|---|---:|---|---|---:|---:|---:|",
        ]
    )
    for m in telemetry.per_paper_metrics:
        lines.append(
            f"| `{m['paper_id']}` | {m['claims']} | `{m['verdicts']}` | "
            f"**{m['recommendation']}** ({m['confidence']}) | {m.get('evr', 0.0):.4f} | "
            f"{m['runtime_s']:.2f} | ${m['cost_usd']:.5f} |"
        )
    lines.append("")
    return "\n".join(lines)
