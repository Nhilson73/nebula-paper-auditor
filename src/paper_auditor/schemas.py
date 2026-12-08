"""Strict Pydantic v2 schemas matching the exact AI Robotix Hackathon 100-point rubric."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

# Exact verdict vocabulary confirmed by competition host & rubric
VerdictLabel = Literal["Verified", "Contradicted", "Cannot be assessed"]

RecommendationLabel = Literal[
    "Accept",
    "Minor revision",
    "Major revision",
    "Reject",
]

ConfidenceLabel = Literal["High", "Medium", "Low"]


class Citation(BaseModel):
    """Traceable source reference verified deterministically against the supplied collection."""

    paper_id: str
    file: str
    location: str  # e.g., "Page 3, Results, Table 1" or "data/cohort.xlsx [Sheet1, rows 2-45]" or "code/run.py:42"
    quote: str = ""
    page: int | None = None
    line_start: int | None = None
    line_end: int | None = None
    sheet: str | None = None
    verified: bool = False


class MainClaim(BaseModel):
    number: int = Field(ge=1)
    claim: str
    quantitative_values: list[str] = Field(default_factory=list)
    source_citation: Citation


class EvidenceCheckItem(BaseModel):
    claim_number: int = Field(ge=1)
    claim: str
    verdict: VerdictLabel
    rationale: str
    citations: list[Citation] = Field(default_factory=list)
    computed_vs_reported: list[str] = Field(default_factory=list)


class ExecutedScriptLog(BaseModel):
    script_name: str
    origin: Literal["supplied_code", "synthesized_verification"]
    status: Literal["passed", "failed", "timeout", "blocked_unsafe", "skipped"]
    exit_code: int | None = None
    runtime_seconds: float = 0.0
    stdout: str = ""
    stderr: str = ""


class DataCodeCheckResult(BaseModel):
    verified: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    could_not_run: list[str] = Field(default_factory=list)
    executed_scripts: list[ExecutedScriptLog] = Field(default_factory=list)


class ReportingGaps(BaseModel):
    """Rubric requirement: documented problems MUST be kept separate from missing information."""

    documented_problems: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class Recommendation(BaseModel):
    decision: RecommendationLabel
    confidence: ConfidenceLabel
    rationale: str


class ReviewDossier(BaseModel):
    """Exact 7-section Review Dossier required for every paper in a collection."""

    paper_id: str
    title: str
    summary: str  # Deterministically enforced <= 150 words
    summary_word_count: int = 0
    main_claims: list[MainClaim] = Field(default_factory=list)
    evidence_check: list[EvidenceCheckItem] = Field(default_factory=list)
    data_and_code_check: DataCodeCheckResult = Field(default_factory=DataCodeCheckResult)
    reporting_gaps: ReportingGaps = Field(default_factory=ReportingGaps)
    questions_for_authors: list[str] = Field(default_factory=list)
    recommendation: Recommendation
    stripped_unverified_citations: int = 0
    citation_integrity_rate: float = 1.0
    evidence_value_per_resource: float = 0.0
    runtime_seconds: float = 0.0
    tokens_used: int = 0
    estimated_cost_usd: float = 0.0


class ConflictItem(BaseModel):
    topic: str
    paper_a: str
    paper_b: str
    description: str
    citations: list[Citation] = Field(default_factory=list)


class SharedDataCluster(BaseModel):
    papers: list[str]
    evidence_type: Literal["identical_file_hash", "column_and_id_overlap", "shared_cohort_reference"]
    details: str
    citations: list[Citation] = Field(default_factory=list)


class CollectionSummary(BaseModel):
    collection_name: str
    total_papers: int
    dossiers_completed: int
    conflicting_findings: list[ConflictItem] = Field(default_factory=list)
    shared_data_studies: list[SharedDataCluster] = Field(default_factory=list)
    further_evidence_needed: list[str] = Field(default_factory=list)
    overview_notes: str = ""


class RunTelemetry(BaseModel):
    collection_path: str
    output_path: str
    mode: str
    external_retrieval_enabled: bool = False
    cited_resource_fetch_enabled: bool = False
    cited_resources_fetched: int = 0
    models_configured: dict[str, str] = Field(default_factory=dict)
    models_actually_used: list[str] = Field(default_factory=list)
    total_papers: int
    dossiers_generated: int
    total_runtime_seconds: float
    total_tokens: int
    estimated_cost_usd: float
    total_citations_verified: int
    total_citations_stripped: int
    citation_integrity_rate: float = 1.0
    avg_evidence_value_per_resource: float = 0.0
    collection_evr: float = 0.0
    per_paper_metrics: list[dict[str, Any]] = Field(default_factory=list)
