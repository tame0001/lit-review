"""Pydantic schemas for FastAPI request and response models."""

from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator, model_validator


class HealthResponse(BaseModel):
    status: str
    zotero_mode: str
    zotero_local_available: bool
    obsidian_vault_exists: bool
    obsidian_vault_path: str


class CollectionItem(BaseModel):
    key: str
    name: str
    parent_key: str | None = None


class PaperSummary(BaseModel):
    key: str
    version: int | None = None
    citekey: str
    title: str
    authors: list[str] = []
    author_short: str | None = None
    year: int | None = None
    doi: str | None = None
    publication: str | None = None
    tags: list[str] = []
    collections: list[str] = []
    has_obsidian_note: bool = False
    status: str = "unread"
    relevance_score: float = 0.0
    priority_score: float = 0.0
    manual_bonus: float = 0.0
    llm_analyzed: bool = False
    llm_analyzed_at: str | None = None
    llm_source: str = "neither"
    scite_total_citations: int = 0


class BonusUpdateRequest(BaseModel):
    manual_bonus: float = Field(description="New manual bonus score adjustment")


class BonusUpdateResponse(BaseModel):
    citekey: str
    manual_bonus: float
    priority_score: float


class StatusUpdateRequest(BaseModel):
    status: Literal["read", "unread"]


class StatusUpdateResponse(BaseModel):
    citekey: str
    status: str


class PaperDetailResponse(BaseModel):
    citekey: str
    zotero_key: str | None = None
    metadata: dict[str, Any]
    content: str
    path: str


class SyncPaperResult(BaseModel):
    key: str
    citekey: str
    status: str
    highlights: int
    path: str | None = None


class SyncErrorItem(BaseModel):
    key: str
    error: str


class SyncAllResponse(BaseModel):
    previous_version: int | None = None
    new_version: int
    changed_raw_items: int
    affected_papers: int
    deleted_papers: int = 0
    results: list[SyncPaperResult]
    errors: list[SyncErrorItem] = []


class AnalyzePaperResult(BaseModel):
    key: str
    citekey: str
    status: str
    priority_score: float = 0.0
    llm_source: str = "neither"
    path: str | None = None


class BatchAnalyzeRequest(BaseModel):
    force: bool = False
    max_workers: int = Field(default=5, ge=1, le=10)


class BatchAnalyzeErrorItem(BaseModel):
    key: str
    citekey: str
    title: str
    error: str


class BatchAnalyzeStatusResponse(BaseModel):
    status: Literal[
        "idle",
        "preparing",
        "running",
        "cancelling",
        "completed",
        "cancelled",
        "failed",
    ]
    job_id: str | None = None
    force: bool = False
    max_workers: int = 5
    total: int = 0
    processed: int = 0
    analyzed: int = 0
    skipped: int = 0
    failed: int = 0
    active_papers: list[str] = Field(default_factory=list)
    last_completed: str | None = None
    errors: list[BatchAnalyzeErrorItem] = Field(default_factory=list)
    warning: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class RefreshCitationsResponse(BaseModel):
    checked: int
    updated: int


class PingResponse(BaseModel):
    status: Literal["ok"] = "ok"
    paper_count: int


class PaperLookupRequest(BaseModel):
    doi: str | None = None
    arxiv_id: str | None = None
    title: str | None = None
    query: str | None = None


class PaperLookupMatch(BaseModel):
    citekey: str
    title: str
    author_short: str | None = None
    year: int | None = None
    doi: str | None = None
    status: str = "unread"
    has_obsidian_note: bool = False


class PaperLookupResponse(BaseModel):
    found: bool
    match_type: Literal["doi", "arxiv", "title", "none"]
    paper: PaperLookupMatch | None = None


