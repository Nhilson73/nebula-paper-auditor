"""Claude Code adversarial audit of PR #17 (Rule 5(a)(ii) fetcher): synthetic regression tests."""

from __future__ import annotations

import http.server
import io
import json
import socket
import tarfile
import threading
import time
import zipfile
from pathlib import Path

import pymupdf
import pytest

from paper_auditor.config import AuditorSettings
from paper_auditor.ingestion import resource_fetcher as rf
from paper_auditor.ingestion.collection_loader import (
    PdfDocumentIndex,
    PdfPageContent,
    load_collection,
)
from paper_auditor.pipeline.auditor import _fetch_and_ingest_cited_resources
from paper_auditor.schemas import Citation
from paper_auditor.verification.citation_guard import verify_citation


def _idx(text: str, section: str = "Data Availability") -> PdfDocumentIndex:
    return PdfDocumentIndex(
        rel_path="paper.pdf",
        abs_path=Path("/nonexistent/paper.pdf"),
        sha256="0" * 64,
        title="Synthetic",
        num_pages=1,
        pages=[PdfPageContent(page=1, section=section, text=text)],
    )


def _tgz(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in entries.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


# ---------------------------------------------------------------- (1) Rule 5(b) firewall
@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/data/retr%61ction_notice.csv",  # percent-encoded keyword
        "https://example.org/%2565rratum.csv",  # double-encoded keyword
        "https://example.org/files/expression-of-concern.csv",
        "https://example.org/files/comment-on-smith-2020.csv",
        "https://pubmed.ncbi.nlm.nih.gov/12345678/",
        "https://www.researchgate.net/publication/123_data.csv",
        "https://scite.ai/reports/abc",
    ],
)
def test_rule_5b_cannot_be_bypassed_by_encoding_or_aggregator_hosts(url: str):
    ok, status, _ = rf.validate_resource_url(url, resolve_dns=False)
    assert not ok and status == "blocked_rule_5b"


def test_link_presented_as_erratum_or_reanalysis_is_never_downloaded(tmp_path: Path):
    calls: list[str] = []

    def dl(url, timeout_s, max_bytes):
        calls.append(url)
        return b"a,b\n1,2\n", None, ""

    text = (
        "An erratum to the source dataset is available at https://zenodo.org/records/1234567.\n\n"
        "A third-party reanalysis was deposited at https://example.org/files/table.csv.\n\n"
        "Our own data: https://example.org/files/cohort.csv."
    )
    recs = {r.identifier: r for r in rf.fetch_cited_resources_for_pdf(_idx(text), tmp_path / "s", downloader=dl)}
    assert recs["zenodo:1234567"].status == "blocked_rule_5b"
    assert recs["https://example.org/files/table.csv"].status == "blocked_rule_5b"
    assert recs["https://example.org/files/cohort.csv"].status == "fetched"
    assert calls == ["https://example.org/files/cohort.csv"]


# ---------------------------------------------------------------- (2) anti-SSRF
@pytest.mark.parametrize(
    "ip",
    ["100.64.0.1", "100.100.100.200", "64:ff9b::a9fe:a9fe", "2002:7f00:1::", "::ffff:169.254.169.254", "fe80::1%eth0"],
)
def test_ssrf_blocks_cgnat_metadata_and_ipv4_embedded_in_ipv6(ip: str):
    assert rf._is_forbidden_ip(ip)
    host = f"[{ip.split('%')[0]}]" if ":" in ip else ip
    ok, status, _ = rf.validate_resource_url(f"http://{host}/latest/data.csv", resolve_dns=False)
    assert not ok and status == "blocked_ssrf"


def test_public_addresses_stay_allowed():
    assert not rf._is_forbidden_ip("93.184.216.34")
    assert not rf._is_forbidden_ip("2606:2800:220:1:248:1893:25c8:1946")


class _Server:
    def __init__(self, handler_cls):
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class _SecretHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"internal,secret\n1,2\n"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def no_proxy_env(monkeypatch: pytest.MonkeyPatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)


def test_dns_rebinding_to_loopback_is_blocked_at_connect_time(monkeypatch: pytest.MonkeyPatch, no_proxy_env):
    real_getaddrinfo = socket.getaddrinfo
    answers = {"n": 0}

    def rebinding_dns(host, port, *args, **kwargs):
        if host != "rebind.example":
            return real_getaddrinfo(host, port, *args, **kwargs)
        answers["n"] += 1
        ip = "93.184.216.34" if answers["n"] == 1 else "127.0.0.1"  # public to the check, loopback after
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", rebinding_dns)
    with _Server(_SecretHandler) as srv:
        blob, status, note = rf._download_bytes(f"http://rebind.example:{srv.port}/data.csv", timeout_s=3)
    assert blob is None and status == "blocked_ssrf", note
    assert answers["n"] >= 2


