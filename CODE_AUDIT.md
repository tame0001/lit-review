# Literature Review Cockpit: Code Audit and Inspection Roadmap

This file tracks the open findings from the code audit of `backend/`, `frontend/`, and `Makefile`. It has **4 phases** so you can inspect, check, and refactor the codebase one step at a time.

> [!NOTE]
> **Re-audit on 2026-11-24.** These items were confirmed fixed and removed: full-library annotation fetching, the SQL-side collection and tag filters (`json_each`), router file I/O moved into `ObsidianService`, a missing LLM key no longer crashing dependency injection, Scite contrasting snippets wired into sync, the Reading Queue auto-refresh after "Sync Now", `zotero_key` returned by the paper-detail API, the Research Focuses UI, the broken `app.spec.ts`, unused CSS, and the font mismatch.
> Items that were only partly fixed still appear below with their remaining scope. New findings are marked **🆕**.

---

## Phase 1: Backend Bugs, Performance, and Data Integrity

### 1.1 🆕 Citekey collision handling reads the *other* paper's note before disambiguating
- **Files:** [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L141-L193), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L247-L263), [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L132-L144)
- **Issue:** The disambiguation step (`{citekey}_{zotero_key}`) happens only inside `create_or_update_literature_note()`. Before that point, `sync_paper()` and `analyze_paper()` already call `get_literature_note(paper["citekey"])` and `is_llm_analyzed(citekey)` with the **base** citekey. When two papers collide, the second paper:
  - reuses the first paper's Scite tallies, `relevance_score`, and `manual_bonus` when computing its own priority, and
  - can be wrongly skipped as `skipped_already_analyzed` because the *first* paper was analyzed.
- **Fix direction:** Resolve the final citekey from `zotero_key` once, up front, in a single helper. Use it for every read and write.

### 1.2 🆕 Collision protection doesn't cover legacy notes, and SQLite and Obsidian can disagree
- **Files:** [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L135-L144), [index_service.py](file:///home/tam/github/lit-review/backend/app/services/index_service.py#L291-L300)
- **Issues:**
  1. Disambiguation only triggers when the existing note has a `zotero_key`. Notes written before this change have none, so a colliding paper still **overwrites** them silently.
  2. `rebuild_from_sources()` disambiguates by *Zotero iteration order* (the first one seen keeps the base key). `ObsidianService` disambiguates by *who owns the file*. These two rules can give the same paper different citekeys in SQLite and in Obsidian, which breaks the frontmatter merge and the `WHERE citekey = ?` updates.
- **Fix direction:** Use one deterministic rule (for example, look up the owner by `zotero_key` across existing notes) and add a one-time backfill of `zotero_key` into legacy notes.

### 1.3 🆕 Citekeys with `:` produce note filenames that Obsidian and Dropbox reject
- **Files:** [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L218-L224), [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L51-L59)
- **Issue:** The citekey regex now accepts `:` (`[A-Za-z0-9_.:+-]+`), and the citekey goes straight into the filename `@{citekey}.md`. Obsidian forbids `: * " \ / < > | ?` in note names, and the vault lives in Dropbox, which conflicts on Windows and macOS clients. `_resolve_note_path()` only blocks traversal characters.
- **Fix direction:** Keep the raw citekey in frontmatter, but map it to a filesystem-safe filename (for example, replace `:` with `-`). Look notes up by that mapped name.

### 1.4 🆕 Bonus and status set on papers *without* a note are lost on the next sync
- **Files:** [papers.py](file:///home/tam/github/lit-review/backend/app/routers/papers.py#L77-L132), [index_service.py](file:///home/tam/github/lit-review/backend/app/services/index_service.py#L262-L277), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L132-L139)
- **Issue:** For papers with no Obsidian note, `PATCH /bonus` and `PATCH /status` write **only to SQLite**. On the next sync of that paper (including the `skipped_unread` path) or an index rebuild, `build_summary_record(paper, None)` resets them to `manual_bonus=0` and `status="unread"`. The frontend now shows bonus controls for every paper, so users will hit this.
- **Fix direction:** Either create a minimal note on the first triage action, or store these overrides in a SQLite table that sync never overwrites.

### 1.5 Priority score: remaining drift and duplicated scoring logic
- **Files:** [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L393-L423), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L157-L179), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L115-L117), [llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py)
- **Remaining issues:**
  1. The "infer legacy `relevance_score`" fallback is copy-pasted in **3 places** (`ObsidianService.update_bonus`, `SyncService.sync_paper`, `SyncService.refresh_citations`).
  2. The inference recomputes recency with the *current* year, so a note written last year infers the wrong relevance once its recency bucket changes.
  3. Recency is only recomputed when a note is touched, so untouched papers keep stale scores and the ranking across papers is inconsistent.
  4. `SyncService._citation_score()` is now dead code that duplicates the formula in `LLMService.calculate_priority_score()`.
  5. `ObsidianService.update_bonus(score_fn: Any)` takes the scoring function as an untyped callback. This leaks scoring rules into the persistence layer.
