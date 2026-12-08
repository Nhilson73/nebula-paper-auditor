"""Rule 5(a)(ii) Cited-Resource Extractor & Safe Fetcher (with Hard Rule 5(b) Firewall).

Extracts public datasets (accessions/DOIs), code repositories, and supplementary files
explicitly cited in the paper's own text, and retrieves them into an isolated staging
directory so the sandbox and CitationGuard can verify claims even when a paper folder
contains only the PDF.

Compliance & security invariants:
- Rule 5(a)(ii) ONLY: never performs open web search; only fetches URLs/IDs literally
  cited in the paper body (excluding the References bibliography).
- Rule 5(b) HARD BLOCK: rejects search engines, review/commentary platforms (PubPeer,
  RetractionWatch, etc.), and URL paths containing third-party assessment keywords
  (retraction, erratum, corrigendum, commentary, peer-review, matters-arising).
- Anti-SSRF on initial request AND every HTTP redirect hop (blocks loopback/private/
  link-local/metadata IPs).
- Anti-Zip-Slip / Tar-Slip / zip-bomb caps (no symlinks, no `..`, max file/total bytes).
"""

from __future__ import annotations

import gzip
import hashlib
import http.client
import io
import ipaddress
import json
import logging
import re
import socket
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from paper_auditor.ingestion.collection_loader import (
    _POST_REF_RESUME_RE,
    _REF_HEADER_RE,
    PdfDocumentIndex,
)

logger = logging.getLogger(__name__)

ResourceKind = Literal[
    "github_repo",
    "gitlab_repo",
    "zenodo",
    "figshare",
    "osf",
    "dryad",
    "ncbi_geo",
    "direct_file",
    "restricted_portal",
]

FetchStatus = Literal["fetched", "restricted", "blocked_rule_5b", "blocked_ssrf", "skipped_size", "failed"]

# Hard Rule 5(b) blocklist: search engines, third-party review/commentary/retraction sites
_BLOCKED_HOST_SUBSTRINGS = (
    "google.",
    "bing.com",
    "duckduckgo.com",
    "yahoo.com",
    "pubpeer.com",
    "retractionwatch.com",
    "wikipedia.org",
    "reddit.com",
    "twitter.com",
    "x.com",
    "semanticscholar.org",
    "crossref.org",
    "openalex.org",
    "news.ycombinator.com",
    "medium.com",
    "substack.com",
    # Pages that aggregate comments, retraction notices or third-party assessments of papers
    "pubmed.ncbi.nlm.nih.gov",
    "europepmc.org",
    "researchgate.net",
    "academia.edu",
    "scite.ai",
    "publons.com",
    "retractiondatabase.org",
    "altmetric.com",
    "scholar.archive.org",
    "connectedpapers.com",
    "facebook.com",
    "linkedin.com",
    "youtube.com",
    "bsky.app",
)

# Rule 5(b): never fetch external third-party assessments/retractions/commentaries/errata
_BLOCKED_PATH_RE = re.compile(
    r"(?:retract(?:ion|ed)|errat(?:um|a)|corrigend(?:um|a)|commentary|peer[_-]?review|"
    r"pubpeer|replication[_-]?study|reanalysis|matters[_-]?arising|letter[_-]?to[_-]?editor|"
    r"author[_-]?response|review[_-]?report|expression[_-]?of[_-]?concern|comment[_-]?on|reply[_-]?to)",
    flags=re.IGNORECASE,
)

# Extensions useful for computational scientific verification inside archives
_KEEP_ARCHIVE_EXTS = {
    ".csv",
    ".tsv",
    ".xlsx",
    ".xls",
    ".rda",
    ".rdata",
    ".rds",
    ".py",
    ".r",
    ".ipynb",
    ".md",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".rd",
    ".pdf",
}

_DIRECT_DATA_EXTS = (
    ".csv",
    ".tsv",
    ".xlsx",
    ".xls",
    ".zip",
    ".tar.gz",
    ".tgz",
    ".rda",
    ".rdata",
    ".rds",
    ".py",
    ".r",
    ".ipynb",
    ".json",
    ".txt",
)

_PRIORITY_SECTIONS = {
    "data availability",
    "code availability",
    "supplementary",
    "methods",
    "materials and methods",
    "abstract",
    "appendix",
}

# ---- Citation extractors (paper body only, never References) ----
_GITHUB_RE = re.compile(
    r"https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/[^\s)\],;\"'<>]*)?",
    flags=re.IGNORECASE,
)
_GITLAB_RE = re.compile(
    r"https?://(?:www\.)?gitlab\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/[^\s)\],;\"'<>]*)?",
    flags=re.IGNORECASE,
)
_ZENODO_URL_RE = re.compile(
    r"(?:https?://(?:www\.)?zenodo\.org/records?/|10\.5281/zenodo\.)(\d{4,12})",
    flags=re.IGNORECASE,
)
_FIGSHARE_RE = re.compile(
    r"(?:https?://(?:www\.)?figshare\.com/(?:articles/[^/\s]+/[^/\s]+/|ndownloader/articles/)|10\.6084/m9\.figshare\.)(\d{4,12})",
    flags=re.IGNORECASE,
)
_OSF_RE = re.compile(
    r"(?:https?://(?:www\.)?osf\.io/|10\.17605/osf\.io/)([A-Za-z0-9]{5})(?:[/?#\s)\],;.\"'<>]|$)",
    flags=re.IGNORECASE,
)
_DRYAD_RE = re.compile(
    r"(?:10\.5061/dryad\.|datadryad\.org/stash/dataset/doi:10\.5061/dryad\.)([A-Za-z0-9._-]+)",
    flags=re.IGNORECASE,
)
_GEO_RE = re.compile(r"\b(GSE\d{4,7})\b")
_RESTRICTED_RE = re.compile(r"\b(phs\d{6}(?:\.v\d+\.p\d+)?|syn\d{5,9}|EGA[SD]\d{11})\b")
_DIRECT_URL_RE = re.compile(r"https?://[^\s)\],;\"'<>]+", flags=re.IGNORECASE)

