"""Zero-Fabrication Citation Verifier (25 points + 1st Tie-Breaker).

Rubric penalty: "A fabricated citation scores zero for the claim it supports."
Every citation emitted by any LLM or rule MUST pass deterministic verification against
the real indexed files of the supplied collection before entering a ReviewDossier.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata

import pandas as pd

from paper_auditor.ingestion.collection_loader import (
    CollectionBundle,
    PaperBundle,
    PdfDocumentIndex,
    normalize_text,
)
from paper_auditor.schemas import Citation

_PUNCT_MAP = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u00a0": " ",
        "\u00ad": "",
    }
)
_ELLIPSIS_RE = re.compile(r"\s*(?:\.\.\.|\u2026|\[\.\.\.\])\s*")
MIN_QUOTE_ALNUM = 4
_LOST_GLYPH_RE = re.compile(r"(?<=[a-z])[?\ufffd](?=[a-z])")
_LIGATURES = ("ffi", "ffl", "ff", "fi", "fl")
# Ligatures live in words: never strip "ff"/"fi" touching a digit ("A12FFI34").
_LIGATURE_RE = re.compile(rf"(?<![0-9])(?:{'|'.join(_LIGATURES)})(?![0-9])")


# Placeholder for a line-break hyphen between words: "downregu-\nlated" (split word) and
# "rank-\nsum" (real compound) look identical, so it matches as joined OR as a token break.
_HYPHEN_BREAK = "\x00"



def _split_variants(lig: str) -> list[str]:
    """Ligature letters with a line-break hyphen in at least one gap ("f\x00f", "f\x00fi", ...)."""
    out = [lig[0]]
    for ch in lig[1:]:
        out = [v + sep + ch for v in out for sep in ("", _HYPHEN_BREAK)]
    return [v for v in out if _HYPHEN_BREAK in v]


# Optional skip of a ligature a line-break hyphen split ("ef-\nfect"), when glyph loss forces stripping.
_BROKEN_LIGATURE_SKIP = (
    rf"(?:(?<![0-9])(?:{'|'.join(v for lig in _LIGATURES for v in _split_variants(lig))})(?![0-9]))?"
)


def _canonical(text: str) -> str:
    """NFKC (ligatures), unified quotes/dashes, ambiguous line-break hyphens, collapsed spaces."""
    t = unicodedata.normalize("NFKC", text).translate(_PUNCT_MAP).replace(_HYPHEN_BREAK, " ")
    # Between two digits the hyphen is a range ("12-\n15"), never a split number.
    t = re.sub(r"(?<=\d)-[ \t]*\n[ \t]*(?=\d)", "-", t)
    t = re.sub(r"(\w)-[ \t]*\n[ \t]*(\w)", rf"\1{_HYPHEN_BREAK}\2", t)
    # A number ending a line ("n = 12.\n2 Methods") is not a decimal split across lines.
    t = re.sub(r"(?<=\d)\.[ \t]*\n", " .\n", t)
    return normalize_text(t)


_NUMERIC_MARKS = (
    (re.compile(r"(?<=\d)\. ?(?=\d)"), "d"),
    # PDF superscripts lose the caret ("10\u22125"): "10^-5" reads like "10-5", "10^5" never does.
    (re.compile(r"(?<=\d) ?\^ ?-(?=\d)"), " r "),
    (re.compile(r"\^"), " e "),
    # A dash between digits (range or lost exponent) is kept: "0.79-0.98" is not "0.79, 0.98".
    (re.compile(r"(?<=\d)-(?=\.?\d)"), " r "),
    (re.compile(r"(?<![0-9a-z])-(?=\.?\d)"), "m"),
    (re.compile(r"[\u2264\u2a7d]|<="), " le "),
    (re.compile(r"[\u2265\u2a7e]|>="), " ge "),
    (re.compile(r"\u2260|!="), " ne "),
    (re.compile(r"<"), " lt "),
    (re.compile(r">"), " gt "),
    (re.compile(r"="), " eq "),
    (re.compile(r"\u00b1"), " pm "),
    (re.compile(r"%"), " pc "),
)


def _tokens(text: str) -> str:
    """Space-separated alphanumeric tokens; keeps marks that change a number's meaning (1.25 vs 1, 25; <; -)."""
    for pattern, repl in _NUMERIC_MARKS:
        text = pattern.sub(repl, text)
    text = re.sub(rf"[^0-9a-z{_HYPHEN_BREAK}]+", " ", text)
    return re.sub(rf" ?{_HYPHEN_BREAK}+ ?", lambda m: m.group(0) if m.group(0) == _HYPHEN_BREAK else " ", text).strip()


def trim_quote(text: str, limit: int) -> str:
    """Cut a quote at a word boundary so it still matches the source on whole tokens."""
    if len(text) <= limit:
        return text
    cut = text[: limit + 1].rsplit(None, 1)[0]
    return cut if cut else text[:limit]


def _has_quote(quote: str) -> bool:
    return len(_tokens(_canonical(quote or "")).replace(" ", "").replace(_HYPHEN_BREAK, "")) >= MIN_QUOTE_ALNUM


