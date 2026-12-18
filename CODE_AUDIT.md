# Literature Review Cockpit: Code Audit and Inspection Roadmap

This file tracks the open findings from the code audit of `backend/`, `frontend/`, `Makefile`, and `pyproject.toml`. It has **4 phases** so you can inspect, check, and refactor the codebase one step at a time.

> [!NOTE]
> **Re-audit on 2026-12-08 (v0.4.0).** Changes since the 2026-11-24 audit:
> - **Confirmed fixed & removed:** Hardcoded frontend backend URL (`ApiClient` now uses `/api` with `frontend/proxy.conf.json`, plus optional `LIT_REVIEW_SERVE_FRONTEND` via `app.frontend()`); dev dependencies (`pyright`, `ruff`) added to `pyproject.toml`; `eslint` + `prettier` added to `frontend/`; lazy loading enabled for the new `CitationFinder` route; partial LLM rate-limit retry added in `LLMService._chat_json()`.
> - **Fixed after 2026-12-08 audit:**
>   - Bug 1.1 (broken `get_pdf_annotations` unit test and repeated full-library localhost annotation fetches during batch sync / analysis) has been resolved and removed.
>   - Bug 1.2 (29 Pyright type errors across `backend/`) has been resolved and removed (`uv run pyright` passes with 0 errors).
>   - Bugs 1.3, 1.4, and 1.5 (plus the hidden `paper_metadata` mutation in 2.6): up-front citekey collision resolution, legacy-note ownership protection, deterministic SQLite/Obsidian parity, and Obsidian/Dropbox-safe `:` filename sanitization have been resolved and removed.
>   - Bug 1.6 (bonus/status edits on papers without an Obsidian note lost on sync/rebuild) has been resolved and removed by materializing a minimal `@citekey.md` note on first edit.
>   - Bugs 1.7 and 2.6 (duplicated scoring/legacy inference, cross-year recency drift, and `refresh_citations()` bypassing `ObsidianService`) have been resolved and removed via `scoring.py` and `ObsidianService.update_citations_and_score()`.
>   - Bug 1.8 (`IndexService.lookup_paper()` missing arXiv IDs in `url`/`archiveID`/`extra`) has been resolved and removed with `arxiv_id_normalized` indexing, automatic backfill, and lookup/normalizer tests.
>   - Bug 1.9 (`CitationService._parse_note_sections()` dropping personal notes under `## ` subheadings) has been resolved and removed.
>   - Bug 1.10 (unverified Zotero `itemType` negation syntax & unfiltered `analyze_library()`) has been resolved and removed by switching `get_read_papers()` to `/items/top` (and collection `/items/top`) without `itemType` negation (verified against live Zotero Local API), forwarding `tag` in local collection queries, and routing `analyze_library()` through `get_read_papers(limit=10000)`.
>   - Bug 1.11 (sync never handling Zotero deletions) has been resolved and removed via active top-level key reconciliation (`items/top?format=versions`) in both `SyncService.sync_all_changes()` and `IndexService.rebuild_from_sources()`, pruning trashed/deleted Zotero items from SQLite without deleting Obsidian notes on disk.
>   - Bug 1.12 (non-atomic writes to Dropbox-backed vault and state files) has been resolved and removed via `atomic_io.atomic_write_text()` (temp file + `fsync` + `os.replace()`) across notes, `research_focus.json`, and `.sync_state.json`, plus per-note and focus-config `threading.Lock` guards.
>   - Item 2.1 (Citation Finder service wiring: duplicate `ZoteroService` with lazy-init race and split `LLMService` concurrency semaphores) has been resolved and removed by sharing `get_llm_service()` and `get_zotero_service()` in `get_citation_service()`, supporting per-call `model` overrides in `LLMService.chat_json()`, and adding double-checked locking to `CitationService._get_zotero()`.
>   - Item 2.2 (blocking requests & wave `time.sleep(60)` in Citation Finder and Sync) has been mitigated via Option A: elapsed-aware wave pacing (`_run_in_waves`) in `CitationService` and non-blocking `409 Conflict` in-flight locks on `POST /api/sync` and `POST /api/sync/citations` (SSE progress streaming deferred unless needed later).
>   - Item 2.3 (single failure aborting delta sync, Stage 1 screening, and Stage 2 verification, plus swallowed PDF exceptions) has been resolved and removed via per-item error isolation + `failed_keys` retry persistence in `SyncService.sync_all_changes()`, per-item outcome isolation with `warnings` + PDF error logging in `CitationService`, and re-raising on total failure.
>   - Item 2.4 (incomplete/misleading error mapping across `sync.py`, `citations.py`, and `papers.py`) has been resolved and removed by introducing `exceptions.py` (`InvalidCitekeyError`, `ZoteroUnavailableError`, `LLMUnavailableError`, `LLMBadResponseError`) with centralized FastAPI exception handlers in `main.py` and letting unexpected errors propagate to FastAPI's default 500 handler.
>   - Items 2.5, 2.7, and 2.8 have been resolved and removed (`LLMService` jittered backoff + balanced JSON extraction + `_parse_rating`; skipping redundant `get_contrasting_snippets` without `api_key` or fresh tallies while preserving Obsidian contrasting sections; thread-safe `ZoteroService.refresh_connection_status` locking and `logging` replacing service `print()` calls).
>   - Items 3.1–3.9 have been resolved and removed (global `MatIconRegistry` default `material-symbols-outlined`, fixed ESLint/Prettier checks, Citation Finder & Reading Queue sync reactivity / `has_notes` / concurrency guards / `?key=` links, zero-dependency `PaperDetail` inline Markdown & Personal Notes subheading rendering, reactive `itemKey` reset & avoiding redundant `getPapers()`, `PATCH /api/config/research-focuses/{id}` + `mat-slide-toggle`, `relevance_score`, lazy-loaded routes, `NgOptimizedImage`, Reactive Forms migration, feature unit tests, and keyring-isolated backend tests).
> - **Still open** items below have updated line numbers and scope.
> - **New findings** (marked **🆕**) cover the newly added Citation Finder (Stage 1 & Stage 2) and paper lookup/ping endpoints, plus `eslint`/`prettier` check failures.

