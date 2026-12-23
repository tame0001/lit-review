# Frontend (Angular)

Web interface for the Literature Review Cockpit.

## Stack

- **Angular:** `22.2.x` (`@angular/core ^22.2.0`, `@angular/cli ^22.2.5`)
- **UI Library:** Angular Material `22.2.7` (Material 3 `azure-blue` theme)
- **Testing:** Vitest `^5.0.0` (`ng test`)
- **Best Practices & Agent Guidance:** Follow the `angular-developer` skill (`.agents/skills/angular-developer/SKILL.md`) and [frontend/AGENTS.md](AGENTS.md).

## Features

All feature routes are lazy-loaded:
- **Reading Queue** (`/`) — Ranked paper list with collection, tag, and read-status filtering (with a quick link to Research Focuses when unanalyzed papers exist).
- **Paper Detail** (`/papers/:citekey`) — Rendered Obsidian note, highlights, bonus/status controls, single-paper sync/LLM analysis, and collapsible **Ask this Paper** Q&A panel.
- **Research Focuses** (`/focuses`) — Add, pause/reactivate, and remove active scoring focuses, plus Batch LLM Analyze controls (`Analyze Unanalyzed`, opt-in `Re-analyze All`, `Workers` 1–10 selector, and live progress/cancellation panel).
- **Citation Finder** (`/citations`) — Stage 1 batched screening and Stage 2 quote verification.
- **Claim Checker** (`/claim-checker`) — Audit a draft claim against 1–10 selected `Read` papers with full-text PDFs on a `-3..+3` scale.
- **Scoping Review** (`/scoping-review`) — `.ris`/`.bib` import, optional Stage A bulk coarse screen, Stage B look-ahead Q&A review queue, and CSV / filtered `.ris` exports.

## Commands

Run from `frontend/` (or use `make frontend` / `make dev` from the repo root):

```bash
npm start            # Start dev server at http://localhost:4200
npm run build        # Production build into dist/frontend
npm test             # Run Vitest unit tests
npm run lint         # Run ESLint
npm run format       # Format with Prettier
npm run format:check # Verify Prettier formatting
```
