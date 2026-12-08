"""Unit and end-to-end tests for Rule 5(a)(ii) cited-resource fetching and Rule 5(b) firewall."""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import tarfile
import urllib.request
import zipfile
from pathlib import Path

import pymupdf
import pytest

from paper_auditor.cli import build_parser
from paper_auditor.config import AuditorSettings
from paper_auditor.ingestion.collection_loader import (
    PdfDocumentIndex,
    PdfPageContent,
    ingest_fetched_files,
    load_collection,
)
from paper_auditor.ingestion.resource_fetcher import (
    _BlockedRedirectError,
    _safe_extract_tar_gz,
    _safe_extract_zip,
    _SafeRedirectHandler,
    extract_cited_resources,
    fetch_cited_resources_for_pdf,
    validate_resource_url,
)
from paper_auditor.pipeline.auditor import audit_collection
from paper_auditor.schemas import Citation
from paper_auditor.verification.citation_guard import verify_citation


def _make_pdf_index(pages: list[tuple[int, str, str]]) -> PdfDocumentIndex:
    return PdfDocumentIndex(
        rel_path="paper.pdf",
        abs_path=Path("/tmp/paper.pdf"),
        sha256="0" * 64,
        title="Synthetic Test Paper",
        num_pages=len(pages),
        pages=[PdfPageContent(page=p, section=sec, text=txt) for p, sec, txt in pages],
    )


def _build_tar_gz(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in entries.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def _build_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _create_pdf_file(path: Path, pages_text: list[str]) -> None:
    doc = pymupdf.open()
    for txt in pages_text:
        page = doc.new_page()
        page.insert_text((50, 72), txt, fontsize=10)
    doc.save(path)
    doc.close()


# ---- 1. Extraction & bibliography omission ----
def test_extract_cited_resources_all_connectors_and_excludes_references():
    pdf_idx = _make_pdf_index(
        [
            (
                1,
                "Abstract",
                "We evaluated a clinical cohort. Direct table: https://example.org/files/cohort_v2.csv.",
            ),
            (
                2,
                "Methods",
                ("Code is hosted at https://github.com/BioLab/Alpha-\nPipeline.git and "
                "https://gitlab.com/Org/StatsRepo.\n"
                "Expression data are deposited in NCBI GEO under accession GSE123456.\n"
                "Zenodo archive: 10.5281/zenodo.9876543, Figshare: 10.6084/m9.figshare.7654321, "
                "OSF: https://osf.io/ab12c/, Dryad: 10.5061/dryad.5qfttdz0p."),
            ),
            (
                3,
                "References",
                ("References\n"
                "1. Smith et al. https://github.com/OtherAuthor/ShouldBeIgnored\n"
                "2. Doe et al. GSE999999 and 10.5281/zenodo.1111111.\n"
                "Data Availability\n"
                "Controlled individual-level data are available via Synapse syn18485175 and dbGaP phs000424.v8.p2."),
            ),
        ]
    )

    found = extract_cited_resources(pdf_idx, max_resources=20)
    by_id = {(r.kind, r.identifier): r for r in found}

    # A URL broken at a hyphen keeps it (typesetters do not hyphenate URLs: "Multicore-\nTSNE" is
    # the repo "Multicore-TSNE"); the unhyphenated spelling is kept as the fallback identifier.
    assert ("github_repo", "BioLab/Alpha-Pipeline") in by_id
    assert by_id[("github_repo", "BioLab/Alpha-Pipeline")].alt_identifier == "BioLab/AlphaPipeline"
    assert ("gitlab_repo", "Org/StatsRepo") in by_id
    assert ("zenodo", "zenodo:9876543") in by_id
    assert ("figshare", "figshare:7654321") in by_id
    assert ("osf", "osf:ab12c") in by_id
    assert ("dryad", "10.5061/dryad.5qfttdz0p") in by_id
    assert ("ncbi_geo", "GSE123456") in by_id
    assert ("direct_file", "https://example.org/files/cohort_v2.csv") in by_id

    # Resumed after References when 'Data Availability' heading appeared!
    assert ("restricted_portal", "syn18485175") in by_id
    assert ("restricted_portal", "phs000424.v8.p2") in by_id

    # Strictly ignored entries inside References!
    assert ("github_repo", "OtherAuthor/ShouldBeIgnored") not in by_id
    assert ("ncbi_geo", "GSE999999") not in by_id
    assert ("zenodo", "zenodo:1111111") not in by_id


# ---- 2. Hard Rule 5(b) firewall & Anti-SSRF ----
@pytest.mark.parametrize(
    "url",
    [
        "https://www.google.com/search?q=paper+review",
        "https://scholar.google.com/citations?user=123",
        "https://pubpeer.com/publications/ABCDEF123",
        "https://retractionwatch.com/2025/01/paper-retracted/",
        "https://en.wikipedia.org/wiki/Reproducibility",
        "https://www.reddit.com/r/science/comments/abc",
        "https://x.com/researcher/status/12345",
        "https://api.semanticscholar.org/graph/v1/paper/123",
        "https://example.org/journal/retraction-notice.pdf",
        "https://example.org/article/erratum_2025.csv",
        "https://example.org/article/corrigendum.zip",
        "https://example.org/article/peer-review-report.pdf",
        "https://example.org/article/matters_arising.csv",
        "https://github.com/critic/paper-reanalysis/issues/1",
    ],
)
def test_rule_5b_blocks_search_engines_and_third_party_assessments(url: str):
    ok, status, _ = validate_resource_url(url, resolve_dns=False)
    assert ok is False
    assert status == "blocked_rule_5b"


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/data.csv",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal.csv",
        "http://192.168.1.10/secret.zip",
        "http://[::1]/data.csv",
        "http://[::ffff:127.0.0.1]/data.csv",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://localhost:8080/data.csv",
        "http://metadata.local/data.csv",
        "file:///etc/passwd",
        "ftp://example.org/data.csv",
    ],
)
def test_ssrf_blocks_private_loopback_metadata_and_bad_schemes(url: str):
    ok, status, _ = validate_resource_url(url, resolve_dns=False)
    assert ok is False
    assert status == "blocked_ssrf"


