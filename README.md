# Literature Review & Knowledge Synthesis System

A personal research cockpit combining **Zotero**, **Scite.ai**, **Purdue GenAI**, **Obsidian**, an **Angular + FastAPI** web UI, and a local **Chrome extension** for paper triage, citation tracking, and research gap discovery.

## Features

### Current

- **Zotero & Obsidian Sync:** Syncs papers, citekeys, and color-coded PDF highlights into structured Obsidian notes without overwriting personal reading notes or manual status/bonus overrides.
- **Priority Ranking & AI Triage:** Scores and summarizes papers against your active research focuses alongside Scite.ai citation signals and recency.
- **Web Cockpit:** Filterable Reading Queue (with a dynamic 7-bucket horizontal score distribution bar and collection, tag, and read-status filters), Paper Detail view with on-demand sync/analysis, and Research Focus management with non-blocking Batch LLM Analysis (`1–10` workers, live progress/cancellation, and opt-in re-analysis).
- **Chrome Extension:** Flags academic pages as you browse (`Read`, `Unread`, `New`, or `Backend Offline`), with popup lookup and right-click checking on any page or PDF.
- **Citation Finder:** Two-stage manuscript helper (`/citations`) to screen indexed papers for a draft claim, review/select candidates, and verify verbatim quotes with page numbers.
- **Claim Checker:** Verify a draft claim against 1–10 selected `Read` papers with full-text PDFs (`/claim-checker`) on a `-3` to `+3` support/contradiction scale (sorted descending) with multi-section verbatim quotes.
- **Paper Q&A:** Collapsible **Ask this Paper** panel inside `PaperDetail` for structured fact-checking questions (controlled options, shared `qa_presets.json`, full text + highlights with abstract fallback, ephemeral results, **Copy as Markdown**).
- **Scoping Review:** Dedicated `/scoping-review` tab for `.ris`/`.bib` exports with auto-deduplication, missing-abstract quarantine, optional Stage A bulk coarse screening, Stage B 3–5 paper look-ahead Q&A queue with editable overrides, and wide CSV / filtered `.ris` exports (backed by `.scoping_reviews.db`).

### Planned

- **Local MCP Server ([MCP_SPEC.md](MCP_SPEC.md)):** Read-only `FastMCP` server mounted at `/mcp` inside FastAPI (`127.0.0.1:28101/mcp` + `--stdio`) powered by SQLite FTS5 for paper search and note reading.
- **Concept Hubs & Research Gaps:** Browse `02-Concepts/` topic backlinks and `03-Research-Gaps/` contrasting-evidence summaries directly in the web UI.
- **Predatory Venue & Quality Flags:** Check paper journals/publishers against open predatory watchlists (with OpenAlex/DOAJ cross-checks and custom allow/block overrides) to surface an advisory warning badge for potentially low-quality venues.
- **UI Redesign with Google Stitch:** Use Google Stitch to redesign the web UI.
- **Revisit Testing Scheme:** Review and define independent testing strategy and acceptance criteria across backend and frontend.
- **OpenAPI TypeScript Client Generation:** Generate Angular TypeScript types and API client methods directly from FastAPI's `/openapi.json` (and optionally lint/fuzz with Spectral or Schemathesis).

## System Architecture

```mermaid
flowchart LR
    subgraph Storage["1. Storage & Second Brain"]
        Zotero["Zotero Desktop\n(PDFs & 4-Color Highlights)"]
        Vault["Obsidian Vault (Dropbox)\n(01-Literature, 02-Concepts, 03-Research-Gaps)"]
        Index["SQLite Read Index\n(.lit_review_index.db)"]
    end

    subgraph Service["2. lit-review Backend & Web UI"]
        Backend["FastAPI Backend\n(Zotero + Scite + LLM + Obsidian + Index)"]
        Frontend["Angular v22 + Material UI\n(Reading Queue & Paper Detail)"]
    end

    subgraph Writing["3. Writing Projects (Independent)"]
        Quarto["Quarto Manuscripts (.qmd)\n(e.g. ~/github/dissertation/)"]
    end

    Zotero <--> Backend
    Vault <--> Backend
    Index <--> Backend
    Backend <--> Frontend
    Backend -.->|API / Obsidian| Quarto
```

---

## Repository Map

- `backend/` — FastAPI application (`app/main.py`, `app/routers/`, `app/services/`, `app/models/`).
- `frontend/` — Angular v22.2 + Angular Material web application (`src/app/core/`, `src/app/features/`).
- `extension/` — Local Manifest V3 Chrome extension for checking papers in `.lit_review_index.db` as you browse.
- `obsidian/` — Symlink to your private Dropbox Obsidian vault (`01-Literature/`, `02-Concepts/`, `03-Research-Gaps/`).
- `research_focus.json` / `qa_presets.json` — Active research topics for LLM scoring and shared Q&A question presets (Paper Q&A + Scoping Review).
- `Makefile` — Shortcuts for running servers, syncing, analyzing, refreshing citations, checking, and testing.
- `.lit_review_index.db` / `.scoping_reviews.db` / `.sync_state.json` — Local SQLite read cache, Scoping Review session DB, and Zotero incremental sync state (gitignored).

