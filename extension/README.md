# Lit Review Paper Checker (Chrome Extension)

A local-only Manifest V3 Chrome extension that checks whether academic papers you browse (or highlight) are already in your local `.lit_review_index.db` via the FastAPI backend.

---

## Features

- **Automatic Academic Page Detection (`document_idle`):**
  - Reads structured `<meta>` tags (`citation_doi`, `citation_title`, `citation_arxiv_id`, `prism.doi`, DOI `dc.identifier`), JSON-LD `ScholarlyArticle`, and academic URL patterns (`doi.org`, `arxiv.org/abs|pdf`, PubMed, and publisher `/doi/` / `/article/` paths).
  - Ignores general webpages and `localhost` / `127.0.0.1` tabs so it never slows down everyday browsing.
- **5-State Toolbar Badge:**
  | Badge | Color | Meaning |
  | :---: | :--- | :--- |
  | **`✓`** | Green | Academic paper in DB and marked **Read** |
  | **`IN`** | Blue | Academic paper in DB and marked **Unread** |
  | **`NEW`** | Slate | Academic paper detected, **not in DB** |
  | **`!`** | Amber | Academic paper detected, **backend unreachable** |
  | *(blank)* | — | General webpage |
- **Toolbar Popup:**
  - Live backend status (`Online · <count> papers` or `Backend unreachable` banner with **Retry**).
  - Current-page match card with `title`, `author_short · year`, `@citekey`, `doi`, **Open in Lit Review**, and **Copy `@citekey`**.
  - **Manual Lookup** box for exact lookup by DOI, `doi.org` URL, arXiv ID, or exact title.
  - Collapsible **Settings** for custom Backend URL (`http://localhost:8000`) and Web UI URL (`http://localhost:4200`).
- **Right-Click Context Menu:**
  - Select any DOI, arXiv ID, or paper title (or right-click a DOI/arXiv link) → **Check in Lit Review**.
  - Displays a Shadow-DOM auto-dismissing toast on regular webpages, or a desktop Chrome notification on PDF viewer / restricted tabs.

---

## How to Install & Use

1. **Start the local backend** from the repository root:
   ```bash
   make backend
   # or `make dev` to also run the Angular web UI on http://localhost:4200
   ```
2. Open `chrome://extensions` in Google Chrome and toggle **Developer mode** on (top right).
3. Click **Load unpacked** and select this `extension/` folder (`/home/tam/github/lit-review/extension`).
4. Click Chrome's puzzle-piece icon and **pin** **Lit Review Paper Checker** to your toolbar.

> **Updating after code changes:** Click the **Reload** (`↻`) button on the extension card in `chrome://extensions`.

---

## Folder Structure

```text
extension/
├── manifest.json                 # MV3 manifest
├── icons/                        # 16px, 48px, and 128px PNG icons
├── shared/extract-utils.js       # Pure DOI, arXiv, and URL normalization helpers
├── background/service-worker.js  # API client, per-tab session state, badges, context menu
├── content/
│   ├── extractor.js              # 3-tier structured academic metadata extractor
│   └── toast.js                  # Shadow-DOM toast for right-click lookups
└── popup/
    ├── popup.html
    ├── popup.css
    └── popup.js
```

---

## Troubleshooting

- **Amber `!` badge / "Backend unreachable":** Make sure `make backend` is running on `http://localhost:8000` (or update the URL in popup **Settings**), then click **Retry**.
- **PDF tabs:** Chrome blocks content scripts inside its built-in PDF viewer. URL-encoded IDs (such as `https://arxiv.org/pdf/2401.12345.pdf`) still update the toolbar badge automatically; for generic PDF URLs, highlight a DOI inside the PDF and right-click → **Check in Lit Review** (results appear as a Chrome notification) or paste the DOI into the popup's **Manual Lookup**.