def test_allows_legitimate_scientific_data_urls():
    for url in (
        "https://github.com/org/repro-code",
        "https://codeload.github.com/org/repro-code/tar.gz/HEAD",
        "https://zenodo.org/api/records/123456",
        "https://api.figshare.com/v2/articles/654321",
        "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE123nnn/GSE123456/matrix/GSE123456_series_matrix.txt.gz",
        "https://storage.googleapis.com/public-cohort/table1.csv",
    ):
        ok, status, reason = validate_resource_url(url, resolve_dns=False)
        assert ok is True, f"Unexpectedly blocked {url}: {status} {reason}"


def test_redirect_handler_blocks_ssrf_and_rule_5b_hops():
    handler = _SafeRedirectHandler(resolve_dns=False)
    req = urllib.request.Request("https://zenodo.org/records/12345")

    with pytest.raises(_BlockedRedirectError) as exc_ssrf:
        handler.redirect_request(req, None, 302, "Found", {}, "http://169.254.169.254/latest/meta-data/")
    assert exc_ssrf.value.status == "blocked_ssrf"

    with pytest.raises(_BlockedRedirectError) as exc_5b:
        handler.redirect_request(req, None, 302, "Found", {}, "https://pubpeer.com/publications/999")
    assert exc_5b.value.status == "blocked_rule_5b"


