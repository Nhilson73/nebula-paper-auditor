"""Isolated computational reproduction sandbox & deterministic planted-error auditor."""

from __future__ import annotations

import ast
import inspect
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from paper_auditor.ingestion import tables
from paper_auditor.ingestion.collection_loader import PaperBundle
from paper_auditor.schemas import Citation, ExecutedScriptLog
from paper_auditor.verification.citation_guard import trim_quote

_BLOCKED_IMPORTS = {
    "socket",
    "urllib",
    "urllib3",
    "requests",
    "httpx",
    "aiohttp",
    "http",
    "ftplib",
    "smtplib",
    "subprocess",
    "multiprocessing",
    "webbrowser",
    "ctypes",
    "importlib",
    "builtins",
    "pty",
}

# Bare-name calls (e.g. `eval(...)`); attribute calls such as `re.compile` stay allowed.
_BLOCKED_NAME_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint"}

# Attribute calls (e.g. `os.system(...)`); in-sandbox file cleanup is policed at runtime instead.
_BLOCKED_ATTR_CALLS = {
    "system",
    "popen",
    "startfile",
    "execl",
    "execle",
    "execlp",
    "execlpe",
    "execv",
    "execve",
    "execvp",
    "execvpe",
    "spawnl",
    "spawnle",
    "spawnlp",
    "spawnlpe",
    "spawnv",
    "spawnve",
    "spawnvp",
    "spawnvpe",
    "posix_spawn",
    "posix_spawnp",
    "fork",
    "forkpty",
    "kill",
    "killpg",
}

_SECRET_ENV_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "AUTH")


def _scrubbed_env() -> dict[str, str]:
    """Copy of os.environ without proxies, API keys, tokens, or other credentials."""
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        up = k.upper()
        if up.endswith("_PROXY") or any(marker in up for marker in _SECRET_ENV_MARKERS):
            continue
        env[k] = v
    env["PYTHONIOENCODING"] = "utf-8"
    return env


