"""End-to-end Collection & Paper Auditor (Zero Web Search, Guaranteed Dossier Coverage)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel, Field

from paper_auditor.config import AuditorSettings
from paper_auditor.ingestion.collection_loader import (
    CollectionBundle,
    PaperBundle,
    ingest_fetched_files,
    load_collection,
    normalize_text,
)
from paper_auditor.ingestion.resource_fetcher import DownloaderFn, fetch_cited_resources_for_pdf
from paper_auditor.llm.gateway import HybridLLMGateway
from paper_auditor.pipeline.renderer import (
    render_collection_summary_markdown,
    render_dossier_markdown,
)
from paper_auditor.schemas import (
    Citation,
    CollectionSummary,
    ConflictItem,
    DataCodeCheckResult,
    EvidenceCheckItem,
    MainClaim,
    Recommendation,
    ReportingGaps,
    ReviewDossier,
    RunTelemetry,
)
from paper_auditor.verification.citation_guard import filter_and_verify_citations, trim_quote
from paper_auditor.verification.cross_paper import (
    detect_deterministic_conflicts,
    detect_shared_data_studies,
)
from paper_auditor.verification.sandbox import (
    DeterministicAuditFindings,
    run_deterministic_paper_checks,
    run_python_script_in_sandbox,
)

logger = logging.getLogger(__name__)


# ---- Internal LLM structured output schemas ----
class ClaimAndCodePlan(BaseModel):
    summary_draft: str
    main_claims: list[MainClaim] = Field(default_factory=list)
    verification_python_script: str = ""


class LLMReviewDraft(BaseModel):
    summary: str
    evidence_check: list[EvidenceCheckItem] = Field(default_factory=list)
    data_verified: list[str] = Field(default_factory=list)
    data_failed: list[str] = Field(default_factory=list)
    data_could_not_run: list[str] = Field(default_factory=list)
    documented_problems: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    questions_for_authors: list[str] = Field(default_factory=list)
    recommendation: Recommendation


class LLMCollectionReview(BaseModel):
    overview_notes: str
    conflicting_findings: list[ConflictItem] = Field(default_factory=list)
    further_evidence_needed: list[str] = Field(default_factory=list)


def enforce_word_limit(text: str, max_words: int = 150) -> tuple[str, int]:
    """Deterministically guarantee Summary <= 150 words as required by the rubric."""
    words = text.split()
    if len(words) <= max_words:
        return text.strip(), len(words)
    trimmed = " ".join(words[:max_words]).rstrip(",;:")
    if not trimmed.endswith("."):
        trimmed += "."
    return trimmed, len(trimmed.split())


def compute_evidence_value_per_resource(
    *,
    verified_claims: int,
    verified_citations: int,
    stripped_citations: int,
    sandbox_passed: int,
    sandbox_total: int,
    total_tokens: int,
    llm_calls: int,
    estimated_cost_usd: float,
) -> tuple[float, float]:
    """Normalized Evidence Value per Resource (EVR) & Citation Integrity Rate (CIR).

    Inherited from Nebula Origin Intelligence™ and adapted for computational paper auditing:
      CIR = verified_citations / max(1, verified_citations + stripped_citations)
      evidence_quality = max(0.0, min(1.0, CIR * (0.7 + 0.3 * sandbox_rate) - 0.25 * (1 - CIR)))
      EVR = (verified_claims * evidence_quality) / (1 + tokens/1000 + llm_calls + cost_usd*100)
    """
    total_cites = verified_citations + stripped_citations
    cir = round(verified_citations / total_cites, 4) if total_cites > 0 else 1.0
    sandbox_rate = (sandbox_passed / sandbox_total) if sandbox_total > 0 else 0.5
    quality = max(0.0, min(1.0, cir * (0.7 + 0.3 * sandbox_rate) - 0.25 * (1.0 - cir)))
    denom = 1.0 + (total_tokens / 1000.0) + float(llm_calls) + (estimated_cost_usd * 100.0)
    evr = round((verified_claims * quality) / denom, 4)
    return evr, cir


def merge_cross_paper_conflicts(
    det_conflicts: list[ConflictItem],
    llm_conflicts: list[ConflictItem],
) -> list[ConflictItem]:
    """Keep verified LLM conflicts and retain at most one deterministic conflict per uncovered pair."""
    merged: list[ConflictItem] = []
    covered_pairs: set[tuple[str, str]] = set()

    for cf in llm_conflicts:
        a, b = cf.paper_a.strip(), cf.paper_b.strip()
        if not a or not b or a == b:
            continue
        pair = (min(a, b), max(a, b))
        covered_pairs.add(pair)
        merged.append(cf)

    for cf in det_conflicts:
        a, b = cf.paper_a.strip(), cf.paper_b.strip()
        if not a or not b or a == b:
            continue
        pair = (min(a, b), max(a, b))
        if pair in covered_pairs:
            continue
        covered_pairs.add(pair)
        merged.append(cf)

    return merged


def _build_paper_context_digest(
    bundle: PaperBundle,
    det: DeterministicAuditFindings,
    *,
    max_pdf_chars: int = 85000,
) -> str:
    """Compact structured context of paper text, tables, supplements, code, and deterministic checks."""
    parts = [f"PAPER_ID: {bundle.paper_id}", f"TITLE: {bundle.title}"]
    parts.append("SUPPLIED_FILES:\n" + "\n".join(f"- {p}" for p in sorted(bundle.all_rel_paths())))

    if bundle.main_pdf:
        parts.append(
            f"\n=== MAIN PAPER ({bundle.main_pdf.rel_path}, {bundle.main_pdf.num_pages} pages) ===\n"
            + bundle.main_pdf.full_text(max_chars=max_pdf_chars, exclude_references=True)
        )

    for spdf in bundle.supplement_pdfs[:3]:
        parts.append(
            f"\n=== SUPPLEMENT PDF ({spdf.rel_path}, {spdf.num_pages} pages) ===\n"
            + spdf.full_text(max_chars=12000, exclude_references=True)
        )

    if bundle.tabular_profiles:
        tab_lines = ["\n=== SUPPLIED TABULAR DATA PROFILES ==="]
        for prof in bundle.tabular_profiles[:15]:
            hdr_note = (
                f" | Header row index: {prof.header_row_index} "
                f"(pass header={prof.header_row_index} to pd.read_excel)"
                if prof.header_row_index > 0
                else ""
            )
            tab_lines.append(
                f"File: {prof.rel_path} | Sheet/Object: {prof.sheet_name} | "
                f"Shape: {prof.rows} rows x {prof.cols} cols | Missing cells: {prof.missing_cells}{hdr_note}\n"
                f"Columns: {prof.columns[:30]}\n"
                f"Numeric summary (subset): {json.dumps(dict(list(prof.numeric_summary.items())[:10]))}\n"
                f"Sample rows: {json.dumps(prof.sample_rows[:3])}"
            )
        parts.append("\n".join(tab_lines))

    if bundle.code_files:
        code_lines = ["\n=== SUPPLIED CODE FILES (with exact line numbers) ==="]
        for cf in bundle.code_files[:4]:
            code_lines.append(f"File: {cf.rel_path} ({cf.language})\n{cf.numbered_preview(180)}")
        parts.append("\n".join(code_lines))

    if bundle.text_files:
        doc_lines = ["\n=== SUPPLIED DOCUMENTATION / .Rd / README FILES ==="]
        for tf in bundle.text_files[:8]:
            if tf.rel_path.lower().endswith("license"):
                continue
            preview = "\n".join(tf.lines[:60])
            doc_lines.append(f"File: {tf.rel_path}\n{preview[:2000]}")
        parts.append("\n".join(doc_lines))

    if bundle.fetched_resource_notes:
        parts.append(
            "\n=== CITED RESOURCES RETRIEVED / CHECKED (RULE 5a-ii) ===\n"
            + "\n".join(f"- {note}" for note in bundle.fetched_resource_notes)
        )

    if det.anomalies or det.verified_facts or det.executed_logs:
        det_lines = ["\n=== DETERMINISTIC SANDBOX & ARITHMETIC CHECKS ==="]
        if det.anomalies:
            det_lines.append("DETECTED ANOMALIES:\n" + "\n".join(f"- {a}" for a in det.anomalies))
        if det.verified_facts:
            det_lines.append("VERIFIED DATA FACTS:\n" + "\n".join(f"- {v}" for v in det.verified_facts))
        for log in det.executed_logs:
            det_lines.append(
                f"Executed `{log.script_name}` ({log.origin}): status={log.status}\n"
                f"stdout: {log.stdout[:2000]}\nstderr: {log.stderr[:800]}"
            )
        parts.append("\n".join(det_lines))

    return "\n\n".join(parts)


def _extract_deterministic_claims(bundle: PaperBundle, max_claims: int = 8) -> list[MainClaim]:
    """Zero-cost deterministic fallback claim extractor grounded in exact PDF pages."""
    claims: list[MainClaim] = []
    if not bundle.main_pdf:
        return claims

    cues = (
        "significant",
        "associated",
        "sensitivity",
        "specificity",
        "auc",
        "c-statistic",
        "mutated",
        "increased",
        "decreased",
        "identified",
        "demonstrat",
        "predict",
        "p <",
        "p=",
        "%",
    )
    for page in bundle.main_pdf.pages:
        if page.section.lower() == "references":
            continue
        sents = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", page.text))
        for sent in sents:
            s = sent.strip()
            if len(s) < 55 or len(s) > 360:
                continue
            low = s.lower()
            if any(c in low for c in cues) and re.search(r"\d", s):
                quants = re.findall(r"\b\d+(?:\.\d+)?%?\b", s)[:6]
                claims.append(
                    MainClaim(
                        number=len(claims) + 1,
                        claim=s,
                        quantitative_values=quants,
                        source_citation=Citation(
                            paper_id=bundle.paper_id,
                            file=bundle.main_pdf.rel_path,
                            page=page.page,
                            location=f"Page {page.page}, {page.section}",
                            quote=trim_quote(s, 180),
                            verified=True,
                        ),
                    )
                )
                if len(claims) >= max_claims:
                    return claims
    return claims


def _script_outcomes(det: DeterministicAuditFindings) -> tuple[list[str], list[str]]:
    """Split sandbox logs into 'failed' (incl. anomalies) and 'could not be run' bullet items."""
    failed = list(det.anomalies)
    could_not_run: list[str] = []
    for log in det.executed_logs:
        if log.status in ("failed", "timeout", "blocked_unsafe"):
            failed.append(f"Script `{log.script_name}` ({log.origin}) -> {log.status}: {log.stderr[:220]}")
        elif log.status == "skipped":
            could_not_run.append(f"Script `{log.script_name}` skipped: {log.stderr}")
    return failed, could_not_run


def _no_claims_evidence_item(bundle: PaperBundle) -> EvidenceCheckItem:
    """Explicit rubric verdict when no main claim could be read from the supplied files."""
    if not bundle.main_pdf:
        reason = "no main paper PDF was found in the folder"
    elif not any(pg.text.strip() for pg in bundle.main_pdf.pages):
        reason = "the main PDF has no extractable text layer (scanned image or unreadable file)"
    else:
        reason = "no quantitative main claim could be located verbatim in the extracted text"
    detail = f" Parse warnings: {'; '.join(bundle.parse_warnings[:3])}" if bundle.parse_warnings else ""
    return EvidenceCheckItem(
        claim_number=1,
        claim="Main claims of the paper (not extractable from the supplied files).",
        verdict="Cannot be assessed",
        rationale=f"No claim can be checked because {reason}.{detail}",
        citations=[],
    )


def _evidence_renumbering(claims: list[MainClaim], evidence: list[EvidenceCheckItem]):
    """Map LLM evidence items onto the 1..n numbering the dossier gives the kept main claims.

    Claims are renumbered 1..n, so an LLM that numbered them 1, 3, 4 (or listed more than
    max_claims_per_paper) would otherwise attach verdicts to the wrong claim. Matching is by claim
    text first, then by the LLM's original number when every evidence number refers to a claim.
    """
    by_text = {normalize_text(mc.claim): idx for idx, mc in enumerate(claims, start=1)}
    by_number: dict[int, int] = {}
    for idx, mc in enumerate(claims, start=1):
        by_number.setdefault(mc.number, idx)
    numbers_known = all(ev.claim_number in by_number for ev in evidence)

    def renumber(ev: EvidenceCheckItem) -> int:
        text_idx = by_text.get(normalize_text(ev.claim))
        if text_idx is not None:
            return text_idx
        if numbers_known:
            return by_number[ev.claim_number]
        return ev.claim_number

    return renumber


def _unverified_source(bundle: PaperBundle) -> Citation:
    """Placeholder that is explicitly NOT a citation: the LLM's source failed verbatim checks."""
    return Citation(
        paper_id=bundle.paper_id,
        file="",
        location="Source not located verbatim in the supplied files (citation removed by CitationGuard)",
        verified=False,
    )


