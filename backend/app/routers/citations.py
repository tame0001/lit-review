"""Citation Finder API routes (Stage 1 screening & Stage 2 verification)."""

from fastapi import APIRouter

from ..dependencies import CitationDep
from ..models.schemas import (
    CitationScreenRequest,
    CitationScreenResponse,
    CitationVerifyRequest,
    CitationVerifyResponse,
    ClaimCheckRequest,
    ClaimCheckResponse,
)

router = APIRouter(prefix="/api/citations", tags=["citations"])


@router.post("/screen")
def screen_citations(
    payload: CitationScreenRequest,
    citations: CitationDep,
) -> CitationScreenResponse:
    """Stage 1: Screen indexed Obsidian-noted papers against a draft claim."""
    result = citations.screen_citations(
        claim=payload.claim,
        max_candidates=payload.max_candidates,
    )
    return CitationScreenResponse(**result)


@router.post("/verify")
def verify_citations(
    payload: CitationVerifyRequest,
    citations: CitationDep,
) -> CitationVerifyResponse:
    """Stage 2: Verify selected papers with notes and PDF full-text quotes + page numbers."""
    result = citations.verify_citations(
        claim=payload.claim,
        paper_keys=payload.paper_keys,
    )
    return CitationVerifyResponse(**result)


@router.post("/check")
def check_claim(
    payload: ClaimCheckRequest,
    citations: CitationDep,
) -> ClaimCheckResponse:
    """Claim Checker: Validate a draft claim against 1–10 selected read papers with full PDF text."""
    result = citations.check_claim(
        claim=payload.claim,
        paper_keys=payload.paper_keys,
    )
    return ClaimCheckResponse(**result)