def _hyphen_break_pattern(ch: str) -> str:
    if ch == " ":
        return f"[ {_HYPHEN_BREAK}]"
    if ch == _HYPHEN_BREAK:
        return f"[ {_HYPHEN_BREAK}]?"
    return re.escape(ch) + f"{_HYPHEN_BREAK}?"


def _segment_span(seg_tokens: str, padded_target: str, start: int, skip: str = "") -> tuple[int, int] | None:
    """(start, end) offsets of the segment matched on whole-token boundaries, or None if absent."""
    if not seg_tokens:
        return start, start
    if _HYPHEN_BREAK not in padded_target and _HYPHEN_BREAK not in seg_tokens:
        idx = padded_target.find(f" {seg_tokens} ", start)
        return None if idx < 0 else (idx, idx + len(seg_tokens) + 1)
    # Each line-break hyphen may be skipped (split word) or read as a token break (compound word).
    body = "".join(_hyphen_break_pattern(ch) + skip for ch in seg_tokens)
    m = re.compile(f" {skip}{body} ").search(padded_target, start)
    return None if m is None else (m.start(), m.end() - 1)


def _segment_found(seg_tokens: str, padded_target: str, start: int, skip: str = "") -> int:
    """End offset of the segment matched on whole-token boundaries, or -1 if absent."""
    span = _segment_span(seg_tokens, padded_target, start, skip)
    return -1 if span is None else span[1]


# A quote may not drop a negation: neither through an ellipsis gap nor by starting right after it
# ("did not reduce mortality" can't be quoted as "did ... reduce mortality" or "reduce mortality").
_NEGATIONS = frozenset(
    {
        "not", "no", "never", "none", "neither", "nor", "without", "cannot", "nonsignificant",
        "didn", "doesn", "don", "isn", "wasn", "weren", "aren", "hasn", "haven", "hadn", "won",
        "wouldn", "shouldn", "couldn", "can",
    }
)


def _drops_negation(gap: str, *, before_only: bool) -> bool:
    words = gap.replace(_HYPHEN_BREAK, " ").split()
    if before_only:
        words = words[-1:]
    for i, word in enumerate(words):
        if word == "can" and words[i + 1 : i + 2] != ["t"]:
            continue  # only "can't", not "can"
        if word in _NEGATIONS:
            return True
    return False


def _quote_matches_text(quote: str, target_text: str) -> bool:
    """Verbatim match only: every token of the quote must appear in order, on token boundaries.

    Tolerated: case, whitespace/punctuation between tokens, ligatures, curly quotes, dash variants,
    PDF line-break hyphenation, and explicit ellipses ("...") between verbatim segments.
    """
    q_canon = _canonical(quote or "")
    t_canon = _canonical(target_text)
    if not _tokens(q_canon):
        return False
    if not _has_quote(quote):
        return _segment_found(_tokens(q_canon), f" {_tokens(t_canon)} ", 0) >= 0
    if _segments_in_order(q_canon, _tokens(t_canon)):
        return True
    if _LOST_GLYPH_RE.search(t_canon):
        # Ligature glyphs the PDF font could not map (e.g. "classi?cation" for "classification").
        lossy_t = _LIGATURE_RE.sub("", _tokens(_LOST_GLYPH_RE.sub("", t_canon)))
        return _segments_in_order(
            q_canon, lossy_t, lambda seg: _LIGATURE_RE.sub("", seg), skip=_BROKEN_LIGATURE_SKIP
        )
    return False


def _code_segment_re(seg: str) -> re.Pattern[str]:
    """Exact segment that cannot end or start inside an identifier or number ("alpha = 0.0" in "0.05")."""
    head = r"(?<![\w.])" if seg[0].isdigit() else (r"(?<!\w)" if seg[0].isalpha() or seg[0] == "_" else "")
    tail = r"(?![\w]|\.\d)" if seg[-1].isdigit() else (r"(?!\w)" if seg[-1].isalnum() or seg[-1] == "_" else "")
    return re.compile(head + re.escape(seg) + tail)


def _code_quote_matches(quote: str, code: str) -> bool:
    """Code is quoted exactly (operators and punctuation included); only whitespace runs are collapsed."""
    pos = 0
    flat = " ".join(code.split())
    segments = [" ".join(seg.split()) for seg in _ELLIPSIS_RE.split(quote or "")]
    if not any(segments):
        return False
    for seg in segments:
        if not seg:
            continue
        m = _code_segment_re(seg).search(flat, pos)
        if m is None:
            return False
        pos = m.end()
    return True


def _segments_in_order(q_canon: str, t_tokens: str, transform=lambda seg: seg, skip: str = "") -> bool:
    padded = f" {t_tokens} "
    pos = 0
    for idx, segment in enumerate(_ELLIPSIS_RE.split(q_canon)):
        seg_tokens = transform(_tokens(segment))
        search_from = pos
        while True:
            span = _segment_span(seg_tokens, padded, search_from, skip)
            if span is None:
                return False
            if not seg_tokens:
                break
            gap = padded[pos : span[0]] if idx > 0 else padded[max(0, span[0] - 40) : span[0]]
            if not _drops_negation(gap, before_only=idx == 0):
                break
            search_from = span[0] + 1
        pos = span[1]
    return True


