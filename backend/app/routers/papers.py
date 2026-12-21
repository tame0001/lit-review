"""Papers & Reading List API routes."""

from typing import Annotated
from fastapi import APIRouter, HTTPException, Query
from ..dependencies import CitationDep, IndexDep, ObsidianDep, ZoteroDep
from ..exceptions import InvalidCitekeyError, LLMBadResponseError
from ..services.index_service import IndexService
from ..services.obsidian_service import ObsidianService
from ..models.schemas import (
    BonusUpdateRequest,
    BonusUpdateResponse,
    CollectionItem,
    PaperAskRequest,
    PaperAskResponse,
    PaperDetailResponse,
    PaperLookupMatch,
    PaperLookupRequest,
    PaperLookupResponse,
    PaperSummary,
    PingResponse,
    StatusUpdateRequest,
    StatusUpdateResponse,
)

router = APIRouter(prefix="/api/papers", tags=["papers"])


@router.get("/ping")
def ping_papers(idx: IndexDep) -> PingResponse:
    """Lightweight SQLite-only reachability check returning indexed paper count."""
    return PingResponse(status="ok", paper_count=idx.count_papers())


@router.post("/lookup")
def lookup_paper(payload: PaperLookupRequest, idx: IndexDep) -> PaperLookupResponse:
    """Exact lookup in SQLite index by normalized DOI, arXiv ID, title, or raw query."""
    result = idx.lookup_paper(
        doi=payload.doi,
        arxiv_id=payload.arxiv_id,
        title=payload.title,
        query=payload.query,
    )
    paper = PaperLookupMatch(**result["paper"]) if result["paper"] else None
    return PaperLookupResponse(
        found=result["found"],
        match_type=result["match_type"],
        paper=paper,
    )


@router.get("/collections")
def list_collections(zot: ZoteroDep, idx: IndexDep) -> list[CollectionItem]:
    """List all Zotero collections (served from SQLite index; auto-populated if empty)."""
    if idx.count_collections() == 0:
        cols = zot.get_collections()
        idx.replace_collections(cols)
        return [CollectionItem(**c) for c in cols]
    return [CollectionItem(**c) for c in idx.list_collections()]


@router.get("")
def list_papers(
    zot: ZoteroDep,
    obs: ObsidianDep,
    idx: IndexDep,
    collection_key: Annotated[
        str | None, Query(description="Filter by Zotero collection key")
    ] = None,
    tag: Annotated[str | None, Query(description="Filter by Zotero tag")] = None,
    status: Annotated[
        str | None,
        Query(description="Filter by 'read' or 'unread' (based on Obsidian note)"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=10000)] = 2000,
) -> list[PaperSummary]:
    """List papers from the SQLite index (auto-populates from Zotero + Obsidian on first run)."""
    if idx.count_papers() == 0:
        idx.rebuild_from_sources(zot, obs)

    rows = idx.list_papers(
        collection_key=collection_key,
        tag=tag,
        status=status,
        limit=limit,
    )
    return [PaperSummary(**row) for row in rows]


@router.get("/{citekey}")
def get_paper_note(
    citekey: str,
    obs: ObsidianDep,
    idx: IndexDep,
) -> PaperDetailResponse:
    """Retrieve the parsed Obsidian note (frontmatter + markdown body) for a paper."""
    note = obs.get_literature_note(citekey)

    if not note:
        raise HTTPException(
            status_code=404, detail=f"Obsidian note for '@{citekey}' not found."
        )

    zotero_key = note["metadata"].get("zotero_key")
    if not zotero_key:
        indexed = idx.get_paper_by_citekey(citekey)
        if indexed:
            zotero_key = indexed.get("key")

    return PaperDetailResponse(zotero_key=zotero_key, **note)


def _ensure_note_exists(citekey: str, obs: ObsidianService, idx: IndexService) -> None:
    """Materialize a minimal @citekey.md note from the SQLite index if none exists yet."""
    if obs.note_exists(citekey):
        return
    indexed = idx.get_paper_by_citekey(citekey)
    if not indexed:
        raise HTTPException(status_code=404, detail=f"Paper '@{citekey}' not found.")

    obs.create_or_update_literature_note(
        paper_metadata=indexed,
        scite_metrics={
            "supporting": 0,
            "contrasting": 0,
            "mentioning": 0,
            "total": int(indexed.get("scite_total_citations", 0) or 0),
        },
        priority_scores={
            "relevance_score": float(indexed.get("relevance_score", 0.0) or 0.0),
            "priority_score": float(indexed.get("priority_score", 0.0) or 0.0),
            "manual_bonus": float(indexed.get("manual_bonus", 0.0) or 0.0),
        },
    )


@router.patch("/{citekey}/bonus")
def update_manual_bonus(
    citekey: str,
    payload: BonusUpdateRequest,
    obs: ObsidianDep,
    idx: IndexDep,
) -> BonusUpdateResponse:
    """Adjust manual_bonus in an Obsidian note (creating one if needed) and recalculate priority_score."""
    _ensure_note_exists(citekey, obs, idx)
    result = obs.update_bonus(citekey, payload.manual_bonus)

    if result is None:
        raise HTTPException(status_code=404, detail=f"Paper '@{citekey}' not found.")

    idx.update_bonus(citekey, result["manual_bonus"], result["priority_score"])
    return BonusUpdateResponse(
        citekey=citekey,
        manual_bonus=result["manual_bonus"],
        priority_score=result["priority_score"],
    )


@router.patch("/{citekey}/status")
def update_paper_status(
    citekey: str,
    payload: StatusUpdateRequest,
    obs: ObsidianDep,
    idx: IndexDep,
) -> StatusUpdateResponse:
    """Manually mark a paper as 'read' or 'unread' (creating a note if needed so it persists)."""
    _ensure_note_exists(citekey, obs, idx)
    updated = obs.update_status(citekey, payload.status)

    if not updated:
        raise HTTPException(status_code=404, detail=f"Paper '@{citekey}' not found.")

    idx.update_status(citekey, payload.status)
    return StatusUpdateResponse(citekey=citekey, status=payload.status)


@router.post("/{citekey}/ask")
def ask_paper_questions(
    citekey: str,
    payload: PaperAskRequest,
    citations: CitationDep,
) -> PaperAskResponse:
    """Answer structured factual questions about a single paper (ephemeral, abstract fallback)."""
    try:
        result = citations.ask_paper(citekey, payload.questions)
    except (InvalidCitekeyError, LLMBadResponseError):
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail=f"Paper '@{citekey}' not found.")
    return PaperAskResponse(**result)
