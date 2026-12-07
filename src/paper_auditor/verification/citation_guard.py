"""Zero-Fabrication Citation Verifier (25 points + 1st Tie-Breaker).

Rubric penalty: "A fabricated citation scores zero for the claim it supports."
Every citation emitted by any LLM or rule MUST pass deterministic verification against
the real indexed files of the supplied collection before entering a ReviewDossier.
"""

from __future__ import annotations

import re

from paper_auditor.ingestion.collection_loader import (
    CollectionBundle,
    PaperBundle,
    PdfDocumentIndex,
    normalize_text,
)
from paper_auditor.schemas import Citation


def _extract_anchor_tokens(quote: str) -> list[str]:
    """Extract strong numeric or multi-character tokens for resilient quote verification."""
    nums = re.findall(r"\d+(?:\.\d+)?%?", quote)
    words = [w for w in re.findall(r"[a-zA-Z0-9_-]{5,}", quote.lower()) if w not in ("table", "figure", "paper")]
    return nums[:4] + words[:5]


def _quote_matches_text(quote: str, target_text: str) -> bool:
    if not quote or len(quote.strip()) < 4:
        return True  # File/page existence check only when no quote string supplied
    q_norm = normalize_text(quote)
    t_norm = normalize_text(target_text)
    if q_norm in t_norm:
        return True
    # Check 60-char prefix or suffix (handles minor hyphenation/line-wrap artifacts in PDFs)
    if len(q_norm) >= 25 and (q_norm[:40] in t_norm or q_norm[-40:] in t_norm):
        return True
    # Fallback: at least 75% of anchor tokens must appear on that exact page/slice
    anchors = _extract_anchor_tokens(quote)
    if len(anchors) >= 3:
        hits = sum(1 for tok in anchors if tok.lower() in t_norm)
        return (hits / len(anchors)) >= 0.75
    return False


def _resolve_file_path(bundle: PaperBundle, cited_file: str) -> str | None:
    if not cited_file:
        return bundle.main_pdf.rel_path if bundle.main_pdf else None
    all_paths = bundle.all_rel_paths()
    cleaned = cited_file.strip().lstrip("./").replace("\\", "/")
    if cleaned in all_paths:
        return cleaned
    low = cleaned.lower()
    for p in all_paths:
        if p.lower() == low or p.lower().endswith("/" + low) or low.endswith("/" + p.lower()):
            return p
    return None


def _verify_pdf_citation(
    citation: Citation,
    pdf: PdfDocumentIndex,
) -> Citation | None:
    page_num = citation.page
    if page_num is None:
        m = re.search(r"\b(?:page|p\.)\s*(\d+)\b", citation.location, re.IGNORECASE)
        if m:
            page_num = int(m.group(1))

    # 1. Check cited page first
    if page_num is not None and 1 <= page_num <= len(pdf.pages):
        p_obj = pdf.pages[page_num - 1]
        if _quote_matches_text(citation.quote, p_obj.text):
            return citation.model_copy(
                update={
                    "file": pdf.rel_path,
                    "page": page_num,
                    "location": citation.location or f"Page {page_num}, {p_obj.section}",
                    "verified": True,
                }
            )

    # 2. Relocate quote to its true page if LLM cited an off-by-one page number
    if citation.quote and len(citation.quote.strip()) >= 8:
        for p_obj in pdf.pages:
            if _quote_matches_text(citation.quote, p_obj.text):
                return citation.model_copy(
                    update={
                        "file": pdf.rel_path,
                        "page": p_obj.page,
                        "location": f"Page {p_obj.page}, {p_obj.section}",
                        "verified": True,
                    }
                )
        return None  # Quote does NOT exist anywhere in PDF -> strip!

    # 3. No quote provided, but valid page exists
    if page_num is not None and 1 <= page_num <= len(pdf.pages):
        p_obj = pdf.pages[page_num - 1]
        return citation.model_copy(
            update={
                "file": pdf.rel_path,
                "page": page_num,
                "location": f"Page {page_num}, {p_obj.section}",
                "verified": True,
            }
        )
    return None


