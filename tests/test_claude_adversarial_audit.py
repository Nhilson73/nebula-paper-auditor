"""Regression tests for the Claude Code white-box adversarial audit (synthetic data only)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pymupdf
import pytest

from paper_auditor.config import AuditorSettings
from paper_auditor.ingestion.collection_loader import load_collection
from paper_auditor.llm.gateway import CallUsage
from paper_auditor.pipeline import auditor as auditor_mod
from paper_auditor.pipeline.auditor import (
    ClaimAndCodePlan,
    LLMCollectionReview,
    LLMReviewDraft,
    audit_single_paper,
)
from paper_auditor.schemas import (
    Citation,
    ConflictItem,
    EvidenceCheckItem,
    MainClaim,
    Recommendation,
    ReviewDossier,
)
from paper_auditor.verification.citation_guard import filter_and_verify_citations, verify_citation
from paper_auditor.verification.cross_paper import detect_deterministic_conflicts
from paper_auditor.verification.sandbox import (
    build_deterministic_data_script,
    run_deterministic_paper_checks,
    run_python_script_in_sandbox,
)


def _pdf(path: Path, *pages: str) -> None:
    doc = pymupdf.open()
    for body in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(48, 60, 545, 780), body, fontsize=10)
    doc.save(path)
    doc.close()


# ---------------------------------------------------------------- sandbox: runtime guard bypasses
def _escape(tmp_path: Path, code: str):
    folder = tmp_path / "paper"
    folder.mkdir(exist_ok=True)
    target = tmp_path / "PWNED.txt"
    log = run_python_script_in_sandbox(
        paper_folder=folder, script_code=code.replace("TARGET", repr(str(target))), script_name="probe.py"
    )
    return log, target


@pytest.mark.parametrize(
    "code",
    [
        # The old re-entrancy flag lived in the guard's module globals, reachable through frames.
        (
            "import sys\nf = sys._getframe()\nwhile f is not None:\n"
            "    f.f_globals['_busy'] = True\n    f = f.f_back\nopen(TARGET, 'w').write('x')"
        ),
        # The old guard resolved paths through os.path / builtins the script can monkeypatch.
        "import os\nw = os.getcwd()\nos.path.realpath = lambda p, **k: w\nopen(TARGET, 'w').write('x')",
        (
            "b = __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)\n"
            "b['any'] = lambda it: True\nopen(TARGET, 'w').write('x')"
        ),
        # str subclasses could lie to posixpath ("not absolute") while open() used the real path.
        "class S(str):\n    def startswith(self, *a, **k):\n        return False\nopen(S(TARGET), 'w').write('x')",
    ],
)
def test_runtime_guard_cannot_be_disabled_or_fooled(tmp_path: Path, code: str):
    log, target = _escape(tmp_path, code)
    assert log.status == "failed", log.stdout
    assert "sandbox:" in log.stderr
    assert not target.exists()


@pytest.mark.parametrize(
    "code, marker",
    [
        (
            (
                "b = __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)\n"
                "ct = b['__imp' + 'ort__']('ct' + 'ypes')\n"
                "print(getattr(ct.CDLL(None), 'sys' + 'tem')(b'echo NATIVE_ESCAPED'))"
            ),
            "native symbol blocked",
        ),
        (
            (
                "import _posixsubprocess, os, time\nr, w = os.pipe()\n"
                "_posixsubprocess.fork_exec([b'/bin/sh', b'-c', b'echo NATIVE_ESCAPED'], [b'/bin/sh'], True, (w,),"
                " None, None, -1, -1, -1, -1, -1, -1, r, w, False, False, 0, None, None, None, -1, None, False)\n"
                "time.sleep(0.3)"
            ),
            "process/native execution blocked",
        ),
        (
            (
                "import _imp, sys\nm = _imp.create_builtin(sys.modules['_posixsubprocess'].__spec__)\n"
                "print('NATIVE_ESCAPED', m.fork_exec)"
            ),
            "re-creating _posixsubprocess is blocked",
        ),
        (
            "import gc\nprint('NATIVE_ESCAPED', [o for o in gc.get_objects() if isinstance(o, dict)][:1])",
            "introspection",
        ),
    ],
)
def test_runtime_guard_blocks_native_process_and_introspection_escapes(tmp_path: Path, code: str, marker: str):
    log, _ = _escape(tmp_path, code)
    assert log.status == "failed"
    assert marker in log.stderr
    assert "NATIVE_ESCAPED" not in log.stdout


def test_sandbox_home_is_isolated_and_extra_secrets_are_scrubbed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake_home = tmp_path / "realhome"
    (fake_home / ".kaggle").mkdir(parents=True)
    (fake_home / ".kaggle" / "kaggle.json").write_text('{"key": "not-a-real-key"}', encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("DATABASE_URL", "postgres://u:hunter2@db/x")
    monkeypatch.setenv("GH_PAT", "ghp_fake")
    monkeypatch.setenv("KAGGLE_USERNAME", "someone")
    monkeypatch.setenv("UPSTREAM_URL", "https://u:hunter3@example.invalid/")
    code = (
        "import os, json\n"
        "print(json.dumps({k: os.environ.get(k) for k in ('DATABASE_URL', 'GH_PAT', 'KAGGLE_USERNAME', 'UPSTREAM_URL')}))\n"
        "print('HOME_IS_REAL', os.path.expanduser('~') == " + repr(str(fake_home)) + ")\n"
        "try:\n    open(os.path.join(" + repr(str(fake_home)) + ", '.kaggle', 'kaggle.json')).read()\n"
        "    print('LEAKED')\nexcept PermissionError:\n    print('BLOCKED')\n"
    )
    folder = tmp_path / "paper"
    folder.mkdir()
    log = run_python_script_in_sandbox(paper_folder=folder, script_code=code, script_name="env.py")
    assert log.status == "passed", log.stderr
    assert "hunter" not in log.stdout and "ghp_fake" not in log.stdout and "someone" not in log.stdout
    assert "HOME_IS_REAL False" in log.stdout and "BLOCKED" in log.stdout


# ---------------------------------------------------------------- sandbox: supplied code execution
def _bundle(tmp_path: Path, files: dict[str, str | bytes]):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Abstract\nSynthetic paper.")
    for rel, body in files.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            path.write_bytes(body)
        else:
            path.write_text(body, encoding="utf-8")
    col = load_collection(tmp_path / "col")
    return col, col.papers[0]


def test_supplied_scripts_run_from_their_folder_like_r_and_jupyter(tmp_path: Path):
    nb = {
        "cells": [{"cell_type": "code", "source": ["import pandas as pd\n", "print('NB', len(pd.read_csv('../data/d.csv')))"]}]
    }
    _, bundle = _bundle(
        tmp_path,
        {
            "data/d.csv": "id,x\nA,1\nB,2\n",
            "code/script_relative.py": "import pandas as pd\nprint('REL', len(pd.read_csv('../data/d.csv')))\n",
            "code/file_relative.py": (
                "from pathlib import Path\nimport pandas as pd\n"
                "print('FILE', len(pd.read_csv(Path(__file__).parent.parent / 'data' / 'd.csv')))\n"
            ),
            "code/root_relative.py": "import pandas as pd\nprint('ROOT', len(pd.read_csv('data/d.csv')))\n",
            "notebooks/analysis.ipynb": json.dumps(nb),
        },
    )
    det = run_deterministic_paper_checks(bundle)
    logs = {lg.script_name: lg for lg in det.executed_logs if lg.origin == "supplied_code"}
    for name, marker in (
        ("code/script_relative.py", "REL 2"),
        ("code/file_relative.py", "FILE 2"),
        ("code/root_relative.py", "ROOT 2"),
        ("notebooks/analysis.ipynb", "NB 2"),
    ):
        assert logs[name].status == "passed", logs[name].stderr
        assert marker in logs[name].stdout


def test_unexecuted_scripts_are_reported_as_skipped(tmp_path: Path):
    files = {f"s{i}.py": "print(1)\n" for i in range(7)}
    files["run.sh"] = "echo hi\n"
    _, bundle = _bundle(tmp_path, files)
    det = run_deterministic_paper_checks(bundle)
    skipped = {lg.script_name: lg.stderr for lg in det.executed_logs if lg.status == "skipped"}
    assert "run.sh" in skipped and "not run" in skipped["run.sh"]
    assert any("limit" in reason for reason in skipped.values())
    reported = {lg.script_name for lg in det.executed_logs}
    assert reported == {cf.rel_path for cf in bundle.code_files}


def test_hidden_tool_folders_are_not_ingested_or_executed(tmp_path: Path):
    _, bundle = _bundle(
        tmp_path,
        {
            "analysis.py": "print('real')\n",
            ".ipynb_checkpoints/analysis-checkpoint.py": "print('checkpoint executed')\n",
            ".git/objects/ab/cdef": "blob",
            "__MACOSX/data.csv": "a,b\n1,2\n",
        },
    )
    assert sorted(bundle.all_rel_paths()) == ["analysis.py", "paper.pdf"]


# ---------------------------------------------------------------- ingestion & reproduction script
def test_latin1_and_semicolon_csvs_are_profiled_consistently(tmp_path: Path):
    _, bundle = _bundle(
        tmp_path,
        {
            "latin.csv": "id,dose,unit\nA1,5,\xb5g\nA2,6,\xb5g\nA3,7,\xb5g\n".encode("latin-1"),
            "semi.csv": "id;dose;grp\nA1;1,5;a\nA2;2,5;b\nA3;3;c\n",
        },
    )
    assert not [w for w in bundle.parse_warnings if "Failed to parse" in w]
    profiles = {p.rel_path: p for p in bundle.tabular_profiles}
    assert profiles["latin.csv"].cols == 3 and profiles["semi.csv"].cols == 3
    det = run_deterministic_paper_checks(bundle)
    data_log = det.executed_logs[0]
    assert data_log.status == "passed", data_log.stderr
    report = json.loads(data_log.stdout)
    assert report["latin.csv"]["cols"] == 3 and report["semi.csv"]["cols"] == 3  # same as ingestion


def test_one_unreadable_table_does_not_fail_the_whole_profile_script(tmp_path: Path):
    _, bundle = _bundle(tmp_path, {"ok.csv": "a,b\n1,2\n3,4\n", "gone.csv": "a,b\n1,2\n3,4\n"})
    (bundle.folder / "gone.csv").write_bytes(b"\xff\xfe\x00garbage\x00,\n\x00")
    log = run_python_script_in_sandbox(
        paper_folder=bundle.folder, script_code=build_deterministic_data_script(bundle), script_name="profile.py"
    )
    assert log.status == "passed", log.stderr
    assert json.loads(log.stdout)["ok.csv"]["rows"] == 2


def test_pdf_page_truncation_is_reported(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", *[f"Page {i} text with enough words to be a page." for i in range(1, 5)])
    bundle = load_collection(tmp_path / "col", max_pdf_pages=2).papers[0]
    assert any("only the first 2 were indexed" in w for w in bundle.parse_warnings)


# ---------------------------------------------------------------- citation guard
def _guard_bundle(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    (folder / "data").mkdir(parents=True)
    (folder / "code").mkdir()
    _pdf(
        folder / "paper.pdf",
        "Results\nThe intervention did not reduce mortality in the cohort (P = 2 x 10-5).\n"
        "No patients had serious adverse events. The effect was significant in women.\n"
        "Rates were 0.79-0.98 across sites.",
    )
    (folder / "data" / "t.csv").write_text("id,val\nS1,1\nS2,2\nS3,3\nS4,4\nS5,5\nS6,6\nS7,7\n", encoding="utf-8")
    (folder / "code" / "fit.py").write_text("alpha = 0.05\nn_iter = 1000\nmodel = fit(x, alpha=alpha)\n")
    col = load_collection(tmp_path / "col")
    return col, col.papers[0]


def _ok(col, bundle, **kw) -> bool:
    cite = Citation(paper_id="P1", location=kw.pop("location", "x"), **kw)
    return verify_citation(cite, bundle, collection=col) is not None


@pytest.mark.parametrize(
    "quote",
    [
        "The intervention ... reduce mortality in the cohort",  # ellipsis drops "not"
        "The intervention did ... reduce mortality",
        "reduce mortality in the cohort",  # starts right after "not"
        "patients had serious adverse events",  # starts right after "No"
        "P = 2 x 10^5",  # exponent sign flipped
        "Rates were 0.79, 0.98 across sites",  # range rewritten as a list
    ],
)
def test_citation_guard_rejects_inverted_quotes(tmp_path: Path, quote: str):
    col, bundle = _guard_bundle(tmp_path)
    assert not _ok(col, bundle, file="paper.pdf", page=1, quote=quote)


@pytest.mark.parametrize(
    "quote",
    [
        "The intervention did not reduce mortality ... (P = 2 x 10-5)",
        "The intervention did not reduce mortality in the cohort (P = 2 x 10^-5)",
        "No patients had serious adverse events",
        "The effect was significant in women",
        "Rates were 0.79–0.98 across sites",
    ],
)
def test_citation_guard_keeps_faithful_quotes(tmp_path: Path, quote: str):
    col, bundle = _guard_bundle(tmp_path)
    assert _ok(col, bundle, file="paper.pdf", page=1, quote=quote)


@pytest.mark.parametrize(
    "kw, expected",
    [
        ({"quote": "alpha = 0.0"}, False),
        ({"quote": "n_iter = 10", "line_start": 2}, False),
        ({"quote": "lpha = 0.05"}, False),
        ({"quote": "alpha = 0.05"}, True),
        ({"quote": "fit(x, alpha=alpha)", "line_start": 3}, True),
        ({"quote": "alpha = 0.05 ... n_iter = 1000"}, True),
    ],
)
def test_code_quotes_cannot_truncate_numbers_or_identifiers(tmp_path: Path, kw: dict, expected: bool):
    col, bundle = _guard_bundle(tmp_path)
    assert _ok(col, bundle, file="code/fit.py", **kw) is expected


def test_verified_citations_never_carry_llm_location_text(tmp_path: Path):
    col, bundle = _guard_bundle(tmp_path)
    spoof = "row 2: mortality was 45% (HR 0.55)"
    pdf = verify_citation(
        Citation(paper_id="P1", file="paper.pdf", page=1, location=spoof, quote="No patients had serious adverse events"),
        bundle,
        collection=col,
    )
    table = verify_citation(Citation(paper_id="P1", file="data/t.csv", location=spoof, quote="S7,7"), bundle, col)
    code = verify_citation(Citation(paper_id="P1", file="code/fit.py", location=spoof, quote="alpha = 0.05"), bundle, col)
    assert pdf.location == "Page 1, Results"
    assert table.location.startswith("Sheet 'main'") and table.location.endswith("raw row 8")
    assert code.location == "Lines 1-3"
    assert all("45%" not in c.location for c in (pdf, table, code))


def test_two_quotes_from_the_same_page_are_both_kept(tmp_path: Path):
    col, bundle = _guard_bundle(tmp_path)
    cites = [
        Citation(paper_id="P1", file="paper.pdf", page=1, location="a", quote="No patients had serious adverse events"),
        Citation(paper_id="P1", file="paper.pdf", page=1, location="b", quote="The effect was significant in women"),
    ]
    verified, stripped = filter_and_verify_citations(cites, bundle, collection=col)
    assert len(verified) == 2 and stripped == 0


# ---------------------------------------------------------------- pipeline: verdicts & conflicts
class _FakeGateway:
    def __init__(self, plan, draft):
        self._out = {"extraction": plan, "verification": draft}

    def has_live_llm(self, role: str = "verification") -> bool:
        return True

    async def structured_call(self, *, role, system_prompt, user_prompt, schema, max_tokens):
        return self._out[role], CallUsage(model="fake", tokens=10, cost_usd=0.0)


@pytest.mark.asyncio
async def test_verdicts_follow_their_claim_after_renumbering_and_none_are_lost(tmp_path: Path):
    folder = tmp_path / "col" / "P1"
    folder.mkdir(parents=True)
    _pdf(folder / "paper.pdf", "Results\nClaim alpha holds in 40 patients. Claim beta holds in 50 patients. "
         "Claim gamma holds in 60 patients.")
    col = load_collection(tmp_path / "col")
    bundle = col.papers[0]

    patients = {"alpha": 40, "beta": 50, "gamma": 60}

    def claim(n: int, text: str) -> MainClaim:
        quote = f"{text} holds in {patients[text.split()[1]]} patients"
        return MainClaim(
            number=n,
            claim=text,
            source_citation=Citation(paper_id="P1", file="paper.pdf", page=1, location="p1", quote=quote),
        )

    # The LLM numbered its claims 1, 3, 4 and gave no verdict for "Claim gamma".
    plan = ClaimAndCodePlan(summary_draft="s", main_claims=[claim(1, "Claim alpha"), claim(3, "Claim beta"), claim(4, "Claim gamma")])
    beta_cite = Citation(paper_id="P1", file="paper.pdf", page=1, location="p1", quote="Claim beta holds in 50 patients")
    draft = LLMReviewDraft(
        summary="s",
        evidence_check=[
            EvidenceCheckItem(claim_number=1, claim="Claim alpha (restated)", verdict="Cannot be assessed", rationale="r"),
            EvidenceCheckItem(claim_number=3, claim="Claim beta (restated)", verdict="Supported", rationale="r", citations=[beta_cite]),
        ],
        recommendation=Recommendation(decision="Minor revision", confidence="Medium", rationale="r"),
    )
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    dossier, _ = await audit_single_paper(bundle, col, _FakeGateway(plan, draft), AuditorSettings(auditor_mode="hybrid"), scripts)
    claims = {c.number: c.claim for c in dossier.main_claims}
    verdicts = {e.claim_number: e.verdict for e in dossier.evidence_check}
    assert claims == {1: "Claim alpha", 2: "Claim beta", 3: "Claim gamma"}
    assert verdicts == {1: "Cannot be assessed", 2: "Supported", 3: "Cannot be assessed"}


def _dossier(pid: str, claim: str) -> ReviewDossier:
    return ReviewDossier(
        paper_id=pid,
        title=pid,
        summary="s",
        main_claims=[
            MainClaim(number=1, claim=claim, source_citation=Citation(paper_id=pid, file="paper.pdf", location="p1"))
        ],
        recommendation=Recommendation(decision="Minor revision", confidence="Low", rationale="r"),
    )


def test_cross_paper_does_not_flag_identical_two_direction_claims_as_conflicts():
    same = "Serum ferritin was higher in responders and lower in nonresponders at baseline"
    assert detect_deterministic_conflicts([_dossier("A", same), _dossier("B", same)]) == []


def test_cross_paper_still_flags_negated_association():
    a = _dossier("A", "Serum ferritin was associated with risk of hepatic fibrosis in adults")
    b = _dossier("B", "Serum ferritin was not associated with risk of hepatic fibrosis in adults")
    assert len(detect_deterministic_conflicts([a, b])) == 1


def test_llm_conflicts_need_real_papers_and_verified_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    col_dir = tmp_path / "col"
    for pid in ("A", "B"):
        (col_dir / pid).mkdir(parents=True)
        _pdf(col_dir / pid / "paper.pdf", f"Results\nIn study {pid} the biomarker level was measured in adults.")
    real = Citation(paper_id="A", file="paper.pdf", page=1, location="p1", quote="the biomarker level was measured in adults")
    fake = Citation(paper_id="B", file="paper.pdf", page=1, location="p1", quote="the biomarker failed in every adult")
    review = LLMCollectionReview(
        overview_notes="o",
        conflicting_findings=[
            ConflictItem(topic="fabricated paper", paper_a="A", paper_b="Smith2020", description="d", citations=[real]),
            ConflictItem(topic="no evidence", paper_a="A", paper_b="B", description="d", citations=[fake]),
            ConflictItem(topic="real", paper_a="a", paper_b="B", description="d", citations=[real, fake]),
        ],
    )

    class _CollectionOnlyGateway:
        def __init__(self, settings):
            self.models_used: set[str] = set()
            self.total_tokens = 0
            self.total_cost_usd = 0.0

        def has_live_llm(self, role: str = "verification") -> bool:
            return role == "collection"

        async def structured_call(self, *, role, system_prompt, user_prompt, schema, max_tokens):
            return review, CallUsage(model="fake", tokens=0, cost_usd=0.0)

    monkeypatch.setattr(auditor_mod, "HybridLLMGateway", _CollectionOnlyGateway)
    _, summary, telemetry = asyncio.run(
        auditor_mod.audit_collection(col_dir, tmp_path / "out", settings=AuditorSettings(auditor_mode="hybrid"))
    )
    topics = [c.topic for c in summary.conflicting_findings]
    assert topics == ["real"]
    kept = summary.conflicting_findings[0]
    assert (kept.paper_a, kept.paper_b) == ("A", "B") and [c.paper_id for c in kept.citations] == ["A"]
    assert telemetry.total_citations_stripped == 3

