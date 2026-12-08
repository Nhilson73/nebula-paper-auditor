"""Universal local collection loader supporting PDF, XLSX (all sheets), CSV/TSV, R .rda/.rds, DOCX, JSON, and Code."""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pymupdf

from paper_auditor.ingestion.tables import promote_header_row_with_index, read_text_table

logger = logging.getLogger(__name__)

_GENERIC_PDF_TITLES = {
    "original article",
    "article",
    "research",
    "research article",
    "science journals — aaas",
    "science journals - aaas",
    "brief report",
    "letter",
    "letters",
    "editorial",
    "report",
    "untitled",
    "review",
    "review article",
    "proc. natl. acad. sci. usa",
    "the new england journal of medicine",
}

_MASTHEAD_RE = re.compile(
    r"^[«»\"'\s]*(?:the\s+new\s+engl|the\s+astrophysical\s+journal|proc\.?\s*natl\.?\s*acad|"
    r"journal\s+of\b|nature\b|science\b|microsoft\s+word\b|doi\s*:|https?://|arxiv\s*:|"
    r"10\.\d{4,9}/|fermentation\s+\d{4}|vol\.?\s*\d+|pp\.?\s*\d+|issn\b|provided\s+by\s+the\s+nasa)",
    flags=re.IGNORECASE,
)

_REF_HEADER_RE = re.compile(
    r"^\s*(?:\d+\.?\s+)?(?:references|bibliography|literature\s+cited|works\s+cited)\s*:?\s*$",
    flags=re.IGNORECASE,
)

_POST_REF_RESUME_RE = re.compile(
    r"^\s*(?:\d+\.?\s+)?(?:online\s+methods|methods|materials\s+and\s+methods|"
    r"extended\s+data\b|appendix\b|supplementary\s+(?:information|material|materials|"
    r"tables?|figures?|methods|notes?)|supporting\s+information|data\s+availability|"
    r"code\s+availability)\b",
    flags=re.IGNORECASE,
)

_SECTION_HEADERS = (
    "abstract",
    "summary",
    "introduction",
    "background",
    "methods",
    "materials and methods",
    "patients and methods",
    "study design",
    "statistical analysis",
    "results and discussion",
    "results",
    "discussion",
    "limitations",
    "conclusions",
    "conclusion",
    "data availability",
    "code availability",
    "references",
    "supplementary",
    "appendix",
)

_TABULAR_EXTS = {".csv", ".tsv", ".xlsx", ".xls", ".rda", ".rdata", ".rds"}
_CODE_EXTS = {".py", ".r", ".ipynb", ".sh"}
_TEXT_EXTS = {".md", ".txt", ".json", ".yaml", ".yml", ".docx", ".rd"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _is_suspicious_pdf_title(raw: str) -> bool:
    """Detect non-title PDF metadata (codes, DOIs, filenames, journal mastheads)."""
    cleaned = re.sub(r"\s+", " ", raw or "").strip()
    if len(cleaned) < 8:
        return True
    low = cleaned.lower()
    if low in _GENERIC_PDF_TITLES:
        return True
    if _MASTHEAD_RE.match(cleaned):
        return True
    if low.endswith((".pdf", ".docx", ".doc", ".tex", ".dvi")):
        return True
    # Single token without spaces (e.g., 'j.jfns.20261405.19' or manuscript IDs)
    if " " not in cleaned:
        return True
    # Truncated fragment ending on a dangling preposition/conjunction
    return bool(
        re.search(r"\b(?:of|the|in|on|for|and|with|to|by|from|a|an)$", low) and len(cleaned) < 40
    )


_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\t]")


def _sanitize_pdf_text(raw: str) -> str:
    """Replace stray non-newline control bytes and tabs from legacy/math PDF fonts with spaces."""
    return _CTRL_CHARS_RE.sub(" ", raw or "")


