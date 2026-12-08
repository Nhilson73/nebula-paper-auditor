"""Isolated computational reproduction sandbox & deterministic planted-error auditor."""

from __future__ import annotations

import ast
import functools
import inspect
import os
import re
import shutil
import site
import subprocess
import sys
import tempfile
import textwrap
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

_SECRET_ENV_MARKERS = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASS",
    "CREDENTIAL",
    "CREDS",
    "AUTH",
    "PRIVATE",
    "COOKIE",
    "SESSION",
    "DSN",
    "DATABASE_URL",
    "CONNECTION_STRING",
)
_SECRET_ENV_PREFIXES = ("KAGGLE_",)
_SECRET_ENV_SUFFIXES = ("_PROXY", "_PAT")
_URL_WITH_PASSWORD_RE = re.compile(r"://[^/\s:@]+:[^/\s@]+@")


def _scrubbed_env() -> dict[str, str]:
    """Copy of os.environ without proxies, API keys, tokens, Kaggle settings, or other credentials."""
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        up = k.upper()
        if (
            up.endswith(_SECRET_ENV_SUFFIXES)
            or up.startswith(_SECRET_ENV_PREFIXES)
            or any(marker in up for marker in _SECRET_ENV_MARKERS)
            or _URL_WITH_PASSWORD_RE.search(v)
        ):
            continue
        env[k] = v
    env["PYTHONIOENCODING"] = "utf-8"
    return env