### Other Project Documents

- **[backend/README.md](backend/README.md)** — Full FastAPI endpoint reference and backend service details.
- **[frontend/README.md](frontend/README.md)** — Frontend stack, build, and test commands.
- **[AGENTS.md](AGENTS.md)** — Root instructions and invariants for coding agents.
- **[frontend/AGENTS.md](frontend/AGENTS.md)** — Angular-specific coding rules for agents.
- **[MCP_SPEC.md](MCP_SPEC.md)** — Planned local read-only MCP server spec & development tracker.
- **[CHANGELOG.md](CHANGELOG.md)** — Release history across backend, frontend, and Chrome extension.
- **[extension/README.md](extension/README.md)** — Local Chrome extension features, architecture, and unpacked install guide.
- **[deploy/README.md](deploy/README.md)** — Background local release setup (`systemd --user` + Caddy `*.localhost`).

---

## Common Commands

Run from the repository root:

```bash
make dev         # Run FastAPI backend (:8000) and Angular frontend (:4200) concurrently
make backend     # Start FastAPI backend only (uv run uvicorn ...)
make frontend    # Start Angular frontend only (npm start)
make sync        # Run Zotero -> Scite -> Obsidian + SQLite incremental delta sync
make analyze     # Run LLM scoring & extraction on unanalyzed papers only
make citations   # Refresh Scite citation counts and recalculate priority scores
make check       # Run backend, frontend, and extension lint/format/type/syntax checks
make test        # Run backend, frontend, and extension unit tests
make bump V=0.7.0 # Bump unified version across backend, frontend, and extension
make deploy      # Deploy latest GitHub release tag to local background service
```

---

## Key API Endpoints

- `GET /api/papers` — Ranked paper list (served from `.lit_review_index.db`)
- `GET /api/papers/{citekey}` — Parsed Obsidian note + metadata
- `POST /api/sync` — Incremental Zotero → Scite → Obsidian delta sync
- `POST /api/sync/analyze`, `GET /api/sync/analyze/status`, `POST /api/sync/analyze/cancel` — Non-blocking batch LLM analysis job control and live progress
- `POST /api/citations/check` — Claim Checker (`-3..+3` read/full-PDF verification across 1–10 papers)
- `POST /api/papers/{citekey}/ask` — Paper Q&A (structured factual extraction with abstract fallback)
- `/api/scoping/*` — Scoping Review sessions, Stage A bulk screen, Stage B look-ahead queue, CSV & `.ris` exports
- `GET` / `POST` / `PATCH` / `DELETE /api/config/research-focuses` & `/api/config/qa-presets` — Manage active research topics and shared Q&A presets
- `GET /api/papers/ping` & `POST /api/papers/lookup` — Lightweight backend reachability & exact paper lookup for the Chrome extension

See **[backend/README.md](backend/README.md)** for the full endpoint list.

---

## 🧩 Chrome Extension (Paper Library Checker)

A local-only Manifest V3 Chrome extension (`extension/`) that tells you while browsing whether a paper is already in `.lit_review_index.db`.

### Features

- **Automatic Paper Detection:** Reads structured `<meta>` tags (`citation_doi`, `citation_title`, `citation_arxiv_id`, `prism.doi`, DOI `dc.identifier`), JSON-LD `ScholarlyArticle`, and academic URLs (including `doi.org`, `arxiv.org/abs|pdf`, PubMed, and publisher DOI paths) with negligible page-load overhead (`document_idle`).
- **5-State Toolbar Badge:**
  - Green `✓` — Paper is in your DB and marked **Read**
  - Blue `IN` — Paper is in your DB and marked **Unread**
  - Slate `NEW` — Academic paper detected, **not in DB**
  - Amber `!` — Academic paper detected, **backend unreachable**
  - _(blank)_ — General webpage
- **Toolbar Popup:** Shows live backend status (`Online` paper count or `Backend unreachable` banner with **Retry**), current-tab match metadata (`@citekey`, `author_short · year`, `doi`), **Open in Lit Review** / **Copy `@citekey`** actions, an exact **Manual Lookup** box (DOI, `doi.org` URL, arXiv ID, or exact title), and configurable local URLs.
- **Right-Click Context Menu:** Select any DOI, arXiv ID, or title (or right-click a DOI/arXiv link) → **Check in Lit Review** to get an inline toast on webpages or a Chrome notification on PDF/restricted tabs.

