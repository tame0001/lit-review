# Research Analysis Workflows Spec (Claim Checker, Paper Q&A, and Scoping Review)

> **Status:** Planned — ready to implement backend-first (post-v0.4.0 audit fixes are complete, reusing domain exceptions, hardened `LLMService` retries, `SlidingWindowRateLimiter`, JSON extraction, `CitationService._run_in_waves`, atomic file writes, and Angular/Material conventions). This unified spec minimizes code overlap across **Claim Checker**, **Paper Q&A**, and **Scoping Review**, and replaces `scripts/screen_ris.py` once the web Scoping Review tab is verified.

---

## 1. Overview & Workflow Comparison

All three new features (plus the existing Citation Finder Stage 2) analyze papers against user input using **Purdue GenAI (`gemma4:26b-a4b`)** and share the same core evidence and Q&A primitives while preserving distinct prompts, guardrails, and persistence models.

| Workflow | Entry Point | Input Scope | `Read` Guardrail | Evidence Policy | Output & Persistence | Concurrency / Rate Control |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| **Citation Finder Stage 2** *(existing, untouched)* | `/citations` · `POST /api/citations/verify` | 1–N library papers + draft claim | No | Notes + PDF full text; falls back to notes → abstract | Stance (`supporting`/`contrasting`/`context`/`weak`) + quotes; **ephemeral** | `_run_in_waves` (`<= 10` workers) |
| **1. Claim Checker** | `/claim-checker` · `POST /api/citations/check` | 1–10 selected library papers + draft claim | **Yes** (`status == "read"`) | Highlights/notes + **full PDF required** (`>= 500` chars); skip if missing | Signed `-3..+3` verdict + reasoning + multi-section quotes; **ephemeral** | `_run_in_waves` (`<= 10` workers) |
| **2. Paper Q&A** | `PaperDetail` section · `POST /api/papers/{citekey}/ask` | 1 library paper + 1–15 structured questions | No | Highlights/notes + full PDF; falls back to abstract / LLM summary | Per-question answer, status, quote, page, source; **ephemeral + Copy Markdown** | 1 LLM call per paper (all questions batched) |
| **3. Scoping Review** | `/scoping-review` · `/api/scoping/*` | `.ris` or `.bib` upload (50–1,000+ papers) + optional screening theme + structured questions | No (external bibliography) | Title + abstract (`evidence_source = "abstract"`); missing abstracts auto-quarantined | **Stage A:** bulk coarse screen (`related`/`uncertain`/`unrelated`)<br>**Stage B:** 3–5 paper look-ahead Q&A + human `include`/`exclude`/`maybe` + wide CSV & filtered `.ris` exports; **persisted in `.scoping_reviews.db`** | Shared `SlidingWindowRateLimiter` (Stage A: batch ~30; Stage B: `ThreadPoolExecutor(max_workers=3)` look-ahead) |

**Shared across Paper Q&A and Scoping Review:** Reusable question sets saved in `DATA_DIR / "qa_presets.json"` (never modifying Obsidian reading notes).

---

## 2. Unified Backend Architecture & Module Map

```mermaid
flowchart LR
    subgraph Sources["Inputs & Storage"]
        Zot["Zotero + Obsidian\n(Library Papers)"]
        Bib["Uploaded .ris / .bib\n(Scoping Imports)"]
        Presets["qa_presets.json\n(Shared Question Sets)"]
        ScopingDB[(".scoping_reviews.db\n(SQLite WAL)")]
    end

    subgraph Core["Shared Backend Core"]
        Evidence["paper_evidence.py\n(PaperEvidence loader & blob formatter)"]
        BibParser["bibliography_parser.py\n(.ris + .bib parser, dedupe, RIS serializer)"]
        QA["paper_qa.py\n(Pure QuestionSpec, prompt builder, JSON parser, quote cleaner)"]
        LLM["LLMService\n(chat_json + SlidingWindowRateLimiter)"]
    end

    subgraph Workflows["Feature Services & Routers"]
        CitSvc["citation_service.py\n(/verify, /check, /ask)"]
        ScopeSvc["scoping_service.py\n(Stage A + Stage B look-ahead + exports)"]
    end

    Zot --> Evidence
    Bib --> BibParser
    BibParser --> Evidence
    BibParser --> ScopingDB
    Presets --> CitSvc
    Presets --> ScopeSvc
    Evidence --> CitSvc
    Evidence --> ScopeSvc
    QA --> CitSvc
    QA --> ScopeSvc
    LLM --> CitSvc
    LLM --> ScopeSvc
    ScopeSvc <--> ScopingDB
```