def _build_deterministic_dossier(
    bundle: PaperBundle,
    det: DeterministicAuditFindings,
    settings: AuditorSettings,
    elapsed_s: float,
) -> ReviewDossier:
    """Guaranteed, zero-cost, 100% citation-verified deterministic ReviewDossier."""
    claims = _extract_deterministic_claims(bundle, max_claims=settings.max_claims_per_paper)

    # Build concise <=150-word summary from Abstract / Page 1 (without duplicating leading title)
    raw_summary = f"Paper '{bundle.title}' ({bundle.paper_id}) was audited against its supplied files."
    if bundle.main_pdf and bundle.main_pdf.pages:
        p1 = re.sub(r"\s+", " ", bundle.main_pdf.pages[0].text).strip()
        title_norm = normalize_text(bundle.title)
        if p1 and title_norm and normalize_text(p1).startswith(title_norm):
            raw_summary = p1[:950]
        elif p1:
            raw_summary = f"{bundle.title}. {p1[:850]}"
    summary, word_count = enforce_word_limit(raw_summary, max_words=150)

    has_data = bool(bundle.tabular_profiles)
    has_code = bool(bundle.code_files)
    anomaly_text_blob = " ".join(det.anomalies).lower()

    evidence_checks: list[EvidenceCheckItem] = []
    for mc in claims:
        # An anomaly hits this claim only if its flagged span sits inside this exact sentence.
        claim_norm = normalize_text(mc.claim)
        hit_cites = [
            c
            for c in det.anomaly_citations
            if c.quote
            and c.file == mc.source_citation.file
            and c.page == mc.source_citation.page
            and normalize_text(c.quote) in claim_norm
        ]
        matching_anomalies = [a for a in det.anomalies if any(c.quote in a for c in hit_cites)]
        if hit_cites:
            verdict = "Contradicted"
            rationale = (
                "Deterministic arithmetic/statistical verification detected a discrepancy: "
                + "; ".join((matching_anomalies or [c.quote for c in hit_cites])[:2])
            )
            cites = [mc.source_citation, *hit_cites[:2]]
        elif has_data and any(
            q in json.dumps([p.numeric_summary for p in bundle.tabular_profiles[:6]])
            for q in mc.quantitative_values
        ):
            verdict = "Cannot be assessed"
            rationale = (
                "Partial check only: claim text and related tabular data were loaded in sandbox, "
                "but full statistical model replication requires executable domain-specific scripts."
            )
            cites = [mc.source_citation]
        elif not has_data and not has_code:
            verdict = "Cannot be assessed"
            rationale = (
                "No raw tabular datasets or executable analysis scripts were supplied in this folder "
                "to independently recompute this claim beyond the reported text."
            )
            cites = [mc.source_citation]
        else:
            verdict = "Cannot be assessed"
            rationale = (
                "Partial check only: source text verified verbatim and supplied tables were profiled, "
                "but full end-to-end statistical reproduction requires executable methods code."
            )
            cites = [mc.source_citation]

        evidence_checks.append(
            EvidenceCheckItem(
                claim_number=mc.number,
                claim=mc.claim,
                verdict=verdict,  # type: ignore[arg-type]
                rationale=rationale,
                citations=cites,
            )
        )

    if not evidence_checks:
        evidence_checks.append(_no_claims_evidence_item(bundle))

    failed_items, could_not_run = _script_outcomes(det)
    could_not_run.extend(bundle.parse_warnings)
    could_not_run.extend(bundle.fetched_resource_unavailable)
    if not has_code:
        could_not_run.append("No analysis scripts (.py, .R, .ipynb) were provided to re-execute.")
    if bundle.other_files:
        could_not_run.append(
            f"Non-tabular/binary files not executed directly: {', '.join(bundle.other_files[:6])}"
        )

    doc_problems = list(det.anomalies)
    supplied_failed = [
        lg for lg in det.executed_logs
        if lg.origin == "supplied_code"
        and not lg.script_name.startswith("fetched/")
        and lg.status in ("failed", "timeout", "blocked_unsafe")
    ]
    if "discrepancy" in anomaly_text_blob or "invalid" in anomaly_text_blob:
        decision = "Major revision"
        confidence = "Medium"
        rec_rationale = (
            "Deterministic checks flagged concrete numerical or statistical discrepancies in the "
            "reported manuscript/data that require author clarification and correction."
        )
    elif supplied_failed:
        decision = "Major revision"
        confidence = "Medium"
        rec_rationale = (
            "The authors' own analysis code did not run to completion in the offline sandbox "
            f"({', '.join(lg.script_name for lg in supplied_failed[:3])}), so reported results "
            "cannot be reproduced from the supplied materials."
        )
    elif not has_data and not has_code:
        decision = "Major revision"
        confidence = "Low"
        rec_rationale = (
            "Key quantitative claims could not be independently reproduced because neither raw data "
            "nor executable analysis scripts were supplied in the collection."
        )
    else:
        decision = "Minor revision"
        confidence = "Medium"
        rec_rationale = (
            "Supplied tabular data were loaded and verified without detected arithmetic anomalies, "
            "but executable code for full end-to-end reproduction was not supplied."
        )

    questions = [
        f"Regarding {bundle.paper_id}: can the authors provide full executable scripts mapping raw data to every reported table and figure?",
    ]
    for anom in det.anomalies[:3]:
        questions.append(f"Please clarify or correct the following detected issue: {anom}")

    verified_cites_count = sum(len(ev.citations) for ev in evidence_checks)
    assessed_claims = sum(1 for ev in evidence_checks if ev.citations)
    sandbox_passed = sum(1 for lg in det.executed_logs if lg.status == "passed")
    evr, cir = compute_evidence_value_per_resource(
        verified_claims=assessed_claims,
        verified_citations=verified_cites_count,
        stripped_citations=0,
        sandbox_passed=sandbox_passed,
        sandbox_total=len(det.executed_logs),
        total_tokens=0,
        llm_calls=0,
        estimated_cost_usd=0.0,
    )

    restricted_missing = [u for u in bundle.fetched_resource_unavailable if "[restricted]" in u]
    return ReviewDossier(
        paper_id=bundle.paper_id,
        title=bundle.title,
        summary=summary,
        summary_word_count=word_count,
        main_claims=claims,
        evidence_check=evidence_checks,
        data_and_code_check=DataCodeCheckResult(
            verified=list(dict.fromkeys([*bundle.fetched_resource_verified, *det.verified_facts])),
            failed=failed_items,
            could_not_run=list(dict.fromkeys(could_not_run)),
            executed_scripts=det.executed_logs,
        ),
        reporting_gaps=ReportingGaps(
            documented_problems=doc_problems,
            missing_information=list(dict.fromkeys([*det.missing_items, *restricted_missing])),
        ),
        questions_for_authors=questions,
        recommendation=Recommendation(
            decision=decision,  # type: ignore[arg-type]
            confidence=confidence,  # type: ignore[arg-type]
            rationale=rec_rationale,
        ),
        citation_integrity_rate=cir,
        evidence_value_per_resource=evr,
        runtime_seconds=round(elapsed_s, 3),
    )


