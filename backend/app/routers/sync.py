"""Sync API routes."""

import threading
from typing import Annotated
from fastapi import APIRouter, HTTPException, Query
from ..dependencies import AnalysisJobDep, LLMDep, SyncDep
from ..models.schemas import (
    AnalyzePaperResult,
    BatchAnalyzeRequest,
    BatchAnalyzeStatusResponse,
    RefreshCitationsResponse,
    SyncAllResponse,
    SyncPaperResult,
)
from ..services.analysis_job_service import AnalysisJobConflictError

router = APIRouter(prefix="/api/sync", tags=["sync"])
_sync_op_lock = threading.Lock()


@router.post("")
def sync_all_changes(
    sync: SyncDep,
    force_full: Annotated[
        bool, Query(description="Force full re-sync ignoring last saved version")
    ] = False,
) -> SyncAllResponse:
    """Trigger incremental delta sync (or full sync) from Zotero -> Scite -> Obsidian."""
    if not _sync_op_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="A library sync or citation refresh is already in progress.",
        )
    try:
        return SyncAllResponse(**sync.sync_all_changes(force_full=force_full))
    finally:
        _sync_op_lock.release()


@router.post("/citations")
def refresh_citations(sync: SyncDep) -> RefreshCitationsResponse:
    """Refresh Scite.ai citation tallies and recalculate priority scores for all notes."""
    if not _sync_op_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="A library sync or citation refresh is already in progress.",
        )
    try:
        return RefreshCitationsResponse(**sync.refresh_citations())
    finally:
        _sync_op_lock.release()


@router.post("/analyze", status_code=202)
def start_batch_analyze(
    jobs: AnalysisJobDep,
    payload: BatchAnalyzeRequest | None = None,
) -> BatchAnalyzeStatusResponse:
    """Start a non-blocking background batch LLM analysis job."""
    req = payload or BatchAnalyzeRequest()
    try:
        return BatchAnalyzeStatusResponse(
            **jobs.start(force=req.force, max_workers=req.max_workers)
        )
    except AnalysisJobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/analyze/status")
def get_batch_analyze_status(jobs: AnalysisJobDep) -> BatchAnalyzeStatusResponse:
    """Return the current or most recent batch LLM analysis job snapshot."""
    return BatchAnalyzeStatusResponse(**jobs.get_status())


@router.post("/analyze/cancel")
def cancel_batch_analyze(jobs: AnalysisJobDep) -> BatchAnalyzeStatusResponse:
    """Request graceful cancellation of the active batch LLM analysis job."""
    return BatchAnalyzeStatusResponse(**jobs.cancel())


@router.post("/{item_key}")
def sync_single_paper(
    item_key: str,
    sync: SyncDep,
    force: Annotated[
        bool, Query(description="Force note creation even if paper has 0 highlights")
    ] = False,
) -> SyncPaperResult:
    """Sync an individual paper by Zotero item key."""
    return SyncPaperResult(**sync.sync_paper(item_key, force=force))


@router.post("/{item_key}/analyze")
def analyze_single_paper(
    item_key: str,
    sync: SyncDep,
    llm: LLMDep,
    force: Annotated[
        bool, Query(description="Force LLM re-analysis even if already analyzed")
    ] = False,
) -> AnalyzePaperResult:
    """Run relevance scoring and structured LLM extraction for a single paper."""
    return AnalyzePaperResult(
        **sync.analyze_paper(paper_key=item_key, llm=llm, force=force)
    )
