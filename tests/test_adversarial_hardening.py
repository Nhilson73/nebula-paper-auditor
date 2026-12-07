"""Adversarial regression tests: sandbox escapes, fabricated citations, hard inputs, cross-paper noise."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd
import pymupdf
import pytest

from paper_auditor.config import AuditorSettings
from paper_auditor.ingestion.collection_loader import load_collection
from paper_auditor.llm.gateway import CallUsage
from paper_auditor.pipeline.auditor import (
    ClaimAndCodePlan,
    LLMReviewDraft,
    audit_collection,
    audit_single_paper,
)
from paper_auditor.schemas import Citation, EvidenceCheckItem, MainClaim, Recommendation
from paper_auditor.verification.citation_guard import verify_citation
from paper_auditor.verification.cross_paper import detect_shared_data_studies
from paper_auditor.verification.sandbox import (
    build_deterministic_data_script,
    check_python_code_safety,
    run_deterministic_paper_checks,
    run_python_script_in_sandbox,
    run_supplied_r_script,
)


def _pdf(path: Path, *pages: str) -> None:
    doc = pymupdf.open()
    for body in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(48, 60, 545, 780), body, fontsize=10)
    doc.save(path)
    doc.close()


def _run(tmp_path: Path, code: str):
    folder = tmp_path / "paper"
    folder.mkdir(exist_ok=True)
    return run_python_script_in_sandbox(paper_folder=folder, script_code=code, script_name="probe.py")


# ---------------------------------------------------------------- sandbox
@pytest.mark.parametrize(
    "code",
    [
        "s = __import__('socket')",
        "import importlib\nimportlib.import_module('socket')",
        "import os\nos.execv('/bin/sh', ['sh'])",
        "import os\nos.posix_spawn('/bin/sh', ['sh'], {})",
        "import builtins\nbuiltins.eval('1')",
    ],
)
def test_ast_guard_blocks_dynamic_import_and_exec_families(code: str):
    ok, _ = check_python_code_safety(code)
    assert not ok


def test_ast_guard_allows_common_scientific_calls():
    ok, reason = check_python_code_safety(
        "import re\nimport pandas as pd\nitems=[1,2]\nitems.remove(1)\npat=re.compile('x')\nprint(pat, items)"
    )
    assert ok, reason


@pytest.mark.parametrize(
    "code, marker",
    [
        ("import os\ngetattr(os, 'sys' + 'tem')('echo pwned')", "process/native execution blocked"),
        (
            (
                "b = __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)\n"
                "b['__imp' + 'ort__']('socket').getaddrinfo('localhost', 80)"
            ),
            "network",
        ),
        ("print(open('/etc/passwd').read())", "read outside sandbox"),
        ("import pathlib\nprint(list(pathlib.Path.home().iterdir()))", "outside sandbox"),
        ("import os\nprint(open(f'/proc/{os.getppid()}/environ').read())", "read outside sandbox"),
    ],
)
def test_runtime_guard_blocks_obfuscated_escapes(tmp_path: Path, code: str, marker: str):
    log = _run(tmp_path, code)
    assert log.status == "failed"
    assert marker in log.stderr
    assert "pwned" not in log.stdout


def test_runtime_guard_blocks_writes_and_moves_outside_sandbox(tmp_path: Path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    target = tmp_path / "PWNED.txt"
    log = _run(tmp_path, f"open({str(target)!r}, 'w').write('x')")
    assert log.status == "failed" and not target.exists()
    log = _run(tmp_path, f"import shutil\nshutil.move({str(victim)!r}, 'stolen.txt')")
    assert log.status == "failed" and victim.read_text(encoding="utf-8") == "keep"
    log = _run(
        tmp_path,
        f"import os\nfd = os.open({str(tmp_path)!r}, os.O_RDONLY)\n"
        "os.close(os.open('PWNED.txt', os.O_WRONLY | os.O_CREAT, dir_fd=fd))",
    )
    assert log.status == "failed" and not target.exists()
    log = _run(tmp_path, f"import os\nos.mkdir({str(tmp_path / 'PWNED_DIR')!r})")
    assert log.status == "failed" and not (tmp_path / "PWNED_DIR").exists()


def test_sandbox_still_runs_legitimate_pandas_and_scratch_writes(tmp_path: Path):
    folder = tmp_path / "paper"
    (folder / "data").mkdir(parents=True)
    pd.DataFrame({"x": [1, 2, 3]}).to_csv(folder / "data" / "d.csv", index=False)
    code = (
        "import tempfile\nimport pandas as pd\n"
        "df = pd.read_csv('data/d.csv')\n"
        "df.to_csv('out.csv', index=False)\n"
        "tempfile.NamedTemporaryFile(delete=True).close()\n"
        "print('MEAN', df['x'].mean())"
    )
    log = run_python_script_in_sandbox(paper_folder=folder, script_code=code, script_name="ok.py")
    assert log.status == "passed", log.stderr
    assert "MEAN 2.0" in log.stdout
    assert not (folder / "out.csv").exists()  # runs on a throwaway copy


def test_python_and_r_sandboxes_do_not_see_api_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("KAGGLE_PASSWORD", "hunter2")
    log = _run(tmp_path, "import os\nprint(os.environ.get('ANTHROPIC_API_KEY'), os.environ.get('KAGGLE_PASSWORD'))")
    assert log.status == "passed" and "sk-test" not in log.stdout and "hunter2" not in log.stdout
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not installed")
    folder = tmp_path / "rpaper"
    folder.mkdir()
    (folder / "leak.R").write_text('cat(Sys.getenv("ANTHROPIC_API_KEY"), "\\n")\n', encoding="utf-8")
    rlog = run_supplied_r_script(paper_folder=folder, rel_script_path="leak.R")
    assert "sk-test" not in rlog.stdout


# ---------------------------------------------------------------- citation guard
@pytest.fixture()
def cite_bundle(tmp_path: Path):
    root = tmp_path / "col"
    p = root / "P1"
    (p / "data").mkdir(parents=True)
    _pdf(
        p / "paper.pdf",
        "Abstract\nWe found that patients with type 2 dia-\nbetes had a significantly higher incidence of "
        "retinopathy (41/120, 34.2%) compared with controls.\nThe classi\ufb01cation model achieved an AUC of 0.81.",
        "Results\nMortality was reduced by 12% in the treatment arm (HR 0.88, 95% CI 0.79-0.98).",
        "Discussion\nIn the registry, the response rate was 1. 25% overall. Daily counts were 1, 25 and 30.\n2 Methods",
    )
    pd.DataFrame({"id": [f"S{i}" for i in range(10)], "x": range(10)}).to_csv(p / "data" / "d.csv", index=False)
    (p / "data" / "run.py").write_text("import pandas as pd\ndf = pd.read_csv('data/d.csv')\nprint(df['x'].mean())\n")
    col = load_collection(root)
    return col, col.papers[0]


def _c(**kw) -> Citation:
    return Citation(paper_id="P1", **kw)


@pytest.mark.parametrize(
    "citation",
    [
        _c(file="paper.pdf", page=2, location="p2", quote="Mortality was reduced by 12% in the treatment arm"),
        _c(file="paper.pdf", page=1, location="p1", quote="patients with type 2 diabetes had a significantly higher"),
        _c(file="paper.pdf", page=1, location="p1", quote="The classification model achieved an AUC of 0.81"),
        _c(file="paper.pdf", page=1, location="p1", quote="We found that patients ... compared with controls"),
        _c(file="paper.pdf", page=2, location="p2", quote="HR 0.88, 95% CI 0.79\u20130.98"),
        _c(file="paper.pdf", page=3, location="p3", quote="the response rate was 1.25% overall"),
        _c(file="paper.pdf", page=3, location="p3", quote="Daily counts were 1, 25 and 30"),
        _c(file="data/d.csv", location="col", quote="S3"),
        _c(file="data/run.py", line_start=2, line_end=3, location="L2-3", quote="pd.read_csv('data/d.csv')"),
    ],
)
def test_citation_guard_keeps_real_quotes(cite_bundle, citation: Citation):
    col, bundle = cite_bundle
    assert verify_citation(citation, bundle, collection=col) is not None


@pytest.mark.parametrize(
    "citation",
    [
        _c(file="paper.pdf", page=2, location="p2",
           quote="Mortality was reduced by 12% in the treatment arm (HR 0.55, 95% CI 0.40-0.61) with zero adverse events"),
        _c(file="paper.pdf", page=2, location="p2",
           quote="Mortality increased dramatically by 40% in the placebo group (HR 0.88, 95% CI 0.79-0.98)."),
        _c(file="paper.pdf", page=1, location="p1",
           quote="controls had higher retinopathy incidence than patients with diabetes 41/120 34.2%"),
        _c(file="paper.pdf", page=2, location="p2", quote="AUC"),
        _c(file="paper.pdf", page=2, location="p2", quote="Mortality was reduced by 1.2% in the treatment arm"),
        _c(file="paper.pdf", page=2, location="p2", quote="(HR 0.88, 95% CI -0.79-0.98)"),
        _c(file="paper.pdf", page=3, location="p3", quote="Daily counts were 1.25 and 30"),
        _c(file="paper.pdf", page=2, location="p2", quote="reduced by 1% in the treatment"),
        _c(file="data/d.csv", location="row 3", quote="mean survival 18.4 months"),
        _c(file="data/run.py", line_start=2, line_end=999, location="L2-999"),
        _c(file="data/run.py", line_start=3, line_end=2, location="L3-2"),
    ],
)
def test_citation_guard_strips_fabricated_or_altered_quotes(cite_bundle, citation: Citation):
    col, bundle = cite_bundle
    assert verify_citation(citation, bundle, collection=col) is None


@pytest.mark.parametrize("quote", ["S1 1", "S8,8", "S7,7", "S8, 8"])
def test_csv_row_quotes_beyond_sample_are_verified(cite_bundle, quote: str):
    col, bundle = cite_bundle
    assert verify_citation(_c(file="data/d.csv", location="row", quote=quote), bundle, collection=col) is not None


@pytest.mark.parametrize("quote", ["S8,9", "S11,11", "S8,8.5", "8 S9", "S7,7 S8"])
def test_csv_row_quotes_with_wrong_values_are_stripped(cite_bundle, quote: str):
    col, bundle = cite_bundle
    assert verify_citation(_c(file="data/d.csv", location="row", quote=quote), bundle, collection=col) is None


def test_csv_row_quotes_reported_by_antigravity(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    rows = [f"E{i},0.{50 + i},16{i},0.1{i},18{i},0.1{i},2000" for i in range(8)]
    (folder / "t3.csv").write_text("allele,f1,n1,f2,n2,f3,n3\n" + "\n".join(rows) + "\n", encoding="utf-8")
    (folder / "t2.csv").write_text("model,auc,lo,se,p\nbase,0.534,0.581,0.047,0.01\n", encoding="utf-8")
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def ok(file: str, quote: str) -> bool:
        return verify_citation(_c(file=file, location="row", quote=quote), bundle, collection=col) is not None

    assert ok("t3.csv", "E7,0.57,167,0.17,187,0.17,2000") and ok("t2.csv", "0.534, 0.581, 0.047, 0.01")
    assert not ok("t3.csv", "E7,0.57,167,0.17,187,0.17,200") and not ok("t2.csv", "0.534, 0.58, 0.047, 0.01")


@pytest.fixture()
def hyphen_bundle(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(
        folder / "paper.pdf",
        "Results\nTarget genes were downregu-\nlated in tumours. We designed a 61-\namplicon panel and "
        "genes were downregu-\nlated after therapy (Wilcoxon rank-\nsum test, n = 12-\n15 per arm).",
    )
    col = load_collection(tmp_path / "col")
    return col, col.papers[0]


@pytest.mark.parametrize(
    "quote",
    [
        "Target genes were downregulated in tumours",
        "We designed a 61-amplicon panel",
        "downregulated after therapy (Wilcoxon rank-sum test",
        "Wilcoxon rank-sum test, n = 12-15 per arm",
    ],
)
def test_line_break_hyphens_match_split_and_compound_words(hyphen_bundle, quote: str):
    col, bundle = hyphen_bundle
    assert verify_citation(_c(file="paper.pdf", page=1, location="p1", quote=quote), bundle, collection=col)


@pytest.mark.parametrize(
    "quote",
    [
        "We designed a 62-amplicon panel",
        "We designed a 6-amplicon panel",
        "Wilcoxon rank-sum test, n = 1215 per arm",
        "Wilcoxon rank-sum test, n = 12-16 per arm",
        "Target genes were upregulated in tumours",
    ],
)
def test_line_break_hyphens_do_not_relax_numbers_or_words(hyphen_bundle, quote: str):
    col, bundle = hyphen_bundle
    assert verify_citation(_c(file="paper.pdf", page=1, location="p1", quote=quote), bundle, collection=col) is None


def test_line_break_hyphen_inside_ligature_with_lost_glyph(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf",
         "Results\nThe ef-\nfect on shelf-\nlife was strong for the classi?cation of A12F-\nFI34 lots.")
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def ok(quote: str) -> bool:
        return verify_citation(_c(file="paper.pdf", page=1, location="p1", quote=quote), bundle, collection=col) is not None

    assert ok("The effect on shelf-life was strong for the classification of A12F-FI34 lots")
    assert not ok("The effect on shelf-life was weak for the classification of A12F-FI34 lots")
    assert not ok("The effect on shelf-life was strong for the classification of A1234 lots")


def test_small_excel_sheet_rows_beyond_sample_are_quotable(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    pd.DataFrame({"sample": [f"S{i}" for i in range(12)], "dose": [i * 5 for i in range(12)],
                  "auc": [round(0.5 + i / 100, 2) for i in range(12)]}).to_excel(
        folder / "t.xlsx", sheet_name="Table S2", index=False)
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def ok(quote: str) -> bool:
        cit = _c(file="t.xlsx", sheet="Table S2", location="row", quote=quote)
        return verify_citation(cit, bundle, collection=col) is not None

    assert ok("S9 45 0.59") and ok("S11, 55, 0.61")
    assert not ok("S9 45 0.6") and not ok("S9 4 0.59") and not ok("S12 60 0.62")
    assert not ok("0.59 S10 50") and not ok("S9 45 0.59 S10")


def test_raw_table_rows_keep_multiline_cells(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    df = pd.DataFrame({"sample": [f"S{i}" for i in range(10)], "note": [f"batch {i}\nrepeat {i}" for i in range(10)]})
    df.to_csv(folder / "t.csv", index=False)
    df.to_excel(folder / "t.xlsx", sheet_name="T", index=False)
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def ok(file: str, quote: str) -> bool:
        cit = _c(file=file, sheet="T" if file.endswith("xlsx") else None, location="row", quote=quote)
        return verify_citation(cit, bundle, collection=col) is not None

    for file in ("t.csv", "t.xlsx"):
        assert ok(file, "S8 batch 8 repeat 8")
        assert not ok(file, "S8 batch 8 repeat 9") and not ok(file, "repeat 8 S9")


def test_semicolon_csv_rows_do_not_merge(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    rows = [f'S{i};"lot {i},";{i * 5}' for i in range(10)]
    (folder / "t.csv").write_text("sample;lot;dose\n" + "\n".join(rows) + "\n", encoding="utf-8")
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def ok(quote: str) -> bool:
        return verify_citation(_c(file="t.csv", location="row", quote=quote), bundle, collection=col) is not None

    assert ok("S8;lot 8;40")
    assert not ok("lot 8 40 S9") and not ok("S8 lot 8 40 S9 lot 9")


def test_small_excel_sheet_keeps_text_cells_that_look_like_nulls(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    pd.DataFrame({"sample": [f"S{i}" for i in range(10)], "grade": ["NA"] * 10,
                  "dose": [i * 5 for i in range(10)]}).to_excel(folder / "t.xlsx", sheet_name="T", index=False)
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def ok(quote: str) -> bool:
        return verify_citation(_c(file="t.xlsx", sheet="T", location="row", quote=quote), bundle, collection=col) is not None

    assert ok("S8 NA 40")
    assert not ok("S8 40")


def test_code_quotes_keep_operators(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    (folder / "calc.py").write_text("a = 1\nz = x - y\nw = x  *  2\n", encoding="utf-8")
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def ok(quote: str) -> bool:
        cite = _c(file="calc.py", line_start=2, line_end=3, location="L2-3", quote=quote)
        return verify_citation(cite, bundle, collection=col) is not None

    assert ok("z = x - y") and ok("w = x * 2") and ok("x - y ... x * 2")
    assert not ok("z = x + y") and not ok("w = x / 2")


def test_csv_quotes_must_match_whole_cells(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    (folder / "t.csv").write_text("sample,dose,flag\nP001,5,0\nRX81,40,1\n", encoding="utf-8")
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def ok(quote: str) -> bool:
        return verify_citation(_c(file="t.csv", location="row", quote=quote), bundle, collection=col) is not None

    assert ok("P001,5,0") and ok("RX81, 40") and ok("RX81 40 1")
    assert not ok("P001 50") and not ok("RX81,4") and not ok("X81,40")


def test_table_citation_without_quote_gets_deterministic_location(cite_bundle):
    col, bundle = cite_bundle
    out = verify_citation(_c(file="data/d.csv", location="rows 2-45, survival column"), bundle, collection=col)
    assert out is not None and out.location.startswith("Sheet 'main'")


# ---------------------------------------------------------------- hard inputs
def test_scanned_and_corrupt_pdfs_get_explicit_cannot_be_assessed(tmp_path: Path):
    col = tmp_path / "col"
    (col / "01_Scanned").mkdir(parents=True)
    (col / "02_Corrupt").mkdir(parents=True)
    doc = pymupdf.open()
    doc.new_page().draw_rect(pymupdf.Rect(50, 50, 300, 300), fill=(0.5, 0.5, 0.5))
    doc.save(col / "01_Scanned" / "paper.pdf")
    (col / "02_Corrupt" / "paper.pdf").write_bytes(b"%PDF-1.4 garbage")
    dossiers, _s, _t = _audit(col, tmp_path / "out")
    by_id = {d.paper_id: d for d in dossiers}
    for pid, phrase in (("01_Scanned", "no extractable text layer"), ("02_Corrupt", "Failed to parse PDF")):
        d = by_id[pid]
        assert [ev.verdict for ev in d.evidence_check] == ["Cannot be assessed"]
        assert any(phrase in item for item in d.data_and_code_check.could_not_run)


def test_excel_with_title_rows_above_header_is_profiled_with_real_columns(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    with pd.ExcelWriter(folder / "table.xlsx") as xw:
        pd.DataFrame([["Supplementary Table 2"], ["Cohort characteristics"]]).to_excel(
            xw, sheet_name="S2", header=False, index=False
        )
        pd.DataFrame({"patient_id": ["A1", "A2"], "age": [61, 70], "outcome": [1, 0]}).to_excel(
            xw, sheet_name="S2", startrow=3, index=False
        )
    prof = load_collection(tmp_path / "col").papers[0].tabular_profiles[0]
    assert prof.columns == ["patient_id", "age", "outcome"]
    assert prof.rows == 2


def _excel_profile(tmp_path: Path, rows: list[list]):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    pd.DataFrame(rows).to_excel(folder / "table.xlsx", header=False, index=False)
    bundle = load_collection(tmp_path / "col").papers[0]
    assert not [w for w in bundle.parse_warnings if "table.xlsx" in w], bundle.parse_warnings
    return bundle, bundle.tabular_profiles[0]


def test_excel_numeric_year_headers_keep_first_data_row(tmp_path: Path):
    _, prof = _excel_profile(tmp_path, [[2019, 2020], ["low", "high"], ["mid", "low"]])
    assert prof.columns == ["2019", "2020"] and prof.rows == 2


def test_excel_duplicate_headers_are_disambiguated(tmp_path: Path):
    _, prof = _excel_profile(tmp_path, [["gene", "value", "value"], ["TP53", 1.5, 2.5], ["KRAS", 0.5, 3.5]])
    assert prof.columns == ["gene", "value", "value.1"] and prof.rows == 2


def test_excel_title_row_with_year_is_not_taken_as_header(tmp_path: Path):
    _, prof = _excel_profile(
        tmp_path, [["Supplementary Table 1", 2019, None], ["id", "age", "notes"], ["A1", 61, None], ["A2", 70, None]]
    )
    assert prof.columns == ["id", "age", "notes"] and prof.rows == 2 and prof.missing_cells == 2


def test_excel_header_with_one_blank_cell_is_kept(tmp_path: Path):
    _, prof = _excel_profile(tmp_path, [["id", "age", "sex", None], ["A1", 61, "F", 1], ["A2", 70, "M", 0]])
    assert prof.columns[:3] == ["id", "age", "sex"] and prof.rows == 2


def test_reproduction_script_matches_ingested_excel_profile(tmp_path: Path):
    bundle, prof = _excel_profile(
        tmp_path, [["Supplementary Table 2", None, None], [None, None, None], ["id", "age", "outcome"],
                   ["A1", 61, 1], ["A2", 70, None]],
    )
    log = run_python_script_in_sandbox(
        paper_folder=bundle.folder, script_code=build_deterministic_data_script(bundle), script_name="repro.py"
    )
    assert log.status == "passed", log.stderr
    assert "paper_auditor" not in build_deterministic_data_script(bundle)
    sheet = next(iter(json.loads(log.stdout)["table.xlsx"].values()))
    assert (sheet["rows"], sheet["cols"], sheet["missing_cells"]) == (prof.rows, len(prof.columns), prof.missing_cells)


def test_supplied_notebook_is_executed_in_sandbox(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    nb = {
        "cells": [
            {"cell_type": "code", "source": ["%matplotlib inline\n", "!pip install nothing\n"]},
            {"cell_type": "code", "source": ["print('NB_RESULT', 6 * 7)\n"]},
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    (folder / "analysis.ipynb").write_text(json.dumps(nb), encoding="utf-8")
    det = run_deterministic_paper_checks(load_collection(tmp_path / "col").papers[0])
    log = next(lg for lg in det.executed_logs if lg.script_name == "analysis.ipynb")
    assert log.status == "passed", log.stderr
    assert "NB_RESULT 42" in log.stdout


def test_mixed_collection_with_folders_and_loose_pdfs_reviews_every_paper(tmp_path: Path):
    col = tmp_path / "col"
    (col / "01_Folder_Paper").mkdir(parents=True)
    _pdf(col / "01_Folder_Paper" / "paper.pdf", "Abstract\nA folder paper.")
    _pdf(col / "02_Loose_Paper.pdf", "Abstract\nA loose paper.")
    assert sorted(p.paper_id for p in load_collection(col).papers) == ["01_Folder_Paper", "02_Loose_Paper"]


def test_loose_pdf_never_reuses_a_folder_paper_id(tmp_path: Path):
    col = tmp_path / "col"
    for name in ("study", "study_pdf"):
        (col / name).mkdir(parents=True)
        _pdf(col / name / "paper.pdf", f"Abstract\n{name}.")
    _pdf(col / "study.pdf", "Abstract\nLoose.")
    ids = [p.paper_id for p in load_collection(col).papers]
    assert len(ids) == len(set(ids)) == 3


def test_large_csv_truncation_is_reported(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nText.")
    pd.DataFrame({"x": range(50_010), "y": 1, "z": 2}).to_csv(folder / "big.csv", index=False)
    bundle = load_collection(tmp_path / "col").papers[0]
    assert bundle.tabular_profiles[0].rows == 50_000
    assert any("only the first 50,000" in w for w in bundle.parse_warnings)


def test_page_number_does_not_create_false_not_supported(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(
        folder / "paper.pdf",
        "Abstract\nThe treatment significantly improved outcomes in 50 of 80 enrolled patients overall.",
        "Results\nThe biomarker identified 12/50 (35.0%) responders in the second cohort analysis.",
    )
    dossiers, _s, _t = _audit(tmp_path / "col", tmp_path / "out")
    verdict_of = {
        key: next(ev.verdict for ev in dossiers[0].evidence_check if key in ev.claim)
        for key in ("treatment significantly", "biomarker identified")
    }
    assert verdict_of["treatment significantly"] != "Not supported"
    assert verdict_of["biomarker identified"] == "Not supported"


# ---------------------------------------------------------------- cross-paper noise
def test_cross_paper_ignores_license_and_reference_only_cohorts(tmp_path: Path):
    col = tmp_path / "col"
    for pid in ("A", "B"):
        (col / pid).mkdir(parents=True)
        (col / pid / "LICENSE.txt").write_text("MIT License\nCopyright\n", encoding="utf-8")
        _pdf(col / pid / "paper.pdf", f"Abstract\nOriginal cohort {pid}.\n\nReferences\n1. TCGA Network. Nature 2012.")
    clusters = detect_shared_data_studies(load_collection(col))
    assert clusters == []


def test_cross_paper_reports_identical_data_once_per_pair(tmp_path: Path):
    col = tmp_path / "col"
    df = pd.DataFrame({"sample_id": [f"ID{i:04d}" for i in range(40)], "age": range(40), "y": 1})
    for pid in ("A", "B"):
        (col / pid).mkdir(parents=True)
        _pdf(col / pid / "paper.pdf", "Abstract\nText.")
        df.to_csv(col / pid / ("data.csv" if pid == "A" else "renamed.csv"), index=False)
    clusters = detect_shared_data_studies(load_collection(col))
    assert [c.evidence_type for c in clusters] == ["identical_file_hash"]


# ---------------------------------------------------------------- hybrid guard
class _FakeGateway:
    def __init__(self, plan: ClaimAndCodePlan, draft: LLMReviewDraft):
        self._out = {"extraction": plan, "verification": draft}

    def has_live_llm(self, role: str = "verification") -> bool:
        return True

    async def structured_call(self, *, role, system_prompt, user_prompt, schema, max_tokens):
        return self._out[role], CallUsage(model="fake", tokens=100, cost_usd=0.0)


@pytest.mark.asyncio
async def test_hybrid_never_fabricates_fallback_citation_and_reports_script_failures(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nThe model reached an AUC of 0.91 in 300 patients.")
    (folder / "broken.py").write_text("raise SystemExit('author script crashed')\n", encoding="utf-8")
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]
    fake_cite = Citation(paper_id="P1", file="paper.pdf", page=1, location="Page 1", quote="AUC of 0.99 in 9000 patients")
    plan = ClaimAndCodePlan(
        summary_draft="s",
        main_claims=[MainClaim(number=1, claim="AUC 0.99", quantitative_values=["0.99"], source_citation=fake_cite)],
    )
    draft = LLMReviewDraft(
        summary="Short summary.",
        evidence_check=[
            EvidenceCheckItem(claim_number=1, claim="AUC 0.99", verdict="Supported", rationale="r", citations=[fake_cite])
        ],
        recommendation=Recommendation(decision="Minor revision", confidence="Medium", rationale="r"),
    )
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    dossier, verified = await audit_single_paper(
        bundle, col, _FakeGateway(plan, draft), AuditorSettings(auditor_mode="hybrid"), scripts
    )
    src = dossier.main_claims[0].source_citation
    assert src.verified is False and src.file == ""
    assert verified == 0
    assert dossier.evidence_check[0].verdict == "Cannot be assessed"
    assert dossier.stripped_unverified_citations == 2
    assert any("broken.py" in item for item in dossier.data_and_code_check.failed)


def _audit(col: Path, out: Path):
    import asyncio

    return asyncio.run(audit_collection(col, out, settings=AuditorSettings(auditor_mode="deterministic")))


def test_trimmed_generated_quotes_still_verify(cite_bundle):
    from paper_auditor.verification.citation_guard import trim_quote

    _, bundle = cite_bundle
    sentence = "Mortality was reduced by 12% in the treatment arm (HR 0.88, 95% CI 0.79-0.98)."
    for limit in range(10, len(sentence)):
        assert verify_citation(_c(file="paper.pdf", page=2, location="p2", quote=trim_quote(sentence, limit)), bundle)