def _extract_title_from_first_page(page: pymupdf.Page, text: str) -> str:
    """Recover the paper title from page 1 using largest-font spans, falling back to text lines."""
    try:
        page_dict = page.get_text("dict")
    except Exception:  # noqa: BLE001
        page_dict = {}

    scored_lines: list[tuple[float, str]] = []
    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            line_text = _sanitize_pdf_text("".join(s.get("text", "") for s in spans)).strip()
            line_text = re.sub(r"\s+", " ", line_text)
            if len(line_text) < 4:
                continue
            max_sz = max(float(s.get("size", 0.0)) for s in spans)
            scored_lines.append((max_sz, line_text))

    if scored_lines:
        # Filter out obvious mastheads / single-word badges / numbers before picking top font size
        eligible = [
            (sz, txt)
            for sz, txt in scored_lines
            if not _MASTHEAD_RE.match(txt)
            and txt.lower() not in _GENERIC_PDF_TITLES
            and not re.fullmatch(r"[\d\W]+", txt)
            and len(txt) >= 8
        ]
        if eligible:
            top_sz = max(sz for sz, _ in eligible)
            min_sz = min(sz for sz, _ in scored_lines)
            uniform_font = (top_sz - min_sz) < 1.0
            # Collect consecutive lines near the top font size (wrapped multi-line titles),
            # or only the first eligible line when the entire page uses a uniform font size.
            title_parts: list[str] = []
            started = False
            for sz, txt in scored_lines:
                cleaned_hdr = re.sub(r"^\d+(\.\d+)*\.?\s*", "", txt).rstrip(":").strip().lower()
                if cleaned_hdr in _SECTION_HEADERS:
                    if started:
                        break
                    continue
                if sz >= top_sz * 0.90 and not _MASTHEAD_RE.match(txt) and txt.lower() not in _GENERIC_PDF_TITLES:
                    title_parts.append(txt)
                    started = True
                    if uniform_font or len(title_parts) >= 4 or sum(len(p) for p in title_parts) > 220:
                        break
                elif started:
                    break
            candidate = re.sub(r"\s+", " ", " ".join(title_parts)).strip()
            if not _is_suspicious_pdf_title(candidate):
                return candidate[:240]

    # Fallback to plain text line scan (also catches OCR'd scanned pages)
    first_lines = [
        re.sub(r"\s+", " ", _sanitize_pdf_text(ln)).strip()
        for ln in text.splitlines()
        if len(ln.strip()) > 12
        and not _is_suspicious_pdf_title(re.sub(r"\s+", " ", _sanitize_pdf_text(ln)).strip())
        and not re.fullmatch(r"[\d\W]+", ln.strip())
    ]
    if first_lines:
        return first_lines[0][:240]
    return ""


@dataclass
class PdfPageContent:
    page: int
    section: str
    text: str
    tables: list[list[list[str]]] = field(default_factory=list)
    figure_table_mentions: list[str] = field(default_factory=list)


@dataclass
class PdfDocumentIndex:
    rel_path: str
    abs_path: Path
    sha256: str
    title: str
    num_pages: int
    pages: list[PdfPageContent] = field(default_factory=list)
    ocr_pages: int = 0

    def full_text(self, max_chars: int = 85000, *, exclude_references: bool = True) -> str:
        """Return page-annotated text preserving Results/Discussion/Tables within context budget.

        When `exclude_references=True`, bibliography blocks in the back half of multi-page papers
        are omitted (resuming automatically if Methods/Extended Data/Appendix follow References)
        so full experimental results and tables fit cleanly inside the LLM context window.
        """
        parts: list[str] = []
        in_refs = False
        omitted_ref_marker_added = False
        min_ref_page = max(2, int(len(self.pages) * 0.35))

        for p in self.pages:
            page_text = p.text
            if exclude_references and len(self.pages) >= 3 and p.page >= min_ref_page:
                kept_lines: list[str] = []
                for line in page_text.splitlines():
                    stripped = line.strip()
                    if not in_refs and _REF_HEADER_RE.match(stripped):
                        in_refs = True
                        if not omitted_ref_marker_added:
                            kept_lines.append(
                                "[References list omitted to preserve full paper body, results & tables]"
                            )
                            omitted_ref_marker_added = True
                        continue
                    if in_refs and _POST_REF_RESUME_RE.match(stripped) and len(stripped) <= 65:
                        in_refs = False
                        kept_lines.append(line)
                        continue
                    if not in_refs:
                        kept_lines.append(line)
                page_text = "\n".join(kept_lines).strip()
                if not page_text:
                    continue

            parts.append(f"--- PAGE {p.page} [{p.section}] ---\n{page_text}")

        joined = "\n\n".join(parts)
        if len(joined) <= max_chars:
            return joined

        # Preserve both head (75%: Abstract/Methods/Results) and tail (25%: Discussion/Conclusions/Appendix)
        head_budget = int(max_chars * 0.75)
        tail_budget = max_chars - head_budget - 80
        if tail_budget > 500:
            return (
                joined[:head_budget].rstrip()
                + "\n\n[... middle excerpt omitted due to context budget ...]\n\n"
                + joined[-tail_budget:].lstrip()
            )
        return joined[:max_chars]


