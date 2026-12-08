"""Citation Finder API routes (Stage 1 screening & Stage 2 verification)."""

from fastapi import APIRouter, HTTPException
import httpx2

from ..dependencies import CitationDep
from ..models.schemas import (
    CitationScreenRequest,
    CitationScreenResponse,
    CitationVerifyRequest,
    CitationVerifyResponse,
)

router = APIRouter(prefix="/api/citations", tags=["citations"])


def _map_citation_error(exc: Exception) -> HTTPException:
    if isinstance(exc, httpx2.TimeoutException):
        return HTTPException(
            status_code=504,
            detail=f"Upstream LLM request timed out: {exc}",
        )
    if isinstance(exc, httpx2.HTTPStatusError):
        status = exc.response.status_code
        if status == 429 or (
            status == 400 and "rate limit" in exc.response.text.lower()
        ):
            return HTTPException(
                status_code=503,
                detail="Purdue GenAI rate limit reached. Please retry shortly.",
            )
        return HTTPException(
            status_code=502,
            detail=f"Upstream LLM request failed (HTTP {status}).",
        )
    if isinstance(exc, RuntimeError):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=502, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


@router.post("/screen")
def screen_citations(
    payload: CitationScreenRequest,
    citations: CitationDep,
) -> CitationScreenResponse:
    """Stage 1: Screen indexed Obsidian-noted papers against a draft claim."""
    try:
        result = citations.screen_citations(
            claim=payload.claim,
            max_candidates=payload.max_candidates,
        )
        return CitationScreenResponse(**result)
    except Exception as exc:
        raise _map_citation_error(exc) from exc


@router.post("/verify")
def verify_citations(
    payload: CitationVerifyRequest,
    citations: CitationDep,
) -> CitationVerifyResponse:
    """Stage 2: Verify selected papers with notes and PDF full-text quotes + page numbers."""
    try:
        result = citations.verify_citations(
            claim=payload.claim,
            paper_keys=payload.paper_keys,
        )
        return CitationVerifyResponse(**result)
    except Exception as exc:
        raise _map_citation_error(exc) from exc
