# Claim Checker Feature Spec & Implementation Plan

> **Status:** Planned — scheduled for implementation **after** the current round of [`CODE_AUDIT.md`](CODE_AUDIT.md) finishes (reusing post-audit domain exceptions from 2.4, hardened `LLMService` retries and JSON parsing from 2.5, shared `CitationService._run_in_waves` and per-item error isolation, and Phase 3 frontend conventions).

---

## 1. Purpose & Scope

Citation Finder (`/citations`) helps discover unread or candidate papers matching a theme and stays untouched. **Claim Checker** (`/claim-checker`) is the reverse workflow for double-checking citations in active writing:

- **Input:** User enters a draft claim or argument and manually selects **1–10** specific papers (typically **1–3**) from a filterable list of papers they have already read.
- **Process:** For each selected paper independently (1 paper per LLM call), the backend combines the user's Obsidian highlights/notes with the full PDF text and asks `gemma4:26b-a4b` whether and why the paper supports or contradicts the claim.
- **Output:** One individual verdict card per paper with a signed **`-3` to `+3`** rating, reasoning summary, and multiple verbatim excerpts across sections with page numbers.

---

## 2. Guardrails (Enforced on Both Frontend & Backend)

1. **Read-Only Papers (`status == "read"`):**
   - Research ethics rule: papers must be read before being verified for citation.
   - Frontend loads only `status === 'read'` papers into the selector.
   - Backend enforces `paper.get("status") == "read"` in `CitationService.check_claim()`; any unread paper key/citekey is rejected into `unread_rejected` and **never** sent to the LLM.
2. **Full-Text PDF Required:**
   - Missing or unreadable PDF text indicates the paper is unavailable for full-text verification.
   - If Zotero returns no PDF or `< 500` extracted characters, backend **skips** the paper (no fallback to abstract/notes-only), records it in `skipped_no_pdf` + `warnings`, and **never** sends it to the LLM.
3. **Request Cap:**
   - Hard backend limit of `1–10` `paper_keys` per request (`max_length=10`).
   - UI displays a gentle hint that `1–5` papers (mostly `1–3`) is expected.

---

## 3. Rating Scale (`-3` to `+3`)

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

---

## 4. Backend Design (Zero Changes to `/screen` & `/verify`)

- **Model & Execution:** `gemma4:26b-a4b` via `CitationService`, 1 paper per LLM call, executed concurrently with `CitationService._run_in_waves` (`<= 10` workers).
- **Evidence Input per Paper:**
  1. **Personal Notes & Zotero Highlights** via `CitationService._parse_note_sections()` (clearly tagged so the LLM sees what the user previously flagged).
  2. **PDF Full Text** via `ZoteroService.get_pdf_full_text(paper_key, max_chars=150_000)` + `LLMService._prepare_paper_text(..., max_chars=150_000)` with `[Page N]` markers.
  3. **`pdf_truncated: bool`:** Set `True` when trailing References stripping / character cap truncates the body so the UI can warn the user.
- **Schemas (`backend/app/models/schemas.py`):**
  - `ClaimCheckRequest`: `claim: str` (non-empty trimmed), `paper_keys: list[str]` (`min_length=1, max_length=10`).
  - `ClaimCheckExcerpt`: `quote: str`, `page: str | None` (normalized `"p. N"` without links), `section: str` (e.g., `"Results"`, `"Discussion"`, `"Personal Notes"`), `source: Literal["full-text", "my-notes"]`, `relevance_note: str`.
  - `ClaimCheckPaperResult`: `key`, `citekey`, `title`, `authors`, `year`, `has_notes`, `pdf_truncated`, `rating: int` (`-3..3`), `rating_label: str`, `reasoning: str`, `excerpts: list[ClaimCheckExcerpt]` (up to 6 excerpts per paper).
  - `ClaimCheckResponse`: `claim`, `papers_checked`, `not_found`, `unread_rejected`, `skipped_no_pdf`, `warnings`, `results`.
