# Citation Finder — Spec & Development Tracker

Practical spec and step-by-step tracker for finding supporting/relevant citations while writing manuscripts. Feel free to edit or add inline comments anywhere in this file.

---

## 1. Goal & Scope

Narrow hundreds/thousands of papers down to a shortlist of strong citation candidates for a specific **draft statement, claim, or paragraph**, then extract **verbatim quotes + page numbers** so the author can read and confirm before citing `@citekey`.

### Eligibility Rule
- **Only consider papers that exist in `.lit_review_index.db` with `has_obsidian_note = true` (i.e., have an `@citekey.md` file in `obsidian/01-Literature/`).**
- Unsynced or unanalyzed papers are skipped; syncing (`Sync Now` / `make sync`) and analyzing (`make analyze`) beforehand is the user's responsibility.

### Information Priority (Highest → Lowest)
1. **Personal Notes & Zotero Highlights** (`## 📝 My Personal Reading Notes` and highlight sections in `@citekey.md`) — highest trust; prioritized whenever present.
2. **LLM Summary** (`## 🤖 LLM Analysis`: Method of Study, Key Findings, Limitations in `@citekey.md`).
3. **Title & Abstract** (`> [!ABSTRACT]` and frontmatter in `@citekey.md`).
4. **PDF Full-Text** (extracted via `pypdf` from Zotero attachment — used **only in Stage 2** on the small set of user-approved papers).

---

## 2. Two-Stage Human-in-the-Loop Flow

### Stage 1: Library Screening (`1,000 papers → Top ~15–20 candidates`)
1. Build a compact text card per eligible paper from `.lit_review_index.db` + `@citekey.md`:
   - Always include `@citekey`, `Title`, `Year`.
   - Include **Personal Notes + Highlights** (tagged `[USER NOTES & HIGHLIGHTS — PRIORITIZE]`) when non-empty.
   - Include **LLM Analysis** (or **Abstract** if not LLM-analyzed).
2. **Dynamic Token-Budget Packing:**
   - Pack cards into batches up to **`~100,000` characters (~25K tokens)** or **`80` papers max per batch** (whichever comes first).
   - Papers with heavy highlights/notes naturally take more budget, shrinking that batch automatically.
3. **Parallel Execution with Wave Pacing:**
   - Run batches in waves of `18` requests via `LLMService.run_parallel(..., max_workers=10)` using `gemma4:26b-a4b`, sleeping `60s` after each wave when more waves remain (plus a 20s rate-limit retry on Purdue's HTTP `400`/`429`).
   - Each batch asks `gemma4:26b-a4b` to return relevant `@citekey`s scored `1–5` with a 1-sentence reason.
   - Merge and sort results (`score DESC`, `has_notes DESC`, `priority_score DESC`), returning the top candidates.

### Checkpoint: Human-in-the-Loop Selection (Web UI)
- Display Stage 1 candidates with checkboxes (top matches pre-selected), `[Has My Notes]` badge, score, and 1-sentence rationale.
- Provide a **`+ Add Paper` search box** (queries `.lit_review_index.db` by title, author, or `@citekey`) so the user can manually add any paper Stage 1 missed or that they already have in mind.

### Stage 2: Deep Quote & Page Verification (`Selected 5–12 papers → Final Evidence`)
- Runs **only** on the `key`s/`citekey`s selected by the user (`max_workers=10`).
- For each selected paper:
  - Combine its `@citekey.md` highlights/notes with full-text pages extracted from Zotero PDF (`[Page N] ...` via `ZoteroService.get_pdf_full_text()`), falling back to abstract/note content if no PDF is attached.
  - Ask `qwen3.8:27b` to extract:
    1. **Fit / Stance:** `supporting` | `contrasting` | `context` | `weak` + concise explanation of context.
    2. **Verbatim Quotes + Page Annotations:** Exact quote(s) from the paper with plain page labels (e.g., `p. 14`, **no** `zotero://` deep links) and source tag (`my-notes` | `full-text` | `abstract`).

---

## 3. Small-Batch Implementation Roadmap

We will build and review **one batch at a time**, running `ruff`, `pyright`, `lint`, `format`, and `build` as applicable after each batch.

- [x] **Batch 1 — Stage 1 Backend Service (Card Builder + Dynamic Batch Screener)**
  - Create `backend/app/services/citation_service.py` with:
    - `_build_paper_card()` (parses `@citekey.md` notes/highlights/LLM summary/abstract)
    - `_pack_batches()` (dynamic char/token budget packer)
    - `screen_citations(claim, max_candidates=20)` (`gemma4:26b-a4b`, `100K` batch budget, `max_workers=10`, `18`-request wave cooldown)
  - Add unit tests for card priority, dynamic batch packing, wave pacing, and rate-limit retry; verify with a live CLI test on a sample claim.

- [x] **Batch 2 — Stage 2 Backend Service (Full-Text Quote & Page Verifier)**
  - Add `verify_citations(claim, paper_keys)` to `citation_service.py` (`gemma4:26b-a4b`, `max_workers=10`, 18-request wave cooldown).
  - Extract verbatim quotes + plain page numbers (`p. X`) + context summary (prioritizing user notes/highlights + PDF `[Page N]` text, with notes/abstract fallback).
  - Add unit tests + verify on 3 real papers from your library.

- [x] **Batch 3 — FastAPI Endpoints & Pydantic Schemas**
  - Add request/response models in `backend/app/models/schemas.py`.
  - Create `backend/app/routers/citations.py` (`POST /api/citations/screen`, `POST /api/citations/verify`), wire `dependencies.py` & `main.py`, and update `backend/README.md`.
  - Add `TestClient` endpoint tests.

- [ ] **Batch 4 — Angular Citation Finder UI (`/citations`)**
  - Add TypeScript models (`paper.model.ts`) and `ApiClient` methods (`api-client.ts`).
  - Build `frontend/src/app/features/citation-finder/` (Claim input → Stage 1 candidate table with checkboxes & `+ Add Paper` search → Stage 2 verified quote/page cards + copy `@citekey`).
  - Add `Citation Finder` link to navbar (`app.html`, `app.routes.ts`).

---

## 4. Owner Notes / Comments
<!-- Add any adjustments, questions, or comments here before or between batches -->