### Proposed Module Layout

```text
backend/app/
├── models/
│   └── schemas.py                 # QuestionSpec, QuestionAnswer, QaPreset*, ClaimCheck*, PaperAsk*, Scoping*
├── services/
│   ├── paper_evidence.py          # NEW: PaperEvidence dataclass + load_library_evidence() + from_bib_record()
│   ├── paper_qa.py                # NEW: Pure Q&A prompt builder, JSON parser, hash helper, quote/page cleaner
│   ├── bibliography_parser.py     # NEW: .ris (moved/re-exported from ris_screening_service) + .bib parser, dedupe, RIS serializer
│   ├── citation_service.py        # UPDATE: refactor _verify_single_paper() to paper_evidence; add check_claim() & ask_paper()
│   ├── ris_screening_service.py   # UPDATE: re-export .ris parser from bibliography_parser.py (retired in Phase D3)
│   └── scoping_service.py         # NEW: .scoping_reviews.db, Stage A coarse screen, Stage B look-ahead worker, CSV/RIS export
├── config.py                      # UPDATE: qa_presets.json read/write (atomic_write_text + _presets_lock)
└── routers/
    ├── config.py                  # UPDATE: GET / POST / DELETE /api/config/qa-presets
    ├── citations.py               # UPDATE: add POST /api/citations/check (leave /screen & /verify untouched)
    ├── papers.py                  # UPDATE: add POST /api/papers/{citekey}/ask
    └── scoping.py                 # NEW: /api/scoping/* (upload, sessions, screen, queue, decide, rerun, exports)

frontend/src/app/
├── shared/
│   ├── paper-selector/            # NEW: reusable searchable library paper picker (shared by Claim Checker, etc.)
│   ├── evidence-quote/            # NEW: reusable verbatim quote + page + source pill component
│   └── question-editor/           # NEW: reusable structured QuestionSpec editor + preset picker
└── features/
    ├── claim-checker/             # NEW: /claim-checker tab
    ├── paper-detail/              # UPDATE: on-demand "Ask this Paper" panel (ephemeral + Copy Markdown)
    └── scoping-review/            # NEW: /scoping-review tab (upload, Stage A progress, Stage B review queue, exports)
```

---

## 3. Shared Core Contracts (Minimizing Overlap)

### 3.1 `backend/app/services/paper_evidence.py`

Extracts the note/highlight/PDF loading currently embedded inside `CitationService._verify_single_paper()` into a single reusable module with zero behavior change for `/verify`.

- **`PaperEvidence` dataclass:**
  - `key: str | None`, `citekey: str | None`, `title: str`, `authors: list[str]`, `year: int | None`
  - `personal_notes: str`, `highlights: str`, `abstract: str`, `llm_analysis: str`, `full_text: str | None`
  - `has_notes: bool`, `has_full_text: bool`, `pdf_truncated: bool`
  - `evidence_source: Literal["full-text", "my-notes", "abstract", "neither"]`
  - `warnings: list[str]`
- **`load_library_evidence(paper, obs, zot, *, require_full_text: bool, max_chars: int = 150_000) -> PaperEvidence`:**
  - Reads Obsidian note via `obs.get_literature_note(citekey)` and parses sections (`personal_notes`, `highlights`, `abstract`, `llm_analysis`), stripping HTML comments and simplifying `zotero://` links.
  - Fetches PDF full text via `zot.get_pdf_full_text(paper_key, max_chars=max_chars)` and logs/records warnings on failure instead of swallowing exceptions.
  - Marks `has_full_text = bool(full_text and len(full_text.strip()) >= 500)`.
  - Calls `LLMService._prepare_paper_text(full_text, max_chars=max_chars)` and records `pdf_truncated = True` when trailing References stripping or character truncation cuts the body.
  - Resolves `evidence_source`: `"full-text"` if `has_full_text`, else `"my-notes"` if `has_notes`, else `"abstract"` if `llm_analysis` or `abstract`, else `"neither"`.
  - When `require_full_text=True` and `not has_full_text`, callers (Claim Checker) skip the paper without invoking the LLM.
