"""Comprehensive tests verifying planted-error detection, sandbox, zero-fabrication citations, shared data, and CLI."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pymupdf
import pytest

from paper_auditor.cli import main as cli_main
from paper_auditor.config import AuditorSettings
from paper_auditor.ingestion.collection_loader import load_collection
from paper_auditor.pipeline.auditor import audit_collection, enforce_word_limit
from paper_auditor.schemas import Citation
from paper_auditor.verification.citation_guard import filter_and_verify_citations
from paper_auditor.verification.sandbox import check_python_code_safety


def _make_pdf(path: Path, title: str, body: str) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((48, 56), title, fontsize=13)
    rect = pymupdf.Rect(48, 82, 545, 760)
    page.insert_textbox(rect, body, fontsize=10)
    doc.save(path)
    doc.close()


def _create_synthetic_collection(root: Path) -> Path:
    col = root / "Test_Collection"
    p1 = col / "01_Paper_Planted_Error"
    p2 = col / "02_Paper_Shared_Data"
    (p1 / "data").mkdir(parents=True)
    (p2 / "data").mkdir(parents=True)

    # Paper 1 has a planted arithmetic error (12/50 reported as 35% instead of 24%) + invalid p-value + supplied script
    _make_pdf(
        p1 / "paper.pdf",
        "Genetic Risk Prediction in Framingham Offspring Cohort",
        (
            "Abstract\n"
            "We evaluated 50 patients in the Framingham Offspring cohort and found 12/50 (35.0%) "
            "developed diabetes with p = 1.45 and significant AUC = 0.89.\n\n"
            "Results\n"
            "Higher genotype score increased risk significantly in 12/50 (35.0%) subjects.\n"
        ),
    )
    df = pd.DataFrame(
        {
            "patient_id": [f"FRAM_{i:03d}" for i in range(1, 51)],
            "score": [i * 0.5 for i in range(1, 51)],
            "outcome": [1 if i <= 12 else 0 for i in range(1, 51)],
        }
    )
    df.to_excel(p1 / "data" / "cohort.xlsx", index=False)
    (p1 / "data" / "analyze.py").write_text(
        "import pandas as pd\ndf = pd.read_excel('data/cohort.xlsx')\n"
        "print('COMPUTED_RATE', df['outcome'].mean())\n",
        encoding="utf-8",
    )

    # Paper 2 shares the EXACT same Framingham Excel file & cohort reference + conflicting finding
    _make_pdf(
        p2 / "paper.pdf",
        "Validation of Genotype Score in Framingham Offspring Cohort",
        (
            "Abstract\n"
            "In the Framingham Offspring cohort (n=50), genotype score did not improve prediction "
            "and showed no significant risk gain (AUC = 0.52, p = 0.64).\n"
        ),
    )
    df.to_excel(p2 / "data" / "cohort_copy.xlsx", index=False)
    return col


def test_sandbox_blocks_network_and_destructive_code():
    ok, reason = check_python_code_safety("import requests\nrequests.get('https://evil.test')")
    assert not ok
    assert "requests" in reason

    ok2, _ = check_python_code_safety("import pandas as pd\nprint(1 + 1)")
    assert ok2


def test_summary_word_limit_enforced_to_150_words():
    long_text = " ".join(["science"] * 220)
    trimmed, count = enforce_word_limit(long_text, max_words=150)
    assert count <= 150
    assert trimmed.endswith(".")


def test_citation_guard_strips_fabricated_citations_and_keeps_verified(tmp_path: Path):
    col_dir = _create_synthetic_collection(tmp_path)
    col = load_collection(col_dir)
    bundle = col.papers[0]

    good = Citation(
        paper_id=bundle.paper_id,
        file="paper.pdf",
        page=1,
        location="Page 1, Abstract",
        quote="12/50 (35.0%)",
    )
    fabricated_quote = Citation(
        paper_id=bundle.paper_id,
        file="paper.pdf",
        page=1,
        location="Page 1, Results",
        quote="THIS SENTENCE WAS COMPLETELY FABRICATED BY AN LLM",
    )
    fabricated_file = Citation(
        paper_id=bundle.paper_id,
        file="data/nonexistent_table.csv",
        location="Line 10",
        quote="something",
    )
    verified, stripped = filter_and_verify_citations(
        [good, fabricated_quote, fabricated_file], bundle, collection=col
    )
    assert len(verified) == 1
    assert verified[0].verified is True
    assert stripped == 2


@pytest.mark.asyncio
async def test_end_to_end_audit_catches_planted_errors_shared_data_and_runs_cli(tmp_path: Path):
    col_dir = _create_synthetic_collection(tmp_path)
    out_dir = tmp_path / "out"

    settings = AuditorSettings(auditor_mode="deterministic")
    dossiers, summary, telemetry = await audit_collection(col_dir, out_dir, settings=settings)

    # 100% dossier coverage
    assert len(dossiers) == 2
    assert summary.dossiers_completed == 2
    assert telemetry.external_retrieval_enabled is False
    assert telemetry.total_citations_stripped == 0

    # Paper 1 must catch planted arithmetic error (12/50 != 35%) AND invalid p = 1.45 AND run analyze.py
    d1 = next(d for d in dossiers if d.paper_id == "01_Paper_Planted_Error")
    assert d1.summary_word_count <= 150
    assert any("24.0%" in prob for prob in d1.reporting_gaps.documented_problems)
    assert any("p = 1.45" in prob for prob in d1.reporting_gaps.documented_problems)
    assert any(
        s.script_name == "data/analyze.py" and s.status == "passed" and "0.24" in s.stdout
        for s in d1.data_and_code_check.executed_scripts
    )
    assert any(ev.verdict == "Contradicted" for ev in d1.evidence_check)

    # Collection summary must detect shared data (column/ID overlap & Framingham cohort)
    assert len(summary.shared_data_studies) >= 1
    assert (out_dir / "COLLECTION_SUMMARY.md").exists()
    assert (out_dir / "RUN_TELEMETRY.json").exists()
    assert (out_dir / "dossiers" / "01_Paper_Planted_Error_dossier.md").exists()
    assert (out_dir / "dossiers" / "02_Paper_Shared_Data_dossier.md").exists()


def test_single_command_cli_runs_cleanly(tmp_path: Path):
    col_dir = _create_synthetic_collection(tmp_path)
    cli_out = tmp_path / "cli_out"
    rc = cli_main(["--collection", str(col_dir), "--output", str(cli_out), "--mode", "deterministic"])
    assert rc == 0
    assert (cli_out / "COLLECTION_SUMMARY.md").exists()
    assert (cli_out / "RUN_TELEMETRY.json").exists()


@pytest.mark.asyncio
async def test_scientific_notation_pvalue_correction_pdf_and_readme_title(tmp_path: Path):
    col = tmp_path / "SciNot_Collection"
    p1 = col / "01_SciNot_And_Erratum"
    (p1 / "supplements").mkdir(parents=True)

    # Generic journal header in PDF, real title in README.md, valid scientific notation p-values split across lines
    _make_pdf(
        p1 / "paper.pdf",
        "original article",
        (
            "Abstract\n"
            "Sensitivity was significant at P < 10\n-16 and secondary p = 4.6 × 10^-5 in 80/100 (80.0%) cases.\n"
        ),
    )
    _make_pdf(
        p1 / "supplements" / "author_correction.pdf",
        "Author Correction",
        (
            "Correction to: Nature 2019.\n"
            "In Supplementary Table 2, columns Y and Z were inadvertently reversed.\n"
        ),
    )
    (p1 / "README.md").write_text("# Clean Real Scientific Title From README\n\nNotes.\n", encoding="utf-8")

    out_dir = tmp_path / "out_scinot"
    dossiers, _summary, telemetry = await audit_collection(
        col, out_dir, settings=AuditorSettings(auditor_mode="deterministic")
    )
    assert len(dossiers) == 1
    d = dossiers[0]
    assert d.title == "Clean Real Scientific Title From README"
    assert telemetry.total_citations_stripped == 0
    # Must NOT flag P < 10\n-16 or 4.6 x 10^-5 as invalid p-values
    assert not any("Invalid p-value" in prob for prob in d.reporting_gaps.documented_problems)
    # Must explicitly surface the author correction body
    assert any(
        "author_correction.pdf" in prob and "columns Y and Z were inadvertently reversed" in prob
        for prob in d.reporting_gaps.documented_problems
    )


def test_evr_rewards_verified_evidence_and_penalizes_waste_and_hallucinations():
    from paper_auditor.pipeline.auditor import compute_evidence_value_per_resource

    # Deterministic $0.00 run with 100% citation integrity and passing sandbox
    evr_det, cir_det = compute_evidence_value_per_resource(
        verified_claims=8,
        verified_citations=16,
        stripped_citations=0,
        sandbox_passed=2,
        sandbox_total=2,
        total_tokens=0,
        llm_calls=0,
        estimated_cost_usd=0.0,
    )
    assert cir_det == 1.0
    assert evr_det == 8.0

    # Lean hybrid run ($0.08, 44k tokens, 0 hallucinations) beats bloated RAG ($0.45, 90k tokens, 4 hallucinations)
    evr_hybrid, cir_hybrid = compute_evidence_value_per_resource(
        verified_claims=8,
        verified_citations=16,
        stripped_citations=0,
        sandbox_passed=2,
        sandbox_total=2,
        total_tokens=44_000,
        llm_calls=2,
        estimated_cost_usd=0.08,
    )
    evr_bloated, cir_bloated = compute_evidence_value_per_resource(
        verified_claims=8,
        verified_citations=12,
        stripped_citations=4,
        sandbox_passed=0,
        sandbox_total=2,
        total_tokens=90_000,
        llm_calls=25,
        estimated_cost_usd=0.45,
    )
    assert cir_hybrid == 1.0
    assert cir_bloated == 0.75
    assert evr_det > evr_hybrid > evr_bloated > 0.0


def test_excel_header_row_index_propagated_into_context_digest(tmp_path: Path):
    from paper_auditor.pipeline.auditor import _build_paper_context_digest
    from paper_auditor.verification.sandbox import DeterministicAuditFindings

    col = tmp_path / "HeaderIdx_Col"
    p1 = col / "01_TitleRows"
    (p1 / "data").mkdir(parents=True)
    _make_pdf(p1 / "paper.pdf", "Assay Study", "Abstract\nMean sensitivity was 86.7% across runs.\n")
    raw_rows = [
        ["Supplementary Table 1", None, None],
        ["Notes line", None, None],
        [None, None, None],
        ["run_id", "sensitivity_pct", "specificity_pct"],
        ["R1", 86.7, 94.0],
        ["R2", 86.7, 94.0],
    ]
    pd.DataFrame(raw_rows).to_excel(p1 / "data" / "s1.xlsx", index=False, header=False)

    loaded = load_collection(col)
    bundle = loaded.papers[0]
    assert len(bundle.tabular_profiles) == 1
    assert bundle.tabular_profiles[0].header_row_index == 3
    digest = _build_paper_context_digest(bundle, DeterministicAuditFindings())
    assert "Header row index: 3 (pass header=3 to pd.read_excel)" in digest


def test_merge_cross_paper_conflicts_deduplicates_per_paper_pair():
    from paper_auditor.pipeline.auditor import merge_cross_paper_conflicts
    from paper_auditor.schemas import ConflictItem

    det = [
        ConflictItem(topic="h1", paper_a="P1", paper_b="P2", description="heuristic 1"),
        ConflictItem(topic="h2", paper_a="P2", paper_b="P1", description="heuristic 2 dup"),
        ConflictItem(topic="h3", paper_a="P3", paper_b="P4", description="uncovered pair"),
    ]
    llm = [
        ConflictItem(topic="clean", paper_a="P1", paper_b="P2", description="verified synthesis"),
        ConflictItem(topic="self", paper_a="P1", paper_b="P1", description="must be dropped"),
    ]
    merged = merge_cross_paper_conflicts(det, llm)
    assert [c.topic for c in merged] == ["clean", "h3"]


def test_pdf_full_text_omits_references_and_resumes_appendix(tmp_path: Path):
    from paper_auditor.ingestion.collection_loader import PdfDocumentIndex, PdfPageContent

    doc = PdfDocumentIndex(
        rel_path="paper.pdf",
        abs_path=tmp_path / "paper.pdf",
        sha256="abc",
        title="Test Study",
        num_pages=6,
        pages=[
            PdfPageContent(page=1, section="Abstract", text="Abstract\nKey claim alpha."),
            PdfPageContent(page=2, section="Methods", text="Methods\nCohort n=120."),
            PdfPageContent(page=3, section="Results", text="Results\nTable 3 shows p=0.002."),
            PdfPageContent(page=4, section="Discussion", text="Discussion\nConsistent findings."),
            PdfPageContent(
                page=5,
                section="References",
                text="References\n1. Smith et al. 2019.\n2. Doe et al. 2020.",
            ),
            PdfPageContent(
                page=6,
                section="Appendix",
                text="3. Roe et al. 2021.\nAppendix A\nTable S1 raw accuracy = 94.2%.",
            ),
        ],
    )
    body = doc.full_text(max_chars=50000, exclude_references=True)
    assert "Table 3 shows p=0.002." in body
    assert "[References list omitted" in body
    assert "Smith et al. 2019" not in body
    assert "Roe et al. 2021" not in body
    assert "Appendix A" in body
    assert "Table S1 raw accuracy = 94.2%." in body


def test_pdf_full_text_preserves_head_and_tail_when_over_budget(tmp_path: Path):
    from paper_auditor.ingestion.collection_loader import PdfDocumentIndex, PdfPageContent

    pages = [
        PdfPageContent(
            page=i,
            section="Results",
            text=f"PAGE_{i}_START " + ("x" * 2000) + f" PAGE_{i}_END",
        )
        for i in range(1, 15)
    ]
    doc = PdfDocumentIndex(
        rel_path="long.pdf",
        abs_path=tmp_path / "long.pdf",
        sha256="def",
        title="Long Paper",
        num_pages=14,
        pages=pages,
    )
    out = doc.full_text(max_chars=5000, exclude_references=False)
    assert "PAGE_1_START" in out
    assert "PAGE_14_END" in out
    assert "[... middle excerpt omitted due to context budget ...]" in out
    assert len(out) <= 5050


def test_parse_pdf_recovers_real_title_when_metadata_is_journal_code(tmp_path: Path):
    import pymupdf

    from paper_auditor.ingestion.collection_loader import parse_pdf

    pdf_path = tmp_path / "coded_meta.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 60), "Journal of Food Science 2026", fontsize=9)
    page.insert_text((72, 100), "Controlled Cocoa Fermentation with Lyophilized Yeast", fontsize=18)
    page.insert_text((72, 140), "Abstract: Fermentation time decreased from 144 h to 72 h.", fontsize=10)
    doc.set_metadata({"title": "j.jfns.20261405.19"})
    doc.save(pdf_path)
    doc.close()

    parsed = parse_pdf(pdf_path, "coded_meta.pdf")
    assert parsed.title == "Controlled Cocoa Fermentation with Lyophilized Yeast"


def test_context_digest_includes_late_results_beyond_24k_chars(tmp_path: Path):
    import pymupdf

    from paper_auditor.pipeline.auditor import _build_paper_context_digest
    from paper_auditor.verification.sandbox import DeterministicAuditFindings

    col = tmp_path / "LongPaper_Col"
    p1 = col / "01_Long"
    p1.mkdir(parents=True)
    pdf_path = p1 / "paper.pdf"
    doc = pymupdf.open()
    for i in range(1, 10):
        pg = doc.new_page()
        if i < 8:
            pg.insert_text((40, 50), f"Section {i} Methods\n" + ("Method detail line. " * 200), fontsize=8)
        elif i == 8:
            pg.insert_text(
                (40, 50),
                "3. Results\nTable 3 verified sensory score = 8.45 (p = 0.0012).\n",
                fontsize=10,
            )
        else:
            pg.insert_text((40, 50), "References\n1. Author A (2024).\n", fontsize=10)
    doc.set_metadata({"title": "Long Fermentation Trial"})
    doc.save(pdf_path)
    doc.close()

    loaded = load_collection(col)
    bundle = loaded.papers[0]
    digest = _build_paper_context_digest(bundle, DeterministicAuditFindings())
    assert "Table 3 verified sensory score = 8.45 (p = 0.0012)." in digest
    assert "Author A (2024)" not in digest


def test_citation_guard_preserves_math_inequality_direction_and_normalizes_glyphs():
    from paper_auditor.verification.citation_guard import _quote_matches_text

    source = "Then H(v) + c \u2a7e 1/2 and |w(v)| \u2a7d 2L_E(v) for all t \u2a7e 0, with a \u2260 b."
    # Equivalent Unicode / ASCII glyphs match cleanly
    assert _quote_matches_text("H(v) + c >= 1/2", source)
    assert _quote_matches_text("H(v) + c \u2265 1/2", source)
    assert _quote_matches_text("|w(v)| <= 2L_E(v)", source)
    assert _quote_matches_text("a != b", source)
    # Flipped inequality direction MUST be rejected
    assert not _quote_matches_text("H(v) + c <= 1/2", source)
    assert not _quote_matches_text("H(v) + c \u2264 1/2", source)
    assert not _quote_matches_text("|w(v)| >= 2L_E(v)", source)
    assert not _quote_matches_text("a = b", source)


def test_parse_pdf_sanitizes_control_bytes_in_title_and_text(tmp_path: Path):
    import pymupdf

    from paper_auditor.ingestion.collection_loader import parse_pdf

    pdf_path = tmp_path / "ctrl.pdf"
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((50, 80), "Paired Model\x03 Evaluation\tof OCR Algorithms", fontsize=16)
    pg.insert_text((50, 120), "Abstract\nAccuracy was 94.2%\twith p\x07< 0.01.", fontsize=10)
    doc.save(pdf_path)
    doc.close()

    parsed = parse_pdf(pdf_path, "ctrl.pdf", enable_ocr=False)
    assert "\x03" not in parsed.title and "\t" not in parsed.title
    assert "\x07" not in parsed.pages[0].text and "\t" not in parsed.pages[0].text


def test_parse_pdf_offline_ocr_reads_raster_scanned_image_page(tmp_path: Path):
    import shutil

    import pymupdf

    from paper_auditor.ingestion.collection_loader import _text_layer_warning, parse_pdf

    # First render text to a raster image, then embed ONLY that raster image in a 0-text PDF
    src = pymupdf.open()
    spg = src.new_page(width=595, height=400)
    spg.insert_text(
        (50, 80),
        "SCANNED GEOTECHNICAL STUDY 1982\nAbstract: Laboratory data from 170 soils confirm K0 equals 0.45.",
        fontsize=14,
    )
    pix = spg.get_pixmap(dpi=200)
    img_bytes = pix.tobytes("png")
    src.close()

    scanned_path = tmp_path / "scanned_raster.pdf"
    dst = pymupdf.open()
    dpg = dst.new_page(width=595, height=400)
    dpg.insert_image(dpg.rect, stream=img_bytes)
    dst.save(scanned_path)
    dst.close()

    # With OCR disabled -> graceful 0-text warning
    no_ocr = parse_pdf(scanned_path, "scanned_raster.pdf", enable_ocr=False)
    assert no_ocr.ocr_pages == 0
    assert "no extractable text layer" in (_text_layer_warning(no_ocr) or "")

    # With OCR enabled (when tesseract is installed on host) -> text recovered offline
    if shutil.which("tesseract"):
        with_ocr = parse_pdf(scanned_path, "scanned_raster.pdf", enable_ocr=True)
        assert with_ocr.ocr_pages == 1
        combined = with_ocr.full_text()
        assert "170" in combined or "soils" in combined.lower()
        assert "Offline Tesseract OCR" in (_text_layer_warning(with_ocr) or "")


def test_parse_pdf_offline_ocr_triggers_on_watermarked_scanned_page(tmp_path: Path):
    import shutil

    import pymupdf

    from paper_auditor.ingestion.collection_loader import parse_pdf

    if not shutil.which("tesseract"):
        return

    src = pymupdf.open()
    spg = src.new_page(width=595, height=400)
    spg.insert_text(
        (50, 80),
        "A MODEL FOR INTERSTELLAR CLOUD CHEMISTRY\nAbstract: Comprehensive library of 1423 reactions for 137 species.",
        fontsize=14,
    )
    img_bytes = spg.get_pixmap(dpi=200).tobytes("png")
    src.close()

    wm_pdf = tmp_path / "watermarked_scan.pdf"
    dst = pymupdf.open()
    dpg = dst.new_page(width=595, height=400)
    dpg.insert_image(dpg.rect, stream=img_bytes)
    # 45-char archive watermark (would have defeated a <20-char trigger)
    dpg.insert_text((20, 385), "Provided by the NASA Astrophysics Data System", fontsize=8)
    dst.save(wm_pdf)
    dst.close()

    parsed = parse_pdf(wm_pdf, "watermarked_scan.pdf", enable_ocr=True)
    assert parsed.ocr_pages == 1
    assert "1423" in parsed.full_text() or "reactions" in parsed.full_text().lower()


@pytest.mark.asyncio
async def test_uniform_font_pdf_title_and_no_duplicate_deterministic_summary(tmp_path: Path):
    """Uniform-font PDFs must not swallow the whole first page into title or duplicate title in Summary."""
    col = tmp_path / "col"
    pdir = col / "01_Uniform_Font_Paper"
    pdir.mkdir(parents=True)
    _make_pdf(
        pdir / "paper.pdf",
        "",
        (
            "Soil Moisture Sensors in Highland Coffee Farms\n"
            "Abstract\n"
            "We evaluated 30 plots and observed a significant 18% yield improvement (p = 0.02).\n"
            "Methods\n"
            "Plots were randomized across three elevations."
        ),
    )

    dossiers, _summary, _tel = await audit_collection(
        col, tmp_path / "out", settings=AuditorSettings(auditor_mode="deterministic")
    )
    assert len(dossiers) == 1
    d = dossiers[0]
    assert d.title == "Soil Moisture Sensors in Highland Coffee Farms"
    assert d.summary.count("Soil Moisture Sensors in Highland Coffee Farms") == 1

