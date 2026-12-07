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


def promote_header_row(raw: pd.DataFrame, max_scan: int = 15) -> pd.DataFrame:
    """Use the first well-filled row as header; sparse title/note rows above the table are skipped."""
    if raw.empty:
        return raw
    widest = int(raw.notna().sum(axis=1).max())
    min_filled = max(2, math.ceil(0.8 * widest))
    header_idx = 0
    for idx in range(min(max_scan, len(raw))):
        if int(raw.iloc[idx].notna().sum()) >= min_filled:
            header_idx = idx
            break
    row = raw.iloc[header_idx]
    header = [
        str(v).strip() if pd.notna(v) and str(v).strip() else f"Unnamed: {i}" for i, v in enumerate(row)
    ]
    body = raw.iloc[header_idx + 1 :].reset_index(drop=True)
    body.columns = _dedupe(header)
    unnamed_empty = [c for c in body.columns if c.startswith("Unnamed: ") and body[c].isna().all()]
    return body.drop(columns=unnamed_empty).dropna(axis=0, how="all").reset_index(drop=True)
