# Local MCP Server (Paper Search & Notes) — Spec & Development Tracker

Practical spec and small-batch implementation tracker for exposing your Lit Review database and Obsidian notes to local AI agents (Antigravity across other workspaces, OpenClaw, Hermes Agent, Claude Code, etc.) via **Model Context Protocol (MCP)**. Feel free to edit or add inline comments anywhere in this file.

---

## 1. Goal & Scope

Let AI agents search your literature database and read structured `@citekey.md` notes (highlights, LLM summaries, and your personal reading notes) directly while you write manuscripts in other projects—running 100% locally on your machine with zero extra services or public exposure.

### In Scope (5 Read-Only Tools)

| Tool | Purpose While Writing | Key Inputs | Compact Output |
| :--- | :--- | :--- | :--- |
| **`search_papers`** | Full-text ranked search (SQLite FTS5 + Porter stemming + weighted BM25) across titles, authors, tags, abstracts, LLM summaries, Zotero highlights, and personal reading notes. | `query`, optional `collection`, `tag`, `status` (`read`/`unread`), `year_min`, `year_max`, `has_note`, `limit` (default `15`, max `30`) | Ranked papers with `@citekey`, `title`, `author_short`, `year`, `status`, `priority_score`, `has_personal_notes`, and ~25-word matched snippets. |
| **`lookup_paper`** | Exact check for whether a paper is already in `.lit_review_index.db` (reuses `IndexService.lookup_paper()`). | `doi`, `arxiv_id`, `title`, or raw `query` | `found`, `match_type` (`doi`/`arxiv`/`title`/`none`), and lean paper summary. |
| **`get_paper_note`** | Read a paper's parsed `@citekey.md` frontmatter and Markdown sections (`abstract`, `highlights`, `llm_analysis`, `personal_notes`). | `citekey`, optional `sections` filter | Frontmatter metadata + requested sections, flagging clearly when personal notes exist. |
| **`list_collections_and_tags`** | Discover your Zotero collections and tags before filtering searches. | *(none)* | Collections (`key`, `name`, `paper_count`) and tags (`tag`, `paper_count`). |
| **`get_research_focuses`** | Read active research focus titles and descriptions from `research_focus.json`. | `active_only` (default `true`) | Active research focus list and `updated_at`. |

### Explicitly Out of Scope (v1)
- **`search_paper_pdf` / Zotero PDF full-text extraction:** Excluded from v1 so the MCP stays fast, offline-safe, and strictly SQLite + Obsidian notes only.
- **Write / mutation tools:** Read-only only—no editing Obsidian notes, `manual_bonus`, `status`, tags, or triggering Zotero/LLM sync (upholds all `AGENTS.md` invariants).
- **Vector databases or external embeddings:** SQLite FTS5 handles 868+ papers in `< 5ms` with zero extra dependencies.
- **Public internet hosting / OAuth:** Local machine only.

---

## 2. Architecture & Technical Design

### Data Flow

```mermaid
flowchart LR
    Clients["AI Agents & Harnesses\n(Antigravity, OpenClaw,\nHermes Agent, Claude Code)"] -->|Streamable HTTP\n127.0.0.1:28101/mcp\nor --stdio| MCP["FastMCP Server\n(backend/app/mcp_server.py)"]
    MCP -->|FastAPI mount /mcp\nin lit-review.service| API["FastAPI App\n(backend/app/main.py)"]
    MCP -->|FTS5 + lookup| DB[(".lit_review_index.db\npapers + papers_fts")]
    MCP -->|structured read + mtime sync| Vault["Obsidian Vault\n(01-Literature/@*.md)"]
    MCP -->|read focuses| Focus["research_focus.json"]
```

### Transport & Hosting
- **Single `FastMCP` server (`backend/app/mcp_server.py`):** Built with the official Python `mcp` SDK using `FastMCP("lit-review", stateless_http=True)` and `streamable_http_path="/"`.
- **Mounted inside FastAPI (`backend/app/main.py`):**
  - FastAPI's `lifespan` runs `mcp.session_manager.run()`, and `app.mount("/mcp", mcp.streamable_http_app())` is registered **before** `app.frontend(...)` so `/mcp` is reachable at `http://127.0.0.1:28101/mcp` (not `/mcp/mcp`).
  - **Zero extra ports or daemons:** Rides inside your existing `lit-review.service` (`127.0.0.1:28101`), shares `LIT_REVIEW_DATA_DIR`, and updates automatically with `lit-review deploy`.
  - **`stateless_http=True`:** Restarts during `lit-review deploy` never break connected agents with stale-session errors.
  - **Recommended client URL:** Point local clients to **`http://127.0.0.1:28101/mcp`** so Node/Python MCP clients never hit OS CA trust issues against Caddy's `tls internal` cert (`https://api.lit-review.localhost/mcp` also works when the client trusts the OS root CA).
- **Optional Stdio mode:** `uv run --no-sync python -m app.mcp_server --stdio` for Stdio-only clients.