async def audit_single_paper(
    bundle: PaperBundle,
    collection: CollectionBundle,
    gateway: HybridLLMGateway,
    settings: AuditorSettings,
    scripts_dir: Path,
) -> tuple[ReviewDossier, int]:
    """Audit one paper with deterministic checks + optional hybrid LLM reproduction & verification."""
    t0 = time.perf_counter()
    det = run_deterministic_paper_checks(bundle, timeout_seconds=settings.code_timeout_seconds)

    if det.reproduction_script:
        (scripts_dir / f"{bundle.paper_id}_data_profile.py").write_text(
            det.reproduction_script, encoding="utf-8"
        )

    # Fast path: deterministic offline mode, no live LLM keys, OR unreadable 0-text PDF with no data/code
    main_pdf_chars = (
        sum(len(pg.text.strip()) for pg in bundle.main_pdf.pages) if bundle.main_pdf else 0
    )
    has_only_unreadable_pdf = (
        main_pdf_chars < 40
        and not bundle.tabular_profiles
        and not bundle.code_files
        and not bundle.supplement_pdfs
    )
    if (
        (not gateway.has_live_llm("extraction") and not gateway.has_live_llm("verification"))
        or has_only_unreadable_pdf
    ):
        dossier = _build_deterministic_dossier(bundle, det, settings, time.perf_counter() - t0)
        verified_count = sum(len(ev.citations) for ev in dossier.evidence_check)
        return dossier, verified_count

    context_digest = _build_paper_context_digest(bundle, det)
    paper_tokens = 0
    paper_cost = 0.0

    # PASS 1 (extraction role, Claude Haiku by default): Extract main claims + synthesize targeted Python reproduction script
    plan_system = (
        "You are a rigorous scientific reproduction engineer. "
        "Using ONLY the supplied paper and local files (NEVER external knowledge), do two things:\n"
        "1) Extract up to 8 numbered main_claims with EXACT verbatim quotes (<=140 chars), exact file paths from "
        "SUPPLIED_FILES, and exact page numbers. CRITICAL QUOTE RULE: Copy `source_citation.quote` character-for-character "
        "from the raw PDF text below — NEVER rewrite symbols/subscripts/superscripts into LaTeX (`_`, `^`, `{}` or "
        "reconstructed Greek glyphs) and NEVER silently fix OCR typos inside `quote`; for equation-heavy or OCR-noisy "
        "passages, quote the cleanest verbatim prose/theorem substring exactly as extracted.\n"
        "2) If tabular data files (.xlsx, .xls, .csv, .tsv, .rda) are supplied, write a concise, self-contained "
        "Python verification script (`verification_python_script`) using pandas/numpy/scipy/rdata "
        "that loads the local relative file paths and RECOMPUTES key numbers (sample counts n, percentages, "
        "means/SDs, odds ratios, p-values, sensitivity/specificity, AUC, table totals, and checking whether "
        "any errors noted in supplied correction/erratum PDFs still appear in the supplied data tables) and "
        "prints a clear COMPUTED vs REPORTED comparison (<3500 chars).\n"
        "Engineering rules for `verification_python_script`:\n"
        "- For .xlsx/.xls files, use `pd.read_excel(..., sheet_name=..., header=<Header row index>, engine='calamine')` "
        "(default header=0 if not listed) using exact sheet names and Header row index from SUPPLIED TABULAR DATA PROFILES.\n"
        "- For .rda/.RData files, use `import rdata; conv = rdata.conversion.convert(rdata.parser.parse_file(path))`.\n"
        "- Wrap each independent verification block in `try: ... except Exception as e: print('CHECK_ERR:', e)` so one sheet quirk never aborts remaining checks.\n"
        "- Never use network libraries (requests/urllib/socket). Leave empty if no data files are supplied."
    )
    plan, usage1 = await gateway.structured_call(
        role="extraction",
        system_prompt=plan_system,
        user_prompt=context_digest,
        schema=ClaimAndCodePlan,
        max_tokens=12000,
    )
    paper_tokens += usage1.tokens
    paper_cost += usage1.cost_usd

    if plan is None:
        dossier = _build_deterministic_dossier(bundle, det, settings, time.perf_counter() - t0)
        return dossier, sum(len(ev.citations) for ev in dossier.evidence_check)

    # Execute synthesized verification script inside isolated sandbox!
    synth_stdout = ""
    if plan.verification_python_script.strip() and bundle.tabular_profiles:
        script_path = scripts_dir / f"{bundle.paper_id}_verify.py"
        script_path.write_text(plan.verification_python_script, encoding="utf-8")
        synth_log = run_python_script_in_sandbox(
            paper_folder=bundle.folder,
            script_code=plan.verification_python_script,
            script_name=f"{bundle.paper_id}_verify.py",
            origin="synthesized_verification",
            timeout_seconds=settings.code_timeout_seconds,
            extra_fetched_dir=bundle.fetched_dir,
        )
        det.executed_logs.append(synth_log)
        synth_stdout = (
            f"\n=== SYNTHESIZED REPRODUCTION SCRIPT OUTPUT ({synth_log.status}) ===\n"
            f"STDOUT:\n{synth_log.stdout[:4000]}\nSTDERR:\n{synth_log.stderr[:1500]}"
        )

    # PASS 2 (Claude Sonnet 5): Deep scientific audit, planted-error detection & verdict synthesis
    verify_system = (
        "You are an adversarial scientific peer reviewer for the AI Robotix Hackathon. "
        "Use ONLY the supplied folder files, any `fetched/...` files retrieved from public datasets/code "
        "explicitly cited by the paper itself (Rule 5a-ii), and sandbox computation outputs. "
        "ZERO third-party reviews, commentaries, or external web knowledge (Rule 5b).\n"
        "Strict Rubric Rules:\n"
        "1. `summary` MUST be 150 words or fewer.\n"
        "2. For every claim in `main_claims`, output an `evidence_check` entry with exact verdict: "
        "'Verified', 'Contradicted', or 'Cannot be assessed'.\n"
        "3. NEVER fabricate a citation: every Citation MUST specify an exact `paper_id`, `file` from "
        "SUPPLIED_FILES, `page` (or `sheet` / `line_start`), and concise verbatim `quote` (<=140 chars) copied "
        "character-for-character from the raw text (never rewrite math subscripts/superscripts into LaTeX `_`/`^`/`{}` "
        "and never silently fix OCR typos inside `quote`). "
        "When a claim is checked against a table, cite BOTH the PDF sentence and the table file "
        "(quote copied exactly from one row or header of that file).\n"
        "4. Flag planted errors: arithmetic mismatches, invalid p-values, code bugs, or discrepancies "
        "between computed sandbox values and paper-reported numbers -> verdict 'Contradicted'.\n"
        "5. If data/code needed to verify a claim are missing, restricted-access, incomplete, or could not run, "
        "verdict MUST be 'Cannot be assessed' (when only partial evidence is verified, state clearly in the "
        "rationale what was verified and what could not be checked).\n"
        "6. Keep `documented_problems` (actual errors/bugs/contradictions found) STRICTLY SEPARATE from "
        "`missing_information` (omitted data, controlled-access portals, code, sample details, or unreported methods).\n"
        "7. Keep rationales crisp (2-3 sentences each) so JSON is complete and fast. Provide concrete "
        "`questions_for_authors` citing exact locations, and a `recommendation` "
        "('Accept', 'Minor revision', 'Major revision', or 'Reject') with confidence ('High', 'Medium', 'Low')."
    )
    verify_user = (
        f"{context_digest}\n\n"
        f"=== EXTRACTED MAIN CLAIMS ===\n{json.dumps([c.model_dump() for c in plan.main_claims], indent=2)}\n"
        f"{synth_stdout}"
    )
    draft, usage2 = await gateway.structured_call(
        role="verification",
        system_prompt=verify_system,
        user_prompt=verify_user,
        schema=LLMReviewDraft,
        max_tokens=16000,
    )
    paper_tokens += usage2.tokens
    paper_cost += usage2.cost_usd

    if draft is None:
        dossier = _build_deterministic_dossier(bundle, det, settings, time.perf_counter() - t0)
        return dossier, sum(len(ev.citations) for ev in dossier.evidence_check)

    # PASS 3 (Hard Deterministic Citation & Rubric Guard — Unbypassable!)
    total_stripped = 0
    total_verified_cites = 0

    verified_claims: list[MainClaim] = []
    kept_claims = plan.main_claims[: settings.max_claims_per_paper]
    for idx, mc in enumerate(kept_claims, start=1):
        v_cites, st = filter_and_verify_citations([mc.source_citation], bundle, collection=collection)
        total_stripped += st
        if v_cites:
            verified_claims.append(mc.model_copy(update={"number": idx, "source_citation": v_cites[0]}))
            total_verified_cites += 1
        else:
            verified_claims.append(
                mc.model_copy(update={"number": idx, "source_citation": _unverified_source(bundle)})
            )

    verified_checks: list[EvidenceCheckItem] = []
    renumber = _evidence_renumbering(kept_claims, draft.evidence_check)
    for ev in draft.evidence_check:
        ev = ev.model_copy(update={"claim_number": renumber(ev)})
        v_cites, st = filter_and_verify_citations(ev.citations, bundle, collection=collection)
        total_stripped += st
        total_verified_cites += len(v_cites)
        verdict = ev.verdict
        rationale = ev.rationale
        if not v_cites and verdict == "Verified":
            verdict = "Cannot be assessed"
            rationale = (
                f"{rationale} [CitationGuard downgraded to 'Cannot be assessed': "
                "no citation passed verbatim verification against supplied files.]"
            )
        verified_checks.append(
            ev.model_copy(update={"verdict": verdict, "rationale": rationale, "citations": v_cites})
        )

    # Rubric: every listed main claim carries a verdict, even if the LLM skipped it.
    covered = {ev.claim_number for ev in verified_checks}
    for mc in verified_claims:
        if mc.number not in covered:
            verified_checks.append(
                EvidenceCheckItem(
                    claim_number=mc.number,
                    claim=mc.claim,
                    verdict="Cannot be assessed",
                    rationale="The verification pass returned no verdict for this claim.",
                    citations=[],
                )
            )

    if not verified_checks:
        verified_checks.append(_no_claims_evidence_item(bundle))

    summary, word_count = enforce_word_limit(draft.summary, max_words=150)

    # Merge deterministic anomalies so no caught planted error is ever lost
    restricted_missing = [u for u in bundle.fetched_resource_unavailable if "[restricted]" in u]
    documented_problems = list(dict.fromkeys([*det.anomalies, *draft.documented_problems]))
    missing_info = list(dict.fromkeys([*det.missing_items, *restricted_missing, *draft.missing_information]))
    data_verified = list(
        dict.fromkeys([*bundle.fetched_resource_verified, *det.verified_facts, *draft.data_verified])
    )
    det_failed, det_could_not_run = _script_outcomes(det)
    data_failed = list(dict.fromkeys([*det_failed, *draft.data_failed]))
    data_could_not_run = list(
        dict.fromkeys(
            [
                *det_could_not_run,
                *bundle.parse_warnings,
                *bundle.fetched_resource_unavailable,
                *draft.data_could_not_run,
            ]
        )
    )

    sandbox_passed = sum(1 for lg in det.executed_logs if lg.status == "passed")
    evr, cir = compute_evidence_value_per_resource(
        verified_claims=sum(1 for ev in verified_checks if ev.citations),
        verified_citations=total_verified_cites,
        stripped_citations=total_stripped,
        sandbox_passed=sandbox_passed,
        sandbox_total=len(det.executed_logs),
        total_tokens=paper_tokens,
        llm_calls=2,
        estimated_cost_usd=paper_cost,
    )

    dossier = ReviewDossier(
        paper_id=bundle.paper_id,
        title=bundle.title,
        summary=summary,
        summary_word_count=word_count,
        main_claims=verified_claims,
        evidence_check=verified_checks,
        data_and_code_check=DataCodeCheckResult(
            verified=data_verified,
            failed=data_failed,
            could_not_run=data_could_not_run,
            executed_scripts=det.executed_logs,
        ),
        reporting_gaps=ReportingGaps(
            documented_problems=documented_problems,
            missing_information=missing_info,
        ),
        questions_for_authors=draft.questions_for_authors,
        recommendation=draft.recommendation,
        stripped_unverified_citations=total_stripped,
        citation_integrity_rate=cir,
        evidence_value_per_resource=evr,
        runtime_seconds=round(time.perf_counter() - t0, 3),
        tokens_used=paper_tokens,
        estimated_cost_usd=round(paper_cost, 6),
    )
    return dossier, total_verified_cites