@functools.lru_cache(maxsize=1)
def _r_user_library() -> str:
    """The R user library of the real HOME, so R packages still load once HOME is swapped."""
    rscript_bin = shutil.which("Rscript")
    if not rscript_bin:
        return ""
    try:
        out = subprocess.run(
            [rscript_bin, "-e", 'cat(Sys.getenv("R_LIBS_USER"))'],
            env=_scrubbed_env(),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


def _isolated_env(home_dir: Path, *, for_r: bool = False) -> dict[str, str]:
    """Scrubbed env whose HOME is a throwaway folder (~/.kaggle, ~/.ssh, ~/.Renviron stay unreachable).

    The real user site-packages / R user library stay importable through explicit settings.
    """
    env = _scrubbed_env()
    if "PYTHONUSERBASE" not in env:
        env["PYTHONUSERBASE"] = site.getuserbase()
    if for_r and "R_LIBS_USER" not in env and _r_user_library():
        env["R_LIBS_USER"] = _r_user_library()
    for var in ("HOME", "USERPROFILE", "R_USER"):
        env[var] = str(home_dir)
    env.pop("KAGGLE_CONFIG_DIR", None)
    return env


# Runtime guard (PEP 578 audit hook) installed before the audited script runs. It is the real
# enforcement layer: the AST check above is only a fast first filter that obfuscation can evade.
# PEP 578 hooks are not a hard sandbox (memory corruption via ctypes or thread races can still beat
# them), so the offline/ephemeral environment stays the outer boundary; the hook closes every
# deterministic bypass we know of: it keeps no mutable state the script can reach, binds the C
# primitives it needs before the script runs (patching os.path/builtins changes nothing), coerces
# str/bytes/int subclasses to exact values, and resolves symlinks itself.
_RUNTIME_GUARD = r"""
import os
import runpy
import sys


def _install(work_arg, scratch_arg):
    import gc
    import pathlib
    import subprocess

    import _imp
    import _posixsubprocess

    _lstat, _stat, _readlink, _getcwd, _fspath = os.lstat, os.stat, os.readlink, os.getcwd, os.fspath
    _type, _issubclass, _str, _bytes, _int = type, issubclass, str, bytes, int
    _len, _tuple, _frozenset, _any, _repr = len, tuple, frozenset, any, repr
    _item = tuple.__getitem__  # os.stat_result is patchable; its tuple storage is not
    _PermissionError, _OSError, _RecursionError = PermissionError, OSError, RecursionError
    _join_str, _join_bytes = "".join, b"".join
    _str_contains, _int_and = str.__contains__, int.__and__
    _gc_isenabled, _gc_disable, _gc_enable = gc.isenabled, gc.disable, gc.enable
    _fsenc = sys.getfilesystemencoding()
    _posix = os.sep == "/"
    _realpath_nt = os.path.realpath
    _path_types = _frozenset(
        {pathlib.PurePosixPath, pathlib.PosixPath, pathlib.PureWindowsPath, pathlib.WindowsPath}
    )
    _purepath_fspath, _purepath_str = pathlib.PurePath.__fspath__, pathlib.PurePath.__str__
    _purepath_cached = pathlib.PurePath.__dict__.get("_str")
    _dir_entry, _dir_entry_fspath = os.DirEntry, os.DirEntry.__fspath__

    def _blocked(*_a, **_k):
        raise _PermissionError("sandbox: process/native execution blocked (_posixsubprocess.fork_exec)")

    # fork_exec raises no audit event of its own: replace every reachable reference to it.
    _posixsubprocess.fork_exec = _blocked
    subprocess._fork_exec = _blocked
    _create_builtin, _create_dynamic = _imp.create_builtin, _imp.create_dynamic
    _no_reload = _frozenset({"_posixsubprocess", "_signal"})

    class _Spec:
        __slots__ = ("name", "origin")

    def _fixed_spec(spec):
        fixed = _Spec()
        fixed.name = _join_str((spec.name,))
        origin = getattr(spec, "origin", None)
        fixed.origin = None if origin is None else _join_str((origin,))
        if fixed.name in _no_reload:
            raise _PermissionError(f"sandbox: re-creating {fixed.name} is blocked")
        return fixed

    def _safe_create_builtin(spec):
        return _create_builtin(_fixed_spec(spec))

    def _safe_create_dynamic(spec, file=None):
        fixed = _fixed_spec(spec)
        return _create_dynamic(fixed) if file is None else _create_dynamic(fixed, file)

    _imp.create_builtin = _safe_create_builtin
    _imp.create_dynamic = _safe_create_dynamic

    def _text(value):
        # Exact str of a path argument without running any code the script controls: subclasses,
        # patched pathlib/DirEntry methods and custom __fspath__ objects are refused or coerced.
        kind = _type(value)
        if kind is _str:
            return value
        if kind is _bytes:
            return value.decode(_fsenc, "surrogateescape")
        if kind in _path_types:
            if kind.__fspath__ is not _purepath_fspath or kind.__str__ is not _purepath_str:
                raise _PermissionError("sandbox: patched pathlib path blocked")
            if _purepath_cached is None:
                return _text(_purepath_fspath(value))
            try:
                return _text(_purepath_cached.__get__(value))  # cached by the call being audited
            except AttributeError:
                raise _PermissionError("sandbox: unresolved pathlib path blocked") from None
        if kind is _dir_entry:
            if kind.__fspath__ is not _dir_entry_fspath:
                raise _PermissionError("sandbox: patched DirEntry blocked")
            return _text(_dir_entry_fspath(value))
        if _issubclass(kind, _str):
            return _join_str((value,))
        if _issubclass(kind, _bytes):
            return _join_bytes((value,)).decode(_fsenc, "surrogateescape")
        raise _PermissionError("sandbox: unsupported path argument type")

    def _show(value):
        kind = _type(value)
        return _repr(value) if kind is _str or kind is _bytes or kind is _int else "<path object>"

    def _real(path):
        # Absolute path with every symlink resolved (posixpath.realpath, minus anything patchable).
        if not _posix:
            return os.path.normcase(_realpath_nt(path))
        if not path.startswith("/"):
            path = _getcwd() + "/" + path
        pending = path.split("/")[::-1]
        parts = []
        hops = 0
        while pending:
            name = pending.pop()
            if name == "" or name == ".":
                continue
            if name == "..":
                if parts:
                    parts.pop()
                continue
            candidate = "/" + "/".join(parts + [name])
            try:
                mode = _item(_lstat(candidate), 0)
            except (_OSError, ValueError):
                parts.append(name)
                continue
            if _int_and(mode, 0o170000) != 0o120000:
                parts.append(name)
                continue
            hops += 1
            if hops > 40:
                raise _PermissionError("sandbox: symlink loop blocked")
            target = _readlink(candidate)
            if target.startswith("/"):
                parts = []
            pending.extend(target.split("/")[::-1])
        return "/" + "/".join(parts)

    def _under(full, root):
        return full == root or full.startswith(root.rstrip("/") + "/") or root == "/"

    work, scratch = _real(_text(work_arg)), _real(_text(scratch_arg))
    write_roots = _tuple({work, scratch})
    read_roots = _tuple(
        {
            _real(_text(p))
            for p in (
                work,
                scratch,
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
    own_proc = _tuple({_real("/proc/self"), _real("/proc/thread-self")})
    deny_names = _frozenset(
        {"passwd", "shadow", "gshadow", "group", "sudoers", "master.passwd", ".env", ".netrc", "kaggle.json"}
    )
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
    net_events = _frozenset(
        {
            "socket.connect",
            "socket.bind",
            "socket.sendto",
            "socket.sendmsg",
            "socket.getaddrinfo",
            "socket.gethostbyname",
            "socket.gethostbyaddr",
        }
    )
    proc_prefixes = ("subprocess.", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "pty.")
    proc_events = _frozenset({"os.system", "os.kill", "os.killpg", "os.startfile", "os.pidfd_open"})
    # Reaching the hook's own objects (gc, other threads' frames, tracers) or raw memory is blocked.
    introspection_events = _frozenset(
        {
            "gc.get_objects",
            "gc.get_referrers",
            "gc.get_referents",
            "sys._current_frames",
            "sys._current_exceptions",
            "sys.settrace",
            "sys.setprofile",
            "ctypes.cdata",
        }
    )
    native_symbols = _frozenset(
        {
            "system", "popen", "execl", "execle", "execlp", "execv", "execve", "execvp", "execvpe",
            "execveat", "fexecve", "fork", "vfork", "_Fork", "clone", "clone3", "posix_spawn",
            "posix_spawnp", "syscall", "dlopen", "dlmopen", "dlsym", "dlvsym", "mprotect",
            "PyRun_SimpleString", "PyRun_SimpleStringFlags", "PyRun_String", "PyRun_StringFlags",
            "Py_Main", "Py_RunMain", "PyImport_ImportModule", "PySys_AddAuditHook",
            "_PySys_ClearAuditHooks",
        }
    )
    fs_mutations = {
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

    def _within(path, roots):
        if _issubclass(_type(path), _int):
            return True  # file descriptors were checked when they were opened
        full = _real(_text(path))
        if full.rsplit("/", 1)[-1] in deny_names or "/ssh" in full or "/.ssh" in full:
            return False
        if _under(full, "/proc"):
            # Only this interpreter's own /proc entries (never the parent auditor's environ/memory).
            rest = full[len("/proc") :].strip("/").split("/")[0]
            return not rest.isdigit() or _any(_under(full, own) for own in own_proc)
        return _any(_under(full, r) for r in roots)

    def _is_dir(path):
        try:
            return _int_and(_item(_stat(_real(_text(path))), 0), 0o170000) == 0o040000
        except (_OSError, ValueError):
            return False

    def _check(event, args):
        if event in net_events:
            raise _PermissionError(f"sandbox: network access blocked ({event})")
        if event in proc_events or event.startswith(proc_prefixes):
            raise _PermissionError(f"sandbox: process/native execution blocked ({event})")
        if event in introspection_events:
            raise _PermissionError(f"sandbox: introspection/raw memory access blocked ({event})")
        if event in ("ctypes.dlsym", "ctypes.dlsym/handle") and _len(args) > 1:
            name = args[1]
            if _issubclass(_type(name), _str) and _join_str((name,)) in native_symbols:
                raise _PermissionError(f"sandbox: native symbol blocked ({_show(_join_str((name,)))})")
            return
        if event == "import" and args and (_type(args[0]) is _str) and args[0] in _no_reload:
            raise _PermissionError(f"sandbox: re-importing {args[0]} is blocked")
        if event == "open" and args and args[0] is not None:
            mode = _join_str((args[1],)) if _len(args) > 1 and _issubclass(_type(args[1]), _str) else ""
            flags = args[2] if _len(args) > 2 and _issubclass(_type(args[2]), _int) else 0
            writing = _any(_str_contains(mode, ch) for ch in "wax+") or _int_and(flags, write_flags) != 0
            if (
                not writing
                and not _issubclass(_type(args[0]), _int)
                and _is_dir(args[0])
                and not _within(args[0], write_roots)
            ):
                # A directory fd outside the sandbox would let dir_fd= calls escape the path checks.
                raise _PermissionError(f"sandbox: directory handle outside sandbox blocked ({_show(args[0])})")
            if writing and not _within(args[0], write_roots):
                raise _PermissionError(f"sandbox: write outside sandbox blocked ({_show(args[0])})")
            if not writing and not _within(args[0], read_roots):
                raise _PermissionError(f"sandbox: read outside sandbox blocked ({_show(args[0])})")
        elif event in ("os.listdir", "os.scandir") and args and args[0] is not None:
            if not _within(args[0], read_roots):
                raise _PermissionError(f"sandbox: listing outside sandbox blocked ({_show(args[0])})")
        elif event in fs_mutations:
            for target in args[: fs_mutations[event]]:
                if target is not None and not _within(target, write_roots):
                    raise _PermissionError(f"sandbox: {event} outside sandbox blocked ({_show(target)})")

    def _guard(event, args):
        # No re-entrancy flag: the primitives above raise no audit events, so nothing is skipped.
        # Cyclic GC is paused so no finalizer of the script runs inside the hook.
        was_enabled = _gc_isenabled()
        _gc_disable()
        try:
            _check(event, args)
        except _RecursionError:
            raise _PermissionError(f"sandbox: {event} blocked (recursion)") from None
        finally:
            if was_enabled:
                _gc_enable()

    sys.addaudithook(_guard)


_script = sys.argv[3]
_install(sys.argv[1], sys.argv[2])
del _install
sys.argv = [_script]
sys.path.insert(0, os.path.dirname(os.path.abspath(_script)))
runpy.run_path(_script, run_name="__main__")
"""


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
    rel_script_path: str | None = None,
    extra_fetched_dir: Path | None = None,
) -> ExecutedScriptLog:
    """Execute a Python verification script inside a clean isolated temp copy of the paper folder.

    Supplied scripts (`rel_script_path`) run from their own folder with their real `__file__`, like
    `run_supplied_r_script` and Jupyter do; if a script in a subfolder fails because a relative file is
    missing, it is retried once from the paper root (scripts written for `python code/x.py`).
    """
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
        if extra_fetched_dir is not None and extra_fetched_dir.is_dir():
            shutil.copytree(extra_fetched_dir, work_dir / "fetched", dirs_exist_ok=True)

        script_path = work_dir / "_audit_verify.py"
        if rel_script_path:
            rel = Path(rel_script_path)
            script_path = work_dir / rel.parent / (
                rel.name if rel.suffix.lower() == ".py" else f"_notebook_{rel.stem}.py"
            )
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(script_code, encoding="utf-8")
        scratch_dir = tmp_path / "scratch"
        scratch_dir.mkdir()
        home_dir = scratch_dir / "home"
        home_dir.mkdir()
        guard_path = tmp_path / "_sandbox_guard.py"
        guard_path.write_text(_RUNTIME_GUARD, encoding="utf-8")

        safe_env = _isolated_env(home_dir)
        safe_env["PYTHONDONTWRITEBYTECODE"] = "1"
        safe_env["MPLCONFIGDIR"] = str(scratch_dir)
        for tmp_var in ("TMPDIR", "TEMP", "TMP"):
            safe_env[tmp_var] = str(scratch_dir)

        cwds = [script_path.parent]
        if script_path.parent != work_dir and rel_script_path and rel_script_path.lower().endswith(".py"):
            cwds.append(work_dir)
        try:
            for attempt, cwd in enumerate(cwds):
                proc = subprocess.run(
                    [sys.executable, str(guard_path), str(work_dir), str(scratch_dir), str(script_path)],
                    cwd=str(cwd),
                    env=safe_env,
                    capture_output=True,
                    text=True,
                    timeout=max(1, timeout_seconds - (time.perf_counter() - t0)),
                    check=False,
                )
                missing_file = proc.returncode != 0 and "FileNotFoundError" in proc.stderr
                if not missing_file or attempt == len(cwds) - 1:
                    break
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
    extra_fetched_dir: Path | None = None,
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
        if paper_folder.is_dir():
            shutil.copytree(paper_folder, work_dir)
        else:
            work_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(paper_folder, work_dir / paper_folder.name)
        if extra_fetched_dir is not None and extra_fetched_dir.is_dir():
            shutil.copytree(extra_fetched_dir, work_dir / "fetched", dirs_exist_ok=True)
        target = work_dir / rel_script_path
        home_dir = Path(tmpdir) / "home"
        home_dir.mkdir()
        try:
            proc = subprocess.run(
                [rscript_bin, str(target)],
                cwd=str(target.parent),
                env=_isolated_env(home_dir, for_r=True),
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


MAX_SUPPLIED_SCRIPTS = 6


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
        block: list[str] = []
        block.append(f"p = Path({safe_rel!r})")
        block.append("if p.exists():")
        if ext in (".csv", ".tsv"):
            sep = "\t" if ext == ".tsv" else None
            block.append(f"    df = read_text_table(p, sep={sep!r})")
            block.append(
                f"    report[{safe_rel!r}] = {{'rows': int(len(df)), 'cols': int(len(df.columns)), "
                "'missing_cells': int(df.isna().sum().sum()), "
                "'numeric_means': {c: round(float(pd.to_numeric(df[c], errors='coerce').mean()), 4) "
                "for c in df.columns[:15] if pd.to_numeric(df[c], errors='coerce').notna().sum() >= 2}}"
            )
        elif ext in (".xlsx", ".xls"):
            block.append("    try:\n        xl = pd.ExcelFile(p, engine='calamine')\n    except Exception:\n        xl = pd.ExcelFile(p)")
            block.append("    sheets_info = {}")
            block.append("    for sh in xl.sheet_names[:15]:")
            block.append(
                "        raw = pd.read_excel(xl, sheet_name=sh, header=None, nrows=50016)\n"
                "        df = promote_header_row(raw).head(50000)"
            )
            block.append(
                "        sheets_info[sh] = {'rows': int(len(df)), 'cols': int(len(df.columns)), "
                "'missing_cells': int(df.isna().sum().sum())}"
            )
            block.append(f"    report[{safe_rel!r}] = sheets_info")
        elif ext in (".rda", ".rdata", ".rds"):
            block.append("    import rdata")
            block.append("    parsed = rdata.parser.parse_file(p)")
            block.append("    conv = rdata.conversion.convert(parsed)")
            block.append(
                "    if isinstance(conv, dict):\n"
                f"        report[{safe_rel!r}] = {{k: (list(v.shape) if hasattr(v, 'shape') else type(v).__name__) for k, v in conv.items()}}\n"
                "    else:\n"
                f"        report[{safe_rel!r}] = str(type(conv))"
            )
        # One unreadable file must not fail the whole profile (that would read as a paper problem).
        lines.append("try:")
        lines.extend(textwrap.indent(chunk, "    ") for chunk in block)
        lines.append(f"except Exception as exc:\n    report[{safe_rel!r}] = {{'error': repr(exc)}}")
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


def _is_fetched_repo_boilerplate(rel_path: str) -> bool:
    """Skip packaging/test boilerplate inside fetched repos (still readable/citable by the auditor)."""
    if not rel_path.startswith("fetched/"):
        return False
    parts = [p.lower() for p in Path(rel_path).parts]
    fname = parts[-1]
    if fname in {"setup.py", "conftest.py", "__init__.py", "noxfile.py", "fabfile.py"}:
        return True
    if fname.startswith("test_") or fname.endswith("_test.py"):
        return True
    return any(p in {"tests", "test", "docs", "doc", "examples", "example", "benchmarks"} for p in parts[2:-1])


def run_deterministic_paper_checks(
    bundle: PaperBundle,
    timeout_seconds: int = 30,
) -> DeterministicAuditFindings:
    """Run zero-cost deterministic arithmetic, statistical-bound, errata, data, and code checks."""
    findings = DeterministicAuditFindings()

    # 0. Surface published correction / erratum PDFs supplied inside the official paper folder (Rule 5a-i)
    for spdf in bundle.supplement_pdfs:
        if spdf.rel_path.startswith("fetched/"):
            continue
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

    # 1. Scan supplied PDFs (main + supplied supplements, never fetched/ third-party docs) for arithmetic errors
    pdfs = ([bundle.main_pdf] if bundle.main_pdf else []) + [
        spdf for spdf in bundle.supplement_pdfs if not spdf.rel_path.startswith("fetched/")
    ]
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

    # 2. Verify supplied & Rule 5(a)(ii) fetched tabular data programmatically in sandbox
    if bundle.tabular_profiles:
        script = build_deterministic_data_script(bundle)
        findings.reproduction_script = script
        log = run_python_script_in_sandbox(
            paper_folder=bundle.folder,
            script_code=script,
            script_name=f"{bundle.paper_id}_data_profile.py",
            origin="synthesized_verification",
            timeout_seconds=timeout_seconds,
            extra_fetched_dir=bundle.fetched_dir,
        )
        findings.executed_logs.append(log)
        if log.status == "passed":
            findings.verified_facts.append(
                f"Programmatically loaded and profiled {len(bundle.tabular_profiles)} tabular sheet(s)/object(s) "
                f"across {len({p.rel_path for p in bundle.tabular_profiles})} data file(s) in isolated sandbox."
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
            "No machine-readable tabular data files (.csv, .tsv, .xlsx, .rda) were supplied or retrieved for this paper."
        )

    # 3. Execute any supplied or fetched analysis scripts in sandbox (skip fetched packaging/test boilerplate)
    runnable_code = [cf for cf in bundle.code_files if not _is_fetched_repo_boilerplate(cf.rel_path)]
    if runnable_code:
        for idx, cf in enumerate(runnable_code):
            if idx >= MAX_SUPPLIED_SCRIPTS:
                reason = f"Not executed: per-paper limit of {MAX_SUPPLIED_SCRIPTS} scripts reached."
            elif cf.language in ("python", "notebook_python"):
                reason = ""
                log = run_python_script_in_sandbox(
                    paper_folder=bundle.folder,
                    script_code=_notebook_to_script(cf.lines) if cf.language == "notebook_python" else "\n".join(cf.lines),
                    script_name=cf.rel_path,
                    origin="supplied_code",
                    timeout_seconds=timeout_seconds,
                    rel_script_path=cf.rel_path,
                    extra_fetched_dir=bundle.fetched_dir,
                )
                findings.executed_logs.append(log)
            elif cf.language == "r":
                reason = ""
                log = run_supplied_r_script(
                    paper_folder=bundle.folder,
                    rel_script_path=cf.rel_path,
                    timeout_seconds=timeout_seconds,
                    extra_fetched_dir=bundle.fetched_dir,
                )
                findings.executed_logs.append(log)
            else:
                reason = f"Not executed: {cf.language} scripts are not run in the offline sandbox."
            if reason:
                findings.executed_logs.append(
                    ExecutedScriptLog(script_name=cf.rel_path, origin="supplied_code", status="skipped", stderr=reason)
                )
    elif not bundle.code_files:
        findings.missing_items.append(
            "No executable analysis code (.py, .R, .ipynb) was supplied or retrieved for this paper."
        )

    return findings
