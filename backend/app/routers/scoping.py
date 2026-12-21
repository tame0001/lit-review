"""Scoping Review API routes (session CRUD, Stage A coarse screen, Stage B look-ahead, exports)."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response

from ..dependencies import ScopingDep
from ..models.schemas import (
    ScopingDecideRequest,
    ScopingDecideResponse,
    ScopingDecision,
    ScopingExportDecision,
    ScopingGroupFilter,
    ScopingItem,
    ScopingQueueResponse,
    ScopingScreenRequest,
    ScopingScreenStartResponse,
    ScopingSessionCreateRequest,
    ScopingSessionSummary,
    ScopingSessionUpdateRequest,
)
from ..services.scoping_service import ScopingConflictError

router = APIRouter(prefix="/api/scoping", tags=["scoping"])


@router.post("/sessions", status_code=201)
def create_scoping_session(
    payload: ScopingSessionCreateRequest,
    scoping: ScopingDep,
) -> ScopingSessionSummary:
    """Import a .ris or .bib payload (deduped, missing abstracts quarantined)."""
    try:
        session = scoping.create_session(
            name=payload.name,
            filename=payload.filename,
            content=payload.content,
            content_base64=payload.content_base64,
            screening_query=payload.screening_query,
            questions=payload.questions,
            lookahead=payload.lookahead,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ScopingSessionSummary(**session)


@router.get("/sessions")
def list_scoping_sessions(scoping: ScopingDep) -> list[ScopingSessionSummary]:
    return [ScopingSessionSummary(**s) for s in scoping.list_sessions()]


@router.get("/sessions/{session_id}")
def get_scoping_session(session_id: str, scoping: ScopingDep) -> ScopingSessionSummary:
    session = scoping.get_session(session_id)
    if session is None:
        raise HTTPException(
            status_code=404, detail=f"Scoping session '{session_id}' not found."
        )
    return ScopingSessionSummary(**session)


@router.patch("/sessions/{session_id}")
def update_scoping_session(
    session_id: str,
    payload: ScopingSessionUpdateRequest,
    scoping: ScopingDep,
) -> ScopingSessionSummary:
    session = scoping.update_session(
        session_id,
        name=payload.name,
        screening_query=payload.screening_query,
        questions=payload.questions,
        lookahead=payload.lookahead,
    )
    if session is None:
        raise HTTPException(
            status_code=404, detail=f"Scoping session '{session_id}' not found."
        )
    return ScopingSessionSummary(**session)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_scoping_session(session_id: str, scoping: ScopingDep) -> Response:
    if not scoping.delete_session(session_id):
        raise HTTPException(
            status_code=404, detail=f"Scoping session '{session_id}' not found."
        )
    return Response(status_code=204)


@router.post("/sessions/{session_id}/screen", status_code=202)
def start_coarse_screening(
    session_id: str,
    payload: ScopingScreenRequest,
    scoping: ScopingDep,
) -> ScopingScreenStartResponse:
    """Start optional Stage A bulk coarse screening in the background."""
    try:
        result = scoping.start_coarse_screening(session_id, query=payload.query)
    except ScopingConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(
            status_code=404, detail=f"Scoping session '{session_id}' not found."
        )
    return ScopingScreenStartResponse(**result)


@router.get("/sessions/{session_id}/status")
def get_scoping_status(session_id: str, scoping: ScopingDep) -> ScopingSessionSummary:
    session = scoping.get_session(session_id)
    if session is None:
        raise HTTPException(
            status_code=404, detail=f"Scoping session '{session_id}' not found."
        )
    return ScopingSessionSummary(**session)


@router.get("/sessions/{session_id}/queue")
def get_scoping_queue(
    session_id: str,
    scoping: ScopingDep,
    group: ScopingGroupFilter = "all",
    decision: ScopingDecision | Literal["all"] = "pending",
    include_no_abstract: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> ScopingQueueResponse:
    """Fetch the Stage B review queue window and trigger look-ahead prefetching."""
    queue = scoping.get_queue(
        session_id,
        group=group,
        decision=decision,
        include_no_abstract=include_no_abstract,
        limit=limit,
    )
    if queue is None:
        raise HTTPException(
            status_code=404, detail=f"Scoping session '{session_id}' not found."
        )
    return ScopingQueueResponse(**queue)


@router.post("/sessions/{session_id}/items/{item_id}/decide")
def decide_scoping_item(
    session_id: str,
    item_id: int,
    payload: ScopingDecideRequest,
    scoping: ScopingDep,
) -> ScopingDecideResponse:
    """Save human Include/Exclude/Maybe decision + overrides and advance look-ahead."""
    result = scoping.decide_item(
        session_id,
        item_id,
        decision=payload.decision,
        user_answers=payload.user_answers,
        user_note=payload.user_note,
        group=payload.group,
    )
    if result is None:
        raise HTTPException(
            status_code=404,
            detail=f"Scoping item '{item_id}' in session '{session_id}' not found.",
        )
    return ScopingDecideResponse(**result)


@router.post("/sessions/{session_id}/items/{item_id}/rerun", status_code=202)
def rerun_scoping_item(
    session_id: str,
    item_id: int,
    scoping: ScopingDep,
) -> ScopingItem:
    """Explicitly re-queue one eligible item for Paper Q&A extraction."""
    try:
        item = scoping.rerun_item(session_id, item_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(
            status_code=404,
            detail=f"Scoping item '{item_id}' in session '{session_id}' not found.",
        )
    return ScopingItem(**item)


@router.get("/sessions/{session_id}/export/csv")
def export_scoping_csv(session_id: str, scoping: ScopingDep) -> Response:
    exported = scoping.export_csv(session_id)
    if exported is None:
        raise HTTPException(
            status_code=404, detail=f"Scoping session '{session_id}' not found."
        )
    filename, csv_text = exported
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/sessions/{session_id}/export/ris")
def export_scoping_ris(
    session_id: str,
    scoping: ScopingDep,
    decision: ScopingExportDecision = "include",
) -> Response:
    exported = scoping.export_ris(session_id, decision=decision)
    if exported is None:
        raise HTTPException(
            status_code=404, detail=f"Scoping session '{session_id}' not found."
        )
    filename, ris_text = exported
    return Response(
        content=ris_text,
        media_type="application/x-research-info-systems; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