_GITHUB_IGNORED_OWNERS = {"features", "topics", "orgs", "site", "about", "pricing", "login", "search"}


@dataclass
class CitedResource:
    kind: ResourceKind
    identifier: str
    url: str
    cited_page: int
    cited_quote: str
    priority: int = 1
    # Sentence around the citation: a link presented as an erratum/commentary is never fetched (Rule 5b).
    cited_context: str = ""
    # Same resource with a line-break hyphen removed ("Alpha-\nPipeline" may be "AlphaPipeline").
    alt_identifier: str = ""


@dataclass
class FetchedResourceRecord:
    kind: ResourceKind
    identifier: str
    url: str
    cited_page: int
    status: FetchStatus
    local_files: list[str] = field(default_factory=list)
    note: str = ""


def _clean_trailing_punct(token: str) -> str:
    return token.rstrip(".,;:!?)\"'`>]}")


def _body_pages_without_references(pdf_idx: PdfDocumentIndex) -> list[tuple[int, str, str]]:
    """Return (page_num, section, non_reference_text) for every body page of a PDF."""
    out: list[tuple[int, str, str]] = []
    in_refs = False
    min_ref_page = 1 if len(pdf_idx.pages) < 3 else max(2, int(len(pdf_idx.pages) * 0.35))

    for pg in pdf_idx.pages:
        if pg.page >= min_ref_page:
            kept: list[str] = []
            for line in pg.text.splitlines():
                stripped = line.strip()
                if not in_refs and _REF_HEADER_RE.match(stripped):
                    in_refs = True
                    continue
                if in_refs and _POST_REF_RESUME_RE.match(stripped) and len(stripped) <= 65:
                    in_refs = False
                    kept.append(line)
                    continue
                if not in_refs:
                    kept.append(line)
            text = "\n".join(kept).strip()
        else:
            text = pg.text
        if text:
            out.append((pg.page, pg.section, text))
    return out


_URL_OR_DOI = r"(?:https?://|\b10\.\d{4,9}/)\S*"
# A URL/DOI broken at the end of a PDF line continues on the next one. Typesetters break URLs
# after "/", "." or "-" WITHOUT adding a hyphen, so a trailing "-" is part of the URL
# ("Multicore-\nTSNE" is the repo "Multicore-TSNE"). After "." the next line must not start a
# sentence ("repo.\nWe ..." stays split).
_URL_BREAK_RES = (
    re.compile(rf"({_URL_OR_DOI}[/_=?&#%~-])[ \t]*\n[ \t]*(?=[A-Za-z0-9_])"),
    re.compile(rf"({_URL_OR_DOI}\.)[ \t]*\n[ \t]*(?=[a-z0-9])"),
)
_SOFT_HYPHEN_URL_RE = re.compile(rf"({_URL_OR_DOI})-[ \t]*\n[ \t]*(?=[A-Za-z0-9])")


def _join_broken_urls(text: str) -> str:
    for _ in range(4):
        joined = text
        for pattern in _URL_BREAK_RES:
            joined = pattern.sub(r"\1", joined)
        if joined == text:
            break
        text = joined
    return text


def _sentence_around(text: str, start: int, end: int) -> str:
    lo = max(text.rfind(". ", 0, start), text.rfind("\n\n", 0, start), text.rfind(".\n", 0, start))
    hi_candidates = [i for i in (text.find(". ", end), text.find(".\n", end), text.find("\n\n", end)) if i >= 0]
    hi = min(hi_candidates) if hi_candidates else len(text)
    return re.sub(r"\s+", " ", text[lo + 1 if lo >= 0 else 0 : hi]).strip()


def _snippet(text: str, start: int, end: int, radius: int = 45) -> str:
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    return re.sub(r"\s+", " ", text[lo:hi]).strip()[:140]


