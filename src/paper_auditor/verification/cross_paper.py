"""Deterministic cross-paper analyzer: shared data detection + conflicting findings across collection."""

from __future__ import annotations

import re

from paper_auditor.ingestion.collection_loader import CollectionBundle, PaperBundle
from paper_auditor.schemas import Citation, ConflictItem, ReviewDossier, SharedDataCluster

_KNOWN_COHORT_PATTERNS = [
    ("Framingham Heart Study / Framingham Offspring", r"\bframingham(?:\s+(?:heart|offspring))?\b"),
    ("ROSMAP (Religious Orders Study / Memory and Aging Project)", r"\b(?:rosmap|religious orders study|memory and aging project)\b"),
    ("ADNI (Alzheimer's Disease Neuroimaging Initiative)", r"\badni\b"),
    ("TCGA (The Cancer Genome Atlas)", r"\btcga\b|cancer genome atlas"),
    ("UK Biobank", r"\buk\s+biobank\b"),
    ("dbGaP Accession", r"\bphs\d{6}(?:\.v\d+)?\b"),
    ("GEO Accession", r"\bgse\d{4,7}\b"),
    ("Synapse Dataset", r"\bsyn\d{5,9}\b"),
    ("Duke Alzheimer's Disease Research Center", r"\bduke\s+alzheimer'?s?\s+disease\s+research\s+center\b"),
]


_BOILERPLATE_STEMS = {
    "readme",
    "license",
    "licence",
    "copying",
    "notice",
    "citation",
    "contributing",
    "changelog",
    "authors",
    "requirements",
    ".gitkeep",
}
_EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
_REFERENCES_HEADING_RE = re.compile(
    r"(?im)^\s*(?:\d+\.?\s*)?(?:references|bibliography|literature cited|works cited)\s*:?\s*$"
)


def _is_boilerplate(rel_path: str, sha: str) -> bool:
    stem = rel_path.rsplit("/", 1)[-1].lower().split(".")[0] or rel_path.rsplit("/", 1)[-1].lower()
    return sha == _EMPTY_SHA256 or stem in _BOILERPLATE_STEMS


def detect_shared_data_studies(collection: CollectionBundle) -> list[SharedDataCluster]:
    """Detect papers sharing datasets via file SHA-256, tabular column/ID overlap, and cohort IDs."""
    clusters: list[SharedDataCluster] = []

    # 1. Exact file SHA-256 match across different papers (excluding tiny boilerplate READMEs)
    hash_map: dict[str, list[tuple[str, str]]] = {}
    for p in collection.papers:
        for rel, h in p.file_hashes.items():
            if _is_boilerplate(rel, h):
                continue
            hash_map.setdefault(h, []).append((p.paper_id, rel))

    for h, entries in hash_map.items():
        unique_papers = sorted({pid for pid, _ in entries})
        if len(unique_papers) >= 2:
            cites = [
                Citation(
                    paper_id=pid,
                    file=rel,
                    location=f"Identical SHA-256 ({h[:12]})",
                    verified=True,
                )
                for pid, rel in entries
            ]
            clusters.append(
                SharedDataCluster(
                    papers=unique_papers,
                    evidence_type="identical_file_hash",
                    details=(
                        f"Identical binary file (SHA-256 {h[:12]}) appears in papers "
                        f"{', '.join(unique_papers)}."
                    ),
                    citations=cites,
                )
            )

    identical_pairs = {
        (pa_id, ra, pb_id, rb)
        for entries in hash_map.values()
        for pa_id, ra in entries
        for pb_id, rb in entries
        if pa_id != pb_id
    }

    # 2. Tabular column schema & sample-ID / UUID overlap (strongest sheet pair per paper pair)
    for i in range(len(collection.papers)):
        for j in range(i + 1, len(collection.papers)):
            pa, pb = collection.papers[i], collection.papers[j]
            best: tuple[float, int, SharedDataCluster] | None = None
            for ta in pa.tabular_profiles:
                cols_a = {c.lower() for c in ta.columns if not c.lower().startswith("unnamed")}
                for tb in pb.tabular_profiles:
                    cols_b = {c.lower() for c in tb.columns if not c.lower().startswith("unnamed")}
                    if len(cols_a) >= 3 and len(cols_b) >= 3:
                        union = cols_a | cols_b
                        jaccard = len(cols_a & cols_b) / max(1, len(union))
                        id_overlap = len(ta.id_tokens & tb.id_tokens)
                        if (jaccard >= 0.5 or id_overlap >= 10) and (
                            pa.paper_id, ta.rel_path, pb.paper_id, tb.rel_path
                        ) not in identical_pairs:
                            candidate = SharedDataCluster(
                                    papers=[pa.paper_id, pb.paper_id],
                                    evidence_type="column_and_id_overlap",
                                    details=(
                                        f"Tabular overlap between {pa.paper_id} ({ta.rel_path}::{ta.sheet_name}) "
                                        f"and {pb.paper_id} ({tb.rel_path}::{tb.sheet_name}): "
                                        f"column Jaccard={jaccard:.2f}, shared ID tokens={id_overlap}."
                                    ),
                                    citations=[
                                        Citation(
                                            paper_id=pa.paper_id,
                                            file=ta.rel_path,
                                            sheet=ta.sheet_name,
                                            location=f"Sheet '{ta.sheet_name}' ({ta.rows} rows)",
                                            verified=True,
                                        ),
                                        Citation(
                                            paper_id=pb.paper_id,
                                            file=tb.rel_path,
                                            sheet=tb.sheet_name,
                                            location=f"Sheet '{tb.sheet_name}' ({tb.rows} rows)",
                                            verified=True,
                                        ),
                                    ],
                            )
                            if best is None or (jaccard, id_overlap) > best[:2]:
                                best = (jaccard, id_overlap, candidate)
            if best is not None:
                clusters.append(best[2])

    # 3. Shared named clinical cohorts / accession IDs across papers
    for label, pattern in _KNOWN_COHORT_PATTERNS:
        regex = re.compile(pattern, re.IGNORECASE)
        hits_by_paper: dict[str, Citation] = {}
        for p in collection.papers:
            cite = _find_pattern_in_paper(p, regex)
            if cite:
                hits_by_paper[p.paper_id] = cite
        if len(hits_by_paper) >= 2:
            clusters.append(
                SharedDataCluster(
                    papers=sorted(hits_by_paper.keys()),
                    evidence_type="shared_cohort_reference",
                    details=(
                        f"Multiple papers reference the same cohort/dataset '{label}': "
                        f"{', '.join(sorted(hits_by_paper.keys()))}."
                    ),
                    citations=list(hits_by_paper.values()),
                )
            )

    return clusters


