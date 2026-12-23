# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses a single unified [Semantic Versioning](https://semver.org/) (`MAJOR.MINOR.PATCH`) number across the **Backend** (`pyproject.toml`), **Frontend** (`frontend/package.json`), and **Chrome Extension** (`extension/manifest.json`).

---

## [0.7.0]

### Added

- **Batch LLM Analysis GUI & Background Job API (`/focuses`, `/api/sync/analyze*`):** Added non-blocking `AnalysisJobService` (`POST /api/sync/analyze`, `GET /api/sync/analyze/status`, `POST /api/sync/analyze/cancel`), root `BatchAnalyzeStore`, and a **Library LLM Analysis** panel on **Research Focuses** featuring **Analyze Unanalyzed**, opt-in **Re-analyze All** with inline confirmation, a **Workers (`1–10`, default `5`)** selector, live progress/cancellation/failed-paper disclosure, and a conditional `N unanalyzed` link in Reading Queue.

### Changed

- **Batch Analysis Reliability & Rate Limiting:** Upgraded `SyncService.analyze_library()` (shared by `make analyze` and the web GUI) to pre-filter already-analyzed papers when `force=False`, reuse pre-fetched Zotero metadata, pace requests with `SlidingWindowRateLimiter` (`18 req/60s`), isolate per-paper failures, and support graceful cancellation.
- **Reading Queue Score Distribution:** Removed the separate Unread Papers KPI block and replaced the static 5-bar vertical histogram with a full-width, filter-reactive 7-bucket (`0–19`, `20–39`, `40–49`, `50–59`, `60–69`, `70–79`, `80+`) horizontal proportional stacked bar using a high-contrast alternating palette, count-only tooltips, multi-bucket toggle filtering, and a conditional `unanalyzed` link to `/focuses`.

### Fixed

- **PDF Font Decoding (`fonttools`):** Restore `"fonttools>=4.69.1"` in `pyproject.toml` and `uv.lock` so `pypdf` decodes CFF Type1 / TrueType fonts without warnings.
- **UTF-8 Surrogate Sanitization:** Add `sanitize_utf8()` in `backend/app/text_utils.py` and apply it in `ZoteroService.get_pdf_full_text()`, `LLMService._chat_json()`, and `atomic_write_text()` to repair split UTF-16 math surrogate pairs and strip unpaired surrogates (preventing `UnicodeEncodeError: surrogates not allowed` in `httpx2` JSON requests).

---

## [0.6.0]

### Added

- **Shared Paper Analysis Core:** Added `paper_evidence.py` (`PaperEvidence`, `load_library_evidence()`, `from_bib_record()`, `format_evidence_blob()`), `paper_qa.py` (`QuestionSpec`, `QuestionAnswer`, single-call `answer_paper_questions()`, `compute_questions_hash()`, quote/page cleaners), `bibliography_parser.py` (`.ris` + zero-dependency `.bib` parser, cross-linked DOI/title deduplication, missing-abstract quarantine, RIS serializer), and shared `qa_presets.json` storage + `/api/config/qa-presets` CRUD routes.
- **Claim Checker (`/claim-checker`, `POST /api/citations/check`):** Added read-only, full-PDF-required claim verification (`1–10` papers, `-3` to `+3` signed rating sorted descending, multi-section verbatim quotes) plus reusable `<app-paper-selector>`, `<app-evidence-quote>`, and `<app-question-editor>` frontend components.
- **Paper Q&A (`PaperDetail` panel, `POST /api/papers/{citekey}/ask`):** Added collapsible **Ask this Paper** panel inside `PaperDetail` supporting structured questions with controlled options, shared presets, full-text + highlights with abstract fallback, ephemeral results, and **Copy as Markdown**.
- **Scoping Review (`/scoping-review`, `/api/scoping/*`):** Added persistent SQLite WAL session store (`.scoping_reviews.db`), `.ris`/`.bib` import (`content` / `content_base64`) with auto-deduplication and missing-abstract quarantine, optional Stage A bulk coarse screening (`related`/`uncertain`/`unrelated`), Stage B 3–5 paper look-ahead Q&A queue with inline answer overrides and `Include`/`Exclude`/`Maybe` decisions, restart recovery, and wide CSV plus filtered `.ris` (`include`, `exclude`, `maybe`, `no_abstract`) exports.

### Changed

