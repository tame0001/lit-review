# Literature Review Cockpit: Code Audit and Inspection Roadmap

This file tracks the open findings from the code audit of `backend/`, `frontend/`, `Makefile`, and `pyproject.toml`. It has **4 phases** so you can inspect, check, and refactor the codebase one step at a time.

> [!NOTE]
> **Re-audit on 2026-12-08 (v0.4.0).** Changes since the 2026-11-24 audit:
> - **Confirmed fixed & removed:** Hardcoded frontend backend URL (`ApiClient` now uses `/api` with `frontend/proxy.conf.json`, plus optional `LIT_REVIEW_SERVE_FRONTEND` via `app.frontend()`); dev dependencies (`pyright`, `ruff`) added to `pyproject.toml`; `eslint` + `prettier` added to `frontend/`; lazy loading enabled for the new `CitationFinder` route; partial LLM rate-limit retry added in `LLMService._chat_json()`.
> - **Fixed after 2026-12-08 audit:**
>   - Bug 1.1 (broken `get_pdf_annotations` unit test and repeated full-library localhost annotation fetches during batch sync / analysis) has been resolved and removed.
>   - Bug 1.2 (29 Pyright type errors across `backend/`) has been resolved and removed (`uv run pyright` passes with 0 errors).
> - **Still open** items below have updated line numbers and scope.
> - **New findings** (marked **🆕**) cover the newly added Citation Finder (Stage 1 & Stage 2) and paper lookup/ping endpoints, plus `eslint`/`prettier` check failures.

---

## Phase 1: Backend Bugs, Performance, and Data Integrity

### 1.3 Citekey collision handling reads the *other* paper's note before disambiguating
- **Files:** [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L149-L215), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L270-L286), [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L142-L154)
- **Issue:** Disambiguation (`{citekey}_{zotero_key}`) happens only inside `create_or_update_literature_note()`. Before that point, `sync_paper()` and `analyze_paper()` already call `get_literature_note(paper["citekey"])` and `is_llm_analyzed(citekey)` with the **base** citekey. When two papers collide, the second paper:
  - reuses the first paper's Scite tallies, `relevance_score`, and `manual_bonus` when computing its own priority, and
  - can be wrongly skipped as `skipped_already_analyzed` because the *first* paper was analyzed.
- **Fix direction:** Resolve the final citekey from `zotero_key` once, up front, in a single helper. Use it for every read and write.