- **`PaperEvidence.from_bib_record(record) -> PaperEvidence`:**
  - Constructs the exact same dataclass from a `.ris`/`.bib` record (`evidence_source = "abstract"` when abstract is valid, else `"neither"`).
- **`format_evidence_blob(evidence: PaperEvidence) -> str`:**
  - Shared prompt section builder formatting `[USER NOTES & HIGHLIGHTS — PRIORITIZE]`, `[FULL-TEXT PDF PAGES]`, `[LLM SUMMARY]`, and `[ABSTRACT]` consistently across all workflows.

### 3.2 `backend/app/services/paper_qa.py`

Pure module (zero SQLite, Zotero, or file I/O) shared by **Paper Q&A** and **Scoping Review**, plus shared quote/page sanitization reused by **Citation Verifier** and **Claim Checker**.

- **Input model — `QuestionSpec`:**
  ```python
  class QuestionSpec(BaseModel):
      id: str | None = None          # auto-assigned "q1", "q2", ... if omitted
      question: str = Field(min_length=3)
      options: list[str] = Field(default_factory=list)  # optional controlled answers
      allow_other: bool = True       # when options are set, allow concise "Other: ..."
      multi_select: bool = False     # allow multiple selected options
      guidance: str = ""             # optional hint, e.g. "Return an integer count if reported"
  ```
  - When `options` is empty, the prompt asks for a concise factual answer.
  - When `options` is non-empty, the prompt constrains choices to the provided labels (plus `"Other: ..."` only when `allow_other=True`, and `"Not reported"` when absent).
- **Output model — `QuestionAnswer`:**
  ```python
  class QuestionAnswer(BaseModel):
      question_id: str
      question: str
      answer: str
      selected_options: list[str] = Field(default_factory=list)
      status: Literal["found", "partial", "not_reported"]
      quote: str | None = None
      page: str | None = None        # normalized plain "p. N" without links
      source: Literal["full-text", "my-notes", "abstract"]
  ```
- **Hallucination guardrail:** Prompt explicitly requires `status: "not_reported"`, `answer: "Not reported"`, and `quote: null` whenever the provided evidence does not report the fact (especially important for abstract-only Scoping Review records).
- **Single call per paper:** `answer_paper_questions(llm, evidence, questions, *, model=DEFAULT_MODEL) -> list[QuestionAnswer]` sends all `1..15` questions in one `llm.chat_json()` call so a 5-question check costs 1 request under Purdue GenAI's 20 req/min limit.
- **Helpers:**
  - `compute_questions_hash(questions: list[QuestionSpec]) -> str` — canonical SHA-256 hash used by Scoping Review to invalidate stale unreviewed prefetches when questions change mid-session.
  - `normalize_page_label(raw)` — moves `CitationService._normalize_page_label()` here.
  - `sanitize_quote_text(raw)` — strips `zotero://` URLs and Markdown link wrappers consistently.

### 3.3 Shared Question Presets (`DATA_DIR / "qa_presets.json"`)

Follows the same pattern as `research_focus.json`:
- Managed in `backend/app/config.py` using `atomic_write_text()` and a dedicated `threading.Lock` (`_presets_lock`).
- Exposed in `backend/app/routers/config.py` using `SettingsDep` and return type annotations:
  - `GET /api/config/qa-presets`
  - `POST /api/config/qa-presets` (create/update by slugified ID)
  - `DELETE /api/config/qa-presets/{preset_id}`