def _find_pattern_in_paper(bundle: PaperBundle, regex: re.Pattern[str]) -> Citation | None:
    pdfs = ([bundle.main_pdf] if bundle.main_pdf else []) + list(bundle.supplement_pdfs)
    for pdf in pdfs:
        for page in pdf.pages:
            if page.section.lower().startswith(("reference", "bibliograph")):
                break
            text = page.text
            heading = _REFERENCES_HEADING_RE.search(text)
            if heading:
                text = text[: heading.start()]
            m = regex.search(text)
            if m:
                return Citation(
                    paper_id=bundle.paper_id,
                    file=pdf.rel_path,
                    page=page.page,
                    location=f"Page {page.page}, {page.section}",
                    quote=m.group(0),
                    verified=True,
                )
            if heading:
                break
    return None


_GENERIC_TOKENS = {
    "about", "abstract", "after", "among", "analysis", "associated", "based", "before", "between",
    "cases", "compared", "control", "controls", "could", "found", "group", "groups", "higher", "lower",
    "methods", "model", "other", "participants", "patients", "results", "showed", "significant",
    "significantly", "studies", "study", "subjects", "their", "there", "these", "those", "total",
    "using", "which", "while", "within",
}


def _polarity(text: str, pos_re: re.Pattern[str], neg_re: re.Pattern[str]) -> int:
    """+1 / -1 for a one-directional claim, 0 when it has no cue or both directions.

    Positive cues inside a negated phrase ("not associated with risk") do not count, and a claim
    with both directions ("higher in A and lower in B") is not a finding a second paper can contradict.
    """
    neg = bool(neg_re.search(text))
    pos = bool(pos_re.search(neg_re.sub(" ", text)))
    return 0 if pos == neg else (1 if pos else -1)


def detect_deterministic_conflicts(
    dossiers: list[ReviewDossier],
) -> list[ConflictItem]:
    """Baseline deterministic cross-paper conflict detector comparing claims sharing key entities."""
    conflicts: list[ConflictItem] = []
    pos_cues = ("increase", "improved", "higher", "associated with risk", "elevated", "enables", "sensitive")
    neg_cues = ("no significant", "did not improve", "lower", "reduced", "failed", "not associated", "minimal")

    pos_re = re.compile(r"\b(?:" + "|".join(map(re.escape, pos_cues)) + r")\b")
    neg_re = re.compile(r"\b(?:" + "|".join(map(re.escape, neg_cues)) + r")\b")

    for i in range(len(dossiers)):
        for j in range(i + 1, len(dossiers)):
            da, db = dossiers[i], dossiers[j]
            for ca in da.main_claims[:8]:
                ta = ca.claim.lower()
                tokens_a = {w for w in re.findall(r"[a-z0-9]{5,}", ta)} - _GENERIC_TOKENS
                for cb in db.main_claims[:8]:
                    tb = cb.claim.lower()
                    tokens_b = {w for w in re.findall(r"[a-z0-9]{5,}", tb)} - _GENERIC_TOKENS
                    shared = tokens_a & tokens_b
                    if len(shared) < 2:
                        continue
                    a_pol, b_pol = _polarity(ta, pos_re, neg_re), _polarity(tb, pos_re, neg_re)
                    if a_pol and b_pol and a_pol != b_pol:
                        cites = [
                            c for c in (ca.source_citation, cb.source_citation) if c.verified
                        ]
                        conflicts.append(
                            ConflictItem(
                                topic=", ".join(sorted(shared)[:4]),
                                paper_a=da.paper_id,
                                paper_b=db.paper_id,
                                description=(
                                    f"Divergent findings on shared topic ({', '.join(sorted(shared)[:3])}): "
                                    f"{da.paper_id} claims '{ca.claim[:120]}' whereas "
                                    f"{db.paper_id} claims '{cb.claim[:120]}'."
                                ),
                                citations=cites,
                            )
                        )
                        break
    return conflicts[:10]