- **Config Router DI & Typing:** Inject `SettingsDep` (`get_settings()`) and use return type annotations instead of `response_model=` in `backend/app/routers/config.py`.
- **Makefile & Project Metadata:** Default `make analyze` to `WORKERS ?= 5` (safer for Purdue GenAI's 20 req/min limit), add `make check` (backend/frontend/extension lint, format, type, and syntax checks), include extension unit tests in `make test`, set a proper `pyproject.toml` description, and remove the unused `fonttools` dependency.
- **Retire Code Audit Checklist:** Remove `CODE_AUDIT.md` (and update links in `README.md` and `CLAIM_CHECKER_SPEC.md`) ahead of upcoming feature work; a fresh file-by-file inspection will follow.

### Fixed

- **Scite DOI Encoding & Fallback Shape:** Percent-encode special characters in DOIs (preserving `/`) for `SciteService` tallies and contrasting snippets requests, and include `"total": 0` in the empty-DOI `get_tallies()` fallback.
- **Research Focus Config Warning:** Log a warning when reading or parsing `research_focus.json` fails instead of silently ignoring the error.
- **Frontend Global Styles:** Consolidate duplicate `body` / `html, body` rules in `frontend/src/styles.scss` so background, color, and typography are declared once.

### Removed

- **RIS Screening CLI:** Removed `scripts/screen_ris.py`, `make screen-ris`, and the standalone file-based `RisScreeningService` runner (superseded by the `/scoping-review` web tab while retaining shared Stage A batch-screening helpers).

---

## [0.5.1]

### Changed

- **Frontend Navbar:** Shorten the navbar title to "Lit Review" and display the application version pill sourced from `frontend/package.json`.

### Fixed

- **IEEE Xplore Extension Detection:** Recognize IEEE Xplore `/document/<id>`, `/abstract/document/<id>`, and `/stamp/stamp.jsp?arnumber=<id>` URLs in the Chrome extension with CSP-safe `xplGlobal.document.metadata` parsing (`articleNumber`-checked), live DOM and cached same-origin fetch fallbacks, a bounded `MutationObserver`, and `node:test` unit tests.

---

## [0.5.0]

### Added

- **RIS Paper Screening CLI:** Added `RisScreeningService` (`backend/app/services/ris_screening_service.py`), thread-safe `SlidingWindowRateLimiter` in `LLMService`, CLI runner (`scripts/screen_ris.py`, `make screen-ris`), and offline unit tests (`backend/tests/test_ris_screening_service.py`) to screen `.ris` exports against a research theme using Purdue GenAI (`gemma4:26b-a4b`) with upfront no-abstract rejection, dynamic batch packing (`--rpm`, `--workers`, `--dry-run`, `--limit`), automatic missing-ID repair passes, JSONL checkpointing (`--resume`), and atomic `.txt` (DOI with title fallback) plus lossless `.ris` exports for `related`, `uncertain`, `unrelated`, `rejected_no_abstract`, and `failed` groups.
- **Research Focus Activation Toggle:** Added `PATCH /api/config/research-focuses/{focus_id}` and UI `mat-slide-toggle` controls to pause or reactivate research focuses without deleting them.
- **Frontend Feature Tests:** Added Vitest unit tests for `ReadingQueue`, `PaperDetail`, `ResearchFocuses`, and `CitationFinder`.

### Fixed

- **Zotero Annotations:** Pre-fetch local Zotero annotations once per batch sync/analysis run instead of per paper, and update the corresponding backend unit tests.
- **Backend Type Safety:** Resolve all 29 Pyright type errors across `SciteService`, `IndexService`, `ObsidianService`, `SyncService`, and backend unit tests (`uv run pyright` passes cleanly).
- **Citekey Collisions & Safe Filenames:** Resolve citekeys up front via `ObsidianService.resolve_citekey()` with legacy-note ownership matching, deterministic SQLite/Obsidian rebuild parity, and `:` → `-` filename sanitization for Obsidian/Dropbox compatibility.
- **Persistent Triage on Unsynced Papers:** Materialize a minimal `@citekey.md` note on the first `PATCH /bonus` or `PATCH /status` request so triage edits persist across syncs, LLM analysis, and index rebuilds.
- **Centralized Priority Scoring:** Consolidate priority scoring and cross-year legacy `relevance_score` inference (anchored on `llm_analyzed_at`) into `scoring.py`, and encapsulate `refresh_citations()` frontmatter updates (including no-DOI recency refresh) inside `ObsidianService`.
- **arXiv Paper Lookup:** Index `arxiv_id_normalized` from Zotero `doi`, `url`, `archiveID`, and `extra` (with automatic backfill for `10.48550/arXiv.*` DOIs) so `/api/papers/lookup` detects arXiv papers lacking an arXiv DOI.
- **Citation Note Parsing:** Preserve all content (including `## ` subheadings) under `## 📝 My Personal Reading Notes` in `CitationService._parse_note_sections()`.
- **Zotero Top-Level Fetching:** Switch `ZoteroService.get_read_papers()` to `/items/top` (and collection `/items/top`, forwarding `tag` in local collection queries) without the broken `itemType` negation filter, and route `SyncService.analyze_library()` through `get_read_papers(limit=10000)`.
- **Zotero Deletion Sync:** Reconcile SQLite `papers` against active top-level keys (`items/top?format=versions`) during both delta sync and full index rebuild so trashed or deleted Zotero items are pruned from the index while preserving Obsidian notes on disk.
- **Atomic File Writes & Locking:** Replace in-place writes to Obsidian notes, `research_focus.json`, and `.sync_state.json` with temp-file + `fsync` + `os.replace()` via `atomic_io.atomic_write_text()`, and serialize concurrent read-modify-write updates with per-note and focus-config locks.
- **Citation Service Wiring:** Inject shared `get_llm_service()` and `get_zotero_service()` singletons into `get_citation_service()`, add per-call `model` override support to `LLMService.chat_json()`, and guard fallback `CitationService._get_zotero()` lazy initialization with a lock.
- **Wave Pacing & Sync Guard:** Switch `CitationService` Stage 1/Stage 2 wave delays to elapsed-aware pacing via `_run_in_waves()` and add non-blocking `409 Conflict` in-flight locks to `POST /api/sync` and `POST /api/sync/citations`.
- **Batch Error Isolation:** Isolate per-paper errors in `SyncService.sync_all_changes()` (saving progress and retrying `failed_keys` on the next sync) and isolate per-batch/per-paper failures plus PDF full-text fallback warnings in `CitationService` Stage 1/Stage 2.
- **Centralized Error Mapping:** Add domain exceptions in `exceptions.py` with global FastAPI exception handlers in `main.py`, removing ad-hoc and misclassified error catches from `citations.py`, `sync.py`, and `papers.py`.
- **LLM Robustness & Service Concurrency:** Add jittered backoff retries for transient timeouts/5xx/rate-limits, balanced JSON object extraction, and string-safe rating parsing in `LLMService`; skip redundant Scite snippet fetches when using cached tallies while preserving existing contrasting sections; thread-lock `ZoteroService.refresh_connection_status()` and replace service `print()` calls with `logging`.
- **Frontend Stability & Modernization:** Set `material-symbols-outlined` globally via `MatIconRegistry`, fix ESLint/Prettier failures, guard concurrent Citation Finder runs / `has_notes` badge / `?key=` links / reactive sync reloads, fix `ReadingQueue` initial double-load and health refresh after Sync, upgrade `PaperDetail` zero-dependency Markdown rendering and reactive `itemKey` resets, add `relevance_score` to `PaperSummary`, lazy-load all routes, adopt `NgOptimizedImage`, and migrate forms to Reactive Forms.

---

## [0.4.0]

### Added

- **Citation Finder (Backend & API):** Two-stage `CitationService` and REST endpoints (`POST /api/citations/screen`, `POST /api/citations/verify`) using Purdue GenAI (`gemma4:26b-a4b`) to screen indexed Obsidian-noted papers in paced batches and verify verbatim quotes with page labels from personal notes and Zotero PDF full text.
- **Citation Finder (Frontend):** Lazy-loaded Angular UI (`/citations`) with claim screening, human-in-the-loop candidate selection and library autocomplete (`+ Add Paper from Library`), verified quote/stance cards, and accessible `@citekey` copy feedback.
- **Backend (`make analyze`):** Terminal progress output in `SyncService.analyze_paper()` logging each paper (`@citekey`, `llm_source`, and title with `flush=True`) right before sending it to Purdue GenAI.

---

## [0.3.0]

### Added

- **Deploy Pipeline:** Local release pipeline (`deploy/lit-review.service`, `deploy/lit-review.caddy`, `deploy/SERVICES.template.md`, `scripts/deploy.py`, `make deploy`) serving the compiled Angular SPA from FastAPI (`127.0.0.1:28101`) behind Caddy (`https://lit-review.localhost` and `https://api.lit-review.localhost`), with shared `LIT_REVIEW_DATA_DIR`, relative `/api` + Angular `proxy.conf.json`, and `*.localhost` Chrome extension support.

---

## [0.2.0]

### Added

- **Extension:** Local Manifest V3 Chrome extension (`extension/`) with 3-tier academic page detection (`<meta>`, JSON-LD `ScholarlyArticle`, and academic/PDF URLs), 5-state toolbar badge (`✓` Read, `IN` Unread, `NEW` Not in DB, `!` Backend unreachable, blank for general pages), toolbar popup with exact manual lookup & URL settings, and right-click context menu (**Check in Lit Review**) with Shadow-DOM toast and Chrome notification fallback.
- **Backend:** SQLite-only `GET /api/papers/ping` and `POST /api/papers/lookup` endpoints backed by normalized `doi_normalized` and `title_normalized` columns/indexes and automatic backfill in `.lit_review_index.db`.
- **Tooling:** Unified `make bump V=X.Y.Z` version helper (`scripts/bump_version.py`) and dynamic version loading from `pyproject.toml` in FastAPI.

---

## [0.1.0]

### Added

- **Backend:** FastAPI cockpit bridging Zotero Localhost/Cloud APIs, Scite.ai citation tallies, Purdue GenAI (`qwen3.8:27b`) relevance scoring and extraction, non-destructive Obsidian `@citekey.md` notes, and `.lit_review_index.db` SQLite WAL read cache.
- **Frontend:** Angular v22 + Angular Material web UI with ranked Reading Queue, Paper Detail view, inline `manual_bonus` / `status` editing, and Research Focuses management.
