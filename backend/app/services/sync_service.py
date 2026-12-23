"""
Sync Service
------------
Orchestrates incremental synchronization between Zotero, Scite.ai, and Obsidian.

Key Capabilities:
1. Delta Sync (`sync_all_changes`):
   - Uses Zotero's `Last-Modified-Version` and `?since=` API to fetch ONLY items
     and annotations added or modified since the last sync (< 50 ms even for 1,000+ papers).
   - Resolves parent papers from modified PDF annotations (catching re-reads).
   - Skips unchanged papers and unread papers with 0 highlights.

2. Individual Paper Sync (`sync_paper`):
   - Syncs a single paper by Zotero key (used by Delta Sync and Web App endpoints).
   - Preserves existing Scite tallies if already fetched unless `force=True`.
"""

from collections.abc import Callable
import json
import logging
from pathlib import Path
import threading
from typing import Any
from ..atomic_io import atomic_write_text
from ..config import DATA_DIR, settings
from .zotero_service import ZoteroService
from .scite_service import SciteService
from .obsidian_service import ObsidianService
from .llm_service import LLMService, SlidingWindowRateLimiter
from .index_service import IndexService
from .scoring import (
    calculate_priority_score,
    parse_optional_year,
    resolve_relevance_score,
)

logger = logging.getLogger(__name__)


