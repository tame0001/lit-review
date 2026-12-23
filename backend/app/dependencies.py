"""Shared FastAPI dependencies for backend services."""

from functools import lru_cache
from typing import Annotated
from fastapi import Depends
from .config import Settings, settings
from .services.zotero_service import ZoteroService
from .services.scite_service import SciteService
from .services.obsidian_service import ObsidianService
from .services.sync_service import SyncService
from .services.llm_service import LLMService
from .services.index_service import IndexService
from .services.citation_service import CitationService
from .services.scoping_service import ScopingService
from .services.analysis_job_service import AnalysisJobService


def get_settings() -> Settings:
    return settings


@lru_cache
def get_zotero_service() -> ZoteroService:
    return ZoteroService()


@lru_cache
def get_scite_service() -> SciteService:
    return SciteService()


@lru_cache
def get_obsidian_service() -> ObsidianService:
    return ObsidianService()


@lru_cache
def get_index_service() -> IndexService:
    return IndexService()


@lru_cache
def get_sync_service() -> SyncService:
    return SyncService(
        zotero_service=get_zotero_service(),
        scite_service=get_scite_service(),
        obsidian_service=get_obsidian_service(),
        index_service=get_index_service(),
    )


@lru_cache
def get_llm_service() -> LLMService:
    return LLMService()


@lru_cache
def get_citation_service() -> CitationService:
    return CitationService(
        index_service=get_index_service(),
        obsidian_service=get_obsidian_service(),
        llm_service=get_llm_service(),
        zotero_service=get_zotero_service(),
    )


@lru_cache
def get_scoping_service() -> ScopingService:
    return ScopingService(llm_service=get_llm_service())


@lru_cache
def get_analysis_job_service() -> AnalysisJobService:
    return AnalysisJobService(
        sync_service=get_sync_service(),
        llm_service=get_llm_service(),
    )


SettingsDep = Annotated[Settings, Depends(get_settings)]
ZoteroDep = Annotated[ZoteroService, Depends(get_zotero_service)]
SciteDep = Annotated[SciteService, Depends(get_scite_service)]
ObsidianDep = Annotated[ObsidianService, Depends(get_obsidian_service)]
IndexDep = Annotated[IndexService, Depends(get_index_service)]
SyncDep = Annotated[SyncService, Depends(get_sync_service)]
LLMDep = Annotated[LLMService, Depends(get_llm_service)]
CitationDep = Annotated[CitationService, Depends(get_citation_service)]
ScopingDep = Annotated[ScopingService, Depends(get_scoping_service)]
AnalysisJobDep = Annotated[AnalysisJobService, Depends(get_analysis_job_service)]