### 1.4 Collision protection doesn't cover legacy notes, and SQLite and Obsidian can disagree
- **Files:** [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L145-L154), [index_service.py](file:///home/tam/github/lit-review/backend/app/services/index_service.py#L498-L508)
- **Issues:**
  1. Disambiguation only triggers when the existing note has a `zotero_key`. Legacy notes written before `zotero_key` was added have none, so a colliding paper still **overwrites** them silently.
  2. `rebuild_from_sources()` disambiguates by *Zotero iteration order* (the first one seen keeps the base key). `ObsidianService` disambiguates by *who owns the file*. These two rules can give the same paper different citekeys in SQLite and in Obsidian, breaking frontmatter merges and `WHERE citekey = ?` updates.
- **Fix direction:** Use one deterministic rule (for example, look up the owner by `zotero_key` across existing notes) and add a one-time backfill of `zotero_key` into legacy notes.

### 1.5 Citekeys with `:` produce note filenames that Obsidian and Dropbox reject
- **Files:** [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L236-L244), [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L53-L65)
- **Issue:** `_extract_citekey()` accepts `:` (`[A-Za-z0-9_.:+-]+`), and the citekey goes straight into the filename `@{citekey}.md`. Obsidian forbids `: * " \ / < > | ?` in note names, and the vault lives in Dropbox, which conflicts on Windows and macOS clients. `_resolve_note_path()` only blocks traversal characters.
- **Fix direction:** Keep the raw citekey in frontmatter, but map it to a filesystem-safe filename (for example, replace `:` with `-`). Look notes up by that mapped name.

### 1.6 Bonus and status set on papers *without* a note are lost on the next sync
- **Files:** [papers.py](file:///home/tam/github/lit-review/backend/app/routers/papers.py#L111-L170), [index_service.py](file:///home/tam/github/lit-review/backend/app/services/index_service.py#L466-L482), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L140-L147)
- **Issue:** For papers with no Obsidian note, `PATCH /bonus` and `PATCH /status` write **only to SQLite**. On the next sync of that paper (including the `skipped_unread` path) or an index rebuild, `build_summary_record(paper, None)` resets them to `manual_bonus=0` and `status="unread"`. The frontend shows bonus controls for every paper, so users can hit this easily.
- **Fix direction:** Either create a minimal note on the first triage action, or store these overrides in a SQLite table that sync never overwrites.

### 1.7 Priority score: remaining drift and duplicated scoring logic
- **Files:** [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L419-L460), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L123-L125), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L168-L200), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L436-L459), [llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py#L213-L246)
- **Remaining issues:**
  1. The "infer legacy `relevance_score`" fallback is copy-pasted in **3 places** (`ObsidianService.update_bonus`, `SyncService.sync_paper`, `SyncService.refresh_citations`).
  2. The inference recomputes recency with the *current* year, so a note written last year infers the wrong relevance once its recency bucket changes.
  3. Recency is only recomputed when a note is touched, so untouched papers keep stale scores and the ranking across papers drifts over time.
  4. `SyncService._citation_score()` is dead code duplicating `LLMService.calculate_priority_score()`.
  5. `ObsidianService.update_bonus(score_fn: Any)` takes the scoring function as an untyped callback, leaking scoring rules into the persistence layer.
- **Fix direction:** Create one `scoring.py` module that owns the formula and legacy inference; persistence code should store components only.

### 1.8 🆕 `IndexService.lookup_paper()` misses arXiv papers stored via URL or `extra`
- **Files:** [index_service.py](file:///home/tam/github/lit-review/backend/app/services/index_service.py#L287-L346), [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L280-L306)
- **Issue:** `lookup_paper(arxiv_id=...)` only queries `doi_normalized = "10.48550/arxiv.{id}"`. Zotero items saved from arXiv often store the arXiv link in `url` (which isn't stored in the SQLite `papers` table) or `arXiv:...` in `extra` without a `10.48550/arXiv.*` DOI, so those papers are missed. There are also no unit tests for `lookup_paper`, `ping_papers`, or the DOI/arXiv/title normalizers.
- **Fix direction:** Store `url` or a derived `arxiv_id_normalized` column in SQLite (populated from DOI, `url`, or `extra`), and add unit tests for `lookup_paper` and normalizers.

### 1.9 🆕 `CitationService._parse_note_sections()` drops personal notes under `## ` subheadings
- **File:** [citation_service.py](file:///home/tam/github/lit-review/backend/app/services/citation_service.py#L61-L121)
- **Issue:** While parsing an Obsidian note, any line starting with `## ` switches `current_heading`. Since `## 📝 My Personal Reading Notes` is always the final section, if a user writes a `## ` heading inside their personal notes, everything after it is excluded from `personal_notes` during both Stage 1 screening and Stage 2 verification.
- **Fix direction:** Once `ObsidianService.PERSONAL_NOTES_HEADER` is encountered, treat all remaining lines in the file as `personal_notes`.

### 1.10 Unverified Zotero `itemType` negation syntax & unfiltered `analyze_library()`
- **Files:** [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L417-L441), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L392-L397)
- **Issue:** `get_read_papers()` passes `"itemType": "-attachment -note -annotation"`, which is unverified against Zotero's Web/Local API syntax (the Python post-filter masks wasted bandwidth if ignored). `analyze_library()` calls `self.zot._get_items_raw()` with no `itemType` filter at all, pulling every attachment/annotation/note in the library.
- **Fix direction:** Verify against Zotero API docs or a live request, and consider `/items/top` for both methods.

### 1.11 Sync never handles Zotero deletions
- **Files:** [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L357-L415), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L225-L251)
- **Issue:** Delta sync uses `?since=` for items but never queries `/deleted?since=`. Papers deleted or trashed in Zotero stay in the SQLite index (and the Reading Queue / Citation Finder) forever until the DB is wiped.

### 1.12 Non-atomic writes to the Dropbox-backed vault and state files
- **Files:** [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L399), [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L459), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L61-L62), [config.py](file:///home/tam/github/lit-review/backend/app/config.py#L48-L56)
- **Issue:** Notes, `research_focus.json`, and `.sync_state.json` are overwritten in place. A crash or concurrent Dropbox sync mid-write can truncate a note and lose personal notes. There is also no locking between concurrent requests (e.g., a bonus PATCH during a full sync).
- **Fix direction:** Write to a temp file in the same directory, then `os.replace()`, and add a per-note lock if needed.

---

## Phase 2: Backend Architecture, Error Handling, and Endpoints

### 2.1 🆕 Citation Finder service wiring: duplicate `ZoteroService` and split LLM rate-limit semaphores
- **Files:** [dependencies.py](file:///home/tam/github/lit-review/backend/app/dependencies.py#L45-L55), [citation_service.py](file:///home/tam/github/lit-review/backend/app/services/citation_service.py#L42-L58)
- **Issues:**
  1. `get_citation_service()` omits `zotero_service=get_zotero_service()`. When Stage 2 runs, `CitationService._get_zotero()` creates a **second** `ZoteroService` instance (duplicate `httpx2.Client`, duplicate `cloud_client`, duplicate localhost probe, and an unsynchronized lazy-init race on `self._zot is None`).
  2. `CitationService` constructs its own `LLMService(model="gemma4:26b-a4b")` separate from `get_llm_service()` (`qwen3.8:27b`), so each has an independent concurrency semaphore. Concurrent citation runs and paper analysis can together exceed the 10-worker / 20 req/min Purdue GenAI limit (`AGENTS.md` Invariant #6).
- **Fix direction:** Inject `get_zotero_service()` in `get_citation_service()`, and share a single concurrency semaphore / rate limiter across `LLMService` instances (or pass a per-call `model` override to a shared `LLMService`).

### 2.2 🆕 Long-running blocking HTTP requests & wave `time.sleep(60)` in Citation Finder and Sync
- **Files:** [citations.py](file:///home/tam/github/lit-review/backend/app/routers/citations.py#L43-L72), [citation_service.py](file:///home/tam/github/lit-review/backend/app/services/citation_service.py#L331-L341), [citation_service.py](file:///home/tam/github/lit-review/backend/app/services/citation_service.py#L600-L610), [sync.py](file:///home/tam/github/lit-review/backend/app/routers/sync.py#L16-L31)
- **Issue:** `POST /api/citations/screen`, `POST /api/citations/verify`, `POST /api/sync?force_full=true`, and `POST /api/sync/citations` all execute multi-minute workloads synchronously inside a single HTTP request. Stage 1 and Stage 2 explicitly call `time.sleep(60.0)` between every wave of 18 requests—holding a FastAPI worker thread open for several minutes with no progress feedback, cancellation, or duplicate-run guard, and risking browser/Caddy timeouts.
- **Fix direction:** Stream progress via FastAPI SSE (`EventSourceResponse`) or run as background jobs with a status endpoint and in-flight guard.

### 2.3 🆕 Single failure aborts whole batch in delta sync, Stage 1 screening, and Stage 2 verification
- **Files:** [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L236-L243), [citation_service.py](file:///home/tam/github/lit-review/backend/app/services/citation_service.py#L333-L338), [citation_service.py](file:///home/tam/github/lit-review/backend/app/services/citation_service.py#L602-L607)
- **Issues:**
  - `sync_all_changes()` loops over `sync_paper()` with no per-item `try/except`: one bad paper aborts the sync, `_save_state()` never runs, and every subsequent sync retries the same failing batch.
  - `screen_citations()` and `verify_citations()` run via `llm.run_parallel()` where `future.result()` re-raises the first error: if 1 of 20 selected papers returns malformed JSON or times out, all 19 completed results are discarded.
  - Meanwhile, `_verify_single_paper()` (`citation_service.py:422-423`) silently swallows all Zotero/PDF exceptions (`except Exception: full_text = None`) without logging or surfacing a warning.
- **Fix direction:** Collect per-item/per-batch errors and return partial results + warnings/errors instead of aborting everything; log PDF fetch failures explicitly.

### 2.4 Error mapping in `sync.py` and `citations.py` routers is incomplete or misleading
- **Files:** [sync.py](file:///home/tam/github/lit-review/backend/app/routers/sync.py#L16-L62), [citations.py](file:///home/tam/github/lit-review/backend/app/routers/citations.py#L17-L40)
- **Issues:**
  1. Both `analyze_single_paper` and `_map_citation_error` map **every** `RuntimeError` to 503 and **every** `ValueError` to 502. That catches Zotero errors and `ObsidianService` citekey-validation errors as upstream-LLM failures.
  2. `_map_citation_error` catches bare `Exception` and converts it to `HTTPException(500, detail=str(exc))`, swallowing stack traces from server logs and leaking internal exception text.
  3. `sync.py` does not catch `httpx2` timeouts or HTTP status errors (unlike `citations.py`), and `POST /api/sync` / `POST /api/sync/{item_key}` have no error mapping at all.
- **Fix direction:** Define domain exceptions (`ZoteroUnavailable`, `LLMUnavailable`, `LLMBadResponse`, `InvalidCitekey`) and register FastAPI exception handlers once in `main.py`.

### 2.5 LLM robustness: partial retry, thundering herd, greedy JSON extraction, inconsistent score parsing
- **File:** [llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py#L100-L140), [llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py#L205), [llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py#L332)
- **Remaining issues:**
  - Rate-limit retries (`attempt < 2`, `time.sleep(20.0)`) exist now for HTTP 429 and HTTP 400 `"rate limit"`, but there is still no retry on transient timeouts or 5xx errors, and no jitter/backoff (10 parallel workers waking simultaneously after 20s create a thundering herd).
  - The `\{.*\}` fallback regex (`L133`) is greedy and can span multiple JSON-like blocks.
  - `score_paper_relevance` (`L205`) and `analyze_paper_content` (`L332`) still call raw `int(result.get("rating", 0))`, which fails on strings like `"4/5"`—even though `CitationService._parse_score()` already solved this cleanly.

### 2.6 Encapsulation still incomplete in the sync layer
- **Files:** [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L409-L473), [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L151)
- **Issues:**
  - `refresh_citations()` still parses and writes frontmatter directly with `md_file.write_text`, bypassing `ObsidianService`.
  - `create_or_update_literature_note()` mutates the caller's `paper_metadata["citekey"]` as a hidden side effect that `sync_service.py` implicitly relies on.

### 2.7 Contrasting snippets are re-fetched on every sync
- **File:** [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L202-L206), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L350-L354)
- **Issue:** Tallies are cached in frontmatter and reused, but `get_contrasting_snippets()` makes a fresh network call on every sync whenever `contrasting > 0`, even without `force`. Without a Scite subscription key, the call always fails quietly, wasting time on every sync.

### 2.8 Shared mutable state in singleton services & `print()` logging
- **Files:** [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L73-L97), [main.py](file:///home/tam/github/lit-review/backend/app/main.py#L54-L64)
- **Issue:** `ZoteroService` is an `lru_cache` singleton used from FastAPI's threadpool. `refresh_connection_status()` (called on every `/api/health` and on local failures) mutates `is_local_available` and `active_mode` concurrently while other threads read them. Services use `print()` instead of Python's `logging` module throughout.

---

## Phase 3: Frontend UX, Reactivity, and Feature Completeness

### 3.1 🆕 Broken Material icons in Citation Finder (missing `fontSet`)
- **Files:** [citation-finder.html](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.html#L46), [citation-finder.html](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.html#L207), [citation-finder.html](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.html#L284), [index.html](file:///home/tam/github/lit-review/frontend/src/index.html#L15-L18)
- **Issue:** `index.html` loads only `Material Symbols Outlined` (not legacy `Material Icons`). Every other component sets `fontSet="material-symbols-outlined"` on `<mat-icon>`, but `citation-finder.html` omits it on `search`, `fact_check`, and `content_copy`, so those icons render as raw ligature text instead of glyphs.
- **Fix direction:** Register `'material-symbols-outlined'` globally via `MatIconRegistry.setDefaultFontSetClass` (in `app.config.ts`) or add `fontSet="material-symbols-outlined"` to the three icons.

### 3.2 🆕 Frontend lint & formatting checks currently fail
- **Files:** [paper-detail.ts](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.ts#L120), [reading-queue.ts](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.ts#L176)
- **Issues:**
  1. `npm run lint` fails with 2 `@typescript-eslint/no-empty-function` errors (`error: () => {}` in `paper-detail.ts:120` and `reading-queue.ts:176`).
  2. `npm run format:check` fails on 6 files (`app.config.ts`, `main.ts`, `paper-detail.html`, `paper-detail.ts`, `reading-queue.html`, `reading-queue.ts`).

### 3.3 🆕 Citation Finder UX & state bugs
- **Files:** [citation-finder.ts](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.ts#L100-L231), [citation-finder.html](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.html#L163-L168), [citation-finder.html](file:///home/tam/github/lit-review/frontend/src/app/features/citation-finder/citation-finder.html#L262-L267)
- **Issues:**
  1. **Misleading "Has Notes" badge on manually added papers (`L184`):** `onAddPaperSelected()` sets `has_notes: paper.has_obsidian_note`, whereas Stage 1 defines `has_notes` as having actual user highlights or personal notes. Papers with only an LLM-generated note get falsely tagged `"Has Notes"`.
  2. **Concurrent Screen + Verify allowed (`L120`, `L206`):** `screenLibrary()` doesn't check `isVerifying()`, and `verifySelected()` doesn't check `isScreening()`, so a user can trigger both simultaneously; a late screening response can overwrite candidates mid-verification.
  3. **Links to `/papers/:citekey` omit `?key=` (`L165`, `L264`):** Opening a paper in a new tab without `?key=` falls back to `PaperDetail`'s 500-paper `resolveItemKey()` scan, which fails for papers ranked below #500 that have no Obsidian note yet.
  4. **Preloaded library autocomplete (`L101`)** is capped at `limit: 2000` and doesn't react to `api.syncVersion()` after a global Sync.

### 3.4 The Reading Queue double-loads after any sync
- **File:** [reading-queue.ts](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.ts#L53-L60)
- **Issue:** The `effect()` fires on its initial run whenever `syncVersion() > 0`. After any sync, navigating back to the queue causes both `ngOnInit()` and the effect to call `loadData()`, firing duplicate HTTP requests.
- **Also:** After a sync, the header's Zotero health badge in `App` isn't refreshed, and the fallback error text at `reading-queue.ts:187` still hardcodes `(http://localhost:8000)`.

### 3.5 `PaperDetail` markdown rendering: remaining gaps
- **File:** [paper-detail.ts](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.ts#L246-L327)
- **Remaining issues:**
  - Highlight lines look like `🟡 *"text"* ([p. 3](zotero://…))`. Because the line starts with an emoji, `^\*(.*)\*$` doesn't match, so the **asterisks stay visible**.
  - `- **Tags/Models**: [[X]]` has the colon *outside* the bold, so the label regex misses it and raw `**` and `[[wikilinks]]` are shown.
  - No inline markdown (italic, links, `[[wikilinks]]`, code); multi-line paragraphs in Personal Notes split into one `<p>` per line; a `## ` heading inside Personal Notes starts a bogus new section.
- **Fix direction:** Use a small markdown library (e.g., `marked` plus sanitization) instead of a hand-rolled parser.

### 3.6 Stale `itemKey` when navigating between papers, plus a leftover fallback request
- **File:** [paper-detail.ts](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.ts#L98-L146)
- **Issues:**
  - `itemKey` is never reset when `paramMap` changes, and `loadDetail()` only sets it if empty (`!this.itemKey()`). Moving from paper A to paper B without `?key=` keeps A's key, so **Sync** and **Analyze** act on the wrong paper.
  - Query param `key` is read from `snapshot`, so it isn't reactive.
  - `resolveItemKey()` (fetching 500 papers) is redundant when a note exists (since `PaperDetailResponse` returns `zotero_key`), yet it still fires on every load without `?key=`.

### 3.7 Research focuses: the `active` flag can't be toggled
- **Files:** [config.py](file:///home/tam/github/lit-review/backend/app/routers/config.py), [research-focuses.html](file:///home/tam/github/lit-review/frontend/src/app/features/research-focuses/research-focuses.html)
- **Issue:** Focuses have an `active` field that LLM scoring filters on (`active_only=True`), but neither the API nor the UI can toggle it. The only way to deactivate a focus is to delete it, and the UI doesn't show the active state.

### 3.8 Frontend model drift, Angular v22 guideline drift, and test coverage
- **Files:** [paper.model.ts](file:///home/tam/github/lit-review/frontend/src/app/core/models/paper.model.ts#L1-L21), [app.routes.ts](file:///home/tam/github/lit-review/frontend/src/app/app.routes.ts#L6-L17), [app.html](file:///home/tam/github/lit-review/frontend/src/app/app.html#L5), [app.spec.ts](file:///home/tam/github/lit-review/frontend/src/app/app.spec.ts)
- **Issues:**
  - `PaperSummary` (TS) lacks the `relevance_score` field that the backend returns.
  - Only `CitationFinder` is lazy-loaded in `app.routes.ts`; `ReadingQueue`, `ResearchFocuses`, and `PaperDetail` are still eagerly loaded (contrary to `frontend/AGENTS.md`).
  - `app.html:5` uses plain `<img src="logo.png">` instead of `NgOptimizedImage`, and forms use `FormsModule`/`ngModel` instead of Signal Forms or Reactive Forms (`frontend/AGENTS.md`).
  - Only `app.spec.ts` exists (2 smoke tests); `ReadingQueue`, `PaperDetail`, `ResearchFocuses`, and `CitationFinder` have no unit tests.
  - Production `ng build` requires network access for Google Fonts inlining, so it fails offline (the development build succeeds).

### 3.9 Backend test suite touches the real system keyring & misses sync/lookup coverage
- **Files:** [test_backend_audit.py](file:///home/tam/github/lit-review/backend/tests/test_backend_audit.py#L152), [test_citation_service.py](file:///home/tam/github/lit-review/backend/tests/test_citation_service.py)
- **Issue:** `LLMService(api_key=None)` in `test_backend_audit.py:152` falls back to `settings.genai_api_key`, reading the **real** system keyring during tests. `test_citation_service.py` has solid coverage for Stage 1, Stage 2, and the citations router, but `sync_paper`, `analyze_paper`, `lookup_paper`, and the citekey collision path (1.3) still have no tests.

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
- [ ] [services/llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py): client, rate-limit retry, prompts, scoring formula, `run_parallel`.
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
