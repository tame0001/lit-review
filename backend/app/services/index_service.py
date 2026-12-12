"""
Index Service (SQLite)
----------------------
Lightweight SQLite read-cache for paper metadata, read status, and priority scores.
Allows the web UI (`GET /api/papers`) to load 1,000+ papers in milliseconds without
hitting Zotero or scanning Obsidian markdown files on every page load.
"""

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote
import frontmatter
from ..config import DATA_DIR

_DOI_URL_PREFIX_RE = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.IGNORECASE)
_DOI_SCHEME_PREFIX_RE = re.compile(r"^doi:\s*", re.IGNORECASE)
_DOI_VALID_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_DOI_IN_TEXT_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+")
_ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([^\s/?#]+)", re.IGNORECASE)
_ARXIV_URL_PREFIX_RE = re.compile(
    r"^https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/", re.IGNORECASE
)
_ARXIV_PREFIX_RE = re.compile(r"^arxiv:\s*", re.IGNORECASE)
_ARXIV_IN_TEXT_RE = re.compile(r"arxiv:\s*([^\s,;]+)", re.IGNORECASE)
_ARXIV_DOI_RE = re.compile(r"10\.48550/arxiv\.([^\s/?#\"'<>]+)", re.IGNORECASE)
_ARXIV_VERSION_RE = re.compile(r"v\d+$", re.IGNORECASE)
_ARXIV_NEW_RE = re.compile(r"^\d{4}\.\d{4,5}$")
_ARXIV_OLD_RE = re.compile(r"^[a-z-]+(?:\.[a-z-]+)?/\d{7}$")
_TITLE_NON_ALNUM_RE = re.compile(r"[\W_]+", re.UNICODE)


def normalize_doi(raw: str | None) -> str | None:
    """Normalize a DOI or doi.org URL to lowercase bare `10.xxxx/...` form."""
    if not raw:
        return None
    cleaned = unquote(raw).strip()
    cleaned = _DOI_URL_PREFIX_RE.sub("", cleaned)
    cleaned = _DOI_SCHEME_PREFIX_RE.sub("", cleaned).strip().lower()
    cleaned = cleaned.rstrip(".,;:")
    while cleaned.endswith(")") and cleaned.count(")") > cleaned.count("("):
        cleaned = cleaned[:-1].rstrip(".,;:")
    return cleaned if _DOI_VALID_RE.match(cleaned) else None


def extract_doi_from_text(text: str) -> str | None:
    """Extract and normalize the first DOI-like identifier from freeform text or URLs."""
    match = _DOI_IN_TEXT_RE.search(unquote(text))
    return normalize_doi(match.group(0)) if match else None


def normalize_arxiv_id(raw: str | None) -> str | None:
    """Normalize an arXiv ID or URL (stripping `.pdf` and `vN` version suffix)."""
    if not raw:
        return None
    cleaned = _ARXIV_URL_PREFIX_RE.sub("", raw.strip())
    cleaned = _ARXIV_PREFIX_RE.sub("", cleaned).strip()
    if cleaned.lower().endswith(".pdf"):
        cleaned = cleaned[:-4]
    cleaned = _ARXIV_VERSION_RE.sub("", cleaned).lower()
    if _ARXIV_NEW_RE.match(cleaned) or _ARXIV_OLD_RE.match(cleaned):
        return cleaned
    return None


def extract_arxiv_id_from_text(text: str) -> str | None:
    """Extract and normalize an arXiv ID from a URL, `10.48550/arXiv.*` DOI, `arXiv:...` string, or bare ID."""
    match = (
        _ARXIV_URL_RE.search(text)
        or _ARXIV_DOI_RE.search(text)
        or _ARXIV_IN_TEXT_RE.search(text)
    )
    if match:
        normalized = normalize_arxiv_id(match.group(1))
        if normalized:
            return normalized
    return normalize_arxiv_id(text)


def extract_arxiv_id_from_paper(paper: dict[str, Any]) -> str | None:
    """Extract a normalized arXiv ID from a paper's metadata fields (DOI, URL, archive_id, extra)."""
    for candidate in (
        paper.get("arxiv_id"),
        paper.get("archive_id"),
        paper.get("doi"),
        paper.get("url"),
        paper.get("extra"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            extracted = extract_arxiv_id_from_text(candidate)
            if extracted:
                return extracted
    return None


def normalize_title(raw: str | None) -> str | None:
    """Normalize a paper title for exact punctuation- and case-insensitive matching."""
    if not raw:
        return None
    normalized = unicodedata.normalize("NFKC", raw).lower()
    normalized = _TITLE_NON_ALNUM_RE.sub(" ", normalized).strip()
    return normalized or None


class IndexService:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else (DATA_DIR / ".lit_review_index.db")
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS papers (
                    key TEXT PRIMARY KEY,
                    version INTEGER,
                    citekey TEXT NOT NULL,
                    title TEXT NOT NULL,
                    authors_json TEXT NOT NULL DEFAULT '[]',
                    author_short TEXT,
                    year INTEGER,
                    doi TEXT,
                    doi_normalized TEXT,
                    arxiv_id_normalized TEXT,
                    publication TEXT,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    collections_json TEXT NOT NULL DEFAULT '[]',
                    has_obsidian_note INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'unread',
                    relevance_score REAL NOT NULL DEFAULT 0.0,
                    priority_score REAL NOT NULL DEFAULT 0.0,
                    manual_bonus REAL NOT NULL DEFAULT 0.0,
                    llm_analyzed INTEGER NOT NULL DEFAULT 0,
                    llm_analyzed_at TEXT,
                    llm_source TEXT NOT NULL DEFAULT 'neither',
                    scite_total_citations INTEGER NOT NULL DEFAULT 0,
                    title_normalized TEXT,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_papers_citekey ON papers(citekey);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_papers_score ON papers(priority_score DESC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_papers_status ON papers(status);"
            )
            cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(papers)").fetchall()
            }
            if "relevance_score" not in cols:
                conn.execute(
                    "ALTER TABLE papers ADD COLUMN relevance_score REAL NOT NULL DEFAULT 0.0;"
                )
            added_norm_cols = False
            if "doi_normalized" not in cols:
                conn.execute("ALTER TABLE papers ADD COLUMN doi_normalized TEXT;")
                added_norm_cols = True
            if "arxiv_id_normalized" not in cols:
                conn.execute("ALTER TABLE papers ADD COLUMN arxiv_id_normalized TEXT;")
            if "title_normalized" not in cols:
                conn.execute("ALTER TABLE papers ADD COLUMN title_normalized TEXT;")
                added_norm_cols = True
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_papers_doi_norm ON papers(doi_normalized);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_papers_arxiv_norm ON papers(arxiv_id_normalized);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_papers_title_norm ON papers(title_normalized);"
            )
            if added_norm_cols:
                rows_to_backfill = conn.execute(
                    "SELECT key, doi, title FROM papers"
                ).fetchall()
            else:
                rows_to_backfill = conn.execute(
                    "SELECT key, doi, title FROM papers WHERE title_normalized IS NULL"
                ).fetchall()
            if rows_to_backfill:
                updates = [
                    (normalize_doi(r["doi"]), normalize_title(r["title"]), r["key"])
                    for r in rows_to_backfill
                ]
                conn.executemany(
                    "UPDATE papers SET doi_normalized = ?, title_normalized = ? WHERE key = ?",
                    updates,
                )
            arxiv_backfill = conn.execute(
                "SELECT key, doi_normalized FROM papers WHERE arxiv_id_normalized IS NULL AND doi_normalized LIKE '10.48550/arxiv.%'"
            ).fetchall()
            if arxiv_backfill:
                arxiv_updates = [
                    (extract_arxiv_id_from_text(r["doi_normalized"]), r["key"])
                    for r in arxiv_backfill
                ]
                conn.executemany(
                    "UPDATE papers SET arxiv_id_normalized = ? WHERE key = ?",
                    arxiv_updates,
                )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS collections (
                    key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    parent_key TEXT
                );
                """
            )

    def count_papers(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM papers").fetchone()
            return int(row["cnt"]) if row else 0

    def count_collections(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM collections").fetchone()
            return int(row["cnt"]) if row else 0

    @staticmethod
    def _row_to_summary(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "key": row["key"],
            "version": row["version"],
            "citekey": row["citekey"],
            "title": row["title"],
            "authors": json.loads(row["authors_json"] or "[]"),
            "author_short": row["author_short"],
            "year": row["year"],
            "doi": row["doi"],
            "publication": row["publication"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "collections": json.loads(row["collections_json"] or "[]"),
            "has_obsidian_note": bool(row["has_obsidian_note"]),
            "status": row["status"],
            "relevance_score": float(row["relevance_score"] or 0.0),
            "priority_score": float(row["priority_score"] or 0.0),
            "manual_bonus": float(row["manual_bonus"] or 0.0),
            "llm_analyzed": bool(row["llm_analyzed"]),
            "llm_analyzed_at": row["llm_analyzed_at"],
            "llm_source": row["llm_source"],
            "scite_total_citations": int(row["scite_total_citations"] or 0),
        }

    def list_papers(
        self,
        collection_key: str | None = None,
        tag: str | None = None,
        status: str | None = None,
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM papers"
        clauses: list[str] = []
        params: list[Any] = []

        if status in ("read", "unread"):
            clauses.append("status = ?")
            params.append(status)

        if collection_key:
            clauses.append(
                "EXISTS (SELECT 1 FROM json_each(papers.collections_json) WHERE value = ?)"
            )
            params.append(collection_key)

        if tag:
            clauses.append(
                "EXISTS (SELECT 1 FROM json_each(papers.tags_json) WHERE value = ?)"
            )
            params.append(tag)

        if clauses:
            query += " WHERE " + " AND ".join(clauses)

        query += " ORDER BY priority_score DESC, COALESCE(year, 0) DESC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()

        return [self._row_to_summary(row) for row in rows]

    def get_paper_by_citekey(self, citekey: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM papers WHERE citekey = ? LIMIT 1",
                (citekey,),
            ).fetchone()
        return self._row_to_summary(row) if row else None

    def get_paper_by_key(self, key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM papers WHERE key = ? LIMIT 1",
                (key,),
            ).fetchone()
        return self._row_to_summary(row) if row else None

    @staticmethod
    def _row_to_lookup_match(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "citekey": row["citekey"],
            "title": row["title"],
            "author_short": row["author_short"],
            "year": row["year"],
            "doi": row["doi"],
            "status": row["status"],
            "has_obsidian_note": bool(row["has_obsidian_note"]),
        }

    def lookup_paper(
        self,
        doi: str | None = None,
        arxiv_id: str | None = None,
        title: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        """Exact lookup by normalized DOI, arXiv ID, normalized title, or pasted query."""
        raw_query = (query or "").strip()
        if raw_query:
            if not doi:
                doi = extract_doi_from_text(raw_query)
            if not doi and not arxiv_id:
                arxiv_id = extract_arxiv_id_from_text(raw_query)
            if not doi and not arxiv_id and not title:
                title = raw_query

        norm_doi = normalize_doi(doi)
        norm_arxiv = normalize_arxiv_id(arxiv_id)
        norm_title = normalize_title(title)

        with self._connect() as conn:
            if norm_doi:
                row = conn.execute(
                    "SELECT * FROM papers WHERE doi_normalized = ? LIMIT 1",
                    (norm_doi,),
                ).fetchone()
                if row:
                    return {
                        "found": True,
                        "match_type": "doi",
                        "paper": self._row_to_lookup_match(row),
                    }

            if norm_arxiv:
                arxiv_doi = f"10.48550/arxiv.{norm_arxiv}"
                row = conn.execute(
                    "SELECT * FROM papers WHERE arxiv_id_normalized = ? OR doi_normalized = ? LIMIT 1",
                    (norm_arxiv, arxiv_doi),
                ).fetchone()
                if row:
                    return {
                        "found": True,
                        "match_type": "arxiv",
                        "paper": self._row_to_lookup_match(row),
                    }

            if norm_title and len(norm_title) >= 15 and len(norm_title.split()) >= 3:
                row = conn.execute(
                    "SELECT * FROM papers WHERE title_normalized = ? LIMIT 1",
                    (norm_title,),
                ).fetchone()
                if row:
                    return {
                        "found": True,
                        "match_type": "title",
                        "paper": self._row_to_lookup_match(row),
                    }

        return {"found": False, "match_type": "none", "paper": None}

    def upsert_papers(self, papers: list[dict[str, Any]]) -> None:
        if not papers:
            return
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        records = [
            (
                p["key"],
                p.get("version"),
                p["citekey"],
                p.get("title", "Untitled"),
                json.dumps(p.get("authors", [])),
                p.get("author_short"),
                p.get("year"),
                p.get("doi"),
                normalize_doi(p.get("doi")),
                extract_arxiv_id_from_paper(p),
                p.get("publication"),
                json.dumps(p.get("tags", [])),
                json.dumps(p.get("collections", [])),
                1 if p.get("has_obsidian_note") else 0,
                p.get("status", "unread"),
                float(p.get("relevance_score", 0.0) or 0.0),
                float(p.get("priority_score", 0.0) or 0.0),
                float(p.get("manual_bonus", 0.0) or 0.0),
                1 if p.get("llm_analyzed") else 0,
                str(p["llm_analyzed_at"]) if p.get("llm_analyzed_at") else None,
                str(p.get("llm_source", "neither")),
                int(p.get("scite_total_citations", 0) or 0),
                normalize_title(p.get("title", "Untitled")),
                now,
            )
            for p in papers
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO papers (
                    key, version, citekey, title, authors_json, author_short, year, doi, doi_normalized,
                    arxiv_id_normalized, publication, tags_json, collections_json, has_obsidian_note, status,
                    relevance_score, priority_score, manual_bonus, llm_analyzed, llm_analyzed_at, llm_source,
                    scite_total_citations, title_normalized, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    version = excluded.version,
                    citekey = excluded.citekey,
                    title = excluded.title,
                    authors_json = excluded.authors_json,
                    author_short = excluded.author_short,
                    year = excluded.year,
                    doi = excluded.doi,
                    doi_normalized = excluded.doi_normalized,
                    arxiv_id_normalized = excluded.arxiv_id_normalized,
                    publication = excluded.publication,
                    tags_json = excluded.tags_json,
                    collections_json = excluded.collections_json,
                    has_obsidian_note = excluded.has_obsidian_note,
                    status = excluded.status,
                    relevance_score = excluded.relevance_score,
                    priority_score = excluded.priority_score,
                    manual_bonus = excluded.manual_bonus,
                    llm_analyzed = excluded.llm_analyzed,
                    llm_analyzed_at = excluded.llm_analyzed_at,
                    llm_source = excluded.llm_source,
                    scite_total_citations = excluded.scite_total_citations,
                    title_normalized = excluded.title_normalized,
                    updated_at = excluded.updated_at;
                """,
                records,
            )

    def upsert_paper(self, paper: dict[str, Any]) -> None:
        self.upsert_papers([paper])

    def prune_missing_papers(self, active_keys: set[str]) -> list[str]:
        """Remove indexed papers whose Zotero keys are no longer active."""
        with self._connect() as conn:
            rows = conn.execute("SELECT key FROM papers").fetchall()
            stale_keys = sorted(
                str(r["key"]) for r in rows if str(r["key"]) not in active_keys
            )
            if stale_keys:
                conn.executemany(
                    "DELETE FROM papers WHERE key = ?",
                    [(key,) for key in stale_keys],
                )
        return stale_keys

    def update_bonus(
        self, citekey: str, manual_bonus: float, priority_score: float
    ) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "UPDATE papers SET manual_bonus = ?, priority_score = ?, has_obsidian_note = 1, updated_at = ? WHERE citekey = ?",
                (manual_bonus, priority_score, now, citekey),
            )

    def update_status(self, citekey: str, status: str) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "UPDATE papers SET status = ?, has_obsidian_note = 1, updated_at = ? WHERE citekey = ?",
                (status, now, citekey),
            )

    def update_citations(
        self, citekey: str, total_citations: int, priority_score: float
    ) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "UPDATE papers SET scite_total_citations = ?, priority_score = ?, updated_at = ? WHERE citekey = ?",
                (total_citations, priority_score, now, citekey),
            )

    def list_collections(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT key, name, parent_key FROM collections ORDER BY name ASC"
            ).fetchall()
            return [
                {"key": r["key"], "name": r["name"], "parent_key": r["parent_key"]}
                for r in rows
            ]

    def replace_collections(self, collections: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM collections")
            conn.executemany(
                "INSERT INTO collections (key, name, parent_key) VALUES (?, ?, ?)",
                [(c["key"], c["name"], c.get("parent_key")) for c in collections],
            )

    @staticmethod
    def build_summary_record(
        paper: dict[str, Any], obs_meta: dict[str, Any] | None
    ) -> dict[str, Any]:
        meta = obs_meta or {}
        analyzed_at = meta.get("llm_analyzed_at")
        return {
            **paper,
            "has_obsidian_note": obs_meta is not None,
            "status": meta.get("status", "unread"),
            "relevance_score": float(meta.get("relevance_score", 0.0) or 0.0),
            "priority_score": float(meta.get("priority_score", 0.0) or 0.0),
            "manual_bonus": float(meta.get("manual_bonus", 0.0) or 0.0),
            "llm_analyzed": bool(meta.get("llm_analyzed", False)),
            "llm_analyzed_at": str(analyzed_at) if analyzed_at else None,
            "llm_source": str(meta.get("llm_source", "neither")),
            "scite_total_citations": int(meta.get("scite_total_citations", 0) or 0),
        }

    def rebuild_from_sources(self, zot: Any, obs: Any) -> int:
        """Full index rebuild from Zotero + Obsidian frontmatter."""
        obs_meta_by_citekey: dict[str, dict[str, Any]] = {}
        obs_citekey_by_zotero_key: dict[str, str] = {}
        if obs.lit_dir.exists():
            for md_file in sorted(obs.lit_dir.glob("@*.md")):
                try:
                    post = frontmatter.loads(
                        md_file.read_text(encoding="utf-8", errors="ignore")
                    )
                    ck = str(post.metadata.get("citekey") or md_file.stem.lstrip("@"))
                    obs_meta_by_citekey[ck] = post.metadata
                    zkey = post.metadata.get("zotero_key")
                    if zkey:
                        obs_citekey_by_zotero_key[str(zkey)] = ck
                except Exception:
                    continue

        papers = sorted(
            zot.get_read_papers(limit=10000),
            key=lambda p: str(p.get("key") or ""),
        )
        seen_citekeys: set[str] = set(obs_citekey_by_zotero_key.values())
        records = []
        for p in papers:
            key = str(p.get("key") or "")
            if key in obs_citekey_by_zotero_key:
                ck = obs_citekey_by_zotero_key[key]
            else:
                ck = obs.resolve_citekey(p)
                if ck in seen_citekeys:
                    ck = f"{p['citekey']}_{key}"
            seen_citekeys.add(ck)
            p = {**p, "citekey": ck}
            records.append(self.build_summary_record(p, obs_meta_by_citekey.get(ck)))
        self.upsert_papers(records)
        self.prune_missing_papers({str(r["key"]) for r in records if r.get("key")})

        cols = zot.get_collections()
        self.replace_collections(cols)
        return len(records)
