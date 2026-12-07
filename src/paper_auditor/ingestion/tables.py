"""Header detection for spreadsheets, shared by ingestion and the generated reproduction script."""

from __future__ import annotations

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
    header_idx = 0
    for idx in range(min(max_scan, len(raw))):
        if int(raw.iloc[idx].notna().sum()) >= max(2, int(0.6 * widest)):
            header_idx = idx
            break
    row = raw.iloc[header_idx]
    header = [
        str(v).strip() if pd.notna(v) and str(v).strip() else f"Unnamed: {i}" for i, v in enumerate(row)
    ]
    body = raw.iloc[header_idx + 1 :].reset_index(drop=True)
    body.columns = _dedupe(header)
    return body.dropna(axis=1, how="all").dropna(axis=0, how="all").reset_index(drop=True)
