# Backend (FastAPI)

FastAPI service bridging Zotero, Scite.ai, Purdue GenAI Studio, Obsidian, and the local SQLite read index (`.lit_review_index.db`).

## Running Locally

From the repository root:

```bash
make backend
# or:
uv run uvicorn app.main:app --app-dir backend --reload --port 8000
```

Interactive OpenAPI docs are available at `http://localhost:8000/docs`.

## Services (`backend/app/services/`)

- `zotero_service.py` — Zotero Localhost API (`http://localhost:23119/api`, paginated) with Cloud API fallback.
- `scite_service.py` — Scite.ai citation tallies (`supporting`, `contrasting`, `mentioning`, `total`) and contrasting snippets.
- `llm_service.py` — Purdue GenAI Studio (`qwen3.8:27b`) relevance scoring + structured extraction (`analyze_paper_content()`), priority scoring, and concurrency-capped parallel execution.
- `obsidian_service.py` — Reads and non-destructively updates `@citekey.md` notes in `obsidian/01-Literature/`.
- `index_service.py` — SQLite WAL read-cache (`.lit_review_index.db`) for fast UI queries.
- `sync_service.py` — Orchestrates incremental delta sync, single-paper sync, rate-limited parallel LLM analysis (with pre-filtering, error isolation, and cancellation), and citation refreshes.
- `analysis_job_service.py` — Single-active-job background thread coordinator for batch LLM analysis (`start`, `get_status`, `cancel`).
- `citation_service.py` — Citation Finder (`screen_citations`, `verify_citations`), Claim Checker (`check_claim`, read/full-PDF guardrails), and Paper Q&A (`ask_paper`, abstract fallback) powered by `gemma4:26b-a4b`.
- `paper_evidence.py` — Shared `PaperEvidence` loader (`load_library_evidence`, `from_bib_record`, `parse_note_sections`, `format_evidence_blob`).
- `paper_qa.py` — Pure `QuestionSpec`/`QuestionAnswer` prompt builder, JSON parser, `compute_questions_hash()`, and quote/page cleaners.
- `bibliography_parser.py` — Pure `.ris` + zero-dependency `.bib` parser, cross-linked DOI/title deduplication, missing-abstract quarantine, and RIS serializer.
- `scoping_service.py` — Persistent `.scoping_reviews.db` WAL store, optional Stage A bulk coarse screening, Stage B 3–5 paper look-ahead Q&A worker, restart recovery, and CSV/RIS exports.

## Full API Endpoint Reference

### System
- `GET /api/health` — Backend status, Zotero localhost/cloud availability, and Obsidian vault check.

### Papers (`backend/app/routers/papers.py`)
- `GET /api/papers/ping` — Lightweight SQLite-only reachability check (`status`, `paper_count`) without probing Zotero.
- `POST /api/papers/lookup` — Exact normalized paper lookup by `doi`, `arxiv_id`, `title`, or pasted `query` string.
- `GET /api/papers` — List ranked papers from SQLite index (`collection_key`, `tag`, `status`, `limit` up to `10000`).
- `GET /api/papers/collections` — List Zotero collections.
- `GET /api/papers/{citekey}` — Retrieve parsed Obsidian note (`metadata`, `content`, `path`).
- `PATCH /api/papers/{citekey}/bonus` — Update `manual_bonus` and recalculate `priority_score` in Obsidian + SQLite.
- `PATCH /api/papers/{citekey}/status` — Set persistent `status` (`read` or `unread`) with `status_override`.
- `POST /api/papers/{citekey}/ask` — Answer 1–15 structured factual questions about a single paper (read or unread, full-text + highlights with abstract fallback, ephemeral).

### Sync & LLM (`backend/app/routers/sync.py`)
- `POST /api/sync` — Run incremental Zotero → Scite → Obsidian + SQLite delta sync (`force_full=false`).
- `POST /api/sync/analyze` — Start a non-blocking background batch LLM analysis job (`force=false`, `max_workers=5`; `202` / `409` if running / `503` if `GENAI_API_KEY` missing).
- `GET /api/sync/analyze/status` — Poll current or most recent batch analysis job progress, active `@citekey`s, and per-paper errors.
- `POST /api/sync/analyze/cancel` — Request graceful cancellation of the active batch analysis job.
- `POST /api/sync/{item_key}` — Sync a single Zotero paper and recalculate citation-weighted `priority_score` (`force=false`).
- `POST /api/sync/{item_key}/analyze` — Run LLM relevance scoring + insight extraction for a single paper (`force=false`).

### Research Focus & Q&A Presets Config (`backend/app/routers/config.py`)
- `GET /api/config/research-focuses` — List active/all research focuses from `research_focus.json` (`active_only=false`).
- `POST /api/config/research-focuses` — Add a new research focus (`title`, `description`).
- `PATCH /api/config/research-focuses/{focus_id}` — Toggle whether a research focus is `active`.
- `DELETE /api/config/research-focuses/{focus_id}` — Remove a completed research focus.
- `GET /api/config/qa-presets` — List reusable Q&A question presets from `qa_presets.json`.
- `POST /api/config/qa-presets` — Create or update a Q&A question preset (`name`, `description`, `questions`).
- `DELETE /api/config/qa-presets/{preset_id}` — Delete a Q&A question preset by ID.

### Citation Finder & Claim Checker (`backend/app/routers/citations.py`)
- `POST /api/citations/screen` — Stage 1 batched screening of Obsidian-noted papers against a draft claim (`claim`, `max_candidates`).
- `POST /api/citations/verify` — Stage 2 deep verification of selected papers returning stance, context summary, and verbatim quotes with plain page numbers (`claim`, `paper_keys`).
- `POST /api/citations/check` — Claim Checker auditing 1–10 selected `read` papers (full-text PDF required) on a `-3` to `+3` support/contradiction scale sorted descending.

### Scoping Review (`backend/app/routers/scoping.py`)
- `POST /api/scoping/sessions` — Import a `.ris`/`.bib` payload (`content` or `content_base64`), deduplicating and quarantining missing abstracts.
- `GET /api/scoping/sessions` — List all scoping review sessions with import stats and progress counts.
- `GET /api/scoping/sessions/{session_id}` — Retrieve session metadata, questions, and progress counts.
- `PATCH /api/scoping/sessions/{session_id}` — Update `name`, `screening_query`, `lookahead`, or `questions` (invalidating unreviewed stale look-ahead items).
- `DELETE /api/scoping/sessions/{session_id}` — Delete a scoping review session and its items.
- `POST /api/scoping/sessions/{session_id}/screen` — Start optional Stage A background bulk coarse screening (`202` / `409` if already running).
- `GET /api/scoping/sessions/{session_id}/status` — Poll Stage A screening status and session counts.
- `GET /api/scoping/sessions/{session_id}/queue` — Fetch Stage B review window (`group`, `decision`, `include_no_abstract`, `limit`) and trigger look-ahead prefetching.
- `POST /api/scoping/sessions/{session_id}/items/{item_id}/decide` — Record `include`/`exclude`/`maybe`/`pending`, manual answer overrides, and note; advances look-ahead window.
- `POST /api/scoping/sessions/{session_id}/items/{item_id}/rerun` — Explicitly re-queue one eligible item for Q&A extraction (`202`).
- `GET /api/scoping/sessions/{session_id}/export/csv` — Download wide CSV (preferring user overrides over LLM answers).
- `GET /api/scoping/sessions/{session_id}/export/ris?decision=include|exclude|maybe|no_abstract` — Download filtered `.ris` export (lossless for `.ris`, synthesized for `.bib`).