See **[extension/README.md](extension/README.md)** for full details and troubleshooting.

### How to Install (Local Unpacked)

1. Start the backend server from the repo root:
   ```bash
   make backend
   ```
   _(Optional: run `make dev` if you also want the web UI on `http://localhost:4200` for **Open in Lit Review** links.)_
2. Open `chrome://extensions` in Google Chrome and enable **Developer mode** (top-right toggle).
3. Click **Load unpacked** and select the `extension/` folder in this repository.
4. Click Chrome's puzzle-piece extensions icon and **pin** **Lit Review Paper Checker** so the status badge stays visible on your toolbar.

---

## 📁 Obsidian Vault Structure (The 3 Folders)

Actual manuscript drafts (**Quarto `.qmd` files**) live in independent project repositories outside Obsidian. Obsidian is organized into 3 folders:

1. **`01-Literature/` (Atomic Paper Notes):** One note per paper (`@citekey.md`) containing YAML frontmatter (`priority_score`, `status`, `llm_analyzed`, `llm_analyzed_at`, `llm_source`, `scite_*`), Abstract, categorized Zotero PDF highlights with `zotero://open-pdf/...` deep links, `## 🤖 LLM Analysis`, and protected `## 📝 My Personal Reading Notes`.
2. **`02-Concepts/` (Idea & Method Hubs):** Topic and technology notes (e.g. `[[Transformer]]`, `[[Hyperspectral]]`) pooling backlinks.
3. **`03-Research-Gaps/` (Synthesis & Discovery):** Dataview summary tables pooling limitations and contrasting evidence.

---

## 🎨 PDF Highlighting Color Protocol

When reading papers in Zotero's PDF reader, use this color-coding scheme:

|     Color     | Hex Code  | Category              | What to Highlight                                  | Target Section in Obsidian          |
| :-----------: | :-------: | :-------------------- | :------------------------------------------------- | :---------------------------------- |
| 🟡 **Yellow** | `#ffd400` | **Core Findings**     | Main numerical findings, takeaways, or conclusions | `## 💡 Key Findings`                |
| 🟢 **Green**  | `#5fb236` | **Methodology**       | Models, algorithms, experimental setups, datasets  | `## 🔬 Methods`                     |
|  🔴 **Red**   | `#ff6666` | **Limitations**       | Unresolved weaknesses, assumptions, research gaps  | `## ⚠️ Limitations & Research Gaps` |
| 🟣 **Purple** | `#a28ae5` | **Quotes for Citing** | High-impact verbatim quotes for Quarto papers      | `## 📌 Quotes`                      |
|  🔵 **Blue**  | `#2ea8e5` | **Context**           | Background problem statement or industry stats     | `## 📖 Context`                     |

---

## Setup Requirements

### 1. Obsidian Vault Symlink

```bash
# In the root of this repository:
ln -s "/path/to/your/Dropbox/vault" obsidian
```

### 2. Credentials & Secrets

All API credentials are stored securely in the Linux system keyring (`lit-review` service):

```bash
keyring set lit-review ZOTERO_LIBRARY_ID
keyring set lit-review ZOTERO_API_KEY
keyring set lit-review SCITE_API_KEY
keyring set lit-review GENAI_API_KEY
```

---

## 📊 Paper Priority Scoring

Papers are ranked continuously from **high to low** using:

$$\text{Priority Score} = S_{\text{relevance}} + S_{\text{citations}} + S_{\text{recency}} + S_{\text{bonus}}$$

| Component             |     Range      | Calculation                                                                                                                                             | Purpose                                                                                 |
| :-------------------- | :------------: | :------------------------------------------------------------------------------------------------------------------------------------------------------ | :-------------------------------------------------------------------------------------- |
| **1. LLM Relevance**  | **0 – 50 pts** | Purdue GenAI (`qwen3.8:27b`) evaluates full-text (or abstract fallback) against [`research_focus.json`](research_focus.json) (`0–5` scale $\times 10$). | Floats papers most relevant to your current research to the top.                        |
| **2. Citation Count** | **0 – 35 pts** | Logarithmic scaling of total citations: $\min(35,\; 11.5 \times \log_{10}(\text{citations} + 1))$.                                                      | Gives strong weight to influential papers without letting 10,000-cite surveys dominate. |
| **3. Recency**        | **0 – 15 pts** | 0–1 yr old: `15` \| 2–3 yrs: `10` \| 4–5 yrs: `5` \| >5 yrs: `0`.                                                                                       | Keeps your reading list current with recent publications.                               |
| **4. Manual Bonus**   | **Adjustable** | User-defined boost or penalty (e.g., `+5`, `-5`) adjustable inline in the web UI.                                                                       | Overrides automation whenever you want to bump a paper up or down.                      |