class SyncService:
    EXCLUDED_ITEM_TYPES = {"attachment", "note", "annotation"}

    def __init__(
        self,
        zotero_service: ZoteroService | None = None,
        scite_service: SciteService | None = None,
        obsidian_service: ObsidianService | None = None,
        index_service: IndexService | None = None,
        state_path: str | Path | None = None,
    ):
        self.zot = zotero_service or ZoteroService()
        self.scite = scite_service or SciteService()
        self.obs = obsidian_service or ObsidianService()
        self.idx = index_service or IndexService()
        self.state_path = (
            Path(state_path) if state_path else (DATA_DIR / ".sync_state.json")
        )

    # -------------------------------------------------------------------------
    # Sync State Persistence
    # -------------------------------------------------------------------------
    def _load_state(self) -> dict[str, Any]:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"last_library_version": None}

    def _save_state(self, state: dict[str, Any]) -> None:
        atomic_write_text(self.state_path, json.dumps(state, indent=2) + "\n")

    # -------------------------------------------------------------------------
    # Parent Resolution for Delta Items
    # -------------------------------------------------------------------------
    def _resolve_affected_paper_keys(
        self, changed_items: list[dict[str, Any]]
    ) -> set[str]:
        """
        Given raw Zotero items modified since last sync (papers, attachments, annotations),
        resolve the set of top-level Paper keys that need to be checked/synced.
        """
        paper_keys: set[str] = set()
        # Cache parent lookups during this batch to avoid duplicate HTTP requests
        item_cache: dict[str, dict[str, Any]] = {
            item["key"]: item for item in changed_items if "key" in item
        }

        def get_cached_item(key: str) -> dict[str, Any] | None:
            if key not in item_cache:
                try:
                    item_cache[key] = self.zot.get_item_raw(key)
                except Exception:
                    return None
            return item_cache[key]

        for item in changed_items:
            data = item.get("data", {})
            item_type = data.get("itemType")
            key = item.get("key")

            if not key or not item_type:
                continue

            if item_type not in self.EXCLUDED_ITEM_TYPES:
                paper_keys.add(key)
            elif item_type == "annotation":
                # Annotation -> PDF Attachment -> Paper
                pdf_key = data.get("parentItem")
                if pdf_key:
                    pdf_item = get_cached_item(pdf_key)
                    if pdf_item:
                        parent_paper_key = pdf_item.get("data", {}).get("parentItem")
                        if parent_paper_key:
                            paper_keys.add(parent_paper_key)
            elif item_type in ("attachment", "note"):
                parent_key = data.get("parentItem")
                if parent_key:
                    parent_item = get_cached_item(parent_key)
                    if (
                        parent_item
                        and parent_item.get("data", {}).get("itemType")
                        not in self.EXCLUDED_ITEM_TYPES
                    ):
                        paper_keys.add(parent_key)

        return paper_keys

    # -------------------------------------------------------------------------
    # Public Sync Methods
    # -------------------------------------------------------------------------
    def _upsert_paper_index(self, paper: dict[str, Any]) -> None:
        note = self.obs.get_literature_note(paper["citekey"])
        obs_meta = note.get("metadata") if note else None
        self.idx.upsert_paper(self.idx.build_summary_record(paper, obs_meta))

    def sync_paper(
        self,
        paper_key: str,
        force: bool = False,
        annotations_by_pdf: dict[str, list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """
        Sync an individual paper from Zotero -> Scite -> Obsidian.
        Skips generating an Obsidian note if the paper has 0 highlights unless `force=True`.
        """
        paper = self.zot.get_paper_metadata(paper_key)
        citekey = self.obs.resolve_citekey(paper)
        paper = {**paper, "citekey": citekey}
        annotations = self.zot.get_pdf_annotations(
            paper_key, annotations_by_pdf=annotations_by_pdf
        )

        if not annotations and not force:
            self._upsert_paper_index(paper)
            return {
                "key": paper_key,
                "citekey": paper["citekey"],
                "status": "skipped_unread",
                "highlights": 0,
            }

        # Reuse existing Scite tallies from Obsidian frontmatter if already present (unless force=True)
        scite_metrics = None
        existing_note = self.obs.get_literature_note(paper["citekey"])
        existing_meta = existing_note.get("metadata", {}) if existing_note else {}
        if existing_note and not force:
            if (
                "scite_supporting" in existing_meta
                and "scite_total_citations" in existing_meta
            ):
                scite_metrics = {
                    "supporting": existing_meta.get("scite_supporting", 0),
                    "contrasting": existing_meta.get("scite_contrasting", 0),
                    "mentioning": existing_meta.get("scite_mentioning", 0),
                    "total": existing_meta.get("scite_total_citations", 0),
                }

        if scite_metrics is None:
            scite_metrics = self.scite.get_tallies(paper.get("doi"))
            fetched_fresh_scite = True
        else:
            fetched_fresh_scite = False

        priority_scores = None
        if existing_note and "priority_score" in existing_meta:
            new_total = int(
                scite_metrics.get("total", scite_metrics.get("total_citations", 0)) or 0
            )
            old_total = int(existing_meta.get("scite_total_citations", 0) or 0)
            old_bonus = float(existing_meta.get("manual_bonus", 0.0) or 0.0)
            year = parse_optional_year(paper.get("year"))
            relevance_score = resolve_relevance_score(
                existing_meta, total_citations=old_total, year=year
            )
            priority_scores = calculate_priority_score(
                relevance_score=relevance_score,
                total_citations=new_total,
                year=year,
                manual_bonus=old_bonus,
            )

        contrasting_snippets = (
            self.scite.get_contrasting_snippets(paper.get("doi"))
            if (fetched_fresh_scite or force)
            and scite_metrics.get("contrasting", 0) > 0
            and paper.get("doi")
            else None
        )

        note_path = self.obs.create_or_update_literature_note(
            paper_metadata=paper,
            annotations=annotations,
            scite_metrics=scite_metrics,
            contrasting_snippets=contrasting_snippets,
            priority_scores=priority_scores,
        )
        self._upsert_paper_index(paper)

        return {
            "key": paper_key,
            "citekey": paper["citekey"],
            "status": "updated" if existing_note else "created",
            "highlights": len(annotations),
            "path": str(note_path),
        }

    def sync_all_changes(self, force_full: bool = False) -> dict[str, Any]:
        """
        Incremental delta sync using Zotero's `?since=` version tracking.
        Only processes papers that were added, edited, or received new highlights.
        """
        state = self._load_state()
        since_version = None if force_full else state.get("last_library_version")
        prior_failed = set(state.get("failed_keys") or []) if not force_full else set()

        changed_items, new_version = self.zot.get_changes_since(since_version)
        active_keys = self.zot.get_top_item_keys()
        affected_keys = self._resolve_affected_paper_keys(changed_items)
        if prior_failed:
            affected_keys.update(prior_failed & active_keys)

        annotations_by_pdf = (
            self.zot.get_local_annotations_by_pdf() if affected_keys else None
        )

        results: list[dict[str, Any]] = []
        failed_keys: list[str] = []
        errors: list[dict[str, str]] = []
        for key in sorted(affected_keys):
            try:
                results.append(
                    self.sync_paper(
                        key, force=force_full, annotations_by_pdf=annotations_by_pdf
                    )
                )
            except Exception as exc:
                logger.warning("Failed to sync paper %s: %s", key, exc)
                failed_keys.append(key)
                errors.append({"key": key, "error": str(exc)})

        deleted_keys = self.idx.prune_missing_papers(active_keys)

        if force_full or changed_items or deleted_keys:
            self.idx.replace_collections(self.zot.get_collections())

        new_state: dict[str, Any] = {"last_library_version": new_version}
        if failed_keys:
            new_state["failed_keys"] = failed_keys
        self._save_state(new_state)

        return {
            "previous_version": since_version,
            "new_version": new_version,
            "changed_raw_items": len(changed_items),
            "affected_papers": len(affected_keys),
            "deleted_papers": len(deleted_keys),
            "results": results,
            "errors": errors,
        }

    def analyze_paper(
        self,
        paper_key: str,
        llm: LLMService,
        research_focuses: list[dict[str, Any]] | None = None,
        force: bool = False,
        annotations_by_pdf: dict[str, list[dict[str, Any]]] | None = None,
        *,
        paper: dict[str, Any] | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> dict[str, Any]:
        """
        Score relevance, extract structured insights (full-text preferred, abstract fallback),
        and update the Obsidian literature note. Skips papers already marked `llm_analyzed: true`
        unless `force=True`.
        """
        active_focuses: list[dict[str, Any]] = (
            research_focuses
            if research_focuses is not None
            else settings.get_research_focuses(active_only=True)["focuses"]
        )

        resolved_paper = (
            paper if paper is not None else self.zot.get_paper_metadata(paper_key)
        )
        citekey = self.obs.resolve_citekey(resolved_paper)
        paper = {**resolved_paper, "citekey": citekey}

        if self.obs.is_llm_analyzed(citekey) and not force:
            existing = self.obs.get_literature_note(citekey) or {}
            meta = existing.get("metadata", {})
            return {
                "key": paper_key,
                "citekey": citekey,
                "status": "skipped_already_analyzed",
                "priority_score": meta.get("priority_score", 0.0),
                "llm_source": meta.get("llm_source", "neither"),
            }

        annotations = self.zot.get_pdf_annotations(
            paper_key, annotations_by_pdf=annotations_by_pdf
        )
        existing_note = self.obs.get_literature_note(citekey)
        existing_meta = existing_note.get("metadata", {}) if existing_note else {}

        if (
            "scite_supporting" in existing_meta
            and "scite_total_citations" in existing_meta
            and not force
        ):
            fetched_fresh_scite = False
            scite_metrics = {
                "supporting": existing_meta.get("scite_supporting", 0),
                "contrasting": existing_meta.get("scite_contrasting", 0),
                "mentioning": existing_meta.get("scite_mentioning", 0),
                "total": existing_meta.get("scite_total_citations", 0),
            }
        else:
            scite_metrics = self.scite.get_tallies(paper.get("doi"))
            fetched_fresh_scite = True

        full_text = self.zot.get_pdf_full_text(paper_key)
        abstract = paper.get("abstract") or ""
        if full_text and len(full_text.strip()) >= 500:
            llm_source = "full-text"
            analysis_text = full_text
        elif abstract.strip():
            llm_source = "abstract"
            analysis_text = abstract
        else:
            llm_source = "neither"
            analysis_text = ""

        print(
            f"→ [LLM] Analyzing @{citekey} ({llm_source}): {paper.get('title', 'Untitled')}",
            flush=True,
        )

        if analysis_text:
            analysis = llm.analyze_paper_content(
                title=paper.get("title", ""),
                text=analysis_text,
                research_focuses=active_focuses,
                rate_limiter=rate_limiter,
            )
            relevance_score = analysis["relevance_score"]
            llm_insights = {
                "method_of_study": analysis["method_of_study"],
                "key_findings": analysis["key_findings"],
                "limitations": analysis["limitations"],
            }
        else:
            relevance = llm.score_paper_relevance(
                title=paper.get("title", ""),
                abstract="",
                research_focuses=active_focuses,
                rate_limiter=rate_limiter,
            )
            relevance_score = relevance["relevance_score"]
            llm_insights = None

        manual_bonus = float(existing_meta.get("manual_bonus", 0.0) or 0.0)
        priority_scores = calculate_priority_score(
            relevance_score=relevance_score,
            total_citations=scite_metrics.get(
                "total", scite_metrics.get("total_citations", 0)
            ),
            year=parse_optional_year(paper.get("year")),
            manual_bonus=manual_bonus,
        )

        contrasting_snippets = (
            self.scite.get_contrasting_snippets(paper.get("doi"))
            if (fetched_fresh_scite or force)
            and scite_metrics.get("contrasting", 0) > 0
            and paper.get("doi")
            else None
        )

        note_path = self.obs.create_or_update_literature_note(
            paper_metadata=paper,
            annotations=annotations,
            scite_metrics=scite_metrics,
            contrasting_snippets=contrasting_snippets,
            llm_insights=llm_insights,
            llm_source=llm_source,
            priority_scores=priority_scores,
        )
        self._upsert_paper_index(paper)

        return {
            "key": paper_key,
            "citekey": paper["citekey"],
            "status": "analyzed",
            "priority_score": priority_scores["priority_score"],
            "llm_source": llm_source,
            "path": str(note_path),
        }

    def analyze_library(
        self,
        llm: LLMService,
        research_focuses: list[dict[str, Any]] | None = None,
        force: bool = False,
        max_workers: int = 5,
        *,
        rate_limiter: SlidingWindowRateLimiter | None = None,
        cancel_event: threading.Event | None = None,
        on_plan: Callable[[int, int], None] | None = None,
        on_paper_start: Callable[[dict[str, Any]], None] | None = None,
        on_paper_done: (
            Callable[[dict[str, Any], dict[str, Any] | None, Exception | None], None]
            | None
        ) = None,
    ) -> list[dict[str, Any]]:
        """
        Analyze all primary papers in Zotero in parallel (capped at `max_workers` <= 10
        and rate-limited by `SlidingWindowRateLimiter` to stay under Purdue GenAI's 20 req/min limit).
        """
        workers = max(1, min(10, int(max_workers)))
        active_focuses: list[dict[str, Any]] = (
            research_focuses
            if research_focuses is not None
            else settings.get_research_focuses(active_only=True)["focuses"]
        )

        papers = [p for p in self.zot.get_read_papers(limit=10000) if p.get("key")]
        to_analyze: list[dict[str, Any]] = []
        skipped_results: list[dict[str, Any]] = []

        for paper_item in papers:
            if not force and paper_item.get("citekey"):
                citekey = self.obs.resolve_citekey(paper_item)
                if self.obs.is_llm_analyzed(citekey):
                    skipped_results.append(
                        {
                            "key": paper_item["key"],
                            "citekey": citekey,
                            "status": "skipped_already_analyzed",
                        }
                    )
                    continue
            to_analyze.append(paper_item)

        if on_plan is not None:
            on_plan(len(to_analyze), len(skipped_results))

        if not to_analyze:
            return skipped_results

        annotations_by_pdf = self.zot.get_local_annotations_by_pdf()
        limiter = (
            rate_limiter
            if rate_limiter is not None
            else SlidingWindowRateLimiter(max_requests=18, window_seconds=60.0)
        )

        def worker(paper_item: dict[str, Any]) -> dict[str, Any]:
            paper_key = str(paper_item["key"])
            citekey = str(paper_item.get("citekey") or paper_key)
            if cancel_event is not None and cancel_event.is_set():
                return {
                    "key": paper_key,
                    "citekey": citekey,
                    "status": "cancelled",
                }
            if on_paper_start is not None:
                on_paper_start(paper_item)
            try:
                res = self.analyze_paper(
                    paper_key=paper_key,
                    llm=llm,
                    research_focuses=active_focuses,
                    force=force,
                    annotations_by_pdf=annotations_by_pdf,
                    paper=paper_item if "title" in paper_item else None,
                    rate_limiter=limiter,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to analyze paper %s (@%s): %s", paper_key, citekey, exc
                )
                if on_paper_done is not None:
                    on_paper_done(paper_item, None, exc)
                return {
                    "key": paper_key,
                    "citekey": citekey,
                    "title": str(paper_item.get("title") or ""),
                    "status": "failed",
                    "error": str(exc),
                }
            if on_paper_done is not None:
                on_paper_done(paper_item, res, None)
            return res

        analyzed_results = llm.run_parallel(
            to_analyze,
            worker,
            max_workers=workers,
        )
        return [*skipped_results, *analyzed_results]

    def refresh_citations(self) -> dict[str, Any]:
        """
        Fetch fresh Scite.ai citation tallies for Obsidian literature notes (when a DOI exists)
        and recalculate every note's `priority_score` (including recency) + SQLite index.
        """
        notes = self.obs.list_all_notes()
        if not notes:
            return {"checked": 0, "updated": 0}

        checked = 0
        updated = 0
        for note in sorted(notes, key=lambda n: str(n["citekey"])):
            citekey = str(note["citekey"])
            raw_doi = note.get("doi")
            doi = str(raw_doi).strip() if raw_doi else None
            tallies = self.scite.get_tallies(doi) if doi else None
            if doi:
                checked += 1

            res = self.obs.update_citations_and_score(citekey, tallies=tallies)
            if not res:
                continue

            if res["changed"]:
                self.idx.update_citations(
                    citekey, res["total_citations"], res["priority_score"]
                )
                updated += 1

        return {"checked": checked, "updated": updated}