@dataclass
class TabularSheetProfile:
    rel_path: str
    sheet_name: str
    rows: int
    cols: int
    columns: list[str]
    numeric_summary: dict[str, dict[str, float | int]] = field(default_factory=dict)
    sample_rows: list[dict[str, Any]] = field(default_factory=list)
    id_tokens: set[str] = field(default_factory=set)
    missing_cells: int = 0
    header_row_index: int = 0


@dataclass
class CodeFileIndex:
    rel_path: str
    abs_path: Path
    sha256: str
    language: str
    lines: list[str] = field(default_factory=list)

    def numbered_preview(self, max_lines: int = 200) -> str:
        out = [f"{idx}: {line}" for idx, line in enumerate(self.lines[:max_lines], start=1)]
        return "\n".join(out)


@dataclass
class TextFileIndex:
    rel_path: str
    abs_path: Path
    sha256: str
    lines: list[str] = field(default_factory=list)


@dataclass
class PaperBundle:
    paper_id: str
    folder: Path
    title: str
    main_pdf: PdfDocumentIndex | None = None
    supplement_pdfs: list[PdfDocumentIndex] = field(default_factory=list)
    tabular_profiles: list[TabularSheetProfile] = field(default_factory=list)
    code_files: list[CodeFileIndex] = field(default_factory=list)
    text_files: list[TextFileIndex] = field(default_factory=list)
    other_files: list[str] = field(default_factory=list)
    file_hashes: dict[str, str] = field(default_factory=dict)
    parse_warnings: list[str] = field(default_factory=list)
    fetched_dir: Path | None = None
    fetched_resource_notes: list[str] = field(default_factory=list)
    fetched_resource_verified: list[str] = field(default_factory=list)
    fetched_resource_unavailable: list[str] = field(default_factory=list)

    def all_rel_paths(self) -> set[str]:
        return set(self.file_hashes.keys())

    def resolve_local_path(self, rel_path: str) -> Path:
        """Resolve a bundle-relative path (including `fetched/...` staging files) safely."""
        cleaned = rel_path.strip().lstrip("./").replace("\\", "/")
        if cleaned.startswith("fetched/") and self.fetched_dir is not None:
            sub = cleaned[len("fetched/") :]
            root = self.fetched_dir.resolve()
            candidate = (root / sub).resolve()
            if candidate.is_relative_to(root):
                return candidate
        return self.folder / cleaned


@dataclass
class CollectionBundle:
    name: str
    root: Path
    papers: list[PaperBundle] = field(default_factory=list)
    manifest_rows: list[dict[str, str]] = field(default_factory=list)
    readme_text: str = ""


def _detect_section(text: str, current: str) -> str:
    for line in text.splitlines():
        raw = line.strip()
        if not raw or len(raw) > 55:
            continue
        cleaned = re.sub(r"^\d+(\.\d+)*\.?\s*", "", raw).rstrip(":").strip().lower()
        if 2 < len(cleaned) <= 38:
            for hdr in _SECTION_HEADERS:
                if cleaned == hdr or cleaned.startswith(f"{hdr} "):
                    return hdr.title()
    return current