# Runtime guard (PEP 578 audit hook) installed before the audited script runs. It is the real
# enforcement layer: the AST check above is only a fast first filter that obfuscation can evade.
_RUNTIME_GUARD = r'''
import os
import runpy
import sys

_WORK = os.path.normcase(os.path.realpath(sys.argv[1]))
_SCRATCH = os.path.normcase(os.path.realpath(sys.argv[2]))
_SCRIPT = sys.argv[3]
_WRITE_ROOTS = (_WORK, _SCRATCH)
_READ_ROOTS = tuple(
    {
        os.path.normcase(os.path.realpath(p))
        for p in (
            _WORK,
            _SCRATCH,
            sys.prefix,
            sys.base_prefix,
            sys.exec_prefix,
            *[q for q in sys.path if q],
            "/usr",
            "/lib",
            "/lib64",
            "/sys",
            "/dev",
            "/etc",
        )
    }
)
_DENY_NAMES = {"passwd", "shadow", "gshadow", "group", "sudoers", "master.passwd", ".env", ".netrc"}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_NET_EVENTS = {
    "socket.connect",
    "socket.bind",
    "socket.sendto",
    "socket.sendmsg",
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "socket.gethostbyaddr",
}
_PROC_PREFIXES = ("subprocess.", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "pty.")
_PROC_EVENTS = {"os.system", "os.kill", "os.killpg", "os.startfile"}
_FS_MUTATIONS = {
    "os.remove": 1,
    "os.mkdir": 1,
    "os.utime": 1,
    "os.rmdir": 1,
    "os.rename": 2,
    "os.replace": 2,
    "os.link": 2,
    "os.symlink": 2,
    "os.truncate": 1,
    "os.chmod": 1,
    "os.chown": 1,
    "shutil.rmtree": 1,
    "shutil.move": 2,
    "shutil.copyfile": 2,
}
_busy = False


_OWN_PROC = (os.path.realpath("/proc/self"), os.path.realpath("/proc/thread-self"))


def _resolve(path):
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    return os.path.normcase(os.path.realpath(os.path.join(os.getcwd(), os.fspath(path))))


def _under(full, root):
    return full == root or full.startswith(root.rstrip(os.sep) + os.sep)


def _within(path, roots):
    if isinstance(path, int):
        return True
    full = _resolve(path)
    if os.path.basename(full) in _DENY_NAMES or os.sep + "ssh" in full:
        return False
    if _under(full, "/proc"):
        # Only this interpreter's own /proc entries (never the parent auditor's environ/memory).
        rest = full[len("/proc") :].strip(os.sep).split(os.sep)[0]
        return not rest.isdigit() or any(_under(full, own) for own in _OWN_PROC)
    return any(_under(full, r) for r in roots)


def _guard(event, args):
    global _busy
    if _busy:
        return
    _busy = True
    try:
        if event in _NET_EVENTS:
            raise PermissionError(f"sandbox: network access blocked ({event})")
        if event in _PROC_EVENTS or event.startswith(_PROC_PREFIXES):
            raise PermissionError(f"sandbox: process/native execution blocked ({event})")
        if event == "open" and args and args[0] is not None:
            mode = args[1] if len(args) > 1 and isinstance(args[1], str) else ""
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            writing = any(ch in mode for ch in "wax+") or bool(flags & _WRITE_FLAGS)
            if (
                not writing
                and not isinstance(args[0], int)
                and os.path.isdir(_resolve(args[0]))
                and not _within(args[0], _WRITE_ROOTS)
            ):
                # A directory fd outside the sandbox would let dir_fd= calls escape the path checks.
                raise PermissionError(f"sandbox: directory handle outside sandbox blocked ({args[0]!r})")
            if writing and not _within(args[0], _WRITE_ROOTS):
                raise PermissionError(f"sandbox: write outside sandbox blocked ({args[0]!r})")
            if not writing and not _within(args[0], _READ_ROOTS):
                raise PermissionError(f"sandbox: read outside sandbox blocked ({args[0]!r})")
        elif event in ("os.listdir", "os.scandir") and args and args[0] is not None:
            if not _within(args[0], _READ_ROOTS):
                raise PermissionError(f"sandbox: listing outside sandbox blocked ({args[0]!r})")
        elif event in _FS_MUTATIONS:
            for target in args[: _FS_MUTATIONS[event]]:
                if target is not None and not _within(target, _WRITE_ROOTS):
                    raise PermissionError(f"sandbox: {event} outside sandbox blocked ({target!r})")
    finally:
        _busy = False


sys.addaudithook(_guard)
sys.argv = [_SCRIPT]
sys.path.insert(0, os.path.dirname(os.path.abspath(_SCRIPT)))
runpy.run_path(_SCRIPT, run_name="__main__")
'''