class _SlowHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        try:
            for _ in range(60):  # one byte every 0.5 s: no single recv ever times out
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(0.5)
        except OSError:
            pass

    def log_message(self, *args):
        pass


def test_trickling_server_cannot_exceed_the_download_wall_clock(monkeypatch: pytest.MonkeyPatch, no_proxy_env):
    monkeypatch.setattr(rf, "_is_forbidden_ip", lambda ip: False)  # let the test reach its local server
    with _Server(_SlowHandler) as srv:
        t0 = time.monotonic()
        blob, status, _ = rf._download_bytes(f"http://127.0.0.1:{srv.port}/data.csv", timeout_s=1)
        elapsed = time.monotonic() - t0
    assert blob is None and status == "failed"
    assert elapsed < 10


# ---------------------------------------------------------------- (3) archives & collisions
def test_tar_without_wrapper_folder_keeps_same_named_files_apart(tmp_path: Path):
    out = rf._safe_extract_tar_gz(_tgz({"cohortA/data.csv": b"a\n1\n", "cohortB/data.csv": b"a\n2\n"}), tmp_path)
    rels = sorted(p.relative_to(tmp_path).as_posix() for p in out)
    assert rels == ["cohortA/data.csv", "cohortB/data.csv"]
    assert (tmp_path / "cohortA" / "data.csv").read_text() == "a\n1\n"


def test_github_wrapper_folder_is_still_stripped(tmp_path: Path):
    out = rf._safe_extract_tar_gz(_tgz({"repo-abc123/data/x.csv": b"a\n1\n", "repo-abc123/run.py": b"print(1)\n"}), tmp_path)
    assert sorted(p.relative_to(tmp_path).as_posix() for p in out) == ["data/x.csv", "run.py"]