---

## Phase 1: Backend Bugs, Performance, and Data Integrity

*All Phase 1 items have been resolved.*

---

## Phase 2: Backend Architecture, Error Handling, and Endpoints

*All Phase 2 items have been resolved.*

---

## Phase 3: Frontend UX, Reactivity, and Feature Completeness

### 3.10 🆕 Chrome extension does not detect papers on IEEE Xplore
- **Files:** [extension/content/extractor.js](file:///home/tam/github/lit-review/extension/content/extractor.js), [extension/shared/extract-utils.js](file:///home/tam/github/lit-review/extension/shared/extract-utils.js)
- **Issue:** IEEE Xplore (`ieeexplore.ieee.org/document/<id>`) is an Angular SPA whose URLs do not contain a DOI, and metadata is often absent at initial script injection (`document_idle`) or embedded in `xplGlobal.document.metadata` rather than static `citation_*` meta tags or JSON-LD `ScholarlyArticle`. As a result, `isAcademicPaper` evaluates to `false` on IEEE paper pages.
- **Fix direction:** Recognize `ieeexplore.ieee.org/(abstract/)?document/\d+` in `extractFromUrl()`, extract DOI/title from IEEE metadata (`xplGlobal.document.metadata` or delayed/MutationObserver meta extraction), and verify against live IEEE Xplore pages.

---

## Phase 4: File-by-File Audit Checklist (Backend + Frontend + Makefile)

Use this checklist to go through every active project file one at a time, confirm what it's responsible for, and sign it off.

### 4.1 Build and task automation
- [ ] [Makefile](file:///home/tam/github/lit-review/Makefile): `help`, `backend`, `frontend`, `dev`, `sync`, `analyze`, `citations`, `test`, `bump`, `deploy`. Check `max_workers=10` in `make analyze` (can hit 20 req/min rate limit), process cleanup in `make dev`, inline `python -c` one-liners, and consider adding a `make check` target for `ruff` + `pyright` + `npm run lint` + `npm run format:check`.
- [ ] [pyproject.toml](file:///home/tam/github/lit-review/pyproject.toml): placeholder description (`"Add your description here"`), unused `fonttools>=4.69.1` dependency in main `[project] dependencies`, no `[tool.fastapi]` entrypoint.

### 4.2 Backend (`backend/app/`)
- [ ] [config.py](file:///home/tam/github/lit-review/backend/app/config.py): `DATA_DIR` (`LIT_REVIEW_DATA_DIR`), keyring access, vault path, `research_focus.json` I/O (errors swallowed on read, non-atomic write).
- [ ] [main.py](file:///home/tam/github/lit-review/backend/app/main.py): `_load_app_version()`, CORS (`lit-review.localhost`), routers, `/api/health`, `LIT_REVIEW_SERVE_FRONTEND` via `app.frontend()`.
- [ ] [dependencies.py](file:///home/tam/github/lit-review/backend/app/dependencies.py): `lru_cache` singletons and `Annotated` aliases; `get_citation_service()` missing `zotero_service=get_zotero_service()`.
- [ ] [models/schemas.py](file:///home/tam/github/lit-review/backend/app/models/schemas.py): request/response models including lookup, ping, and Stage 1/2 citation schemas.
- [ ] [services/zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py): local/cloud dispatch, pagination, citekeys, PDF text, annotations (Invariant #5).
- [ ] [services/scite_service.py](file:///home/tam/github/lit-review/backend/app/services/scite_service.py): tallies and snippets (DOI not URL-encoded; failures swallowed into zeros).
- [ ] [services/obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py): note generation, personal-note preservation, update helpers.
- [ ] [services/llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py): client, rate-limit retry, prompts, `run_parallel`.
- [ ] [services/scoring.py](file:///home/tam/github/lit-review/backend/app/services/scoring.py): priority scoring formula and legacy relevance inference.
- [ ] [services/index_service.py](file:///home/tam/github/lit-review/backend/app/services/index_service.py): schema/migrations, `lookup_paper()` normalizers, upserts, rebuild.
- [ ] [services/sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py): delta sync, analyze, citation refresh.
- [ ] [services/citation_service.py](file:///home/tam/github/lit-review/backend/app/services/citation_service.py): Stage 1 screening cards/batching/waves, Stage 2 full-text verification and quote extraction.
- [ ] [routers/papers.py](file:///home/tam/github/lit-review/backend/app/routers/papers.py): `/ping`, `/lookup`, `/collections`, list/detail/bonus/status.
- [ ] [routers/sync.py](file:///home/tam/github/lit-review/backend/app/routers/sync.py)
- [ ] [routers/config.py](file:///home/tam/github/lit-review/backend/app/routers/config.py): uses global `settings` instead of DI; still uses `response_model=` instead of return type annotations.
- [ ] [routers/citations.py](file:///home/tam/github/lit-review/backend/app/routers/citations.py): `/screen`, `/verify`, `_map_citation_error`.
- [ ] [tests/test_backend_audit.py](file:///home/tam/github/lit-review/backend/tests/test_backend_audit.py): real keyring access.
- [ ] [tests/test_citation_service.py](file:///home/tam/github/lit-review/backend/tests/test_citation_service.py): 17 passing tests for Stage 1, Stage 2, and citations router.

### 4.3 Frontend (`frontend/`)
- [ ] [package.json](file:///home/tam/github/lit-review/frontend/package.json), [angular.json](file:///home/tam/github/lit-review/frontend/angular.json), [proxy.conf.json](file:///home/tam/github/lit-review/frontend/proxy.conf.json), [eslint.config.js](file:///home/tam/github/lit-review/frontend/eslint.config.js), [frontend/AGENTS.md](file:///home/tam/github/lit-review/frontend/AGENTS.md).
- [ ] [index.html](file:///home/tam/github/lit-review/frontend/src/index.html) and [styles.scss](file:///home/tam/github/lit-review/frontend/src/styles.scss): two parallel token systems (`--mat-sys-*` and custom `--bg-*`/`--text-*`), `html, body` background set twice.
- [ ] [main.ts](file:///home/tam/github/lit-review/frontend/src/main.ts), [app.config.ts](file:///home/tam/github/lit-review/frontend/src/app/app.config.ts), [app.routes.ts](file:///home/tam/github/lit-review/frontend/src/app/app.routes.ts): 3 of 4 feature routes still eagerly loaded.
- [ ] [core/models/paper.model.ts](file:///home/tam/github/lit-review/frontend/src/app/core/models/paper.model.ts): missing `relevance_score` on `PaperSummary`.
- [ ] [core/services/api-client.ts](file:///home/tam/github/lit-review/frontend/src/app/core/services/api-client.ts): uses `/api` proxy cleanly; covers papers, sync, focuses, citations.
- [ ] [app.ts](file:///home/tam/github/lit-review/frontend/src/app/app.ts), [app.html](file:///home/tam/github/lit-review/frontend/src/app/app.html), [app.scss](file:///home/tam/github/lit-review/frontend/src/app/app.scss), [app.spec.ts](file:///home/tam/github/lit-review/frontend/src/app/app.spec.ts).
- [ ] [reading-queue.ts](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.ts), [.html](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.html), [.scss](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.scss): ESLint empty `error` callback, Prettier drift, double-load effect, duplicated `.pill` styles.
- [ ] [paper-detail.ts](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.ts), [.html](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.html), [.scss](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.scss): ESLint empty `error` callback, Prettier drift, stale `itemKey`, markdown parser gaps.
- [ ] [research-focuses.ts](file:///home/tam/github/lit-review/frontend/src/app/features/research-focuses/research-focuses.ts), [.html](file:///home/tam/github/lit-review/frontend/src/app/features/research-focuses/research-focuses.html), [.scss](file:///home/tam/github/lit-review/frontend/src/app/features/research-focuses/research-focuses.scss): cannot toggle `active`.
- [ ] [citation-finder.ts](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.ts), [.html](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.html), [.scss](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.scss): missing `fontSet="material-symbols-outlined"` on 3 icons, `has_notes` mismatch on manual add, concurrent screen/verify not guarded, no unit tests.