- Schema: `QaPresetItem { id, name, description, questions: list[QuestionSpec] }`, `QaPresetListResponse { presets, updated_at }`.
- Example presets users can create: *Literature Review Check* (study type, # reviewed studies, time span, databases), *Empirical Study Check* (sample size, participant population, methodology, primary metric).

### 3.4 `backend/app/services/bibliography_parser.py`

Pure module for external `.ris` and `.bib` files (zero network/DB dependencies):
- **`.ris` parsing:** Moves/re-exports the battle-tested parser from `ris_screening_service.py` (CP1252 fallback, multiline tags, HTML stripping, DOI extraction across fallback tags, placeholder abstract detection, preserving lossless `raw_ris`).
- **`.bib` parsing:** Zero-dependency brace/quote-depth BibTeX parser extracting entry type, citekey, `title`, `abstract`, `doi`, `author` list, and `year`, normalizing LaTeX/brace wrappers and HTML entities.
- **Import-time deduplication (`dedupe_records(records)`):**
  - Primary key: `normalize_doi(record.doi)` when present.
  - Secondary key: `normalize_title(record.title)` (plus year check only when titles are extremely short/generic, if needed).
  - When duplicates collide, keeps the record with a valid abstract (and then DOI, then longer abstract) and records duplicate count in import stats.
- **Missing-abstract quarantine:** Records failing `_is_valid_abstract()` are flagged `is_no_abstract = True` and separated from the LLM queue without being silently dropped.
- **RIS serialization (`serialize_to_ris(record) -> str`):** Returns `raw_ris` verbatim for `.ris` imports, and synthesizes clean standard RIS (`TY  - JOUR`, `TI`, `AU`, `PY`, `DO`, `AB`, `ER  - `) for `.bib` imports so Zotero can import any filtered `.ris` export cleanly.

---

## 4. Feature 1 — Claim Checker (`/claim-checker`, `POST /api/citations/check`)

Citation Finder (`/citations`) helps discover unread or candidate papers matching a theme and stays untouched. **Claim Checker** (`/claim-checker`) is the reverse workflow for double-checking citations in active writing:

- **Input:** User enters a draft claim or argument and manually selects **1–10** specific papers (typically **1–3**) from a filterable list of papers they have already read.
- **Process:** For each selected paper independently (1 paper per LLM call via `_run_in_waves`, `<= 10` workers), the backend loads evidence via `paper_evidence.load_library_evidence(..., require_full_text=True, max_chars=150_000)` and asks `gemma4:26b-a4b` whether and why the paper supports or contradicts the claim.
- **Output:** One individual verdict card per paper with a signed **`-3` to `+3`** rating, reasoning summary, and up to 6 verbatim excerpts across sections with plain page numbers.

### Guardrails (Enforced on Both Frontend & Backend)

1. **Read-Only Papers (`status == "read"`):**
   - Research ethics rule: papers must be read before being verified for citation.
   - Frontend loads only `status === 'read'` papers into the selector.
   - Backend enforces `paper.get("status") == "read"` in `CitationService.check_claim()`; any unread paper key/citekey is rejected into `unread_rejected` and **never** sent to the LLM.
2. **Full-Text PDF Required:**
   - Missing or unreadable PDF text indicates the paper is unavailable for full-text verification.
   - If Zotero returns no PDF or `< 500` extracted characters (`not evidence.has_full_text`), backend **skips** the paper (no fallback to abstract/notes-only), records it in `skipped_no_pdf` + `warnings`, and **never** sends it to the LLM.
3. **Request Cap:**
   - Hard backend limit of `1–10` `paper_keys` per request (`max_length=10`).
   - UI displays a gentle hint that `1–5` papers (mostly `1–3`) is expected.

### Rating Scale (`-3` to `+3`)

LLM returns an integer rating in `[-3, 3]`; backend deterministically maps the rating to a canonical `rating_label`:

| Score | Label | Meaning |
| :---: | :--- | :--- |
| **`+3`** | `Strongly Supports` | Direct, explicit primary evidence confirming the claim |
| **`+2`** | `Moderately Supports` | Supports the claim meaningfully or with stated conditions |
| **`+1`** | `Weakly Supports` | Indirect or tangential support / useful partial context |
| **`0`** | `Neutral / Unrelated` | Does not address the claim or balances both sides |
| **`-1`** | `Slightly Contradicts` | Raises minor caveats or edge-case tension |
| **`-2`** | `Moderately Contradicts` | Conflicts with important aspects of the claim |
| **`-3`** | `Strongly Contradicts` | Directly refutes or contradicts the claim |

### Schemas & Endpoint

- **Schemas (`backend/app/models/schemas.py`):**
  - `ClaimCheckRequest`: `claim: str` (non-empty trimmed), `paper_keys: list[str]` (`min_length=1, max_length=10`).
  - `ClaimCheckExcerpt`: `quote: str`, `page: str | None` (normalized `"p. N"` without links), `section: str` (e.g., `"Results"`, `"Discussion"`, `"Personal Notes"`), `source: Literal["full-text", "my-notes"]`, `relevance_note: str`.
  - `ClaimCheckPaperResult`: `key`, `citekey`, `title`, `authors`, `year`, `has_notes`, `pdf_truncated`, `rating: int` (`-3..3`), `rating_label: str`, `reasoning: str`, `excerpts: list[ClaimCheckExcerpt]` (up to 6 excerpts per paper).
  - `ClaimCheckResponse`: `claim`, `papers_checked`, `not_found`, `unread_rejected`, `skipped_no_pdf`, `warnings`, `results`.
- **Router (`backend/app/routers/citations.py`):**
  - Add `POST /api/citations/check` as a thin sync `def` route calling `CitationService.check_claim()`.
  - Keep existing `POST /api/citations/screen` and `POST /api/citations/verify` unchanged.

### Frontend Design (`/claim-checker` Tab, `/citations` Untouched)

- Lazy-loaded `ClaimChecker` route in `app.routes.ts` + navbar link in `app.html`.
- Reuses `<app-paper-selector>` (configured to `status: 'read'`, max 10, `1–5 recommended` hint) and `<app-evidence-quote>`.
- Per-paper verdict cards with color-coded `-3` to `+3` badge + `rating_label` (red `-3..-1`, neutral `0`, green `+1..+3`), title link (`/papers/:citekey`), `@citekey` chip, `Has Notes` / `PDF truncated` badges, accessible `Copy @citekey` button (`role="status"`), `reasoning`, multi-section excerpts, and warning banners for `unread_rejected`, `skipped_no_pdf`, `not_found`, and `warnings`.

---

## 5. Feature 2 — Paper Q&A (`PaperDetail` Section, `POST /api/papers/{citekey}/ask`)

Quick fact-checking overview for **one library paper at a time** with complete freedom to define custom questions and optional controlled answers.

- **Evidence policy:** Works for **both `read` and `unread` papers**. Uses `load_library_evidence(..., require_full_text=False, max_chars=150_000)`:
  - Priority: Obsidian highlights/personal notes + full PDF text (`[Page N]` markers).
  - Fallback: LLM summary + abstract when PDF full text is unavailable (`< 500` chars or Zotero error).
  - If `evidence_source == "neither"`, returns HTTP `422` (or clear `no_evidence` message) without calling the LLM.
- **Persistence policy:** **Ephemeral results** — never writes to Obsidian `@citekey.md` or `.lit_review_index.db` (preserves Invariant #2). Users can copy formatted Markdown via a **Copy as Markdown** button (`role="status"` feedback) and save/load question sets via `qa_presets.json`.
- **Schemas & Endpoint (`backend/app/routers/papers.py`):**
  - `PaperAskRequest`: `questions: list[QuestionSpec]` (`min_length=1, max_length=15`).
  - `PaperAskResponse`: `key`, `citekey`, `title`, `evidence_source`, `pdf_truncated`, `warnings: list[str]`, `answers: list[QuestionAnswer]`.
  - Thin sync `def` route: `POST /api/papers/{citekey}/ask` delegating to `CitationService.ask_paper(citekey, questions)` (raises `InvalidCitekeyError` → `400` on invalid citekey, `404` if paper missing).
- **Frontend Design (Inside `PaperDetail`):**
  - Collapsible **Ask this Paper** section on `/papers/:citekey`.
  - Embeds `<app-question-editor>` (load/save `qa_presets.json`, add/remove questions, optional answer-option chips, `multi_select` / `allow_other` toggles, optional `guidance`).
  - Explicit banner when `evidence_source === "abstract"` (*"Abstract only — PDF full text unavailable; missing facts will be marked Not reported"*) or `pdf_truncated === true`.
  - Per-question cards showing `status` pill (`Found` / `Partial` / `Not reported`), selected options / concise answer, verbatim `<app-evidence-quote>`, and **Copy as Markdown**.

---

## 6. Feature 3 — Scoping Review (`/scoping-review`, `/api/scoping/*`)

Interactive web workflow for reviewing **`.ris` or `.bib` exports (50–1,000+ papers)** using an optional **Stage A bulk coarse screen** followed by a **Stage B 3–5 paper look-ahead Q&A review queue**, keeping full human control over `Include / Exclude / Maybe` decisions. Once verified end-to-end, this replaces `scripts/screen_ris.py` and `make screen-ris`.

### 6.1 Persistence (`DATA_DIR / ".scoping_reviews.db"`)

Dedicated SQLite WAL database **separate from `.lit_review_index.db`** so `IndexService.rebuild_from_sources()` can never erase active scoping review sessions or human decisions.

- **`scoping_sessions`:**
  - `id` (UUID/slug PK), `name`, `source_filename`, `source_format` (`'ris' | 'bib'`), `created_at`, `updated_at`
  - `screening_query` (optional text for Stage A), `screening_status` (`'idle' | 'running' | 'done' | 'failed'`), `screening_stats_json`, `screening_error`
  - `questions_json` (`list[QuestionSpec]`), `questions_hash` (SHA-256), `lookahead` (default `5`)
  - `import_stats_json` (`total_parsed`, `duplicates_removed`, `eligible_count`, `no_abstract_count`)
- **`scoping_items`:**
  - `id` (INTEGER PK AUTOINCREMENT), `session_id` (FK), `record_index` (INTEGER)
  - `doi` (normalized, nullable), `title`, `authors_json`, `year` (nullable), `abstract`
  - `raw_ris` (verbatim RIS block for `.ris` imports; empty for `.bib`, synthesized on export), `source_format`
  - `is_no_abstract` (`0 | 1`)
  - `screening_group` (`NULL | 'related' | 'uncertain' | 'unrelated'`)
  - `qa_status` (`'pending' | 'running' | 'done' | 'failed' | 'no_abstract'`)
  - `qa_questions_hash`, `qa_result_json` (`list[QuestionAnswer]`), `qa_error`
  - `user_decision` (`'pending' | 'include' | 'exclude' | 'maybe'`), `user_answers_json` (manual overrides by `question_id`), `user_note`, `decided_at`
  - Index on `(session_id, is_no_abstract, screening_group, user_decision, qa_status, record_index)`.

### 6.2 Import, Deduplication & Quarantine (`POST /api/scoping/sessions`)

- Accepts JSON upload (`filename` + `content` UTF-8 text or `content_base64` raw bytes for CP1252 fidelity — avoiding a `python-multipart` dependency) plus session `name`, optional `screening_query`, optional initial `questions`, and `lookahead` (default `5`).
- Uses `bibliography_parser.py` to:
  1. Parse all records.
  2. **Auto-deduplicate** by normalized DOI, then normalized title (keeping the record with a valid abstract / DOI).
  3. **Auto-quarantine** records lacking a valid abstract (`is_no_abstract = 1`, `qa_status = 'no_abstract'`, `user_decision = 'pending'`). Quarantined items are excluded from LLM calls and shown in their own filter/export bucket.
- Returns session summary + `import_stats` (`total_parsed`, `duplicates_removed`, `eligible_count`, `no_abstract_count`).

### 6.3 Stage A — Optional Bulk Coarse Screening

- `POST /api/scoping/sessions/{session_id}/screen` accepts `{ "query": "..." }` (or reuses saved `screening_query`).
- Runs in a background thread (returning `202 Accepted`; `409 Conflict` if a Stage A run is already active for that session).
- Reuses `RisScreeningService` batch packing (~30 abstracts/batch), `SlidingWindowRateLimiter`, and missing-ID repair pass to populate `screening_group` (`'related' | 'uncertain' | 'unrelated'`) directly in `scoping_items`.
- Progress is persisted batch-by-batch and read via `GET /api/scoping/sessions/{session_id}/status` (supports safe resume if interrupted).
- Users may **skip Stage A completely** and jump straight into Stage B over all eligible records.

### 6.4 Stage B — 3–5 Paper Look-Ahead Review Queue

- **Queue & Prefetch (`GET /api/scoping/sessions/{session_id}/queue`):**
  - Accepts filter params: `group` (`all | related | uncertain | unrelated | relevant_and_uncertain`), `decision` (`pending | include | exclude | maybe | all`), `include_no_abstract` (default `false`), `limit` (default `10`).
  - Returns the current active item + upcoming look-ahead window (`qa_status`, extracted `answers`, `user_answers`, `user_decision`, `user_note`) and session progress counts.
  - Immediately calls non-blocking `ensure_lookahead(session_id, filter_params, count=session.lookahead)` (default `5`):
    1. Under a per-session lock, selects the next `count` unreviewed (`user_decision = 'pending'`) eligible items matching the current filter where `qa_status = 'pending'` OR `(qa_status = 'done' AND qa_questions_hash != session.questions_hash)`.
    2. Atomically marks them `qa_status = 'running'` in SQLite and submits them to a small shared `ThreadPoolExecutor(max_workers=3)` using `paper_qa.answer_paper_questions()` and `LLMService`'s `SlidingWindowRateLimiter`.
    3. Each worker writes `qa_status = 'done'`, `qa_questions_hash`, and `qa_result_json` (or `qa_status = 'failed'` + `qa_error`) back to SQLite.
- **Saving Decisions (`POST /api/scoping/sessions/{session_id}/items/{item_id}/decide`):**
  - Persists `user_decision` (`include | exclude | maybe | pending`), optional manual answer overrides (`user_answers`), and `user_note`, sets `decided_at`, triggers `ensure_lookahead(...)` for the next window, and returns the updated item + next pending item immediately.
- **Editing Questions Mid-Session (`PATCH /api/scoping/sessions/{session_id}`):**
  - Updates `name`, `lookahead` (clamped `1..10`), and/or `questions`.
  - When `questions_hash` changes: leaves already-decided items (`user_decision != 'pending'`) untouched, and resets unreviewed `pending`/`done`/`failed` items with stale hashes so the look-ahead worker naturally re-analyzes them.
- **Manual Retry (`POST /api/scoping/sessions/{session_id}/items/{item_id}/rerun`):**
  - Explicitly queues one item (even if `failed` or already decided) for re-analysis with the current `questions_hash`.
- **Restart Recovery:** On FastAPI startup (`lifespan`), reset any leftover `qa_status = 'running'` rows back to `'pending'` and any interrupted `screening_status = 'running'` sessions back to `'idle'` (preserving all already-completed items).
- **Session Deletion (`DELETE /api/scoping/sessions/{session_id}`):** Deletes the session and cascades its `scoping_items`.
- **Frontend Polling:** Polls `GET .../queue` (e.g., every 1.5–2s) only while any visible item is `pending`/`running` or Stage A is `running`; stops polling when idle.

### 6.5 Exports

1. **Wide CSV (`GET /api/scoping/sessions/{session_id}/export/csv`):**
   - Columns: `record_index`, `doi`, `title`, `authors`, `year`, `is_no_abstract`, `screening_group`, `user_decision`, `user_note`, `qa_status`, followed per question in `questions_json` by `<id>_answer` (user override if present, otherwise LLM answer), `<id>_status`, `<id>_quote`.
   - Uses `text/csv; charset=utf-8` with `Content-Disposition: attachment` and formula-safe quoting via stdlib `csv`.
2. **Filtered RIS (`GET /api/scoping/sessions/{session_id}/export/ris?decision=include|exclude|maybe|no_abstract`):**
   - Primary exports: **`include`** (`<slug>_include.ris`) and **`exclude`** (`<slug>_exclude.ris`), plus **`maybe`** and **`no_abstract`** for quarantined records.
   - Uses `bibliography_parser.serialize_to_ris()` (lossless verbatim `raw_ris` for `.ris` imports; synthesized valid RIS for `.bib` imports).

### 6.6 Retiring `scripts/screen_ris.py`

Once Scoping Review Stage A, Stage B, CSV export, and `.ris` exports are verified end-to-end in the web UI, remove `scripts/screen_ris.py`, the `screen-ris` target from `Makefile`, and any dead CLI-only code in `ris_screening_service.py` (keeping the shared batch-screening helper used by `ScopingService`).

---

## 7. Backend-First Implementation Roadmap (Small Batches)

Each batch should pass `uv run ruff format backend`, `uv run ruff check backend`, `uv run pyright`, and `PYTHONPATH=backend uv run python -m unittest discover -s backend/tests -v` (plus frontend checks for Phase D).

### Phase A — Shared Backend Core
- [x] **Batch A1 (`paper_evidence.py` + `CitationService` refactor):** Extract `PaperEvidence`, `load_library_evidence()`, `from_bib_record()`, and `format_evidence_blob()`. Refactor `CitationService._verify_single_paper()` to use them with zero behavior change. Add unit tests.
- [x] **Batch A2 (`paper_qa.py` + `qa_presets.json`):** Add `QuestionSpec`, `QuestionAnswer`, `compute_questions_hash()`, `answer_paper_questions()`, quote/page cleaners, `qa_presets.json` storage in `config.py`, and `/api/config/qa-presets` routes in `routers/config.py`. Add unit tests.

### Phase B — Library Endpoints
- [x] **Batch B1 (Claim Checker API):** Add `ClaimCheck*` schemas, `CitationService.check_claim()` (`read`-only + full-PDF required + `-3..+3` rating labels), and `POST /api/citations/check` in `routers/citations.py`. Add unit & router tests.
- [x] **Batch B2 (Paper Q&A API):** Add `PaperAsk*` schemas, `CitationService.ask_paper()` (abstract fallback, ephemeral), and `POST /api/papers/{citekey}/ask` in `routers/papers.py`. Add unit & router tests.

### Phase C — Scoping Review Backend
- [x] **Batch C1 (`bibliography_parser.py`):** Move/re-export `.ris` parser from `ris_screening_service.py`, add `.bib` parser, DOI/title deduplication, missing-abstract quarantine, and `serialize_to_ris()`. Add unit tests covering `.ris`, `.bib`, dedupe, and malformed entries.
- [x] **Batch C2 (`scoping_service.py` + `routers/scoping.py`):** Implement `.scoping_reviews.db` WAL schema, startup recovery, session upload/CRUD, Stage A background coarse screening (reusing `RisScreeningService` batching), Stage B 3–5 look-ahead worker (`ThreadPoolExecutor(max_workers=3)` + `questions_hash` invalidation), and CSV/RIS export endpoints. Add comprehensive offline unit & API tests.

### Phase D — Frontends & CLI Retirement
- [x] **Batch D1 (Shared UI + Claim Checker):** Build reusable `<app-paper-selector>`, `<app-evidence-quote>`, and `<app-question-editor>` components, then build lazy-loaded `/claim-checker`.
- [x] **Batch D2 (Paper Q&A Panel):** Add collapsible **Ask this Paper** section inside `PaperDetail` with preset picker, `Abstract only` / `PDF truncated` banners, and Copy as Markdown.
- [ ] **Batch D3 (Scoping Review Tab & Cleanup):** Build lazy-loaded `/scoping-review` tab (upload + dedupe summary, optional Stage A trigger/progress, Stage B look-ahead review queue with editable answers/decisions/notes, CSV & `include.ris`/`exclude.ris` downloads), live-test with real `.ris`/`.bib` exports, update docs, and retire `scripts/screen_ris.py`.