def extract_cited_resources(pdf_idx: PdfDocumentIndex, max_resources: int = 8) -> list[CitedResource]:
    """Deterministically extract public data/code/supplement citations from a paper's body."""
    found: list[CitedResource] = []
    seen_keys: set[tuple[str, str]] = set()

    def add(res: CitedResource) -> None:
        key = (res.kind, res.identifier.lower())
        if key not in seen_keys:
            seen_keys.add(key)
            found.append(res)

    for page_num, section, text in _body_pages_without_references(pdf_idx):
        prio = 0 if section.lower() in _PRIORITY_SECTIONS else 1
        unwrapped = _join_broken_urls(text)
        # Rare soft hyphen inside a URL: keep the unhyphenated spelling as a fallback identifier.
        soft_matches = list(_GITHUB_RE.finditer(_join_broken_urls(_SOFT_HYPHEN_URL_RE.sub(r"\1", text))))
        hard_matches = list(_GITHUB_RE.finditer(unwrapped))
        soft_ids = (
            [f"{m.group(1)}/{_clean_trailing_punct(m.group(2)).removesuffix('.git')}" for m in soft_matches]
            if len(soft_matches) == len(hard_matches)
            else [""] * len(hard_matches)
        )

        for m, soft_id in zip(hard_matches, soft_ids, strict=True):
            raw_match = _clean_trailing_punct(m.group(0))
            owner = m.group(1)
            repo = _clean_trailing_punct(m.group(2))
            repo = repo.removesuffix(".git")
            if owner.lower() in _GITHUB_IGNORED_OWNERS or len(repo) < 2:
                continue
            ident = f"{owner}/{repo}"
            canonical_url = raw_match if _BLOCKED_PATH_RE.search(raw_match) else f"https://github.com/{ident}"
            add(
                CitedResource(
                    kind="github_repo",
                    identifier=ident,
                    alt_identifier=soft_id if soft_id and soft_id != ident else "",
                    url=canonical_url,
                    cited_page=page_num,
                    cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                    priority=prio,
                )
            )

        for m in _GITLAB_RE.finditer(unwrapped):
            raw_match = _clean_trailing_punct(m.group(0))
            owner = m.group(1)
            repo = _clean_trailing_punct(m.group(2))
            repo = repo.removesuffix(".git")
            if len(repo) < 2:
                continue
            ident = f"{owner}/{repo}"
            canonical_url = raw_match if _BLOCKED_PATH_RE.search(raw_match) else f"https://gitlab.com/{ident}"
            add(
                CitedResource(
                    kind="gitlab_repo",
                    identifier=ident,
                    url=canonical_url,
                    cited_page=page_num,
                    cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                    priority=prio,
                )
            )

        for m in _ZENODO_URL_RE.finditer(unwrapped):
            rec_id = m.group(1)
            add(
                CitedResource(
                    kind="zenodo",
                    identifier=f"zenodo:{rec_id}",
                    url=f"https://zenodo.org/records/{rec_id}",
                    cited_page=page_num,
                    cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                    priority=prio,
                )
            )

        for m in _FIGSHARE_RE.finditer(unwrapped):
            art_id = m.group(1)
            add(
                CitedResource(
                    kind="figshare",
                    identifier=f"figshare:{art_id}",
                    url=f"https://figshare.com/articles/dataset/{art_id}",
                    cited_page=page_num,
                    cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                    priority=prio,
                )
            )

        for m in _OSF_RE.finditer(unwrapped):
            node_id = m.group(1)
            add(
                CitedResource(
                    kind="osf",
                    identifier=f"osf:{node_id}",
                    url=f"https://osf.io/{node_id}/",
                    cited_page=page_num,
                    cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                    priority=prio,
                )
            )

        for m in _DRYAD_RE.finditer(unwrapped):
            did = _clean_trailing_punct(m.group(1))
            if len(did) >= 4:
                add(
                    CitedResource(
                        kind="dryad",
                        identifier=f"10.5061/dryad.{did}",
                        url=f"https://datadryad.org/stash/dataset/doi:10.5061/dryad.{did}",
                        cited_page=page_num,
                        cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                        priority=prio,
                    )
                )

        for m in _GEO_RE.finditer(unwrapped):
            acc = m.group(1).upper()
            add(
                CitedResource(
                    kind="ncbi_geo",
                    identifier=acc,
                    url=f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={acc}",
                    cited_page=page_num,
                    cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                    priority=prio,
                )
            )

        for m in _RESTRICTED_RE.finditer(unwrapped):
            acc = m.group(1)
            add(
                CitedResource(
                    kind="restricted_portal",
                    identifier=acc,
                    url="",
                    cited_page=page_num,
                    cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                    priority=prio + 2,
                )
            )

        for m in _DIRECT_URL_RE.finditer(unwrapped):
            raw_url = _clean_trailing_punct(m.group(0))
            parsed = urllib.parse.urlparse(raw_url)
            path_low = parsed.path.lower()
            if any(path_low.endswith(ext) for ext in _DIRECT_DATA_EXTS):
                # Avoid duplicating repo URLs already handled by dedicated connectors
                if parsed.netloc.lower().endswith(("github.com", "gitlab.com")) and "/raw/" not in path_low:
                    continue
                add(
                    CitedResource(
                        kind="direct_file",
                        identifier=raw_url,
                        url=raw_url,
                        cited_page=page_num,
                        cited_quote=_snippet(unwrapped, m.start(), m.end()),
                    cited_context=_sentence_around(unwrapped, m.start(), m.end()),
                        priority=prio,
                    )
                )

    found.sort(key=lambda r: (r.priority, r.cited_page))
    return found[:max_resources]


_NAT64_NETS = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def _is_forbidden_ip(ip_str: str) -> bool:
    """Only globally routable unicast addresses are allowed.

    `is_global` also rejects carrier-grade NAT (100.64.0.0/10, e.g. the 100.100.100.200 cloud
    metadata service) and benchmarking ranges that `is_private` misses. IPv4 addresses embedded in
    IPv6 (mapped, 6to4, Teredo, NAT64) are checked as IPv4 on every Python version.
    """
    try:
        addr = ipaddress.ip_address(ip_str.split("%", 1)[0])
    except ValueError:
        return True
    if isinstance(addr, ipaddress.IPv6Address):
        embedded = addr.ipv4_mapped or addr.sixtofour or (addr.teredo[1] if addr.teredo else None)
        if embedded is None and any(addr in net for net in _NAT64_NETS):
            embedded = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
        if embedded is not None:
            return _is_forbidden_ip(str(embedded))
    return bool(not addr.is_global or addr.is_multicast or addr.is_reserved or addr.is_unspecified)