def check_python_code_safety(code: str) -> tuple[bool, str]:
    """Static AST pre-filter blocking network, process, and dynamic-import code before execution."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, f"SyntaxError: {exc}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg in _BLOCKED_IMPORTS:
                    return False, f"Blocked import '{root_pkg}' (no network/subprocess in sandbox)."
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                root_pkg = node.module.split(".")[0]
                if root_pkg in _BLOCKED_IMPORTS:
                    return False, f"Blocked import '{root_pkg}' (no network/subprocess in sandbox)."
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _BLOCKED_NAME_CALLS:
                return False, f"Blocked call '{node.func.id}'."
            if isinstance(node.func, ast.Attribute) and node.func.attr in _BLOCKED_ATTR_CALLS:
                return False, f"Blocked attribute call '{node.func.attr}'."
    return True, "ok"


def run_python_script_in_sandbox(
    *,
    paper_folder: Path,
    script_code: str,
    script_name: str,
    origin: str = "synthesized_verification",
    timeout_seconds: int = 30,
) -> ExecutedScriptLog:
    """Execute a Python verification script inside a clean isolated temp copy of the paper folder."""
    is_safe, reason = check_python_code_safety(script_code)
    if not is_safe:
        return ExecutedScriptLog(
            script_name=script_name,
            origin=origin,  # type: ignore[arg-type]
            status="blocked_unsafe",
            stderr=reason,
        )

    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="auditor_sbx_") as tmpdir:
        tmp_path = Path(tmpdir)
        work_dir = tmp_path / "paper_work"
        if paper_folder.is_dir():
            shutil.copytree(paper_folder, work_dir)
        else:
            work_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(paper_folder, work_dir / paper_folder.name)

        script_path = work_dir / "_audit_verify.py"
        script_path.write_text(script_code, encoding="utf-8")
        scratch_dir = tmp_path / "scratch"
        scratch_dir.mkdir()
        guard_path = tmp_path / "_sandbox_guard.py"
        guard_path.write_text(_RUNTIME_GUARD, encoding="utf-8")

        safe_env = _scrubbed_env()
        safe_env["PYTHONDONTWRITEBYTECODE"] = "1"
        safe_env["MPLCONFIGDIR"] = str(scratch_dir)
        for tmp_var in ("TMPDIR", "TEMP", "TMP"):
            safe_env[tmp_var] = str(scratch_dir)

        try:
            proc = subprocess.run(
                [sys.executable, str(guard_path), str(work_dir), str(scratch_dir), str(script_path)],
                cwd=str(work_dir),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            elapsed = round(time.perf_counter() - t0, 3)
            return ExecutedScriptLog(
                script_name=script_name,
                origin=origin,  # type: ignore[arg-type]
                status="passed" if proc.returncode == 0 else "failed",
                exit_code=proc.returncode,
                runtime_seconds=elapsed,
                stdout=proc.stdout[:8000],
                stderr=proc.stderr[:4000],
            )
        except subprocess.TimeoutExpired:
            elapsed = round(time.perf_counter() - t0, 3)
            return ExecutedScriptLog(
                script_name=script_name,
                origin=origin,  # type: ignore[arg-type]
                status="timeout",
                runtime_seconds=elapsed,
                stderr=f"Execution exceeded {timeout_seconds}s timeout.",
            )


def run_supplied_r_script(
    *,
    paper_folder: Path,
    rel_script_path: str,
    timeout_seconds: int = 30,
) -> ExecutedScriptLog:
    """Run a supplied R script if Rscript is installed; otherwise mark cleanly as skipped."""
    rscript_bin = shutil.which("Rscript")
    if not rscript_bin:
        return ExecutedScriptLog(
            script_name=rel_script_path,
            origin="supplied_code",
            status="skipped",
            stderr="Rscript runtime is not installed in this environment.",
        )

    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="auditor_r_") as tmpdir:
        work_dir = Path(tmpdir) / "paper_work"
        shutil.copytree(paper_folder, work_dir)
        target = work_dir / rel_script_path
        try:
            proc = subprocess.run(
                [rscript_bin, str(target)],
                cwd=str(target.parent),
                env=_scrubbed_env(),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            elapsed = round(time.perf_counter() - t0, 3)
            return ExecutedScriptLog(
                script_name=rel_script_path,
                origin="supplied_code",
                status="passed" if proc.returncode == 0 else "failed",
                exit_code=proc.returncode,
                runtime_seconds=elapsed,
                stdout=proc.stdout[:6000],
                stderr=proc.stderr[:4000],
            )
        except subprocess.TimeoutExpired:
            return ExecutedScriptLog(
                script_name=rel_script_path,
                origin="supplied_code",
                status="timeout",
                runtime_seconds=round(time.perf_counter() - t0, 3),
                stderr=f"Rscript exceeded {timeout_seconds}s timeout.",
            )


@dataclass
class DeterministicAuditFindings:
    verified_facts: list[str] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)
    anomaly_citations: list[Citation] = field(default_factory=list)
    missing_items: list[str] = field(default_factory=list)
    reproduction_script: str = ""
    executed_logs: list[ExecutedScriptLog] = field(default_factory=list)


_FRACTION_PCT_RE = re.compile(
    r"\b(\d{1,5})\s*(?:/|of|out of)\s*(\d{1,5})\s*\(\s*(\d{1,3}(?:\.\d+)?)\s*%\s*\)",
    re.IGNORECASE,
)
_PVAL_RE = re.compile(r"\b[pP]\s*(?:=|<|>|<=|>=)\s*(-?\d+(?:\.\d+)?)")
_AUC_RE = re.compile(r"\b(?:AUC|AUROC|C[- ]statistic)\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\b", re.IGNORECASE)


# Inlined so the exported script reproduces ingestion's header detection without the auditor installed.
_TABLES_SOURCE = inspect.getsource(tables).replace("from __future__ import annotations\n", "")


def build_deterministic_data_script(bundle: PaperBundle) -> str:
    """Build a standalone reproducible Python script recomputing core stats on every supplied table."""
    lines = [
        '"""Auto-generated reproducible verification script for supplied paper data."""',
        "from pathlib import Path",
        "import json",
        "import pandas as pd",
        "",
        _TABLES_SOURCE,
        "report = {}",
    ]
    seen_files: list[str] = []
    for prof in bundle.tabular_profiles:
        if prof.rel_path not in seen_files:
            seen_files.append(prof.rel_path)

    for rel in seen_files[:12]:
        ext = Path(rel).suffix.lower()
        safe_rel = rel.replace("\\", "/")
        lines.append(f"p = Path({safe_rel!r})")
        lines.append("if p.exists():")
        if ext in (".csv", ".tsv"):
            sep = r"\t" if ext == ".tsv" else ","
            lines.append(f"    df = pd.read_csv(p, sep={sep!r}, engine='python')")
            lines.append(
                f"    report[{safe_rel!r}] = {{'rows': int(len(df)), 'cols': int(len(df.columns)), "
                "'missing_cells': int(df.isna().sum().sum()), "
                "'numeric_means': {c: round(float(pd.to_numeric(df[c], errors='coerce').mean()), 4) "
                "for c in df.columns[:15] if pd.to_numeric(df[c], errors='coerce').notna().sum() >= 2}}"
            )
        elif ext in (".xlsx", ".xls"):
            lines.append("    try:\n        xl = pd.ExcelFile(p, engine='calamine')\n    except Exception:\n        xl = pd.ExcelFile(p)")
            lines.append("    sheets_info = {}")
            lines.append("    for sh in xl.sheet_names[:15]:")
            lines.append(
                "        raw = pd.read_excel(xl, sheet_name=sh, header=None, nrows=50016)\n"
                "        df = promote_header_row(raw).head(50000)"
            )
            lines.append(
                "        sheets_info[sh] = {'rows': int(len(df)), 'cols': int(len(df.columns)), "
                "'missing_cells': int(df.isna().sum().sum())}"
            )
            lines.append(f"    report[{safe_rel!r}] = sheets_info")
        elif ext in (".rda", ".rdata", ".rds"):
            lines.append("    import rdata")
            lines.append("    parsed = rdata.parser.parse_file(p)")
            lines.append("    conv = rdata.conversion.convert(parsed)")
            lines.append(
                "    if isinstance(conv, dict):\n"
                f"        report[{safe_rel!r}] = {{k: (list(v.shape) if hasattr(v, 'shape') else type(v).__name__) for k, v in conv.items()}}\n"
                "    else:\n"
                f"        report[{safe_rel!r}] = str(type(conv))"
            )
    lines.append("print(json.dumps(report, indent=2, default=str))")
    return "\n".join(lines) + "\n"


def _is_scientific_notation_pvalue(full_text: str, match: re.Match[str]) -> bool:
    """Ignore valid scientific-notation p-values split across PDF superscripts (e.g. 'P < 10\\n-16' or '1.2 x 10^-5')."""
    val_str = match.group(1)
    tail = full_text[match.end() : match.end() + 18]
    if val_str == "10" and re.match(r"^\s*[\^−–-]?\s*\d+", tail):
        return True
    return bool(re.match(r"^\s*(?:[eE][+-]?\d+|[×xX*]\s*10)", tail))


def _notebook_to_script(lines: list[str]) -> str:
    """Notebook cells as one script; IPython magics/shell escapes are commented out (not executed)."""
    out = []
    for ln in lines:
        stripped = ln.lstrip()
        out.append(f"# [notebook magic skipped] {ln}" if stripped.startswith(("%", "!")) else ln)
    return "\n".join(out)


def run_deterministic_paper_checks(
    bundle: PaperBundle,
    timeout_seconds: int = 30,
) -> DeterministicAuditFindings:
    """Run zero-cost deterministic arithmetic, statistical-bound, errata, data, and code checks."""
    findings = DeterministicAuditFindings()

    # 0. Surface published correction / erratum PDFs explicitly (critical for Dossier Quality!)
    for spdf in bundle.supplement_pdfs:
        if any(tok in spdf.rel_path.lower() for tok in ("correction", "errat", "retract")):
            full_p1 = re.sub(r"\s+", " ", spdf.pages[0].text).strip() if spdf.pages else ""
            # Jump past author lists when 'Correction to:' or 'In Table' / 'In the ' begins the actual erratum body
            body_match = re.search(
                r"(?:Correction to:|In Table|In Figure|In the |In Supplementary|Erratum:)",
                full_p1,
                flags=re.IGNORECASE,
            )
            excerpt = full_p1[body_match.start() : body_match.start() + 750] if body_match else full_p1[:750]
            findings.anomalies.append(
                f"Published correction/erratum supplied in `{spdf.rel_path}` (Page 1): {excerpt}"
            )
            findings.anomaly_citations.append(
                Citation(
                    paper_id=bundle.paper_id,
                    file=spdf.rel_path,
                    location="Page 1, Correction/Erratum",
                    quote=trim_quote(excerpt, 160),
                    page=1,
                    verified=True,
                )
            )

    # 1. Scan all PDFs (main + supplements) for planted arithmetic & statistical bound errors
    pdfs = ([bundle.main_pdf] if bundle.main_pdf else []) + list(bundle.supplement_pdfs)
    for pdf in pdfs:
        for page in pdf.pages:
            # Fraction vs reported percentage check: e.g., "12/50 (35%)" -> real is 24.0%!
            for m in _FRACTION_PCT_RE.finditer(page.text):
                num_val, den_val, rep_pct = int(m.group(1)), int(m.group(2)), float(m.group(3))
                if den_val == 0:
                    continue
                if num_val > den_val:
                    msg = (
                        f"Impossible fraction '{m.group(0)}' (numerator > denominator) "
                        f"in {pdf.rel_path} Page {page.page} ({page.section})."
                    )
                    findings.anomalies.append(msg)
                    findings.anomaly_citations.append(
                        Citation(
                            paper_id=bundle.paper_id,
                            file=pdf.rel_path,
                            location=f"Page {page.page}, {page.section}",
                            quote=m.group(0),
                            page=page.page,
                            verified=True,
                        )
                    )
                    continue
                calc_pct = (100.0 * num_val) / den_val
                if abs(calc_pct - rep_pct) > 1.5:
                    msg = (
                        f"Arithmetic discrepancy in {pdf.rel_path} Page {page.page} ({page.section}): "
                        f"reported '{m.group(0)}', but {num_val}/{den_val} = {calc_pct:.1f}% "
                        f"(delta {abs(calc_pct - rep_pct):.1f} pp)."
                    )
                    findings.anomalies.append(msg)
                    findings.anomaly_citations.append(
                        Citation(
                            paper_id=bundle.paper_id,
                            file=pdf.rel_path,
                            location=f"Page {page.page}, {page.section}",
                            quote=m.group(0),
                            page=page.page,
                            verified=True,
                        )
                    )

            # Statistical bound checks: p-values outside [0, 1], ignoring PDF superscript 'P < 10^-16'
            for pm in _PVAL_RE.finditer(page.text):
                if _is_scientific_notation_pvalue(page.text, pm):
                    continue
                val = float(pm.group(1))
                if val < 0.0 or val > 1.0:
                    msg = (
                        f"Invalid p-value '{pm.group(0)}' (outside [0, 1]) in "
                        f"{pdf.rel_path} Page {page.page} ({page.section})."
                    )
                    findings.anomalies.append(msg)
                    findings.anomaly_citations.append(
                        Citation(
                            paper_id=bundle.paper_id,
                            file=pdf.rel_path,
                            location=f"Page {page.page}, {page.section}",
                            quote=pm.group(0),
                            page=page.page,
                            verified=True,
                        )
                    )

            for am in _AUC_RE.finditer(page.text):
                val = float(am.group(1))
                if val > 1.0 and val <= 10.0:
                    msg = (
                        f"Invalid AUC/C-statistic '{am.group(0)}' (> 1.0) in "
                        f"{pdf.rel_path} Page {page.page} ({page.section})."
                    )
                    findings.anomalies.append(msg)
                    findings.anomaly_citations.append(
                        Citation(
                            paper_id=bundle.paper_id,
                            file=pdf.rel_path,
                            location=f"Page {page.page}, {page.section}",
                            quote=am.group(0),
                            page=page.page,
                            verified=True,
                        )
                    )

    # 2. Verify supplied tabular data programmatically in sandbox
    if bundle.tabular_profiles:
        script = build_deterministic_data_script(bundle)
        findings.reproduction_script = script
        log = run_python_script_in_sandbox(
            paper_folder=bundle.folder,
            script_code=script,
            script_name=f"{bundle.paper_id}_data_profile.py",
            origin="synthesized_verification",
            timeout_seconds=timeout_seconds,
        )
        findings.executed_logs.append(log)
        if log.status == "passed":
            findings.verified_facts.append(
                f"Programmatically loaded and profiled {len(bundle.tabular_profiles)} tabular sheet(s)/object(s) "
                f"across {len({p.rel_path for p in bundle.tabular_profiles})} supplied data file(s) in isolated sandbox."
            )
            for prof in bundle.tabular_profiles[:8]:
                findings.verified_facts.append(
                    f"Data verified [{prof.rel_path} :: {prof.sheet_name}]: "
                    f"{prof.rows} rows x {prof.cols} columns, {prof.missing_cells} missing cells."
                )
        else:
            findings.anomalies.append(
                f"Data profiling script failed ({log.status}): {log.stderr[:300]}"
            )
    else:
        findings.missing_items.append(
            "No machine-readable tabular data files (.csv, .tsv, .xlsx, .rda) were supplied in this paper folder."
        )

    # 3. Execute any supplied analysis scripts in sandbox
    if bundle.code_files:
        for cf in bundle.code_files[:6]:
            if cf.language in ("python", "notebook_python"):
                log = run_python_script_in_sandbox(
                    paper_folder=bundle.folder,
                    script_code=_notebook_to_script(cf.lines) if cf.language == "notebook_python" else "\n".join(cf.lines),
                    script_name=cf.rel_path,
                    origin="supplied_code",
                    timeout_seconds=timeout_seconds,
                )
                findings.executed_logs.append(log)
            elif cf.language == "r":
                log = run_supplied_r_script(
                    paper_folder=bundle.folder,
                    rel_script_path=cf.rel_path,
                    timeout_seconds=timeout_seconds,
                )
                findings.executed_logs.append(log)
    else:
        findings.missing_items.append(
            "No executable analysis code (.py, .R, .ipynb) was supplied in this paper folder."
        )

    return findings
