# Nebula Paper Auditor — Reproducible Scientific Paper & Data/Code Verification Engine

> **Single-command, zero-web-search AI system** that reads every paper in a scientific collection along with its supplementary tables (`.xlsx`, `.csv`, `.tsv`, `.rda`), supplements (`.pdf`), and code (`.py`, `.R`), **re-runs analyses step by step in an isolated sandbox**, deterministically verifies every citation against the exact source file/page/line, and generates a complete **Review Dossier** per paper plus a **Collection Summary**.

---

## Single-Command Quickstart (Reproducibility)

```bash
# 1. Install dependencies (Python 3.11+)
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# 2. Configure optional LLM API keys (or run 100% offline/free with --mode deterministic)
cp .env.example .env

# 3. Run on any paper collection with ONE command (zero web search)
python -m paper_auditor --collection /path/to/AI_Robotix_Hackathon_Papers --output ./outputs
```

### Generated Outputs
```text
outputs/
├── dossiers/
│   ├── <paper_id>_dossier.md       # Exact 7-section Review Dossier (1 per paper, guaranteed)
│   └── <paper_id>_dossier.json     # Machine-readable structured dossier
├── reproduction_scripts/
│   └── <paper_id>_verify.py        # Reproducible Python verification script executed in sandbox
├── COLLECTION_SUMMARY.md           # Conflicting findings, shared datasets, further evidence needed
├── COLLECTION_SUMMARY.json
└── RUN_TELEMETRY.json              # Exact models, versions, wall-clock runtime, tokens, USD cost
```

---

## How the System Works

1. **Universal Local Collection Ingestion (Zero External Retrieval — Rule 6b):**
   - Recursively discovers every paper folder (`paper.pdf`, `README.md`, `data/`, `supplements/`) and optional `sources.csv`.
   - Parses **PDFs** (`PyMuPDF`) preserving page numbers, section headings, extracted tables, figure/table mentions, and SHA-256 hashes.
   - Parses **Excel workbooks (`.xlsx` — all sheets)**, **`.csv`/`.tsv`**, **R data files (`.rda`/`.RData`/`.rds` via `rdata`)**, **JSON**, **Word (`.docx`)**, and **code files (`.py`, `.R`, `.ipynb`)** with exact `file:line` numbering.
2. **Computational Reproduction Sandbox (`Data & Code Check`):**
   - Runs supplied scripts (`.py`, `.R`) inside an isolated temporary sandbox (timeout-guarded, no network).
   - Runs deterministic statistical & internal consistency audits on all tables/text (`percentage != count/N`, invalid p-values/bounds, sample-size mismatches between paper text and supplied data rows).
   - Synthesizes and executes targeted Python verification scripts (`pandas`, `numpy`, `scipy`, `openpyxl`, `rdata`, `scikit-learn`) to step-by-step recompute key metrics and compare computed values against reported results.
3. **Strict Zero-Fabrication Citation Guard (`Traceability`):**
   - Every citation (`paper_id | file | page/sheet/line | quote`) is deterministically verified against the indexed collection files before output.
   - Misplaced page numbers are relocated to their true verified page; any quote or file that cannot be verified in the supplied collection is stripped — **zero fabricated citations pass through**.
   - Claims lacking underlying data or runnable code are explicitly marked **`Cannot be assessed`**.
4. **Cross-Paper Collection Analysis (`Collection Summary`):**
   - Detects **studies sharing the same data** via file SHA-256 hashes, tabular column/sample-ID overlap, and shared cohort/repository identifiers (e.g., Framingham, ROSMAP, TCGA, ADNI, GEO/dbGaP).
   - Surfaces **conflicting findings across papers** with exact citations to both sources.
5. **Guaranteed Coverage & Speed/Cost Optimization:**
   - Processes papers concurrently (`asyncio.Semaphore`), caches deterministic steps, uses `gemini/gemini-2.5-flash` for fast extraction/codegen and `anthropic/claude-sonnet-4-5` for deep scientific verification, and degrades gracefully to a local deterministic verifier so **no paper is ever missing a dossier**.

---

## Disclosed Models, Dependencies & Run Details (Rule 6d)

| Component | Model / Library | Purpose |
|---|---|---|
| Fast Extraction & Verification Codegen | `gemini/gemini-2.5-flash` (Google Gemini API via LiteLLM) | Claim extraction, quantitative assertion parsing, verification script synthesis |
| Deep Scientific Verification & Cross-Paper Audit | `anthropic/claude-sonnet-4-5` (Anthropic API via LiteLLM) | Methodological critique, planted-error detection, final verdicts & recommendations |
| Fallback Model | `openai/gpt-4.1-mini` → Local Deterministic Engine ($0.00) | Automatic zero-crash fallback |
| Document & Data Parsing | `PyMuPDF`, `pandas`, `openpyxl`, `rdata`, `scipy`, `scikit-learn`, `python-docx`, `rank-bm25` | Local offline parsing & statistical reproduction |

*(Exact per-collection runtime, token count, and estimated USD cost are written to `outputs/RUN_TELEMETRY.json` on every run and summarized here after testing on the starter collection.)*

---

## One Documented Failure *(Required Deliverable)*

*(To be populated with a real observed failure case, root cause, and mitigation after running on the official 5-paper starter collection.)*

---

## Development & Tests

```bash
pip install -e ".[dev]"
ruff check src tests
pytest tests -v
```