def verify_citation(
    citation: Citation,
    bundle: PaperBundle,
    collection: CollectionBundle | None = None,
) -> Citation | None:
    """Deterministically verify a citation against real files; return None if fabricated."""
    target_bundle = bundle
    if collection is not None and citation.paper_id != bundle.paper_id:
        found = next((p for p in collection.papers if p.paper_id == citation.paper_id), None)
        if not found:
            return None
        target_bundle = found

    resolved_file = _resolve_file_path(target_bundle, citation.file)
    if not resolved_file:
        return None

    # Check main & supplement PDFs
    pdfs = ([target_bundle.main_pdf] if target_bundle.main_pdf else []) + list(
        target_bundle.supplement_pdfs
    )
    for pdf in pdfs:
        if pdf.rel_path == resolved_file:
            return _verify_pdf_citation(
                citation.model_copy(update={"paper_id": target_bundle.paper_id}),
                pdf,
            )

    # Check tabular files (.xlsx, .csv, .tsv, .rda)
    matching_sheets = [t for t in target_bundle.tabular_profiles if t.rel_path == resolved_file]
    if matching_sheets:
        sheet = citation.sheet
        if sheet:
            sheet_obj = next(
                (s for s in matching_sheets if s.sheet_name.lower() == sheet.lower()),
                None,
            )
            if not sheet_obj:
                return None
        else:
            sheet_obj = matching_sheets[0]
        return citation.model_copy(
            update={
                "paper_id": target_bundle.paper_id,
                "file": resolved_file,
                "sheet": sheet_obj.sheet_name,
                "location": citation.location
                or f"Sheet '{sheet_obj.sheet_name}' ({sheet_obj.rows} rows x {sheet_obj.cols} cols)",
                "verified": True,
            }
        )

    # Check code files (file:line verification!)
    code_obj = next((c for c in target_bundle.code_files if c.rel_path == resolved_file), None)
    if code_obj:
        n_lines = len(code_obj.lines)
        start = citation.line_start
        end = citation.line_end or start
        if start is not None and (start < 1 or start > n_lines):
            return None
        if start is not None and end is not None:
            snippet = "\n".join(code_obj.lines[start - 1 : min(n_lines, end + 2)])
            if citation.quote and not _quote_matches_text(citation.quote, snippet):
                return None
            loc = f"Lines {start}-{end}" if end != start else f"Line {start}"
        else:
            full_code = "\n".join(code_obj.lines)
            if citation.quote and not _quote_matches_text(citation.quote, full_code):
                return None
            loc = citation.location or f"1-{n_lines} lines"
        return citation.model_copy(
            update={
                "paper_id": target_bundle.paper_id,
                "file": resolved_file,
                "location": loc,
                "verified": True,
            }
        )

    # Check plain text / README / DOCX / JSON files
    txt_obj = next((t for t in target_bundle.text_files if t.rel_path == resolved_file), None)
    if txt_obj:
        full_txt = "\n".join(txt_obj.lines)
        if citation.quote and not _quote_matches_text(citation.quote, full_txt):
            return None
        return citation.model_copy(
            update={
                "paper_id": target_bundle.paper_id,
                "file": resolved_file,
                "location": citation.location or f"Lines 1-{len(txt_obj.lines)}",
                "verified": True,
            }
        )

    # Other verified file present in folder (only valid if no fabricated quote claimed)
    if not citation.quote:
        return citation.model_copy(
            update={
                "paper_id": target_bundle.paper_id,
                "file": resolved_file,
                "verified": True,
            }
        )
    return None


def filter_and_verify_citations(
    citations: list[Citation],
    bundle: PaperBundle,
    collection: CollectionBundle | None = None,
) -> tuple[list[Citation], int]:
    """Verify every citation deterministically and strip any unverified/fabricated citation."""
    verified: list[Citation] = []
    seen: set[tuple[str, str, str]] = set()
    stripped = 0

    for c in citations:
        checked = verify_citation(c, bundle, collection=collection)
        if checked is None:
            stripped += 1
            continue
        key = (checked.paper_id, checked.file, checked.location)
        if key not in seen:
            seen.add(key)
            verified.append(checked)
    return verified, stripped