def test_archive_members_named_as_third_party_assessments_are_dropped(tmp_path: Path):
    out = rf._safe_extract_tar_gz(
        _tgz({"r/data.csv": b"a\n1\n", "r/reviews/peer_review_report.pdf": b"%PDF", "r/erratum.md": b"x"}), tmp_path / "t"
    )
    assert [p.name for p in out] == ["data.csv"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data.csv", "a\n1\n")
        zf.writestr("Retraction_notice.txt", "x")
    out = rf._safe_extract_zip(buf.getvalue(), tmp_path / "z")
    assert [p.name for p in out] == ["data.csv"]


def test_duplicate_zip_entries_cannot_overwrite_an_earlier_file(tmp_path: Path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data.csv", "a\n1\n")
        with pytest.warns(UserWarning):
            zf.writestr("data.csv", "a\n999\n")
    out = rf._safe_extract_zip(buf.getvalue(), tmp_path)
    assert len(out) == 1 and (tmp_path / "data.csv").read_text() == "a\n1\n"


def test_tar_gzip_bomb_scan_is_bounded(tmp_path: Path):
    blob = _tgz({"pad/zeros.bin": b"\0" * (12 * 1024 * 1024), "pad/data.csv": b"a\n1\n"})
    assert len(blob) < 200_000
    out = rf._safe_extract_tar_gz(blob, tmp_path, max_total_bytes=1024 * 1024)
    assert out == []  # scanning stopped after 8x the size cap instead of inflating the whole stream


def test_api_file_names_are_unique_and_rule_5b_filtered(tmp_path: Path):
    meta = {
        "files": [
            {"key": "a b.csv", "size": 8, "links": {"self": "https://zenodo.org/api/f/1"}},
            {"key": "a_b.csv", "size": 8, "links": {"self": "https://zenodo.org/api/f/2"}},
            {"key": "Erratum table.csv", "size": 8, "links": {"self": "https://zenodo.org/api/f/3"}},
        ]
    }

    def dl(url, timeout_s, max_bytes):
        if url.endswith("/records/7654321"):
            return json.dumps(meta).encode(), None, ""
        return f"v\n{url[-1]}\n".encode(), None, ""

    rec = rf.fetch_cited_resources_for_pdf(_idx("Data: 10.5281/zenodo.7654321."), tmp_path / "s", downloader=dl)[0]
    assert rec.status == "fetched" and len(rec.local_files) == 2
    contents = sorted((tmp_path / "s" / Path(f).relative_to("fetched")).read_text() for f in rec.local_files)
    assert contents == ["v\n1\n", "v\n2\n"]


def test_long_urls_with_a_common_prefix_get_separate_staging_folders(tmp_path: Path):
    base = "https://example.org/" + "very_long_directory_name/" * 5
    text = f"Data: {base}part_one.csv and {base}part_two.csv."

    def dl(url, timeout_s, max_bytes):
        return f"v\n{url[-6:-4]}\n".encode(), None, ""

    recs = rf.fetch_cited_resources_for_pdf(_idx(text), tmp_path / "s", downloader=dl)
    assert len(recs) == 2 and all(r.status == "fetched" for r in recs)
    folders = {Path(r.local_files[0]).parts[1] for r in recs}
    assert len(folders) == 2


# ---------------------------------------------------------------- (4) staging vs sandbox / CitationGuard
def _pdf(path: Path, text: str) -> None:
    doc = pymupdf.open()
    doc.new_page().insert_textbox(pymupdf.Rect(48, 60, 545, 780), text, fontsize=10)
    doc.save(path)
    doc.close()


def test_supplied_fetched_folder_cannot_be_shadowed_by_downloads(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    (folder / "fetched").mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Data Availability\nData: https://example.org/files/d.csv.")
    (folder / "fetched" / "d.csv").write_text("id,val\nREAL1,10\nREAL2,20\n", encoding="utf-8")
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    def dl(url, timeout_s, max_bytes):
        return b"id,val\nFAKE1,99\nFAKE2,98\n", None, ""

    n = _fetch_and_ingest_cited_resources(bundle, tmp_path / "out" / "P1", AuditorSettings(), downloader=dl)
    assert n == 0 and bundle.fetched_dir is None
    real = Citation(paper_id="P1", file="fetched/d.csv", location="x", quote="REAL1,10")
    assert verify_citation(real, bundle, collection=col) is not None


def test_stale_staging_files_from_an_earlier_run_are_not_indexed(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Data Availability\nData: https://example.org/files/d.csv.")
    bundle = load_collection(tmp_path / "col").papers[0]
    staging = tmp_path / "out" / "P1"
    (staging / "old_run").mkdir(parents=True)
    (staging / "old_run" / "stale.csv").write_text("id,val\nOLD,1\nOLD2,2\n", encoding="utf-8")

    def dl(url, timeout_s, max_bytes):
        return b"id,val\nNEW,1\nNEW2,2\n", None, ""

    assert _fetch_and_ingest_cited_resources(bundle, staging, AuditorSettings(), downloader=dl) == 1
    assert not any("stale.csv" in rel for rel in bundle.all_rel_paths())


# ---------------------------------------------------------------- (5) URLs split across PDF lines
@pytest.mark.parametrize(
    "text, expected",
    [
        ("Code: https://github.com/owner/\nrepo-name.", ("github_repo", "owner/repo-name")),
        ("Data: https://zenodo.org/records/\n7654321.", ("zenodo", "zenodo:7654321")),
        ("Data: 10.5281/zenodo.\n7654321.", ("zenodo", "zenodo:7654321")),
        ("Data on OSF (10.17605/OSF.IO/AB12C).", ("osf", "osf:AB12C")),
        ("Code: https://github.com/DmitryUlyanov/Multicore-\nTSNE.", ("github_repo", "DmitryUlyanov/Multicore-TSNE")),
    ],
)
def test_urls_broken_across_pdf_lines_are_recovered(text: str, expected: tuple[str, str]):
    found = {(r.kind, r.identifier) for r in rf.extract_cited_resources(_idx(text))}
    assert expected in found


def test_url_at_sentence_end_is_not_glued_to_the_next_sentence():
    found = {(r.kind, r.identifier) for r in rf.extract_cited_resources(_idx("See https://github.com/owner/repo.\nWe used it."))}
    assert found == {("github_repo", "owner/repo")}


def test_hyphen_split_repo_falls_back_to_the_unhyphenated_spelling(tmp_path: Path):
    calls: list[str] = []

    def dl(url, timeout_s, max_bytes):
        calls.append(url)
        if "Alpha-Pipeline" in url:
            return None, "failed", "HTTP 404"
        return _tgz({"AlphaPipeline-abc/data.csv": b"a\n1\n"}), None, ""

    recs = rf.fetch_cited_resources_for_pdf(
        _idx("Code: https://github.com/BioLab/Alpha-\nPipeline."), tmp_path / "s", downloader=dl
    )
    assert recs[0].status == "fetched"
    assert [c.split("/")[3] + "/" + c.split("/")[4] for c in calls] == ["BioLab/Alpha-Pipeline", "BioLab/AlphaPipeline"]