def is_rule_5b_blocked_name(text: str) -> bool:
    """Rule 5(b) keyword filter on a URL path/query or file name, after undoing percent-encoding.

    "retr%61ction" or double-encoded "%2565rratum" reach the server as "retraction"/"erratum".
    """
    decoded = text
    for _ in range(3):
        nxt = urllib.parse.unquote_plus(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    return bool(_BLOCKED_PATH_RE.search(text) or _BLOCKED_PATH_RE.search(decoded))


def _is_blocked_rule_5b_host(host: str) -> bool:
    for blocked in _BLOCKED_HOST_SUBSTRINGS:
        if blocked.endswith("."):
            if host.startswith(blocked) or f".{blocked}" in host:
                return True
        elif host == blocked or host.endswith(f".{blocked}"):
            return True
    return False


def validate_resource_url(url: str, *, resolve_dns: bool = True) -> tuple[bool, FetchStatus | None, str]:
    """Validate URL against Rule 5(b) (no third-party assessments) and anti-SSRF rules."""
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:  # noqa: BLE001
        return False, "blocked_ssrf", "Malformed URL"

    if parsed.scheme.lower() not in ("http", "https"):
        return False, "blocked_ssrf", f"Unsupported URL scheme: {parsed.scheme!r}"

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False, "blocked_ssrf", f"Forbidden local host: {host!r}"

    # Check IP literals directly (including IPv6-mapped IPv4 addresses)
    try:
        ipaddress.ip_address(host)
        if _is_forbidden_ip(host):
            return False, "blocked_ssrf", f"Forbidden private/loopback IP: {host}"
    except ValueError:
        pass

    # Rule 5(b): block search engines, review platforms, and third-party critique paths
    if _is_blocked_rule_5b_host(host):
        return False, "blocked_rule_5b", f"Host blocked by Rule 5(b) policy: {host}"

    if is_rule_5b_blocked_name(f"{parsed.path}?{parsed.query}"):
        return False, "blocked_rule_5b", "URL path matches Rule 5(b) third-party assessment filter"

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
            ips = {info[4][0] for info in infos if info and info[4]}
            if not ips or any(_is_forbidden_ip(ip) for ip in ips):
                return False, "blocked_ssrf", f"Host {host} resolved to forbidden IP address"
        except OSError:
            # DNS resolution failure will be caught cleanly on download as 'failed'
            pass

    return True, None, ""


def _proxy_hosts() -> set[str]:
    hosts = set()
    for value in urllib.request.getproxies().values():
        host = urllib.parse.urlparse(value if "://" in value else f"http://{value}").hostname
        if host:
            hosts.add(host.lower())
    return hosts


def _check_connected_peer(conn: http.client.HTTPConnection) -> None:
    """Anti DNS-rebinding: the address actually connected to must be public.

    The URL is validated by resolving its host first, but the connection resolves it again; a
    hostile DNS server can answer a public IP to the check and 127.0.0.1 / 169.254.169.254 to the
    connection. Connections to a configured proxy are exempt (the proxy resolves the target).
    """
    if getattr(conn, "_tunnel_host", None) or conn.host.lower() in _proxy_hosts():
        return
    try:
        peer_ip = conn.sock.getpeername()[0]
    except (OSError, AttributeError, IndexError):
        return
    if _is_forbidden_ip(str(peer_ip)):
        conn.close()
        raise _BlockedRedirectError("blocked_ssrf", f"Connected to forbidden IP address {peer_ip} (DNS rebinding)")


class _CheckedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _check_connected_peer(self)


class _CheckedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        _check_connected_peer(self)


class _CheckedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_CheckedHTTPConnection, req)


class _CheckedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_CheckedHTTPSConnection, req, context=self._context)