- **Router (`backend/app/routers/citations.py`):**
  - Add `POST /api/citations/check` as a thin sync `def` route calling `CitationService.check_claim()`.
  - Keep existing `POST /api/citations/screen` and `POST /api/citations/verify` unchanged.

---

## 5. Frontend Design (`/claim-checker` Tab, `/citations` Untouched)

- **Navigation & Routing:**
  - Add **Claim Checker** link in `frontend/src/app/app.html` navbar pointing to `/claim-checker`.
  - Lazy-load `ClaimChecker` in `frontend/src/app/app.routes.ts`.
- **Models & API Client:**
  - Add TypeScript interfaces (`ClaimCheckExcerpt`, `ClaimCheckPaperResult`, `ClaimCheckResponse`) in `frontend/src/app/core/models/paper.model.ts`.
  - Add `checkClaim(claim: string, paperKeys: string[])` in `frontend/src/app/core/services/api-client.ts`.
- **Component (`frontend/src/app/features/claim-checker/claim-checker.{ts,html,scss}`):**
  1. **Claim / Argument Input:** Textarea for the manuscript statement/argument being checked.
  2. **Read-Paper Selector (Filtered):**
     - Fetches `getPapers({ status: 'read', limit: 2000 })` (with a clear note that only `Read` papers are eligible).
     - Live search/filter input matching `@citekey`, `title`, `authors`, and `year`.
     - Add/remove selected papers up to 10 (with `1–5 recommended` hint).
  3. **Per-Paper Verdict Cards:**
     - Color-coded `-3` to `+3` badge + `rating_label` (red `-3..-1`, neutral `0`, green `+1..+3`).
     - Paper title link (`/papers/:citekey`), `@citekey` chip, `Has Notes` / `PDF truncated` badges, and accessible `Copy @citekey` button (`role="status"` live region).
     - Clear `reasoning` explanation.
     - Multi-section excerpt list showing `section`, plain `p. N` badge (no duplicate prefix), `source` (`full-text` / `my-notes`), verbatim quote, and `relevance_note`.
     - Warning/info banners for `unread_rejected`, `skipped_no_pdf`, `not_found`, and `warnings`.

---

## 6. Post-Audit Implementation Plan (4 Small Batches)

- [ ] **Batch 1 — Backend Service (`CitationService.check_claim`)**
  - Implement `_parse_signed_rating()`, `_RATING_LABELS`, `_check_single_paper()`, and `check_claim()` in `backend/app/services/citation_service.py` (reusing post-audit domain exceptions and `LLMService` hardening).
  - Add unit tests in `backend/tests/test_citation_service.py` covering `read`-only guardrail, missing-PDF skip, `-3..+3` clamping/labeling, `pdf_truncated`, and multi-section excerpts.
- [ ] **Batch 2 — Schemas & FastAPI Endpoint**
  - Add `ClaimCheck*` Pydantic models in `backend/app/models/schemas.py` and `POST /api/citations/check` in `backend/app/routers/citations.py`.
  - Add router/integration tests and verify with `uv run ruff check backend`, `uv run ruff format backend`, `uv run pyright`, and `unittest`.
- [ ] **Batch 3 — Angular Claim Checker UI (`/claim-checker`)**
  - Update `paper.model.ts`, `api-client.ts`, `app.routes.ts`, and `app.html`.
  - Build `frontend/src/app/features/claim-checker/claim-checker.{ts,html,scss}` and verify with `prettier`, `npm run lint`, and `npm run build`.
- [ ] **Batch 4 — Live Check & Docs Cleanup**
  - Test against 1–3 real read papers in Zotero + Purdue GenAI.
  - Move Claim Checker from `### Planned` to `### Current` in `README.md`, document `POST /api/citations/check` in `backend/README.md`, and remove `CLAIM_CHECKER_SPEC.md`.
