"""Pydantic schemas for FastAPI request and response models."""

from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator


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