# ---- 3. Archive safety (Zip-Slip, Tar-Slip, symlinks, bombs) ----
def test_safe_extract_tar_gz_blocks_traversal_symlinks_and_bombs(tmp_path: Path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        # Legitimate scientific CSV inside repo-main/
        good = b"id,value\n1,42\n"
        ti_good = tarfile.TarInfo("repo-main/data/ok.csv")
        ti_good.size = len(good)
        tf.addfile(ti_good, io.BytesIO(good))

        # Tar-Slip attempt
        evil = b"pwned"
        ti_slip = tarfile.TarInfo("repo-main/../../escape.csv")
        ti_slip.size = len(evil)
        tf.addfile(ti_slip, io.BytesIO(evil))

        # Symlink attempt
        ti_sym = tarfile.TarInfo("repo-main/link.csv")
        ti_sym.type = tarfile.SYMTYPE
        ti_sym.linkname = "/etc/passwd"
        tf.addfile(ti_sym)

        # Hidden dotfile (.env)
        env = b"API_KEY=leak"
        ti_env = tarfile.TarInfo("repo-main/.env")
        ti_env.size = len(env)
        tf.addfile(ti_env, io.BytesIO(env))

        # Disallowed executable binary
        exe = b"MZ\x90\x00"
        ti_exe = tarfile.TarInfo("repo-main/tool.exe")
        ti_exe.size = len(exe)
        tf.addfile(ti_exe, io.BytesIO(exe))

    dest = tmp_path / "extracted"
    files = _safe_extract_tar_gz(buf.getvalue(), dest, max_total_bytes=1024)
    assert [f.name for f in files] == ["ok.csv"]
    assert not (tmp_path / "escape.csv").exists()
    assert not (dest / ".env").exists()
    assert not (dest / "tool.exe").exists()


def test_safe_extract_zip_blocks_zip_slip_symlinks_and_size_cap(tmp_path: Path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("tables/good.csv", "a,b\n1,2\n")
        zf.writestr("../../evil.csv", "pwned")
        zf.writestr("huge.csv", "x" * 5000)
        # Unix symlink entry
        sym_info = zipfile.ZipInfo("symlink.csv")
        sym_info.external_attr = (0o120777 << 16)
        zf.writestr(sym_info, "/etc/passwd")

    dest = tmp_path / "zip_out"
    files = _safe_extract_zip(buf.getvalue(), dest, max_total_bytes=1024)
    assert [f.name for f in files] == ["good.csv"]
    assert not (tmp_path / "evil.csv").exists()
    assert not (dest / "huge.csv").exists()
    assert not (dest / "symlink.csv").exists()


# ---- 4. Multi-connector offline tests (Zenodo, GEO + gzip bomb, restricted, Rule 5b) ----
def test_connectors_zenodo_geo_restricted_and_rule_5b(tmp_path: Path):
    pdf_idx = _make_pdf_index(
        [
            (
                1,
                "Data Availability",
                ("Zenodo: 10.5281/zenodo.424242. GEO: GSE54321. "
                "Controlled: syn18485175. "
                "Bad critic link: https://github.com/critic/paper-reanalysis/blob/main/erratum.py."),
            )
        ]
    )

    geo_gz = gzip.compress(b"sample_id\tscore\nS1\t0.85\nS2\t0.92\n")
    zen_meta = json.dumps(
        {
            "files": [
                {
                    "key": "results.csv",
                    "size": 24,
                    "links": {"self": "https://zenodo.org/api/files/results.csv"},
                }
            ]
        }
    ).encode()

    called_urls: list[str] = []

    def mock_dl(url: str, timeout_s: float, max_bytes: int):
        called_urls.append(url)
        if url == "https://zenodo.org/api/records/424242":
            return zen_meta, None, ""
        if url == "https://zenodo.org/api/files/results.csv":
            return b"arm,rate\nA,0.75\nB,0.50\n", None, ""
        if "GSE54321_series_matrix.txt.gz" in url:
            return geo_gz, None, ""
        return None, "failed", f"unexpected {url}"

    recs = fetch_cited_resources_for_pdf(pdf_idx, tmp_path / "stage", downloader=mock_dl)
    by_kind = {r.kind: r for r in recs}

    assert by_kind["zenodo"].status == "fetched"
    assert len(by_kind["zenodo"].local_files) == 1
    assert by_kind["ncbi_geo"].status == "fetched"
    assert by_kind["ncbi_geo"].local_files[0].endswith("GSE54321_series_matrix.tsv")
    assert by_kind["restricted_portal"].status == "restricted"
    assert by_kind["github_repo"].status == "blocked_rule_5b"
    # Confirm neither restricted portal nor Rule 5(b)-blocked repo triggered any download!
    assert all("syn18485175" not in u and "reanalysis" not in u for u in called_urls)


def test_geo_gzip_bomb_rejected_by_cap(tmp_path: Path):
    pdf_idx = _make_pdf_index([(1, "Data Availability", "GEO dataset GSE77777.")])
    bomb_gz = gzip.compress(b"A" * 20_000)

    def mock_dl(url: str, timeout_s: float, max_bytes: int):
        return bomb_gz, None, ""

    recs = fetch_cited_resources_for_pdf(
        pdf_idx, tmp_path / "stage", max_file_bytes=4096, downloader=mock_dl
    )
    assert len(recs) == 1
    assert recs[0].status == "skipped_size"


# ---- 5. End-to-end PDF-only collection audit with Rule 5(a)(ii) fetch + Sandbox + CitationGuard ----
def test_e2e_pdf_only_collection_fetches_ingests_sandboxes_and_cites(tmp_path: Path):
    col_dir = tmp_path / "collection"
    paper_dir = col_dir / "01_PDF_Only_Paper"
    paper_dir.mkdir(parents=True)
    _create_pdf_file(
        paper_dir / "paper.pdf",
        [
            ("Evaluating Cohort Biomarker Accuracy\n"
            "Abstract\n"
            "We evaluated 40 patients and found a significant response rate of 28/40 (70.0%) in the treated cohort.\n"
            "Data Availability\n"
            "Code and de-identified cohort CSV are publicly available at https://github.com/TestOrg/BioRepro.\n"
            "Restricted raw sequencing files are hosted at Synapse syn18485175.")
        ],
    )

    repo_tar = _build_tar_gz(
        {
            "BioRepro-main/data/cohort.csv": b"patient_id,treated,responded\nP001,1,1\nP002,1,1\nP003,1,0\nP004,1,1\n",
            "BioRepro-main/analysis.py": (
                b"import pandas as pd\n"
                b"df = pd.read_csv('data/cohort.csv')\n"
                b"print('MEAN_RESPONDED:', round(df['responded'].mean(), 4))\n"
            ),
            # Packaging boilerplate should be indexed but skipped from auto-execution
            "BioRepro-main/setup.py": b"raise RuntimeError('setup.py must not be auto-executed')\n",
        }
    )

    def mock_dl(url: str, timeout_s: float, max_bytes: int):
        if url == "https://codeload.github.com/TestOrg/BioRepro/tar.gz/HEAD":
            return repo_tar, None, ""
        return None, "failed", f"unexpected {url}"

    out_dir = tmp_path / "outputs"
    settings = AuditorSettings(
        auditor_mode="deterministic",
        allow_cited_resource_fetch=True,
        fetch_in_deterministic_mode=True,
    )
    dossiers, _summary, telemetry = asyncio.run(
        audit_collection(col_dir, out_dir, settings=settings, resource_downloader=mock_dl)
    )

    # Rule 5(b) remains strictly disabled while Rule 5(a)(ii) fetched 1 resource
    assert telemetry.external_retrieval_enabled is False
    assert telemetry.cited_resource_fetch_enabled is True
    assert telemetry.cited_resources_fetched == 1
    assert len(dossiers) == 1

    # Original supplied folder MUST NOT be mutated
    assert [p.name for p in paper_dir.iterdir()] == ["paper.pdf"]

    dossier = dossiers[0]
    # Sandbox ran BOTH the auto-generated data profiler on fetched/ CSV AND fetched/ analysis.py,
    # and skipped setup.py boilerplate!
    scripts = {lg.script_name: lg for lg in dossier.data_and_code_check.executed_scripts}
    assert any(name.endswith("_data_profile.py") and lg.status == "passed" for name, lg in scripts.items())
    analysis_logs = [lg for name, lg in scripts.items() if name.endswith("analysis.py")]
    assert len(analysis_logs) == 1
    assert analysis_logs[0].status == "passed"
    assert "MEAN_RESPONDED: 0.75" in analysis_logs[0].stdout
    assert not any(name.endswith("setup.py") for name in scripts)

    # Verified & restricted portal notices surfaced cleanly in dossier
    assert any("BioRepro" in v for v in dossier.data_and_code_check.verified)
    assert any("syn18485175" in c for c in dossier.data_and_code_check.could_not_run)
    assert any("syn18485175" in m for m in dossier.reporting_gaps.missing_information)

    # CitationGuard can verify verbatim rows directly against staged fetched/... CSV!
    col = load_collection(col_dir)
    bundle = col.papers[0]
    ingest_fetched_files(bundle, out_dir / "_fetched_resources" / "01_PDF_Only_Paper")
    csv_rel = next(p for p in bundle.all_rel_paths() if p.endswith("cohort.csv"))
    cite = Citation(
        paper_id=bundle.paper_id,
        file=csv_rel,
        location="Fetched CSV row",
        quote="P001,1,1",
    )
    verified = verify_citation(cite, bundle)
    assert verified is not None and verified.verified is True

    # Summary markdown distinguishes Rule 5(b) vs Rule 5(a)(ii)
    summary_md = (out_dir / "COLLECTION_SUMMARY.md").read_text(encoding="utf-8")
    assert "Rule 5(b)" in summary_md
    assert "Rule 5(a)(ii)" in summary_md


# ---- 6. CLI flags ----
def test_cli_fetch_resource_flags():
    parser = build_parser()
    args_default = parser.parse_args(["--collection", "/tmp/x"])
    assert args_default.fetch_resources is False
    assert args_default.no_fetch_resources is False

    args_on = parser.parse_args(["--collection", "/tmp/x", "--fetch-resources"])
    assert args_on.fetch_resources is True

    args_off = parser.parse_args(["--collection", "/tmp/x", "--no-fetch-resources"])
    assert args_off.no_fetch_resources is True


def test_short_paper_excludes_references_bibliography():
    pdf_idx = _make_pdf_index(
        [
            (
                1,
                "Abstract",
                (
                    "Brief Report: our code is at https://github.com/OwnLab/ShortRepo.\n"
                    "References\n"
                    "1. Prior work: https://github.com/ThirdParty/RefOnlyRepo and GSE888888.\n"
                ),
            )
        ]
    )
    found = extract_cited_resources(pdf_idx)
    ids = {r.identifier for r in found}
    assert "OwnLab/ShortRepo" in ids
    assert "ThirdParty/RefOnlyRepo" not in ids
    assert "GSE888888" not in ids


def test_fetched_pdf_not_flagged_by_blind_regex_arithmetic_scanner(tmp_path: Path):
    from paper_auditor.verification.sandbox import run_deterministic_paper_checks

    paper_dir = tmp_path / "col" / "01_Clean_Paper"
    paper_dir.mkdir(parents=True)
    _create_pdf_file(paper_dir / "paper.pdf", ["Clean paper with 10/20 (50.0%) valid result."])

    stage_dir = tmp_path / "stage"
    stage_dir.mkdir()
    # Third-party manual PDF inside fetched/ with a contrived fraction mismatch
    _create_pdf_file(stage_dir / "library_manual.pdf", ["Manual note: 1/10 (95%) example typo."])

    bundle = load_collection(tmp_path / "col").papers[0]
    ingest_fetched_files(bundle, stage_dir)
    findings = run_deterministic_paper_checks(bundle)
    assert findings.anomalies == []


def test_relative_output_dir_fetches_tar_and_zip_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """CLI default `--output ./outputs` is relative; tar/zip extraction must resolve staging_dir cleanly."""
    monkeypatch.chdir(tmp_path)
    col_dir = Path("collection")
    paper_dir = col_dir / "01_Rel_Out_Paper"
    paper_dir.mkdir(parents=True)
    _create_pdf_file(
        paper_dir / "paper.pdf",
        [
            ("Relative Output Dir Test\n"
            "Data Availability\n"
            "Code at https://github.com/RelOrg/RelRepo and archive https://example.org/data.zip.")
        ],
    )

    repo_tar = _build_tar_gz({"RelRepo-main/data.csv": b"x,y\n1,2\n3,4\n"})
    extra_zip = _build_zip({"extra.csv": b"a,b\n5,6\n7,8\n"})

    def mock_dl(url: str, timeout_s: float, max_bytes: int):
        if "codeload.github.com/RelOrg/RelRepo" in url:
            return repo_tar, None, ""
        if url == "https://example.org/data.zip":
            return extra_zip, None, ""
        return None, "failed", f"unexpected {url}"

    settings = AuditorSettings(
        auditor_mode="deterministic",
        allow_cited_resource_fetch=True,
        fetch_in_deterministic_mode=True,
    )
    dossiers, _summary, telemetry = asyncio.run(
        audit_collection(col_dir, Path("outputs/rel_run"), settings=settings, resource_downloader=mock_dl)
    )
    assert telemetry.cited_resources_fetched == 2
    assert len(dossiers) == 1
    assert any("RelOrg/RelRepo" in v for v in dossiers[0].data_and_code_check.verified)
    assert any("data.zip" in v for v in dossiers[0].data_and_code_check.verified)