def _fetch_and_ingest_cited_resources(
    bundle: PaperBundle,
    staging_dir: Path,
    cfg: AuditorSettings,
    *,
    downloader: DownloaderFn | None = None,
) -> int:
    """Rule 5(a)(ii): identify & safely retrieve public datasets/code cited by `bundle.main_pdf`."""
    if not bundle.main_pdf:
        return 0
    if any(rel == "fetched" or rel.startswith("fetched/") for rel in bundle.file_hashes):
        bundle.parse_warnings.append(
            "Cited resources were not fetched: the supplied folder already contains a `fetched/` entry."
        )
        return 0
    # Files left by an earlier run (or a resource that failed this time) must never be indexed.
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    try:
        records = fetch_cited_resources_for_pdf(
            bundle.main_pdf,
            staging_dir,
            timeout_per_request_s=cfg.cited_resource_timeout_seconds,
            paper_budget_s=cfg.cited_resource_budget_seconds,
            downloader=downloader,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cited resource fetch failed for %s: %s", bundle.paper_id, exc)
        return 0

    fetched_ok = 0
    for rec in records:
        bundle.fetched_resource_notes.append(
            f"[{rec.status.upper()}] {rec.kind} `{rec.identifier}` (cited p.{rec.cited_page}): {rec.note}"
        )
        if rec.status == "fetched":
            fetched_ok += 1
            bundle.fetched_resource_verified.append(
                f"Retrieved cited {rec.kind} `{rec.identifier}` (p.{rec.cited_page}, Rule 5a-ii): "
                f"{len(rec.local_files)} file(s) staged under `fetched/`."
            )
        else:
            bundle.fetched_resource_unavailable.append(
                f"Cited {rec.kind} `{rec.identifier}` (p.{rec.cited_page}) [{rec.status}]: {rec.note}"
            )

    if fetched_ok > 0:
        ingest_fetched_files(bundle, staging_dir, max_pdf_pages=cfg.max_pdf_pages)
    return fetched_ok


async def audit_collection(
    collection_dir: Path,
    output_dir: Path,
    settings: AuditorSettings | None = None,
    *,
    resource_downloader: DownloaderFn | None = None,
) -> tuple[list[ReviewDossier], CollectionSummary, RunTelemetry]:
    """Run full reproducible audit over a scientific paper collection (Rule 5a-i/5a-ii, Rule 5b firewall)."""
    t_start = time.perf_counter()
    cfg = settings or AuditorSettings()
    gateway = HybridLLMGateway(cfg)

    collection = load_collection(collection_dir, max_pdf_pages=cfg.max_pdf_pages)
    output_dir.mkdir(parents=True, exist_ok=True)
    dossiers_dir = output_dir / "dossiers"
    scripts_dir = output_dir / "reproduction_scripts"
    dossiers_dir.mkdir(parents=True, exist_ok=True)
    scripts_dir.mkdir(parents=True, exist_ok=True)

    fetch_enabled = cfg.should_fetch_cited_resources()
    total_resources_fetched = 0
    if fetch_enabled and collection.papers:
        fetched_root = output_dir / "_fetched_resources"
        max_fetch_workers = min(4, max(1, len(collection.papers)))
        with ThreadPoolExecutor(max_workers=max_fetch_workers) as pool:
            fetched_counts = list(
                pool.map(
                    lambda b: _fetch_and_ingest_cited_resources(
                        b,
                        fetched_root / b.paper_id,
                        cfg,
                        downloader=resource_downloader,
                    ),
                    collection.papers,
                )
            )
        total_resources_fetched = sum(fetched_counts)

    sem = asyncio.Semaphore(cfg.max_concurrency)

    async def _run_with_guarantee(bundle: PaperBundle) -> tuple[ReviewDossier, int]:
        async with sem:
            try:
                return await audit_single_paper(bundle, collection, gateway, cfg, scripts_dir)
            except Exception as exc:  # noqa: BLE001  # pragma: no cover - guarantees zero missing dossiers!
                logger.error("Fallback deterministic dossier triggered for %s: %s", bundle.paper_id, exc)
                det = run_deterministic_paper_checks(bundle, timeout_seconds=cfg.code_timeout_seconds)
                fallback = _build_deterministic_dossier(bundle, det, cfg, 0.1)
                return fallback, sum(len(ev.citations) for ev in fallback.evidence_check)

    results = await asyncio.gather(*(_run_with_guarantee(p) for p in collection.papers))
    dossiers = [r[0] for r in results]
    total_verified_cites = sum(r[1] for r in results)
    total_stripped_cites = sum(d.stripped_unverified_citations for d in dossiers)

    # Write 1 Markdown + 1 JSON dossier per paper (100% guaranteed coverage!)
    for d in dossiers:
        (dossiers_dir / f"{d.paper_id}_dossier.md").write_text(
            render_dossier_markdown(d), encoding="utf-8"
        )
        (dossiers_dir / f"{d.paper_id}_dossier.json").write_text(
            d.model_dump_json(indent=2), encoding="utf-8"
        )

    # Cross-paper collection summary (deterministic shared-data + conflict detection + optional Claude pass)
    shared_clusters = detect_shared_data_studies(collection)
    conflicts = detect_deterministic_conflicts(dossiers)
    overview_notes = (
        f"Audited {len(dossiers)} papers in '{collection.name}' with third-party web search strictly disabled (Rule 5b)"
        + (
            f" and Rule 5(a)(ii) cited-resource retrieval enabled ({total_resources_fetched} resource(s) fetched)."
            if fetch_enabled
            else "."
        )
    )
    further_evidence = [
        "Supply raw anonymized data tables and executable scripts for all papers with 'Cannot be assessed' claims.",
        "Provide independent external cohort replication where claims rely on a single cohort or sample.",
    ]

    if gateway.has_live_llm("collection") and len(dossiers) >= 2:
        digest = [
            {
                "paper_id": d.paper_id,
                "title": d.title,
                "summary": d.summary,
                "claims": [
                    {
                        "n": c.number,
                        "claim": c.claim,
                        "file": c.source_citation.file,
                        "page": c.source_citation.page,
                    }
                    for c in d.main_claims[:6]
                ],
                "verdicts": [
                    {"n": e.claim_number, "verdict": e.verdict, "rationale": e.rationale[:180]}
                    for e in d.evidence_check[:6]
                ],
                "gaps": d.reporting_gaps.model_dump(),
            }
            for d in dossiers
        ]
        coll_res, _ = await gateway.structured_call(
            role="collection",
            system_prompt=(
                "Synthesize a cross-paper Collection Summary using ONLY the supplied dossiers. "
                "In `conflicting_findings`, ONLY list genuine conflicts between TWO DISTINCT papers "
                "(paper_a != paper_b) with exact verified paper_id, file, page citations. "
                "If no two distinct papers contradict each other, return `conflicting_findings: []` "
                "and summarize any within-paper discrepancies inside `overview_notes`. "
                "Also list concrete `further_evidence_needed`."
            ),
            user_prompt=json.dumps(
                {
                    "dossiers": digest,
                    "detected_shared_data": [s.model_dump() for s in shared_clusters],
                },
                ensure_ascii=False,
            ),
            schema=LLMCollectionReview,
            max_tokens=8192,
        )
        if coll_res:
            overview_notes = coll_res.overview_notes
            further_evidence = coll_res.further_evidence_needed or further_evidence
            # Verify every cross-paper conflict citation deterministically (and enforce paper_a != paper_b)!
            llm_conflicts: list[ConflictItem] = []
            papers_by_id = {p.paper_id.lower(): p for p in collection.papers}
            for cf in coll_res.conflicting_findings:
                pa = papers_by_id.get(cf.paper_a.strip().lower())
                pb = papers_by_id.get(cf.paper_b.strip().lower())
                if pa is None or pb is None or pa is pb:
                    # A conflict naming a paper that is not in the collection is itself fabricated.
                    total_stripped_cites += len(cf.citations)
                    continue
                valid_cites: list[Citation] = []
                for c in cf.citations:
                    target = papers_by_id.get(c.paper_id.strip().lower())
                    if target is not pa and target is not pb:
                        total_stripped_cites += 1  # evidence from a third or unknown paper
                        continue
                    vc, st = filter_and_verify_citations(
                        [c.model_copy(update={"paper_id": target.paper_id})], target, collection=collection
                    )
                    total_stripped_cites += st
                    valid_cites.extend(vc)
                if not valid_cites:
                    continue  # no verbatim evidence survived: the deterministic detector covers the pair
                llm_conflicts.append(
                    cf.model_copy(update={"paper_a": pa.paper_id, "paper_b": pb.paper_id, "citations": valid_cites})
                )
            conflicts = merge_cross_paper_conflicts(conflicts, llm_conflicts)
        else:
            conflicts = merge_cross_paper_conflicts(conflicts, [])
    else:
        conflicts = merge_cross_paper_conflicts(conflicts, [])

    summary = CollectionSummary(
        collection_name=collection.name,
        total_papers=len(collection.papers),
        dossiers_completed=len(dossiers),
        conflicting_findings=conflicts,
        shared_data_studies=shared_clusters,
        further_evidence_needed=further_evidence,
        overview_notes=overview_notes,
    )

    per_paper_metrics = [
        {
            "paper_id": d.paper_id,
            "claims": len(d.main_claims),
            "verdicts": dict(Counter(e.verdict for e in d.evidence_check)),
            "recommendation": d.recommendation.decision,
            "confidence": d.recommendation.confidence,
            "evr": d.evidence_value_per_resource,
            "citation_integrity_rate": d.citation_integrity_rate,
            "runtime_s": d.runtime_seconds,
            "tokens": d.tokens_used,
            "cost_usd": d.estimated_cost_usd,
            "stripped_citations": d.stripped_unverified_citations,
        }
        for d in dossiers
    ]
    total_claims = sum(len(d.evidence_check) for d in dossiers)
    total_sb_pass = sum(
        sum(1 for lg in d.data_and_code_check.executed_scripts if lg.status == "passed")
        for d in dossiers
    )
    total_sb_all = sum(len(d.data_and_code_check.executed_scripts) for d in dossiers)
    total_llm_calls = (2 * len(dossiers) + (1 if len(dossiers) >= 2 else 0)) if gateway.models_used else 0
    collection_evr, collection_cir = compute_evidence_value_per_resource(
        verified_claims=total_claims,
        verified_citations=total_verified_cites,
        stripped_citations=total_stripped_cites,
        sandbox_passed=total_sb_pass,
        sandbox_total=total_sb_all,
        total_tokens=gateway.total_tokens,
        llm_calls=total_llm_calls,
        estimated_cost_usd=gateway.total_cost_usd,
    )
    avg_evr = round(
        sum(d.evidence_value_per_resource for d in dossiers) / max(1, len(dossiers)), 4
    )

    telemetry = RunTelemetry(
        collection_path=str(collection_dir),
        output_path=str(output_dir),
        mode=cfg.auditor_mode,
        external_retrieval_enabled=False,
        cited_resource_fetch_enabled=fetch_enabled,
        cited_resources_fetched=total_resources_fetched,
        models_configured={
            "extraction": cfg.extraction_model,
            "codegen": cfg.codegen_model,
            "verification": cfg.verification_model,
            "collection": cfg.collection_model,
        },
        models_actually_used=sorted(gateway.models_used) or ["deterministic-local-v1"],
        total_papers=len(collection.papers),
        dossiers_generated=len(dossiers),
        total_runtime_seconds=round(time.perf_counter() - t_start, 3),
        total_tokens=gateway.total_tokens,
        estimated_cost_usd=round(gateway.total_cost_usd, 6),
        total_citations_verified=total_verified_cites,
        total_citations_stripped=total_stripped_cites,
        citation_integrity_rate=collection_cir,
        avg_evidence_value_per_resource=avg_evr,
        collection_evr=collection_evr,
        per_paper_metrics=per_paper_metrics,
    )

    (output_dir / "COLLECTION_SUMMARY.md").write_text(
        render_collection_summary_markdown(summary, telemetry), encoding="utf-8"
    )
    (output_dir / "COLLECTION_SUMMARY.json").write_text(
        summary.model_dump_json(indent=2), encoding="utf-8"
    )
    (output_dir / "RUN_TELEMETRY.json").write_text(
        telemetry.model_dump_json(indent=2), encoding="utf-8"
    )
    return dossiers, summary, telemetry
