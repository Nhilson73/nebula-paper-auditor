"""Header detection for spreadsheets, shared by ingestion and the generated reproduction script."""

from __future__ import annotations

import math

import pandas as pd


def _dedupe(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for name in names:
        count = seen.get(name, 0)
        seen[name] = count + 1
        out.append(name if count == 0 else f"{name}.{count}")
    return out


def _is_text(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        float(value.replace(",", ""))
        return False
    except ValueError:
        return True


def promote_header_row_with_index(raw: pd.DataFrame, max_scan: int = 15) -> tuple[pd.DataFrame, int]:
    """Use the first well-filled row as header and return `(cleaned_df, header_row_index)`.

    A candidate row is treated as a title when the next row is wider and entirely text
    (i.e. looks like the real header), e.g. ["Supplementary Table 1", 2019, None] above ["id", "age", "notes"].
    """
    if raw.empty:
        return raw, 0
    fill = raw.notna().sum(axis=1).tolist()
    min_filled = max(2, math.ceil(0.6 * max(fill)))
    header_idx = 0
    scan = min(max_scan, len(raw))
    for idx in range(scan):
        if fill[idx] < min_filled:
            continue
        nxt = idx + 1
        if nxt < len(raw) and fill[nxt] > fill[idx] and all(_is_text(v) for v in raw.iloc[nxt].dropna()):
            continue
        header_idx = idx
        break
    row = raw.iloc[header_idx]
    header = [
        str(v).strip() if pd.notna(v) and str(v).strip() else f"Unnamed: {i}" for i, v in enumerate(row)
    ]
    body = raw.iloc[header_idx + 1 :].reset_index(drop=True)
    body.columns = _dedupe(header)
    unnamed_empty = [c for c in body.columns if c.startswith("Unnamed: ") and body[c].isna().all()]
    cleaned = body.drop(columns=unnamed_empty).dropna(axis=0, how="all").reset_index(drop=True)
    return cleaned, header_idx


def promote_header_row(raw: pd.DataFrame, max_scan: int = 15) -> pd.DataFrame:
    """Use the first well-filled row as header; title/note rows above the table are skipped."""
    cleaned, _idx = promote_header_row_with_index(raw, max_scan=max_scan)
    return cleaned


def read_text_table(path, sep=None, nrows=None) -> pd.DataFrame:
    """CSV/TSV with delimiter sniffing (`sep=None`) and a Latin-1 fallback for Excel-exported files."""
    try:
        return pd.read_csv(path, sep=sep, engine="python", nrows=nrows)
    except UnicodeDecodeError:
        return pd.read_csv(path, sep=sep, engine="python", nrows=nrows, encoding="latin-1")