- **Fix direction:** Create one `scoring.py` module that owns the formula and the legacy inference. Persistence code should store the components only.

### 1.6 Unverified Zotero `itemType` negation syntax
- **File:** [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L368-L374)
- **Issue:** The filter is now `"-attachment -note -annotation"`. It's still unconfirmed whether the Zotero Web/Local API accepts several space-separated negations. The Python post-filter keeps the results correct either way, but if the server ignores the filter, bandwidth is still wasted. `analyze_library()` also calls `_get_items_raw()` with **no** item-type filter at all.
- **Fix direction:** Check against the Zotero API docs or with a live request. Consider `/items/top`.

### 1.7 🆕 Sync never handles Zotero deletions
- **Files:** [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L312-L359), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L204-L230)
- **Issue:** Delta sync uses `?since=` for items but never queries `/deleted?since=`. Papers deleted or trashed in Zotero stay in the SQLite index (and the Reading Queue) forever. Only wiping the DB clears them.

### 1.8 🆕 Non-atomic writes to the Dropbox-backed vault
- **Files:** [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L373), [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L422), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py), [config.py](file:///home/tam/github/lit-review/backend/app/config.py#L48-L54)
- **Issue:** Notes, `research_focus.json`, and `.sync_state.json` are written in place. A crash or a concurrent Dropbox sync mid-write can truncate a note, and with it the personal notes the code promises never to lose. There is also no locking between concurrent requests, such as a bonus PATCH during a full sync.
- **Fix direction:** Write to a temp file, then `os.replace()`. Add a per-note lock if needed.

---

## Phase 2: Backend Architecture, Error Handling, and Endpoints

### 2.1 Error mapping in the sync routers is incomplete or misleading
- **File:** [sync.py](file:///home/tam/github/lit-review/backend/app/routers/sync.py)
- **Remaining issues:**
  1. `analyze_single_paper` maps **every** `RuntimeError` to 503 and **every** `ValueError` to 502. That also catches Zotero "Cloud client unavailable" errors and `ObsidianService` citekey-validation errors, which are not upstream-LLM failures.
  2. `httpx2` HTTP errors (LLM 429, timeouts, 5xx) are not caught, so they still surface as a generic 500.
  3. `POST /api/sync` and `POST /api/sync/{item_key}` have no error handling at all. A missing Zotero credential gives a 500.
- **Fix direction:** Define domain exceptions (`ZoteroUnavailable`, `LLMUnavailable`, `LLMBadResponse`, `InvalidCitekey`) and register FastAPI exception handlers.

### 2.2 LLM robustness: no retry, greedy JSON extraction
- **File:** [llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py#L95-L120)
- **Remaining issues:** There is no retry or backoff on 429 or timeouts, even though the code documents a 20 req/min limit. The `\{.*\}` fallback regex is greedy, so it can capture across several JSON-like blocks. `int(result.get("rating", 0))` raises on outputs like `"4/5"`.

### 2.3 🆕 Long-running work runs inside blocking HTTP requests
- **Files:** [sync.py](file:///home/tam/github/lit-review/backend/app/routers/sync.py), [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L204-L230)
- **Issue:** `POST /api/sync?force_full=true` and the new `POST /api/sync/citations` do one network call per paper or DOI, all inside a single request. On a large library this risks browser or proxy timeouts, gives no progress feedback, and a second click starts a duplicate run.
- **Fix direction:** Run them as background jobs with a status endpoint (or SSE progress), plus a "sync already running" guard.

### 2.4 🆕 A single failing paper aborts the whole delta sync
- **File:** [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L215-L222)
- **Issue:** `sync_all_changes()` loops over `sync_paper()` with no per-item `try/except`. One bad PDF or Scite error raises out of the loop, `_save_state()` never runs, and every later sync retries (and fails on) the same batch.

### 2.5 Encapsulation still incomplete in the sync layer
- **Files:** [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py) (`refresh_citations`), [obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py#L141)
- **Issues:**
  - `refresh_citations()` still parses and writes frontmatter directly with `md_file.write_text`, bypassing `ObsidianService`.
  - 🆕 `create_or_update_literature_note()` **mutates the caller's** `paper_metadata["citekey"]` as a hidden side effect. The sync code relies on this implicitly.

### 2.6 🆕 Contrasting snippets are re-fetched on every sync
- **File:** [sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py#L181-L185)
- **Issue:** Tallies are cached in frontmatter and reused, but `get_contrasting_snippets()` makes a fresh network call on every sync whenever `contrasting > 0`, even without `force`. Without a Scite subscription key the call always fails quietly, which wastes time on every sync.

### 2.7 🆕 Shared mutable state in singleton services
- **Files:** [zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py#L71-L91), [main.py](file:///home/tam/github/lit-review/backend/app/main.py)
- **Issue:** `ZoteroService` is an `lru_cache` singleton used from FastAPI's threadpool. `refresh_connection_status()`, called on every `/api/health` and on any local failure, mutates `is_local_available` and `active_mode` while other requests are reading them. Each health check also does a blocking 1s probe and `print`s to stdout.
- **Also:** The services still use `print()` rather than `logging` throughout.

---

## Phase 3: Frontend UX, Reactivity, and Feature Completeness

### 3.1 🆕 The Reading Queue double-loads after any sync
- **File:** [reading-queue.ts](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.ts#L53-L60)
- **Issue:** The `effect()` fires on its first run whenever `syncVersion() > 0`. After any sync, each time you navigate back to the queue, `ngOnInit()` **and** the effect both call `loadData()`, so you get duplicate HTTP requests.
- **Also:** After a sync, the header's Zotero health badge in `App` isn't refreshed.

### 3.2 `PaperDetail` markdown rendering: remaining gaps
- **Files:** [paper-detail.ts](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.ts#L293-L327)
- **Remaining issues:**
  - Highlight lines look like `🟡 *"text"* ([p. 3](zotero://…))`. Because the line starts with an emoji, `^\*(.*)\*$` doesn't match, so the **asterisks stay visible**.
  - `- **Tags/Models**: [[X]]` has the colon *outside* the bold, so the label regex misses it and the raw `**` and `[[wikilinks]]` are shown.
  - There is no inline markdown at all (italic, links, `[[wikilinks]]`, code). Multi-line paragraphs in Personal Notes are split into one `<p>` per line. A `## ` line written inside Personal Notes starts a bogus new section.
- **Fix direction:** Use a small markdown library (for example, `marked` plus sanitization) instead of a hand-rolled parser.

### 3.3 🆕 Stale `itemKey` when navigating between papers, plus a leftover fallback request
- **File:** [paper-detail.ts](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.ts#L98-L136)
- **Issues:**
  - `itemKey` is never reset when `paramMap` changes, and `loadDetail` only sets it if it's empty (`!this.itemKey()`). Moving from paper A to paper B without `?key=` keeps A's key, so **Sync** and **Analyze** act on the wrong paper.
  - The query param is read from `snapshot`, so it isn't reactive.
  - `resolveItemKey()` (fetching 500 papers) is now redundant because the backend returns `zotero_key`, but it still fires.

### 3.4 Hardcoded backend URL (carried over: in the original findings but missing from the earlier note)
- **File:** [api-client.ts](file:///home/tam/github/lit-review/frontend/src/app/core/services/api-client.ts)
- **Issue:** `baseUrl = 'http://localhost:8000/api'` is hardcoded. A dev-server `proxy.conf.json` mapping `/api` would remove the CORS preflight requests and the environment coupling.

### 3.5 🆕 Research focuses: the `active` flag can't be changed
- **Files:** [config.py](file:///home/tam/github/lit-review/backend/app/routers/config.py), [research-focuses.html](file:///home/tam/github/lit-review/frontend/src/app/features/research-focuses/research-focuses.html)
- **Issue:** Focuses have an `active` field that LLM scoring filters on (`active_only=True`), but neither the API nor the UI can toggle it. The only way to deactivate a focus is to delete it. The UI also doesn't show the active state.

### 3.6 🆕 Frontend model drift and test coverage
- **Files:** [paper.model.ts](file:///home/tam/github/lit-review/frontend/src/app/core/models/paper.model.ts), [app.spec.ts](file:///home/tam/github/lit-review/frontend/src/app/app.spec.ts)
- **Issues:**
  - `PaperSummary` (TS) lacks the new `relevance_score` field that the backend now returns.
  - The only spec is the app shell smoke test. `ReadingQueue`, `PaperDetail` (especially the markdown parser), and `ResearchFocuses` have no tests.
  - The production `ng build` needs network access for Google Fonts inlining, so it fails offline (the development build works).

### 3.7 🆕 The backend test suite touches the real system keyring
- **File:** [test_backend_audit.py](file:///home/tam/github/lit-review/backend/tests/test_backend_audit.py)
- **Issue:** `LLMService(api_key=None)` falls back to `settings.genai_api_key`, which reads the **real** keyring during tests. There's no `pytest` or dev-dependency group in `pyproject.toml`, and none of the sync flows (`sync_paper`, `analyze_paper`, the collision path in 1.1) are tested.

---

## Phase 4: File-by-File Audit Checklist (Backend + Frontend + Makefile)

Use this checklist to go through every active project file one at a time, confirm what it's responsible for, and sign it off.

### 4.1 Build and task automation
- [ ] [Makefile](file:///home/tam/github/lit-review/Makefile): `help`, `backend`, `frontend`, `dev`, `sync`, `analyze`, `citations`, `test`. Check process cleanup in `make dev` (`trap 'kill 0' SIGINT`), the hardcoded `max_workers=6` in `make analyze`, and the long inline `python -c` one-liners, which could move into a CLI module.
- [ ] [pyproject.toml](file:///home/tam/github/lit-review/pyproject.toml): placeholder description, no dev or test dependency group, no `[tool.fastapi]` entrypoint.

### 4.2 Backend (`backend/app/`)
- [ ] [config.py](file:///home/tam/github/lit-review/backend/app/config.py): keyring access, vault path, `research_focus.json` I/O (errors are silently swallowed on read).
- [ ] [main.py](file:///home/tam/github/lit-review/backend/app/main.py): app setup, CORS, routers, `/api/health`.
- [ ] [dependencies.py](file:///home/tam/github/lit-review/backend/app/dependencies.py): `lru_cache` singletons and `Annotated` aliases.
- [ ] [models/schemas.py](file:///home/tam/github/lit-review/backend/app/models/schemas.py): request and response models.
- [ ] [services/zotero_service.py](file:///home/tam/github/lit-review/backend/app/services/zotero_service.py): local and cloud dispatch, pagination, citekeys, PDF text, annotations.
- [ ] [services/scite_service.py](file:///home/tam/github/lit-review/backend/app/services/scite_service.py): tallies and snippets (the DOI isn't URL-encoded, and failures are swallowed into zero counts).
- [ ] [services/obsidian_service.py](file:///home/tam/github/lit-review/backend/app/services/obsidian_service.py): note generation, personal-note preservation, update helpers.
- [ ] [services/llm_service.py](file:///home/tam/github/lit-review/backend/app/services/llm_service.py): client, prompts, scoring formula, `run_parallel`.
- [ ] [services/index_service.py](file:///home/tam/github/lit-review/backend/app/services/index_service.py): schema and migration, upserts, rebuild.
- [ ] [services/sync_service.py](file:///home/tam/github/lit-review/backend/app/services/sync_service.py): delta sync, analyze, citation refresh.
- [ ] [routers/papers.py](file:///home/tam/github/lit-review/backend/app/routers/papers.py)
- [ ] [routers/sync.py](file:///home/tam/github/lit-review/backend/app/routers/sync.py)
- [ ] [routers/config.py](file:///home/tam/github/lit-review/backend/app/routers/config.py): uses the global `settings`, not DI.
- [ ] [tests/test_backend_audit.py](file:///home/tam/github/lit-review/backend/tests/test_backend_audit.py)

### 4.3 Frontend (`frontend/`)
- [ ] [package.json](file:///home/tam/github/lit-review/frontend/package.json) and [angular.json](file:///home/tam/github/lit-review/frontend/angular.json): no dev proxy configured.
- [ ] [index.html](file:///home/tam/github/lit-review/frontend/src/index.html) and [styles.scss](file:///home/tam/github/lit-review/frontend/src/styles.scss): two parallel token systems (`--mat-sys-*` and the custom `--bg-*`/`--text-*`), with `html, body` background set twice.
- [ ] [main.ts](file:///home/tam/github/lit-review/frontend/src/main.ts), [app.config.ts](file:///home/tam/github/lit-review/frontend/src/app/app.config.ts), [app.routes.ts](file:///home/tam/github/lit-review/frontend/src/app/app.routes.ts): routes are eagerly loaded.
- [ ] [core/models/paper.model.ts](file:///home/tam/github/lit-review/frontend/src/app/core/models/paper.model.ts)
- [ ] [core/services/api-client.ts](file:///home/tam/github/lit-review/frontend/src/app/core/services/api-client.ts)
- [ ] [app.ts](file:///home/tam/github/lit-review/frontend/src/app/app.ts), [app.html](file:///home/tam/github/lit-review/frontend/src/app/app.html), [app.scss](file:///home/tam/github/lit-review/frontend/src/app/app.scss), [app.spec.ts](file:///home/tam/github/lit-review/frontend/src/app/app.spec.ts)
- [ ] [reading-queue.ts](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.ts), [.html](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.html), [.scss](file:///home/tam/github/lit-review/frontend/src/app/features/reading-queue/reading-queue.scss): the per-component `.pill` styles are duplicated in `paper-detail.scss`, and errors from `getCollections()` are swallowed silently.
- [ ] [paper-detail.ts](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.ts), [.html](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.html), [.scss](file:///home/tam/github/lit-review/frontend/src/app/features/paper-detail/paper-detail.scss): the `paramMap` subscription is never cleaned up (minor, because the router completes it).
- [ ] [research-focuses.ts](file:///home/tam/github/lit-review/frontend/src/app/features/research-focuses/research-focuses.ts), [.html](file:///home/tam/github/lit-review/frontend/src/app/features/research-focuses/research-focuses.html), [.scss](file:///home/tam/github/lit-review/frontend/src/app/features/research-focuses/research-focuses.scss)