class _BlockedRedirectError(Exception):
    def __init__(self, status: FetchStatus, reason: str):
        super().__init__(reason)
        self.status: FetchStatus = status
        self.reason = reason


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every HTTP redirect target against Rule 5(b) and SSRF checks."""

    def __init__(self, *, resolve_dns: bool = True):
        super().__init__()
        self._resolve_dns = resolve_dns

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, status, reason = validate_resource_url(newurl, resolve_dns=self._resolve_dns)
        if not ok:
            raise _BlockedRedirectError(status or "blocked_ssrf", f"Redirect blocked: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_bytes(
    url: str,
    *,
    timeout_s: float = 10.0,
    max_bytes: int = 20 * 1024 * 1024,
    resolve_dns: bool = True,
) -> tuple[bytes | None, FetchStatus | None, str]:
    """Safely stream-download up to `max_bytes` from a validated URL."""
    ok, status, reason = validate_resource_url(url, resolve_dns=resolve_dns)
    if not ok:
        return None, status, reason

    handlers: list[urllib.request.BaseHandler] = [_SafeRedirectHandler(resolve_dns=resolve_dns)]
    if resolve_dns:
        handlers += [_CheckedHTTPHandler(), _CheckedHTTPSHandler()]
    opener = urllib.request.build_opener(*handlers)
    # Wall-clock cap: per-socket timeouts never fire on a server that trickles one byte at a time.
    deadline_s = max(3 * timeout_s, timeout_s + 2)
    deadline = time.monotonic() + deadline_s
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "NebulaPaperAuditor/0.1 (Rule-5a-ii cited resource fetcher; no web search)",
            "Accept": "*/*",
        },
    )
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            content_len = resp.headers.get("Content-Length")
            if content_len and content_len.isdigit() and int(content_len) > max_bytes:
                return None, "skipped_size", f"Resource exceeds {max_bytes // (1024 * 1024)} MB cap"
            buf = bytearray()
            while True:
                if time.monotonic() > deadline:
                    return None, "failed", f"Download exceeded its {deadline_s:.0f}s wall-clock limit"
                chunk = resp.read1(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    return None, "skipped_size", f"Stream exceeded {max_bytes // (1024 * 1024)} MB cap"
            return bytes(buf), None, ""
    except _BlockedRedirectError as exc:
        return None, exc.status, exc.reason
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return None, "restricted", f"HTTP {exc.code} (authentication or permission required)"
        return None, "failed", f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001
        return None, "failed", str(exc)[:180]


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._")
    return cleaned[:96] or "resource"


def _is_safe_archive_member(rel_parts: tuple[str, ...]) -> bool:
    if not rel_parts:
        return False
    for part in rel_parts:
        if not part or part in (".", "..") or part.startswith((".", "__")) or "\\" in part:
            return False
    # Rule 5(b): erratum notices, peer-review reports or commentaries bundled in a dataset/repo
    return not is_rule_5b_blocked_name("/".join(rel_parts))


# Decompressed bytes scanned in a tar.gz before giving up (skipping a member still inflates it).
_TAR_SCAN_FACTOR = 8
_TAR_MAX_MEMBERS = 5000


def _safe_extract_tar_gz(
    blob: bytes,
    dest_dir: Path,
    *,
    max_files: int = 35,
    max_total_bytes: int = 25 * 1024 * 1024,
) -> list[Path]:
    """Safely extract scientific data/code files from a .tar.gz archive (defends Tar-Slip & bombs)."""
    extracted: list[Path] = []
    total_written = 0
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    scan_cap = _TAR_SCAN_FACTOR * max_total_bytes
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        # Streamed member by member: getmembers() would inflate the whole archive (gzip bomb).
        members: list[tarfile.TarInfo] = []
        for _ in range(_TAR_MAX_MEMBERS):
            member = tf.next()
            if member is None or tf.offset > scan_cap:
                break
            members.append(member)
        # Strip the GitHub/GitLab "repo-sha/" wrapper only when EVERY entry sits under one top folder:
        # otherwise "cohortA/data.csv" and "cohortB/data.csv" would collide on "data.csv".
        tops = {Path(m.name).parts[0] for m in members if Path(m.name).parts}
        strip_top = len(tops) == 1 and all(len(Path(m.name).parts) > 1 for m in members if m.isfile())
        for member in members:
            if len(extracted) >= max_files:
                break
            if not member.isfile() or member.issym() or member.islnk():
                continue
            if member.size <= 0 or member.size > max_total_bytes:
                continue
            raw_parts = Path(member.name).parts
            rel_parts = raw_parts[1:] if strip_top else raw_parts
            if rel_parts and rel_parts[0] == "/":
                rel_parts = rel_parts[1:]
            if not _is_safe_archive_member(rel_parts):
                continue
            ext = Path(rel_parts[-1]).suffix.lower()
            if ext not in _KEEP_ARCHIVE_EXTS:
                continue
            target = (dest_root / Path(*rel_parts)).resolve()
            if not target.is_relative_to(dest_root) or target.exists():
                continue  # outside staging, or a duplicate entry that would overwrite an earlier file
            if total_written + member.size > max_total_bytes:
                continue
            fh = tf.extractfile(member)
            if fh is None:
                continue
            data = fh.read(max_total_bytes - total_written + 1)
            if len(data) + total_written > max_total_bytes:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            total_written += len(data)
            extracted.append(target)
    return extracted


def _safe_extract_zip(
    blob: bytes,
    dest_dir: Path,
    *,
    max_files: int = 35,
    max_total_bytes: int = 25 * 1024 * 1024,
) -> list[Path]:
    """Safely extract scientific data/code files from a .zip archive (defends Zip-Slip & bombs)."""
    extracted: list[Path] = []
    total_written = 0
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        for info in zf.infolist():
            if len(extracted) >= max_files:
                break
            if info.is_dir() or info.file_size <= 0 or info.file_size > max_total_bytes:
                continue
            # Reject Unix symlinks inside zip archives
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            rel_parts = Path(info.filename).parts
            if not _is_safe_archive_member(rel_parts):
                continue
            ext = Path(rel_parts[-1]).suffix.lower()
            if ext not in _KEEP_ARCHIVE_EXTS:
                continue
            target = (dest_root / Path(*rel_parts)).resolve()
            if not target.is_relative_to(dest_root) or target.exists():
                continue  # outside staging, or a duplicate entry that would overwrite an earlier file
            if total_written + info.file_size > max_total_bytes:
                continue
            with zf.open(info, "r") as zfh:
                data = zfh.read(max_total_bytes - total_written + 1)
            if len(data) + total_written > max_total_bytes:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            total_written += len(data)
            extracted.append(target)
    return extracted


DownloaderFn = Callable[[str, float, int], tuple[bytes | None, FetchStatus | None, str]]


def _default_downloader(url: str, timeout_s: float, max_bytes: int) -> tuple[bytes | None, FetchStatus | None, str]:
    return _download_bytes(url, timeout_s=timeout_s, max_bytes=max_bytes, resolve_dns=True)


def _fetch_single_resource(
    res: CitedResource,
    dest_root: Path,
    *,
    timeout_s: float,
    max_file_bytes: int,
    downloader: DownloaderFn,
) -> FetchedResourceRecord:
    if res.kind == "restricted_portal":
        return FetchedResourceRecord(
            kind=res.kind,
            identifier=res.identifier,
            url=res.url,
            cited_page=res.cited_page,
            status="restricted",
            note=(
                f"Controlled-access repository accession `{res.identifier}` cited on p.{res.cited_page} "
                "requires institutional DUA/authentication and cannot be downloaded automatically."
            ),
        )

    if res.cited_context and _BLOCKED_PATH_RE.search(res.cited_context):
        # "An erratum/commentary/reanalysis is available at <link>": a third-party assessment (Rule 5b).
        return FetchedResourceRecord(
            kind=res.kind,
            identifier=res.identifier,
            url=res.url,
            cited_page=res.cited_page,
            status="blocked_rule_5b",
            note="Cited as an erratum, commentary, reanalysis or review, not as the paper's own data/code.",
        )

    if res.url:
        ok, err_status, reason = validate_resource_url(res.url, resolve_dns=False)
        if not ok:
            return FetchedResourceRecord(
                kind=res.kind,
                identifier=res.identifier,
                url=res.url,
                cited_page=res.cited_page,
                status=err_status or "blocked_rule_5b",
                note=reason,
            )

    # Distinct resources never share a folder, even when their sanitized names coincide.
    dest_root = dest_root.resolve()
    digest = hashlib.sha256(f"{res.kind}:{res.identifier}".encode()).hexdigest()[:10]
    slug = f"{_safe_filename(f'{res.kind}_{res.identifier}')[:80]}_{digest}"
    sub_dir = dest_root / slug
    used_names: set[str] = set()

    def _api_file_ok(name: str) -> str | None:
        """Unique sanitized file name, or None for Rule 5(b) names (erratum/review notes in a dataset)."""
        fname = _safe_filename(name)
        if is_rule_5b_blocked_name(name) or is_rule_5b_blocked_name(fname):
            return None
        stem, suffix = Path(fname).stem, Path(fname).suffix
        n = 2
        while fname.lower() in used_names:
            fname, n = f"{stem}_{n}{suffix}", n + 1
        used_names.add(fname.lower())
        return fname

    # 1. GitHub repository -> official codeload tarball (zero API key needed!)
    if res.kind == "github_repo":
        tar_url = f"https://codeload.github.com/{res.identifier}/tar.gz/HEAD"
        blob, err_status, note = downloader(tar_url, timeout_s, max_file_bytes)
        if blob is None and err_status == "failed" and res.alt_identifier:
            alt_url = f"https://codeload.github.com/{res.alt_identifier}/tar.gz/HEAD"
            blob, err_status, note = downloader(alt_url, timeout_s, max_file_bytes)
        if blob is None:
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status=err_status or "failed", note=note,
            )
        try:
            files = _safe_extract_tar_gz(blob, sub_dir, max_total_bytes=max_file_bytes)
        except Exception as exc:  # noqa: BLE001
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status="failed", note=f"Tarball extract error: {exc}",
            )
        rels = [f"fetched/{f.relative_to(dest_root).as_posix()}" for f in files]
        return FetchedResourceRecord(
            kind=res.kind, identifier=res.identifier, url=res.url, cited_page=res.cited_page,
            status="fetched" if rels else "failed",
            local_files=rels,
            note=f"Downloaded {len(rels)} code/data file(s) from cited GitHub repo {res.identifier}."
            if rels else "GitHub archive contained no supported data/code files within size cap.",
        )

    # 2. GitLab repository -> archive tarball
    if res.kind == "gitlab_repo":
        repo_name = res.identifier.split("/")[-1]
        tar_url = f"https://gitlab.com/{res.identifier}/-/archive/main/{repo_name}-main.tar.gz"
        blob, err_status, note = downloader(tar_url, timeout_s, max_file_bytes)
        if blob is None:
            tar_url = f"https://gitlab.com/{res.identifier}/-/archive/master/{repo_name}-master.tar.gz"
            blob, err_status, note = downloader(tar_url, timeout_s, max_file_bytes)
        if blob is None:
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status=err_status or "failed", note=note,
            )
        try:
            files = _safe_extract_tar_gz(blob, sub_dir, max_total_bytes=max_file_bytes)
        except Exception as exc:  # noqa: BLE001
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status="failed", note=f"Archive extract error: {exc}",
            )
        rels = [f"fetched/{f.relative_to(dest_root).as_posix()}" for f in files]
        return FetchedResourceRecord(
            kind=res.kind, identifier=res.identifier, url=res.url, cited_page=res.cited_page,
            status="fetched" if rels else "failed", local_files=rels,
            note=f"Downloaded {len(rels)} file(s) from cited GitLab repo {res.identifier}.",
        )

    # 3. Zenodo record -> official public REST API -> download data/code files <= cap
    if res.kind == "zenodo":
        rec_id = res.identifier.split(":")[-1]
        api_url = f"https://zenodo.org/api/records/{rec_id}"
        meta_blob, err_status, note = downloader(api_url, timeout_s, 2 * 1024 * 1024)
        if meta_blob is None:
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status=err_status or "failed", note=note,
            )
        saved: list[Path] = []
        try:
            meta = json.loads(meta_blob.decode("utf-8", errors="replace"))
            for fobj in (meta.get("files") or [])[:12]:
                fname = _api_file_ok(str(fobj.get("key") or "file"))
                if fname is None:
                    continue
                size = int(fobj.get("size") or 0)
                dl = (fobj.get("links") or {}).get("self") or ""
                if not dl or size > max_file_bytes:
                    continue
                ext = Path(fname).suffix.lower()
                if ext not in _KEEP_ARCHIVE_EXTS and ext not in (".zip", ".gz", ".tgz"):
                    continue
                fblob, _, _ = downloader(dl, timeout_s, max_file_bytes)
                if not fblob:
                    continue
                sub_dir.mkdir(parents=True, exist_ok=True)
                if ext == ".zip":
                    saved.extend(_safe_extract_zip(fblob, sub_dir / Path(fname).stem, max_total_bytes=max_file_bytes))
                elif fname.lower().endswith((".tar.gz", ".tgz")):
                    saved.extend(_safe_extract_tar_gz(fblob, sub_dir / Path(fname).stem, max_total_bytes=max_file_bytes))
                else:
                    out_p = sub_dir / fname
                    out_p.write_bytes(fblob)
                    saved.append(out_p)
        except Exception as exc:  # noqa: BLE001
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status="failed", note=f"Zenodo API parse error: {exc}",
            )
        rels = [f"fetched/{f.relative_to(dest_root).as_posix()}" for f in saved]
        return FetchedResourceRecord(
            kind=res.kind, identifier=res.identifier, url=res.url, cited_page=res.cited_page,
            status="fetched" if rels else "failed", local_files=rels,
            note=f"Downloaded {len(rels)} file(s) from cited Zenodo record {rec_id}."
            if rels else f"Zenodo record {rec_id} had no downloadable data/code files within size cap.",
        )

    # 4. Figshare -> public REST API
    if res.kind == "figshare":
        art_id = res.identifier.split(":")[-1]
        api_url = f"https://api.figshare.com/v2/articles/{art_id}"
        meta_blob, err_status, note = downloader(api_url, timeout_s, 2 * 1024 * 1024)
        if meta_blob is None:
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status=err_status or "failed", note=note,
            )
        saved = []
        try:
            meta = json.loads(meta_blob.decode("utf-8", errors="replace"))
            for fobj in (meta.get("files") or [])[:12]:
                fname = _api_file_ok(str(fobj.get("name") or "file"))
                if fname is None:
                    continue
                size = int(fobj.get("size") or 0)
                dl = str(fobj.get("download_url") or "")
                if not dl or size > max_file_bytes:
                    continue
                ext = Path(fname).suffix.lower()
                if ext not in _KEEP_ARCHIVE_EXTS and ext != ".zip":
                    continue
                fblob, _, _ = downloader(dl, timeout_s, max_file_bytes)
                if not fblob:
                    continue
                sub_dir.mkdir(parents=True, exist_ok=True)
                if ext == ".zip":
                    saved.extend(_safe_extract_zip(fblob, sub_dir / Path(fname).stem, max_total_bytes=max_file_bytes))
                else:
                    out_p = sub_dir / fname
                    out_p.write_bytes(fblob)
                    saved.append(out_p)
        except Exception as exc:  # noqa: BLE001
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status="failed", note=f"Figshare API parse error: {exc}",
            )
        rels = [f"fetched/{f.relative_to(dest_root).as_posix()}" for f in saved]
        return FetchedResourceRecord(
            kind=res.kind, identifier=res.identifier, url=res.url, cited_page=res.cited_page,
            status="fetched" if rels else "failed", local_files=rels,
            note=f"Downloaded {len(rels)} file(s) from cited Figshare article {art_id}.",
        )

    # 5. OSF -> public API v2
    if res.kind == "osf":
        node_id = res.identifier.split(":")[-1]
        api_url = f"https://api.osf.io/v2/nodes/{node_id}/files/osfstorage/"
        meta_blob, err_status, note = downloader(api_url, timeout_s, 2 * 1024 * 1024)
        if meta_blob is None:
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status=err_status or "failed", note=note,
            )
        saved = []
        try:
            meta = json.loads(meta_blob.decode("utf-8", errors="replace"))
            for item in (meta.get("data") or [])[:12]:
                attrs = item.get("attributes") or {}
                if attrs.get("kind") != "file":
                    continue
                fname = _api_file_ok(str(attrs.get("name") or "file"))
                if fname is None:
                    continue
                size = int(attrs.get("size") or 0)
                dl = str((item.get("links") or {}).get("download") or "")
                if not dl or size > max_file_bytes:
                    continue
                ext = Path(fname).suffix.lower()
                if ext not in _KEEP_ARCHIVE_EXTS and ext != ".zip":
                    continue
                fblob, _, _ = downloader(dl, timeout_s, max_file_bytes)
                if not fblob:
                    continue
                sub_dir.mkdir(parents=True, exist_ok=True)
                if ext == ".zip":
                    saved.extend(_safe_extract_zip(fblob, sub_dir / Path(fname).stem, max_total_bytes=max_file_bytes))
                else:
                    out_p = sub_dir / fname
                    out_p.write_bytes(fblob)
                    saved.append(out_p)
        except Exception as exc:  # noqa: BLE001
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status="failed", note=f"OSF API parse error: {exc}",
            )
        rels = [f"fetched/{f.relative_to(dest_root).as_posix()}" for f in saved]
        return FetchedResourceRecord(
            kind=res.kind, identifier=res.identifier, url=res.url, cited_page=res.cited_page,
            status="fetched" if rels else "failed", local_files=rels,
            note=f"Downloaded {len(rels)} file(s) from cited OSF node {node_id}.",
        )

    # 6. NCBI GEO -> official HTTPS series matrix (small/moderate datasets <= cap)
    if res.kind == "ncbi_geo":
        acc = res.identifier.upper()
        prefix = acc[:-3] + "nnn" if len(acc) > 3 else "GSEnnn"
        matrix_url = f"https://ftp.ncbi.nlm.nih.gov/geo/series/{prefix}/{acc}/matrix/{acc}_series_matrix.txt.gz"
        blob, err_status, note = downloader(matrix_url, timeout_s, max_file_bytes)
        if blob is None:
            return FetchedResourceRecord(
                kind=res.kind, identifier=acc, url=matrix_url,
                cited_page=res.cited_page, status=err_status or "failed", note=note,
            )
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(blob)) as gz:
                raw_txt = gz.read(max_file_bytes + 1)
            if len(raw_txt) > max_file_bytes:
                return FetchedResourceRecord(
                    kind=res.kind, identifier=acc, url=matrix_url,
                    cited_page=res.cited_page, status="skipped_size",
                    note=f"Decompressed GEO series matrix exceeded {max_file_bytes // (1024 * 1024)} MB cap.",
                )
            sub_dir.mkdir(parents=True, exist_ok=True)
            out_p = sub_dir / f"{acc}_series_matrix.tsv"
            out_p.write_bytes(raw_txt)
            rel = f"fetched/{out_p.relative_to(dest_root).as_posix()}"
            return FetchedResourceRecord(
                kind=res.kind, identifier=acc, url=matrix_url, cited_page=res.cited_page,
                status="fetched", local_files=[rel],
                note=f"Downloaded GEO series matrix for cited accession {acc}.",
            )
        except Exception as exc:  # noqa: BLE001
            return FetchedResourceRecord(
                kind=res.kind, identifier=acc, url=matrix_url,
                cited_page=res.cited_page, status="failed", note=f"GEO decompress error: {exc}",
            )

    # 7. Dryad -> public API v2
    if res.kind == "dryad":
        encoded = urllib.parse.quote(f"doi:{res.identifier}", safe="")
        api_url = f"https://datadryad.org/api/v2/datasets/{encoded}/files"
        meta_blob, err_status, note = downloader(api_url, timeout_s, 2 * 1024 * 1024)
        if meta_blob is None:
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status=err_status or "failed", note=note,
            )
        saved = []
        try:
            meta = json.loads(meta_blob.decode("utf-8", errors="replace"))
            files_list = ((meta.get("_embedded") or {}).get("stash:files") or [])[:10]
            for fobj in files_list:
                fname = _api_file_ok(str(fobj.get("path") or "file"))
                if fname is None:
                    continue
                size = int(fobj.get("size") or 0)
                dl_path = ((fobj.get("_links") or {}).get("stash:download") or {}).get("href") or ""
                if not dl_path or size > max_file_bytes:
                    continue
                dl = urllib.parse.urljoin("https://datadryad.org", dl_path)
                ext = Path(fname).suffix.lower()
                if ext not in _KEEP_ARCHIVE_EXTS and ext != ".zip":
                    continue
                fblob, _, _ = downloader(dl, timeout_s, max_file_bytes)
                if not fblob:
                    continue
                sub_dir.mkdir(parents=True, exist_ok=True)
                if ext == ".zip":
                    saved.extend(_safe_extract_zip(fblob, sub_dir / Path(fname).stem, max_total_bytes=max_file_bytes))
                else:
                    out_p = sub_dir / fname
                    out_p.write_bytes(fblob)
                    saved.append(out_p)
        except Exception as exc:  # noqa: BLE001
            return FetchedResourceRecord(
                kind=res.kind, identifier=res.identifier, url=res.url,
                cited_page=res.cited_page, status="failed", note=f"Dryad API parse error: {exc}",
            )
        rels = [f"fetched/{f.relative_to(dest_root).as_posix()}" for f in saved]
        return FetchedResourceRecord(
            kind=res.kind, identifier=res.identifier, url=res.url, cited_page=res.cited_page,
            status="fetched" if rels else "failed", local_files=rels,
            note=f"Downloaded {len(rels)} file(s) from cited Dryad dataset {res.identifier}.",
        )

    # 8. Direct cited file URL
    blob, err_status, note = downloader(res.url, timeout_s, max_file_bytes)
    if blob is None:
        return FetchedResourceRecord(
            kind=res.kind, identifier=res.identifier, url=res.url,
            cited_page=res.cited_page, status=err_status or "failed", note=note,
        )
    fname = _safe_filename(Path(urllib.parse.urlparse(res.url).path).name or "downloaded_file")
    ext = Path(fname).suffix.lower()
    sub_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    try:
        if ext == ".zip":
            saved.extend(_safe_extract_zip(blob, sub_dir, max_total_bytes=max_file_bytes))
        elif fname.lower().endswith((".tar.gz", ".tgz")):
            saved.extend(_safe_extract_tar_gz(blob, sub_dir, max_total_bytes=max_file_bytes))
        else:
            out_p = sub_dir / fname
            out_p.write_bytes(blob)
            saved.append(out_p)
    except Exception as exc:  # noqa: BLE001
        return FetchedResourceRecord(
            kind=res.kind, identifier=res.identifier, url=res.url,
            cited_page=res.cited_page, status="failed", note=f"Direct file extract error: {exc}",
        )
    rels = [f"fetched/{f.relative_to(dest_root).as_posix()}" for f in saved]
    return FetchedResourceRecord(
        kind=res.kind, identifier=res.identifier, url=res.url, cited_page=res.cited_page,
        status="fetched" if rels else "failed", local_files=rels,
        note=f"Downloaded cited file {fname} ({len(rels)} file(s)).",
    )


def fetch_cited_resources_for_pdf(
    pdf_idx: PdfDocumentIndex,
    staging_dir: Path,
    *,
    max_resources: int = 5,
    timeout_per_request_s: float = 10.0,
    paper_budget_s: float = 30.0,
    max_file_bytes: int = 20 * 1024 * 1024,
    downloader: DownloaderFn | None = None,
) -> list[FetchedResourceRecord]:
    """Extract and safely fetch resources cited in `pdf_idx` within strict time/size/Rule-5(b) bounds."""
    candidates = extract_cited_resources(pdf_idx, max_resources=max_resources)
    if not candidates:
        return []

    staging_dir = staging_dir.resolve()
    dl = downloader or _default_downloader
    records: list[FetchedResourceRecord] = []
    t0 = time.perf_counter()

    for res in candidates:
        if time.perf_counter() - t0 > paper_budget_s:
            records.append(
                FetchedResourceRecord(
                    kind=res.kind,
                    identifier=res.identifier,
                    url=res.url,
                    cited_page=res.cited_page,
                    status="failed",
                    note=f"Skipped due to {paper_budget_s:.0f}s per-paper resource fetch budget.",
                )
            )
            continue
        rec = _fetch_single_resource(
            res,
            staging_dir,
            timeout_s=timeout_per_request_s,
            max_file_bytes=max_file_bytes,
            downloader=dl,
        )
        records.append(rec)
    return records