class CitationScreenRequest(BaseModel):
    claim: str = Field(
        min_length=1,
        description="Manuscript claim, statement, or paragraph to find citations for",
    )
    max_candidates: int = Field(default=20, ge=1, le=100)

    @field_validator("claim")
    @classmethod
    def validate_claim(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Claim cannot be empty.")
        return clean


class CitationCandidate(BaseModel):
    key: str
    citekey: str
    title: str
    authors: list[str] = []
    year: int | None = None
    priority_score: float = 0.0
    has_notes: bool = False
    score: int
    rationale: str = ""


class CitationScreenResponse(BaseModel):
    claim: str
    papers_screened: int
    batches_run: int
    candidates: list[CitationCandidate]
    warnings: list[str] = []


class CitationVerifyRequest(BaseModel):
    claim: str = Field(
        min_length=1,
        description="Manuscript claim, statement, or paragraph to verify",
    )
    paper_keys: list[str] = Field(
        min_length=1,
        max_length=50,
        description="Selected Zotero keys or @citekeys to verify",
    )

    @field_validator("claim")
    @classmethod
    def validate_claim(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Claim cannot be empty.")
        return clean

    @field_validator("paper_keys")
    @classmethod
    def validate_paper_keys(cls, values: list[str]) -> list[str]:
        cleaned = [v.strip() for v in values if v.strip()]
        if not cleaned:
            raise ValueError("At least one paper key or citekey is required.")
        return cleaned


class CitationQuote(BaseModel):
    quote: str
    page: str | None = None
    source: Literal["my-notes", "full-text", "abstract"]


class CitationVerifiedPaper(BaseModel):
    key: str
    citekey: str
    title: str
    authors: list[str] = []
    year: int | None = None
    has_notes: bool = False
    evidence_source: Literal["full-text", "my-notes", "abstract", "neither"]
    stance: Literal["supporting", "contrasting", "context", "weak"]
    score: int
    context_summary: str = ""
    quotes: list[CitationQuote] = []


class CitationVerifyResponse(BaseModel):
    claim: str
    papers_verified: int
    not_found: list[str] = []
    results: list[CitationVerifiedPaper]
    warnings: list[str] = []


class ClaimCheckRequest(BaseModel):
    claim: str = Field(
        min_length=1,
        description="Draft claim or argument to validate against selected read papers",
    )
    paper_keys: list[str] = Field(
        min_length=1,
        max_length=10,
        description="Selected Zotero keys or @citekeys (1–10 read papers)",
    )

    @field_validator("claim")
    @classmethod
    def validate_claim(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Claim cannot be empty.")
        return clean

    @field_validator("paper_keys")
    @classmethod
    def validate_paper_keys(cls, values: list[str]) -> list[str]:
        cleaned = [v.strip() for v in values if v.strip()]
        if not cleaned:
            raise ValueError("At least one paper key or citekey is required.")
        return cleaned


class ClaimCheckExcerpt(BaseModel):
    quote: str
    page: str | None = None
    section: str = ""
    source: Literal["full-text", "my-notes"]
    relevance_note: str = ""


class ClaimCheckPaperResult(BaseModel):
    key: str
    citekey: str
    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    has_notes: bool = False
    pdf_truncated: bool = False
    rating: int = Field(ge=-3, le=3)
    rating_label: str
    reasoning: str = ""
    excerpts: list[ClaimCheckExcerpt] = Field(default_factory=list)


class ClaimCheckResponse(BaseModel):
    claim: str
    papers_checked: int
    not_found: list[str] = Field(default_factory=list)
    unread_rejected: list[str] = Field(default_factory=list)
    skipped_no_pdf: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    results: list[ClaimCheckPaperResult]


class QuestionSpec(BaseModel):
    id: str | None = None
    question: str = Field(min_length=3)
    options: list[str] = Field(default_factory=list)
    allow_other: bool = True
    multi_select: bool = False
    guidance: str = ""

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        clean = value.strip()
        if len(clean) < 3:
            raise ValueError("Question must be at least 3 characters.")
        return clean

    @field_validator("options")
    @classmethod
    def validate_options(cls, values: list[str]) -> list[str]:
        deduped: list[str] = []
        seen: set[str] = set()
        for raw in values:
            clean = raw.strip()
            if not clean:
                continue
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
            deduped.append(clean)
        return deduped

    @field_validator("guidance")
    @classmethod
    def validate_guidance(cls, value: str) -> str:
        return value.strip()


class QuestionAnswer(BaseModel):
    question_id: str
    question: str
    answer: str
    selected_options: list[str] = Field(default_factory=list)
    status: Literal["found", "partial", "not_reported"]
    quote: str | None = None
    page: str | None = None
    source: Literal["full-text", "my-notes", "abstract"]


class QaPresetItem(BaseModel):
    id: str
    name: str
    description: str = ""
    questions: list[QuestionSpec]


class QaPresetCreateRequest(BaseModel):
    name: str = Field(min_length=2)
    description: str = ""
    questions: list[QuestionSpec] = Field(min_length=1, max_length=15)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        clean = value.strip()
        if len(clean) < 2:
            raise ValueError("Preset name must be at least 2 characters.")
        return clean


class QaPresetListResponse(BaseModel):
    presets: list[QaPresetItem]
    updated_at: str


class PaperAskRequest(BaseModel):
    questions: list[QuestionSpec] = Field(min_length=1, max_length=15)


class PaperAskResponse(BaseModel):
    key: str | None = None
    citekey: str
    title: str
    evidence_source: Literal["full-text", "my-notes", "abstract"]
    pdf_truncated: bool = False
    warnings: list[str] = Field(default_factory=list)
    answers: list[QuestionAnswer]


ScopingGroupFilter = Literal[
    "all", "related", "uncertain", "unrelated", "relevant_and_uncertain"
]
ScopingDecision = Literal["pending", "include", "exclude", "maybe"]
ScopingExportDecision = Literal["include", "exclude", "maybe", "no_abstract"]


class ScopingImportStats(BaseModel):
    total_parsed: int
    duplicates_removed: int
    eligible_count: int
    no_abstract_count: int


class ScopingProgressCounts(BaseModel):
    total_items: int
    eligible: int
    no_abstract: int
    pending: int
    include: int
    exclude: int
    maybe: int
    related: int
    uncertain: int
    unrelated: int
    unscreened: int
    qa_done: int
    qa_running: int
    qa_failed: int


class ScopingSessionCreateRequest(BaseModel):
    name: str = Field(min_length=2)
    filename: str = ""
    content: str | None = None
    content_base64: str | None = None
    screening_query: str = ""
    questions: list[QuestionSpec] = Field(default_factory=list, max_length=15)
    lookahead: int = Field(default=5, ge=1, le=10)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        clean = value.strip()
        if len(clean) < 2:
            raise ValueError("Session name must be at least 2 characters.")
        return clean

    @model_validator(mode="after")
    def validate_payload(self) -> "ScopingSessionCreateRequest":
        has_text = bool(self.content and self.content.strip())
        has_b64 = bool(self.content_base64 and self.content_base64.strip())
        if not has_text and not has_b64:
            raise ValueError("Either 'content' or 'content_base64' must be provided.")
        return self


class ScopingSessionUpdateRequest(BaseModel):
    name: str | None = None
    screening_query: str | None = None
    questions: list[QuestionSpec] | None = Field(default=None, max_length=15)
    lookahead: int | None = Field(default=None, ge=1, le=10)

    @field_validator("name")
    @classmethod
    def validate_optional_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if len(clean) < 2:
            raise ValueError("Session name must be at least 2 characters.")
        return clean


class ScopingSessionSummary(BaseModel):
    id: str
    name: str
    source_filename: str
    source_format: Literal["ris", "bib"]
    created_at: str
    updated_at: str
    screening_query: str
    screening_status: Literal["idle", "running", "done", "failed"]
    screening_done: int
    screening_total: int
    screening_error: str | None = None
    questions: list[QuestionSpec]
    questions_hash: str
    lookahead: int
    import_stats: ScopingImportStats
    counts: ScopingProgressCounts


class ScopingItem(BaseModel):
    id: int
    session_id: str
    record_index: int
    doi: str | None = None
    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    abstract: str = ""
    source_format: Literal["ris", "bib"]
    is_no_abstract: bool = False
    screening_group: Literal["related", "uncertain", "unrelated"] | None = None
    qa_status: Literal["pending", "running", "done", "failed", "no_abstract"]
    qa_stale: bool = False
    qa_answers: list[QuestionAnswer] = Field(default_factory=list)
    qa_error: str | None = None
    user_decision: ScopingDecision
    user_answers: dict[str, str] = Field(default_factory=dict)
    user_note: str = ""
    decided_at: str | None = None


class ScopingScreenRequest(BaseModel):
    query: str | None = None


class ScopingScreenStartResponse(BaseModel):
    session_id: str
    screening_status: Literal["running", "done"]
    screening_total: int


class ScopingQueueResponse(BaseModel):
    session: ScopingSessionSummary
    items: list[ScopingItem]
    prefetched_started: int = 0


class ScopingDecideRequest(BaseModel):
    decision: ScopingDecision
    user_answers: dict[str, str] | None = None
    user_note: str | None = None
    group: ScopingGroupFilter = "all"


class ScopingDecideResponse(BaseModel):
    item: ScopingItem
    next_item: ScopingItem | None = None
    prefetched_started: int = 0
    counts: ScopingProgressCounts
