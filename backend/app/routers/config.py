"""Configuration API routes (Research Focuses and shared Q&A presets management)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from ..dependencies import SettingsDep
from ..models.schemas import QaPresetCreateRequest, QaPresetListResponse
from ..services.paper_qa import normalize_questions

router = APIRouter(prefix="/api/config", tags=["config"])


class ResearchFocusItem(BaseModel):
    id: str
    title: str
    description: str = ""
    active: bool = True


class ResearchFocusListResponse(BaseModel):
    focuses: list[ResearchFocusItem]
    updated_at: str


class ResearchFocusCreateRequest(BaseModel):
    title: str = Field(min_length=3, description="Short title of the research topic")
    description: str = Field(
        default="", description="Details/questions to guide LLM scoring"
    )


class ResearchFocusUpdateRequest(BaseModel):
    active: bool


@router.get("/research-focuses")
def list_research_focuses(
    app_settings: SettingsDep, active_only: bool = False
) -> ResearchFocusListResponse:
    """List all active (or all) research focuses stored in research_focus.json."""
    return ResearchFocusListResponse(
        **app_settings.get_research_focuses(active_only=active_only)
    )


@router.post("/research-focuses")
def add_research_focus(
    payload: ResearchFocusCreateRequest, app_settings: SettingsDep
) -> ResearchFocusListResponse:
    """Add or update a research focus."""
    return ResearchFocusListResponse(
        **app_settings.add_research_focus(payload.title, payload.description)
    )


@router.delete("/research-focuses/{focus_id}")
def remove_research_focus(
    focus_id: str, app_settings: SettingsDep
) -> ResearchFocusListResponse:
    """Remove a completed research focus by ID."""
    before = app_settings.get_research_focuses()["focuses"]
    if not any(f.get("id") == focus_id for f in before):
        raise HTTPException(
            status_code=404, detail=f"Research focus '{focus_id}' not found."
        )
    return ResearchFocusListResponse(**app_settings.remove_research_focus(focus_id))


@router.patch("/research-focuses/{focus_id}")
def update_research_focus(
    focus_id: str, payload: ResearchFocusUpdateRequest, app_settings: SettingsDep
) -> ResearchFocusListResponse:
    """Toggle whether a research focus is active for LLM scoring."""
    updated = app_settings.set_research_focus_active(focus_id, payload.active)
    if updated is None:
        raise HTTPException(
            status_code=404, detail=f"Research focus '{focus_id}' not found."
        )
    return ResearchFocusListResponse(**updated)


@router.get("/qa-presets")
def list_qa_presets(app_settings: SettingsDep) -> QaPresetListResponse:
    """List all reusable Q&A question presets stored in qa_presets.json."""
    return QaPresetListResponse(**app_settings.get_qa_presets())


@router.post("/qa-presets")
def upsert_qa_preset(
    payload: QaPresetCreateRequest, app_settings: SettingsDep
) -> QaPresetListResponse:
    """Create or update a reusable Q&A question preset."""
    normalized = [q.model_dump() for q in normalize_questions(payload.questions)]
    return QaPresetListResponse(
        **app_settings.upsert_qa_preset(payload.name, payload.description, normalized)
    )


@router.delete("/qa-presets/{preset_id}")
def remove_qa_preset(preset_id: str, app_settings: SettingsDep) -> QaPresetListResponse:
    """Delete a reusable Q&A question preset by ID."""
    updated = app_settings.remove_qa_preset(preset_id)
    if updated is None:
        raise HTTPException(
            status_code=404, detail=f"Q&A preset '{preset_id}' not found."
        )
    return QaPresetListResponse(**updated)