_OCR_LOCK = threading.Lock()


def parse_pdf(
    path: Path,
    rel_path: str,
    max_pages: int = 60,
    *,
    enable_ocr: bool = True,
    max_ocr_pages: int = 15,
    ocr_dpi: int = 150,
) -> PdfDocumentIndex:
    file_hash = sha256_file(path)
    doc = pymupdf.open(path)
    total_pages = len(doc)
    raw_title = _sanitize_pdf_text((doc.metadata.get("title") or "").strip())
    title = "" if _is_suspicious_pdf_title(raw_title) else raw_title
    pages: list[PdfPageContent] = []
    current_section = "Abstract"
    ocr_available = enable_ocr and shutil.which("tesseract") is not None
    ocr_pages_done = 0

    for idx in range(min(total_pages, max_pages)):
        page = doc[idx]
        p_num = idx + 1
        raw_page_text = page.get_text("text") or ""
        text = _sanitize_pdf_text(raw_page_text)

        # Offline Tesseract OCR fallback ONLY for scanned/watermarked raster image pages (<80 chars)
        if (
            len(text.strip()) < 80
            and ocr_available
            and ocr_pages_done < max_ocr_pages
            and page.get_images()
        ):
            try:
                with _OCR_LOCK:
                    tp = page.get_textpage_ocr(dpi=ocr_dpi, full=True)
                    ocr_raw = page.get_text("text", textpage=tp) or ""
                ocr_text = _sanitize_pdf_text(ocr_raw)
                if len(ocr_text.strip()) > len(text.strip()) + 20:
                    text = ocr_text
                    ocr_pages_done += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Offline OCR failed on %s page %d: %s", rel_path, p_num, exc)

        if p_num == 1 and not title:
            title = _extract_title_from_first_page(page, text)
        current_section = _detect_section(text, current_section)

        mentions = sorted(
            set(
                re.findall(
                    r"\b(?:Table|Figure|Fig\.?|Supplementary\s+(?:Table|Fig\.?|Figure|Data))\s+[S]?\d+[A-Za-z]?\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
        )
        pages.append(
            PdfPageContent(
                page=p_num,
                section=current_section,
                text=text,
                tables=[],
                figure_table_mentions=mentions,
            )
        )

    doc.close()
    return PdfDocumentIndex(
        rel_path=rel_path,
        abs_path=path,
        sha256=file_hash,
        title=title or path.stem,
        num_pages=total_pages,
        pages=pages,
        ocr_pages=ocr_pages_done,
    )


def _profile_dataframe(
    df: pd.DataFrame,
    *,
    rel_path: str,
    sheet_name: str,
    header_row_index: int = 0,
) -> TabularSheetProfile:
    df = df.copy()
    columns = [str(c).strip() for c in df.columns]
    df.columns = columns
    numeric_summary: dict[str, dict[str, float | int]] = {}
    id_tokens: set[str] = set()

    for col in columns[:35]:
        series = df[col]
        if series.dtype == object or str(series.dtype).startswith("string"):
            vals = series.dropna().astype(str).str.strip().unique()[:300]
            if len(vals) >= 5:
                for v in vals[:120]:
                    if 4 <= len(v) <= 48 and re.search(r"[A-Za-z0-9_-]{4,}", v):
                        id_tokens.add(v)
        num = pd.to_numeric(series, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
        if len(num) >= 2:
            numeric_summary[col] = {
                "count": len(num),
                "mean": round(float(num.mean()), 6),
                "std": round(float(num.std(ddof=1)), 6) if len(num) > 1 else 0.0,
                "min": round(float(num.min()), 6),
                "median": round(float(num.median()), 6),
                "max": round(float(num.max()), 6),
                "sum": round(float(num.sum()), 6),
            }

    sample_rows = []
    for rec in df.head(5).to_dict(orient="records"):
        sample_rows.append(
            {
                k: (None if (isinstance(v, float) and np.isnan(v)) else str(v)[:100])
                for k, v in list(rec.items())[:15]
            }
        )

    return TabularSheetProfile(
        rel_path=rel_path,
        sheet_name=sheet_name,
        rows=len(df),
        cols=len(columns),
        columns=columns[:80],
        numeric_summary=numeric_summary,
        sample_rows=sample_rows,
        id_tokens=id_tokens,
        missing_cells=int(df.isna().sum().sum()),
        header_row_index=header_row_index,
    )


MAX_TABLE_ROWS = 50_000


def _cap_rows(df: pd.DataFrame, label: str, warnings: list[str]) -> pd.DataFrame:
    if len(df) > MAX_TABLE_ROWS:
        warnings.append(
            f"{label} has more than {MAX_TABLE_ROWS:,} rows; only the first {MAX_TABLE_ROWS:,} were profiled."
        )
        return df.iloc[:MAX_TABLE_ROWS]
    return df


def parse_tabular_file(path: Path, rel_path: str) -> tuple[list[TabularSheetProfile], list[str]]:
    """Parse CSV, TSV, Excel (.xlsx/.xls all sheets via fast calamine), or R (.rda/.RData/.rds)."""
    ext = path.suffix.lower()
    profiles: list[TabularSheetProfile] = []
    warnings: list[str] = []

    try:
        if ext in (".csv", ".tsv"):
            sep = "\t" if ext == ".tsv" else None
            df = read_text_table(path, sep=sep, nrows=MAX_TABLE_ROWS + 1)
            df = _cap_rows(df, rel_path, warnings)
            profiles.append(_profile_dataframe(df, rel_path=rel_path, sheet_name="main"))
        elif ext in (".xlsx", ".xls"):
            # Rust-backed calamine reads 23MB .xlsx and legacy .xls ~15-20x faster than openpyxl
            try:
                xl = pd.ExcelFile(path, engine="calamine")
            except Exception:  # noqa: BLE001
                xl = pd.ExcelFile(path)
            for sheet in xl.sheet_names[:20]:
                try:
                    raw = pd.read_excel(xl, sheet_name=sheet, header=None, nrows=MAX_TABLE_ROWS + 16)
                    promoted, header_idx = promote_header_row_with_index(raw)
                    df = _cap_rows(promoted, f"{rel_path} [sheet '{sheet}']", warnings)
                    if not df.empty:
                        profiles.append(
                            _profile_dataframe(
                                df,
                                rel_path=rel_path,
                                sheet_name=str(sheet),
                                header_row_index=header_idx,
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"Could not parse sheet '{sheet}' in {rel_path}: {exc}")
        elif ext in (".rda", ".rdata", ".rds"):
            import rdata

            parsed = rdata.parser.parse_file(path)
            converted = rdata.conversion.convert(parsed)
            if isinstance(converted, pd.DataFrame):
                profiles.append(_profile_dataframe(converted, rel_path=rel_path, sheet_name="R_object"))
            elif isinstance(converted, dict):
                for obj_name, obj_val in converted.items():
                    if isinstance(obj_val, pd.DataFrame):
                        profiles.append(
                            _profile_dataframe(obj_val, rel_path=rel_path, sheet_name=str(obj_name))
                        )
                    elif hasattr(obj_val, "shape") and len(getattr(obj_val, "shape", ())) == 2:
                        arr_df = pd.DataFrame(obj_val)
                        profiles.append(
                            _profile_dataframe(arr_df, rel_path=rel_path, sheet_name=str(obj_name))
                        )
            if not profiles:
                warnings.append(f"R data file {rel_path} parsed but contained no 2D tabular frames.")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Failed to parse tabular file {rel_path}: {exc}")

    return profiles, warnings


def parse_code_file(path: Path, rel_path: str) -> CodeFileIndex:
    ext = path.suffix.lower()
    file_hash = sha256_file(path)
    lang_map = {".py": "python", ".r": "r", ".ipynb": "notebook_python", ".sh": "bash"}
    lang = lang_map.get(ext, "text")

    if ext == ".ipynb":
        try:
            nb = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            lines: list[str] = []
            for idx, cell in enumerate(nb.get("cells", []), start=1):
                if cell.get("cell_type") == "code":
                    lines.append(f"# --- Notebook Cell {idx} ---")
                    src = cell.get("source", [])
                    text = "".join(src) if isinstance(src, list) else str(src)
                    lines.extend(text.splitlines())
        except Exception:  # noqa: BLE001
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    else:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

    return CodeFileIndex(
        rel_path=rel_path,
        abs_path=path,
        sha256=file_hash,
        language=lang,
        lines=lines,
    )


def parse_text_file(path: Path, rel_path: str) -> TextFileIndex:
    file_hash = sha256_file(path)
    if path.suffix.lower() == ".docx":
        try:
            import docx

            document = docx.Document(str(path))
            lines = [p.text for p in document.paragraphs if p.text.strip()]
            for table in document.tables:
                for row in table.rows:
                    lines.append(" | ".join(cell.text.strip() for cell in row.cells))
        except Exception:  # noqa: BLE001
            lines = []
    else:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return TextFileIndex(rel_path=rel_path, abs_path=path, sha256=file_hash, lines=lines)


def _is_wrapper_dir(candidate: Path) -> bool:
    """Return True only if candidate is an outer collection wrapper (not an actual paper folder)."""
    if any(candidate.glob("*.pdf")):
        return False
    inner_dirs = [d for d in candidate.iterdir() if d.is_dir() and not d.name.startswith((".", "__"))]
    if not inner_dirs:
        return False
    inner_names = {d.name.lower() for d in inner_dirs}
    return not (inner_names <= {"data", "supplements", "supplement", "code", "scripts", "figures", "tables"})


def _discover_paper_folders(collection_root: Path) -> list[tuple[str, Path]]:
    """Find every paper folder (supports nested wrapper dir like AI_Robotix_Hackathon_Papers/)."""
    # Unwrap single nested wrapper directory if user passes parent zip extraction folder
    subdirs = sorted(
        d for d in collection_root.iterdir() if d.is_dir() and not d.name.startswith((".", "__"))
    )
    if len(subdirs) == 1 and not any(collection_root.glob("*.pdf")) and _is_wrapper_dir(subdirs[0]):
        collection_root = subdirs[0]
        subdirs = sorted(
            d for d in collection_root.iterdir() if d.is_dir() and not d.name.startswith((".", "__"))
        )

    paper_folders: list[tuple[str, Path]] = []
    for d in subdirs:
        # Paper folder contains a PDF or data/supplements directory
        has_pdf = any(d.rglob("*.pdf"))
        has_content = any(p.is_file() for p in d.rglob("*"))
        if has_pdf or has_content:
            paper_folders.append((d.name, d))

    # Loose PDFs at the root are papers too (flat collection or mixed folders + PDFs)
    folder_ids = {pid for pid, _ in paper_folders}
    for pdf in sorted(collection_root.glob("*.pdf")):
        pid, n = pdf.stem, 1
        while pid in folder_ids:
            pid, n = f"{pdf.stem}_pdf{'' if n == 1 else n}", n + 1
        folder_ids.add(pid)
        paper_folders.append((pid, pdf))
    return paper_folders


def _extract_readme_title(text_files: list[TextFileIndex]) -> str:
    for tf in text_files:
        if tf.rel_path.lower() == "readme.md":
            for ln in tf.lines[:8]:
                s = ln.strip()
                if s.startswith("# "):
                    candidate = s[2:].strip()
                    if len(candidate) >= 6:
                        return candidate[:240]
    return ""


def _pdf_warnings(pdf_idx: PdfDocumentIndex) -> list[str]:
    warnings = []
    if pdf_idx.num_pages > len(pdf_idx.pages):
        warnings.append(
            f"PDF {pdf_idx.rel_path} has {pdf_idx.num_pages} pages; only the first {len(pdf_idx.pages)} "
            "were indexed (max_pdf_pages), so later pages cannot be quoted or checked."
        )
    text_warning = _text_layer_warning(pdf_idx)
    return [*warnings, text_warning] if text_warning else warnings


def _text_layer_warning(pdf_idx: PdfDocumentIndex) -> str | None:
    chars = sum(len(pg.text.strip()) for pg in pdf_idx.pages)
    if chars < 40:
        return (
            f"PDF {pdf_idx.rel_path} has no extractable text layer ({len(pdf_idx.pages)} pages, "
            f"{chars} characters); it is likely a scanned image and offline OCR is not available."
        )
    if pdf_idx.ocr_pages > 0:
        return (
            f"Offline Tesseract OCR was applied to {pdf_idx.ocr_pages}/{len(pdf_idx.pages)} "
            f"scanned page(s) in {pdf_idx.rel_path} (minor OCR glyph noise possible)."
        )
    return None


def _load_single_paper(paper_id: str, entry_path: Path, max_pdf_pages: int) -> PaperBundle:
    if entry_path.is_file() and entry_path.suffix.lower() == ".pdf":
        bundle = PaperBundle(paper_id=paper_id, folder=entry_path.parent, title=paper_id)
        bundle.file_hashes[entry_path.name] = sha256_file(entry_path)
        try:
            pdf_idx = parse_pdf(entry_path, rel_path=entry_path.name, max_pages=max_pdf_pages)
            bundle.main_pdf = pdf_idx
            bundle.title = pdf_idx.title or paper_id
            bundle.parse_warnings.extend(_pdf_warnings(pdf_idx))
        except Exception as exc:  # noqa: BLE001
            bundle.parse_warnings.append(f"Failed to parse PDF {entry_path.name}: {exc}")
        return bundle

    bundle = PaperBundle(paper_id=paper_id, folder=entry_path, title=paper_id)
    # Hidden or tool folders (.git, .ipynb_checkpoints, __MACOSX, __pycache__) are not paper files:
    # checkpoint notebooks would otherwise be executed twice and .git objects hashed as data.
    all_files = sorted(
        p
        for p in entry_path.rglob("*")
        if p.is_file()
        and not any(part.startswith((".", "__")) for part in p.relative_to(entry_path).parts)
    )

    pdf_candidates: list[tuple[Path, str]] = []
    for fpath in all_files:
        rel = fpath.relative_to(entry_path).as_posix()
        ext = fpath.suffix.lower()
        bundle.file_hashes[rel] = sha256_file(fpath)

        if ext == ".pdf":
            pdf_candidates.append((fpath, rel))
        elif ext in _TABULAR_EXTS:
            profs, warns = parse_tabular_file(fpath, rel)
            bundle.tabular_profiles.extend(profs)
            bundle.parse_warnings.extend(warns)
        elif ext in _CODE_EXTS:
            bundle.code_files.append(parse_code_file(fpath, rel))
        elif ext in _TEXT_EXTS:
            bundle.text_files.append(parse_text_file(fpath, rel))
        else:
            bundle.other_files.append(rel)

    # Prioritize paper.pdf at root as main_pdf; remaining PDFs are supplements
    pdf_candidates.sort(
        key=lambda pair: (
            0 if pair[1].lower() == "paper.pdf" else (1 if "/" not in pair[1] else 2),
            pair[1].lower(),
        )
    )
    for idx, (pdf_path, rel) in enumerate(pdf_candidates):
        try:
            pdf_idx = parse_pdf(pdf_path, rel_path=rel, max_pages=max_pdf_pages)
            bundle.parse_warnings.extend(_pdf_warnings(pdf_idx))
            if idx == 0:
                bundle.main_pdf = pdf_idx
                bundle.title = pdf_idx.title or paper_id
            else:
                bundle.supplement_pdfs.append(pdf_idx)
        except Exception as exc:  # noqa: BLE001
            bundle.parse_warnings.append(f"Failed to parse PDF {rel}: {exc}")

    readme_title = _extract_readme_title(bundle.text_files)
    if readme_title:
        bundle.title = readme_title
    return bundle


def load_collection(collection_dir: Path, max_pdf_pages: int = 60) -> CollectionBundle:
    """Load and index an entire supplied scientific paper collection locally (0 web access)."""
    root = collection_dir.resolve()
    if not root.exists():
        raise FileNotFoundError(f"Collection path does not exist: {root}")

    # Check for single wrapper dir for manifest/README
    effective_root = root
    top_dirs = [d for d in root.iterdir() if d.is_dir() and not d.name.startswith((".", "__"))]
    if len(top_dirs) == 1 and not any(root.glob("*.pdf")) and _is_wrapper_dir(top_dirs[0]):
        effective_root = top_dirs[0]

    readme_text = ""
    readme_path = effective_root / "README.md"
    if readme_path.exists():
        readme_text = readme_path.read_text(encoding="utf-8", errors="replace")

    manifest_rows: list[dict[str, str]] = []
    sources_csv = effective_root / "sources.csv"
    if sources_csv.exists():
        try:
            with sources_csv.open("r", encoding="utf-8", errors="replace") as f:
                manifest_rows = list(csv.DictReader(f))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not parse sources.csv: %s", exc)

    paper_entries = _discover_paper_folders(effective_root)
    max_workers = min(6, max(1, len(paper_entries)))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        papers = list(
            pool.map(lambda entry: _load_single_paper(entry[0], entry[1], max_pdf_pages), paper_entries)
        )

    return CollectionBundle(
        name=effective_root.name,
        root=effective_root,
        papers=papers,
        manifest_rows=manifest_rows,
        readme_text=readme_text,
    )


def ingest_fetched_files(
    bundle: PaperBundle,
    staging_dir: Path,
    *,
    max_pdf_pages: int = 60,
) -> int:
    """Index Rule 5(a)(ii) fetched files under `fetched/...` without mutating `bundle.folder`."""
    from paper_auditor.ingestion.resource_fetcher import is_rule_5b_blocked_name

    root = staging_dir.resolve()
    if not root.exists() or not root.is_dir():
        return 0
    if any(rel == "fetched" or rel.startswith("fetched/") for rel in bundle.file_hashes):
        # `fetched/` is reserved for retrieved files: a supplied folder with that name would be
        # overwritten in the sandbox copy and its citations checked against the downloaded files.
        bundle.parse_warnings.append(
            "Cited resources were not staged: the supplied folder already contains a `fetched/` entry."
        )
        return 0

    bundle.fetched_dir = root
    indexed = 0
    files = sorted(
        p
        for p in root.rglob("*")
        if p.is_file()
        and not p.is_symlink()
        and not any(part.startswith((".", "__")) for part in p.relative_to(root).parts)
        and not is_rule_5b_blocked_name(p.relative_to(root).as_posix())
    )

    for fpath in files:
        rel = f"fetched/{fpath.relative_to(root).as_posix()}"
        if rel in bundle.file_hashes:
            continue
        ext = fpath.suffix.lower()
        bundle.file_hashes[rel] = sha256_file(fpath)
        indexed += 1

        if ext == ".pdf":
            try:
                pdf_idx = parse_pdf(fpath, rel_path=rel, max_pages=max_pdf_pages)
                bundle.supplement_pdfs.append(pdf_idx)
                bundle.parse_warnings.extend(_pdf_warnings(pdf_idx))
            except Exception as exc:  # noqa: BLE001
                bundle.parse_warnings.append(f"Failed to parse fetched PDF {rel}: {exc}")
        elif ext in _TABULAR_EXTS:
            profs, warns = parse_tabular_file(fpath, rel)
            bundle.tabular_profiles.extend(profs)
            bundle.parse_warnings.extend(warns)
        elif ext in _CODE_EXTS:
            bundle.code_files.append(parse_code_file(fpath, rel))
        elif ext in _TEXT_EXTS:
            bundle.text_files.append(parse_text_file(fpath, rel))
        else:
            bundle.other_files.append(rel)

    return indexed