### SQLite FTS5 Search Engine (`backend/app/services/index_service.py`)
- **Virtual table `papers_fts` (`USING fts5`):**
  - Tokenizer: `porter unicode61` (stemming: `"irrigating"` matches `"irrigation"`, `"optimizing"` matches `"optimization"`).
  - Columns: `key UNINDEXED`, `citekey`, `title`, `authors`, `tags`, `personal_notes`, `note_body`.
  - Weighted BM25 scoring: **`title` (`5.0`), `citekey` (`4.0`), `personal_notes` (`4.0`), `tags` (`3.0`), `authors` (`2.0`), `note_body` (`1.0`)**, prioritizing your personal reading notes and titles over incidental abstract mentions.
- **Query sanitization:** Escape/quote tokens cleanly so natural-language queries with punctuation (hyphens, colons, quotes, parentheses) never trigger FTS5 syntax errors.
- **Automatic note freshness:**
  - Migrate `papers` in `_init_db()` to track `note_mtime REAL` and `has_personal_notes INTEGER NOT NULL DEFAULT 0`, with one-time backfill from existing `papers` + `obsidian/01-Literature/@*.md`.
  - Before `search_papers` executes, run a fast `stat()` check (`sync_fts_from_obsidian(obs)`, ~3ms for ~868 files) to incrementally re-index only `@citekey.md` files edited in Obsidian—so new personal notes become searchable immediately without running `make sync`.
  - Keep `papers_fts` synchronized in `upsert_papers()`.

### Structured Note Parsing (`backend/app/services/obsidian_service.py`)
- Add `get_structured_note(citekey, sections=None)` reusing `_resolve_note_path()` (preserving path-traversal validation) to return parsed frontmatter + clean named sections (`abstract`, `highlights`, `llm_analysis`, `personal_notes`), stripping empty HTML placeholder comments.

---

## 3. Proposed File Changes

```text
pyproject.toml / uv.lock                      # Add `mcp` dependency
backend/
├── README.md                                 # Document /mcp endpoint & --stdio mode
└── app/
    ├── main.py                               # Lifespan + mount /mcp before app.frontend()
    ├── mcp_server.py                         # FastMCP("lit-review") + 5 read-only tools + --stdio
    └── services/
        ├── index_service.py                  # papers_fts, mtime sync, search_papers(), counts
        └── obsidian_service.py               # get_structured_note(citekey, sections)
README.md                                     # Mention MCP server & client config link
deploy/README.md                              # Note http://127.0.0.1:28101/mcp + Antigravity snippet
CHANGELOG.md                                  # Track MCP addition under [Unreleased]
```

---

## 4. Small-Batch Implementation Roadmap

We will build and verify **one batch at a time**, running `ruff`, `pyright`, and targeted smoke checks after each batch.

- [ ] **Batch 1 — SQLite FTS5 Search Engine & Structured Note Helper**
  - Update `backend/app/services/index_service.py`: add `papers_fts` virtual table, `note_mtime` & `has_personal_notes` schema migration + backfill, safe FTS5 query sanitizer, `sync_fts_from_obsidian(obs)`, `search_papers(...)` with BM25 weights & snippets, `list_collections_with_counts()`, `list_tags_with_counts()`, and FTS updates in `upsert_papers()`.
  - Update `backend/app/services/obsidian_service.py`: add `get_structured_note(citekey, sections=None)`.
  - Verify: `uv run --no-sync ruff check backend`, `uv run --no-sync ruff format --check backend`, `uv run --no-sync pyright`, and a smoke test against a temporary copy of `.lit_review_index.db` + real `obsidian/01-Literature/` notes.

- [ ] **Batch 2 — `FastMCP` Server & FastAPI `/mcp` Mount**
  - Add `mcp` dependency (`uv add mcp`).
  - Create `backend/app/mcp_server.py` with the 5 read-only tools (`search_papers`, `lookup_paper`, `get_paper_note`, `list_collections_and_tags`, `get_research_focuses`) and `--stdio` entrypoint.
  - Wire FastAPI `lifespan` (`mcp.session_manager.run()`) and `app.mount("/mcp", ...)` before `app.frontend(...)` in `backend/app/main.py`.
  - Verify: `ruff`, `pyright`, Streamable HTTP MCP smoke test (`initialize` → `tools/list` → `tools/call` for all 5 tools), plus confirm `/api/papers/ping` and SPA fallback still work.

- [ ] **Batch 3 — Client Config, Docs & Live Verification**
  - Update `backend/README.md`, `README.md`, `deploy/README.md`, and `CHANGELOG.md` with global Antigravity config (`~/.gemini/config/mcp_config.json`) and OpenClaw / Hermes Agent / Stdio examples.
  - Configure `~/.gemini/config/mcp_config.json` (if requested), deploy via `lit-review deploy`, and verify tool discovery in Antigravity (**MCP Servers**) and a sample search query.

---

## 5. Owner Notes / Comments

<!-- Add any adjustments, questions, or comments here before or between batches -->