def _table_search_text(sheets: list) -> str:
    parts: list[str] = []
    for sh in sheets:
        parts.append(sh.sheet_name)
        parts.extend(str(c) for c in sh.columns)
        for row in sh.sample_rows:
            parts.append(" ".join(f"{k} {v}" for k, v in row.items()))
            parts.append(" ".join(str(v) for v in row.values()))
        for col, stats in sh.numeric_summary.items():
            parts.append(f"{col} " + " ".join(f"{k} {v}" for k, v in stats.items()))
        parts.extend(sorted(sh.id_tokens))
    return "\n".join(parts)


RAW_TABLE_MAX_BYTES = 256 * 1024
RAW_SHEET_MAX_ROWS = 200


def _cell_text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _raw_table_rows(bundle: PaperBundle, rel_path: str, sheet_name: str = "") -> list[str]:
    """Rows of a small CSV/TSV or Excel sheet, so rows beyond the indexed sample stay quotable."""
    path = bundle.resolve_local_path(rel_path)
    ext = path.suffix.lower()
    if ext not in (".csv", ".tsv", ".xlsx", ".xls") or not path.is_file():
        return []
    if path.stat().st_size > RAW_TABLE_MAX_BYTES:
        return []
    if ext in (".csv", ".tsv"):
        raw_bytes = path.read_bytes()
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            text = raw_bytes.decode("latin-1")  # same fallback as ingestion (Excel-exported CSVs)
        # csv.reader keeps quoted multi-line cells inside their row; sniff the delimiter like the loader does.
        delimiter = "\t" if ext == ".tsv" else ","
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
        except csv.Error:
            pass
        return [",".join(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    try:
        raw = pd.read_excel(
            path, sheet_name=sheet_name, header=None, nrows=RAW_SHEET_MAX_ROWS + 1, engine="calamine",
            keep_default_na=False,
        )
    except Exception:  # noqa: BLE001
        return []
    if len(raw) > RAW_SHEET_MAX_ROWS:
        return []
    return [
        ",".join(_cell_text(v) for v in row if not pd.isna(v) and v != "") for row in raw.itertuples(index=False)
    ]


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
        if _has_quote(citation.quote) and _quote_matches_text(citation.quote, p_obj.text):
            return citation.model_copy(
                update={
                    "file": pdf.rel_path,
                    "page": page_num,
                    "location": f"Page {page_num}, {p_obj.section}",
                    "verified": True,
                }
            )

    # 2. Relocate quote to its true page if LLM cited an off-by-one page number
    if _has_quote(citation.quote):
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
    if not citation.quote.strip() and page_num is not None and 1 <= page_num <= len(pdf.pages):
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
    if citation.quote and not citation.quote.strip():
        citation = citation.model_copy(update={"quote": ""})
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
        # The location is always rebuilt from what was verified: free LLM text ("row 12: HR 0.55")
        # would otherwise ride along inside a citation marked verified.
        location = f"Sheet '{sheet_obj.sheet_name}' ({sheet_obj.rows} rows x {sheet_obj.cols} cols)"
        # Indexed profile first, then the raw text of small CSV/TSV files and Excel sheets.
        if citation.quote and not _quote_matches_text(citation.quote, _table_search_text([sheet_obj])):
            rows = _raw_table_rows(target_bundle, resolved_file, sheet_obj.sheet_name)
            row_no = next(
                (i for i, row in enumerate(rows, start=1) if _quote_matches_text(citation.quote, row)), None
            )
            if row_no is None:
                return None
            location += f", raw row {row_no}"
        return citation.model_copy(
            update={
                "paper_id": target_bundle.paper_id,
                "file": resolved_file,
                "sheet": sheet_obj.sheet_name,
                "location": location,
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
        if start is not None and end is not None and (end < start or end > n_lines):
            return None
        if start is not None and end is not None:
            snippet = "\n".join(code_obj.lines[start - 1 : end])
            if citation.quote and not _code_quote_matches(citation.quote, snippet):
                return None
            loc = f"Lines {start}-{end}" if end != start else f"Line {start}"
        else:
            full_code = "\n".join(code_obj.lines)
            if citation.quote and not _code_quote_matches(citation.quote, full_code):
                return None
            loc = f"Lines 1-{n_lines}"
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
                "location": f"Lines 1-{len(txt_obj.lines)}",
                "verified": True,
            }
        )

    # Other verified file present in folder (only valid if no fabricated quote claimed)
    if not citation.quote:
        return citation.model_copy(
            update={
                "paper_id": target_bundle.paper_id,
                "file": resolved_file,
                "location": "File present in the collection (content not text-indexed)",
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
    seen: set[tuple[str, str, str, str]] = set()
    stripped = 0

    for c in citations:
        checked = verify_citation(c, bundle, collection=collection)
        if checked is None:
            stripped += 1
            continue
        key = (checked.paper_id, checked.file, checked.location, normalize_text(checked.quote))
        if key not in seen:
            seen.add(key)
            verified.append(checked)
    return verified, stripped
