"""
Obsidian Service
----------------
Manages reading, creating, and updating Markdown literature notes
and concept notes within the linked Obsidian vault (./obsidian).

Folders Managed:
- `01-Literature/`: Atomic notes for each paper (`@citekey.md`).
- `02-Concepts/`: Topic and method hub notes (`[[Hyperspectral]]`, `[[Transformer]]`).
- `03-Research-Gaps/`: Dynamic Dataview tables and synthesis boards.

Features Implemented:
1. Directory Management: ensure_directories()
2. Literature Note Generator & Non-Destructive Updater: create_or_update_literature_note()
   - YAML Frontmatter with Better BibTeX citekey and Scite tallies
   - 4-Color categorized highlights with clickable zotero://open-pdf/... deep links
   - Methodologies with [[wikilinks]]
   - Limitations and Scite.ai contrasting evidence
   - Non-destructive preservation of '## 📝 My Personal Reading Notes'
3. Note Querying & Search: get_literature_note(), list_all_notes()
"""

import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast
import frontmatter
from ..atomic_io import atomic_write_text
from ..config import settings
from ..exceptions import InvalidCitekeyError
from .index_service import normalize_doi, normalize_title
from .scoring import (
    calculate_priority_score,
    parse_optional_year,
    resolve_relevance_score,
)

logger = logging.getLogger(__name__)


class ObsidianService:
    PERSONAL_NOTES_HEADER = "## 📝 My Personal Reading Notes"
    _FORBIDDEN_FILENAME_CHARS = ("/", "\\", "\x00", "*", '"', "<", ">", "|", "?")

    def __init__(self, vault_path: str | Path | None = None):
        self.vault_path = (
            Path(vault_path) if vault_path else Path(settings.obsidian_vault_path)
        )
        self.lit_dir = self.vault_path / "01-Literature"
        self.concepts_dir = self.vault_path / "02-Concepts"
        self.gaps_dir = self.vault_path / "03-Research-Gaps"
        self._locks_guard = threading.Lock()
        self._note_locks: dict[Path, threading.Lock] = {}

    def _note_lock(self, file_path: Path) -> threading.Lock:
        with self._locks_guard:
            lock = self._note_locks.get(file_path)
            if lock is None:
                lock = threading.Lock()
                self._note_locks[file_path] = lock
            return lock

    def ensure_directories(self) -> dict[str, bool]:
        """Create standard vault folders (01 to 03) if they do not exist."""
        created = {}
        for directory in (self.lit_dir, self.concepts_dir, self.gaps_dir):
            if not directory.exists():
                directory.mkdir(parents=True, exist_ok=True)
                created[directory.name] = True
            else:
                created[directory.name] = False
        return created

    def _resolve_note_path(self, citekey: str) -> Path:
        """Resolve @citekey.md safely inside 01-Literature/, rejecting unsafe characters."""
        if (
            not citekey
            or any(c in citekey for c in self._FORBIDDEN_FILENAME_CHARS)
            or ".." in citekey
        ):
            raise InvalidCitekeyError(f"Invalid citekey: {citekey!r}")
        safe_stem = citekey.replace(":", "-")
        lit_root = self.lit_dir.resolve()
        note_path = (lit_root / f"@{safe_stem}.md").resolve()
        if not note_path.is_relative_to(lit_root):
            raise InvalidCitekeyError(
                f"Citekey escapes literature directory: {citekey!r}"
            )
        return note_path

    @staticmethod
    def _note_belongs_to_paper(
        existing_meta: dict[str, Any], paper_metadata: dict[str, Any]
    ) -> bool:
        """Determine whether an existing note belongs to `paper_metadata`."""
        zotero_key = str(paper_metadata.get("key") or "")
        existing_zkey = existing_meta.get("zotero_key")
        if existing_zkey:
            return bool(zotero_key and str(existing_zkey) == zotero_key)

        # Legacy note without zotero_key: match by normalized DOI, then normalized title
        paper_doi = normalize_doi(paper_metadata.get("doi"))
        raw_existing_doi = existing_meta.get("doi")
        existing_doi = normalize_doi(
            str(raw_existing_doi) if raw_existing_doi else None
        )
        if paper_doi and existing_doi:
            return paper_doi == existing_doi

        paper_title = normalize_title(paper_metadata.get("title"))
        raw_existing_title = existing_meta.get("title")
        existing_title = normalize_title(
            str(raw_existing_title) if raw_existing_title else None
        )
        if paper_title and existing_title:
            return paper_title == existing_title

        return False

    def resolve_citekey(self, paper_metadata: dict[str, Any]) -> str:
        """
        Resolve the non-colliding citekey for `paper_metadata` without mutating it.
        Uses `{citekey}_{zotero_key}` if `@citekey.md` exists and belongs to another paper.
        """
        base = str(paper_metadata.get("citekey") or "unknown")
        zotero_key = paper_metadata.get("key")
        if not zotero_key:
            return base

        file_path = self._resolve_note_path(base)
        if not file_path.exists():
            return base

        try:
            probe = frontmatter.loads(file_path.read_text(errors="ignore"))
            existing_meta = cast(dict[str, Any], probe.metadata)
        except Exception:
            return base

        if self._note_belongs_to_paper(existing_meta, paper_metadata):
            return base
        return f"{base}_{zotero_key}"

    def note_exists(self, citekey: str) -> bool:
        """Check if an atomic note for @citekey exists in 01-Literature/."""
        return self._resolve_note_path(citekey).exists()

    def is_llm_analyzed(self, citekey: str) -> bool:
        """Return True if @citekey.md exists and already has `llm_analyzed: true`."""
        file_path = self._resolve_note_path(citekey)
        if not file_path.exists():
            return False
        try:
            post = frontmatter.loads(file_path.read_text(errors="ignore"))
            return bool(post.metadata.get("llm_analyzed", False))
        except Exception:
            return False

    def _extract_existing_personal_notes(self, file_path: Path) -> str | None:
        """
        Extract user's manual notes under '## 📝 My Personal Reading Notes'
        to ensure they are never overwritten during re-sync.
        Strips the default placeholder comment if present.
        """
        if not file_path.exists():
            return None

        try:
            content = file_path.read_text(errors="ignore")
            if self.PERSONAL_NOTES_HEADER in content:
                parts = content.split(self.PERSONAL_NOTES_HEADER, 1)
                personal_text = parts[1].strip()
                # Remove default HTML placeholder comment
                cleaned = re.sub(
                    r"<!--.*?-->", "", personal_text, flags=re.DOTALL
                ).strip()
                if cleaned:
                    return cleaned
        except Exception as e:
            logger.warning(
                "Could not read existing personal notes from %s: %s", file_path, e
            )
        return None

    @staticmethod
    def _format_annotation_entry(a: dict[str, Any], badge: str) -> str:
        """Format a single Zotero highlight/annotation with page deep-link and optional comment."""
        page = a.get("page", 1)
        link = a.get("deep_link", "")
        text = (a.get("text") or "").replace("\n", " ").strip()
        comment = a.get("comment")

        entry = f'- {badge} *"{text}"* ([p. {page}]({link}))'
        if comment:
            entry += f"\n  > **Note:** {comment}"
        return entry

    def create_or_update_literature_note(
        self,
        paper_metadata: dict[str, Any],
        annotations: list[dict[str, Any]] | None = None,
        quick_finding: str | None = None,
        methods: list[str] | None = None,
        topics: list[str] | None = None,
        limitations: list[str] | None = None,
        scite_metrics: dict[str, int] | None = None,
        contrasting_snippets: list[dict[str, Any]] | None = None,
        llm_insights: dict[str, Any] | None = None,
        llm_source: str | None = None,
        priority_scores: dict[str, float] | None = None,
    ) -> Path:
        """
        Write or non-destructively update an atomic literature note (@citekey.md).
        Tracks whether the paper was read by the user (`status`) and whether/how
        it was analyzed by the LLM (`llm_analyzed`, `llm_analyzed_at`, `llm_source`).
        """
        self.ensure_directories()

        citekey = self.resolve_citekey(paper_metadata)
        zotero_key = paper_metadata.get("key")
        file_path = self._resolve_note_path(citekey)
        annotations = annotations or []
        methods = methods or []
        topics = topics or []
        limitations = limitations or []
        scite_metrics = scite_metrics or {
            "supporting": 0,
            "contrasting": 0,
            "mentioning": 0,
        }

        with self._note_lock(file_path):
            # Preserve existing user handwritten notes if file already exists
            existing_personal_notes = self._extract_existing_personal_notes(file_path)

            # Preserve existing LLM status/section and contrasting snippets if re-syncing without re-fetching
            existing_llm_section: str | None = None
            existing_contrasting_section: str | None = None
            existing_llm_meta: dict[str, Any] = {}
            if file_path.exists():
                try:
                    existing_post = frontmatter.loads(
                        file_path.read_text(errors="ignore")
                    )
                    existing_llm_meta = {
                        "llm_analyzed": existing_post.metadata.get(
                            "llm_analyzed", False
                        ),
                        "llm_analyzed_at": existing_post.metadata.get(
                            "llm_analyzed_at"
                        ),
                        "llm_source": existing_post.metadata.get(
                            "llm_source", "neither"
                        ),
                        "relevance_score": existing_post.metadata.get(
                            "relevance_score", 0.0
                        ),
                        "priority_score": existing_post.metadata.get(
                            "priority_score", 0.0
                        ),
                        "manual_bonus": existing_post.metadata.get("manual_bonus", 0.0),
                        "status_override": existing_post.metadata.get(
                            "status_override"
                        ),
                    }
                    llm_match = re.search(
                        r"(## 🤖 LLM Analysis.*?)(?=\n## |\Z)",
                        existing_post.content,
                        re.DOTALL,
                    )
                    if llm_match:
                        existing_llm_section = llm_match.group(1).strip()
                    contrasting_match = re.search(
                        r"(## ⚖️ Scite\.ai Contrasting Evidence.*?)(?=\n## |\Z)",
                        existing_post.content,
                        re.DOTALL,
                    )
                    if contrasting_match:
                        existing_contrasting_section = contrasting_match.group(
                            1
                        ).strip()
                except Exception:
                    pass

            # ---------------------------------------------------------------------
            # 1. Frontmatter Metadata (Zotero tags as single source of truth)
            # ---------------------------------------------------------------------
            raw_zotero_tags = paper_metadata.get("tags", [])
            tags = [
                re.sub(r"\s+", "-", t.strip())
                for t in raw_zotero_tags
                if isinstance(t, str) and t.strip()
            ]

            if llm_insights is not None:
                llm_analyzed = True
                llm_analyzed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                resolved_llm_source = llm_source or "abstract"
            else:
                llm_analyzed = existing_llm_meta.get("llm_analyzed", False)
                llm_analyzed_at = existing_llm_meta.get("llm_analyzed_at")
                resolved_llm_source = llm_source or existing_llm_meta.get(
                    "llm_source", "neither"
                )

            resolved_relevance = (
                priority_scores.get("relevance_score", 0.0)
                if priority_scores is not None
                else existing_llm_meta.get("relevance_score", 0.0)
            )
            resolved_priority = (
                priority_scores.get("priority_score", 0.0)
                if priority_scores is not None
                else existing_llm_meta.get("priority_score", 0.0)
            )
            resolved_bonus = (
                priority_scores.get("manual_bonus", 0.0)
                if priority_scores is not None
                else existing_llm_meta.get("manual_bonus", 0.0)
            )

            status_override = existing_llm_meta.get("status_override")
            resolved_status = (
                status_override
                if status_override in ("read", "unread")
                else ("read" if annotations else "unread")
            )

            meta = {
                "citekey": citekey,
                **({"zotero_key": zotero_key} if zotero_key else {}),
                "title": paper_metadata.get("title", "Untitled"),
                "authors": paper_metadata.get("authors", []),
                "year": paper_metadata.get("year"),
                "doi": paper_metadata.get("doi"),
                "status": resolved_status,
                **(
                    {"status_override": status_override}
                    if status_override in ("read", "unread")
                    else {}
                ),
                "relevance_score": resolved_relevance,
                "priority_score": resolved_priority,
                "manual_bonus": resolved_bonus,
                "llm_analyzed": llm_analyzed,
                "llm_analyzed_at": llm_analyzed_at,
                "llm_source": resolved_llm_source,
                "tags": tags,
                "scite_supporting": scite_metrics.get("supporting", 0),
                "scite_contrasting": scite_metrics.get("contrasting", 0),
                "scite_mentioning": scite_metrics.get("mentioning", 0),
                "scite_total_citations": scite_metrics.get(
                    "total", scite_metrics.get("total_citations", 0)
                ),
            }

            # ---------------------------------------------------------------------
            # 2. Section Partitioning of Annotations
            # ---------------------------------------------------------------------
            method_annots = [a for a in annotations if a.get("category") == "method"]
            finding_annots = [a for a in annotations if a.get("category") == "finding"]
            quote_annots = [a for a in annotations if a.get("category") == "quote"]
            context_annots = [a for a in annotations if a.get("category") == "context"]
            limitation_annots = [
                a for a in annotations if a.get("category") == "limitation"
            ]
            other_annots = [a for a in annotations if a.get("category") == "other"]

            # ---------------------------------------------------------------------
            # 3. Construct Markdown Body (Starts directly with Abstract)
            # ---------------------------------------------------------------------
            body_sections: list[str] = []

            # Abstract Callout (if available)
            abstract = paper_metadata.get("abstract")
            if abstract:
                clean_abstract = "\n> ".join(abstract.strip().splitlines())
                body_sections.append(f"> [!ABSTRACT]\n> {clean_abstract}\n")

            def append_highlight_section(
                title: str, items: list[dict[str, Any]], badge: str, empty_msg: str
            ) -> None:
                body_sections.append(title)
                if items:
                    for item in items:
                        body_sections.append(self._format_annotation_entry(item, badge))
                    body_sections.append("")
                else:
                    body_sections.append(f"*{empty_msg}*\n")

            # 1. Methods
            body_sections.append("## 🔬 Methods")
            if methods:
                body_sections.append(
                    f"- **Tags/Models**: {', '.join(f'[[{m}]]' for m in methods)}"
                )
            if method_annots:
                for item in method_annots:
                    body_sections.append(self._format_annotation_entry(item, "🟢"))
                body_sections.append("")
            elif not methods:
                body_sections.append("*No methodology highlights recorded.*\n")
            else:
                body_sections.append("")

            # 2. Key Findings
            append_highlight_section(
                "## 💡 Key Findings",
                finding_annots,
                "🟡",
                "No key finding highlights recorded.",
            )

            # 3. Quotes
            append_highlight_section(
                "## 📌 Quotes", quote_annots, "🟣", "No quote highlights recorded."
            )

            # 4. Context
            append_highlight_section(
                "## 📖 Context", context_annots, "🔵", "No context highlights recorded."
            )

            # 5. Limitations
            body_sections.append("## ⚠️ Limitations & Research Gaps")
            if limitations or limitation_annots:
                for lim in limitations:
                    prefix = "- " if not lim.startswith("- ") else ""
                    body_sections.append(f"{prefix}{lim}")
                for item in limitation_annots:
                    body_sections.append(self._format_annotation_entry(item, "🔴"))
                body_sections.append("")
            else:
                body_sections.append("*No explicit limitations noted yet.*\n")

            # Other uncategorized highlights (only if present)
            if other_annots:
                append_highlight_section(
                    "## ⚪ Other Highlights", other_annots, "⚪", ""
                )

            # Scite.ai Contrasting Evidence
            if contrasting_snippets:
                body_sections.append(
                    "## ⚖️ Scite.ai Contrasting Evidence (Contested Claims)"
                )
                for s in contrasting_snippets:
                    c_doi = s.get("citing_doi", "")
                    c_title = s.get("citing_title") or f"DOI: {c_doi}"
                    snippet = s.get("snippet", "").replace("\n", " ").strip()
                    body_sections.append(
                        f'- **Disputed by {c_title}:**\n  > "{snippet}"'
                    )
                body_sections.append("")
            elif contrasting_snippets is None and existing_contrasting_section:
                body_sections.append(existing_contrasting_section + "\n")

            # LLM Structured Analysis (separated from user highlights)
            if llm_insights is not None:
                body_sections.append(
                    f"## 🤖 LLM Analysis (Source: {resolved_llm_source})"
                )
                method_study = llm_insights.get("method_of_study")
                if method_study:
                    body_sections.append(f"- **Method of Study:** {method_study}")
                kf = llm_insights.get("key_findings", [])
                if kf:
                    body_sections.append("- **Key Findings:**")
                    for item in kf:
                        body_sections.append(f"  - {item}")
                lims = llm_insights.get("limitations", [])
                if lims:
                    body_sections.append("- **Limitations:**")
                    for item in lims:
                        body_sections.append(f"  - {item}")
                body_sections.append("")
            elif existing_llm_section:
                body_sections.append(existing_llm_section + "\n")

            # Protected User Notes Section
            body_sections.append(self.PERSONAL_NOTES_HEADER)
            if existing_personal_notes:
                body_sections.append(existing_personal_notes)
            else:
                body_sections.append(
                    "<!-- You can write your personal thoughts, meeting notes, or project ideas here.\n"
                    "     The sync script will NEVER overwrite this section when updating! -->\n"
                )

            # ---------------------------------------------------------------------
            # 4. Write Frontmatter & Content to File
            # ---------------------------------------------------------------------
            full_content = "\n".join(body_sections)
            post = frontmatter.Post(full_content, **meta)

            atomic_write_text(file_path, frontmatter.dumps(post) + "\n")
            return file_path

    # -------------------------------------------------------------------------
    # Note Querying & Updates
    # -------------------------------------------------------------------------
    def get_literature_note(self, citekey: str) -> dict[str, Any] | None:
        """Read and parse an existing literature note."""
        file_path = self._resolve_note_path(citekey)
        if not file_path.exists():
            return None

        post = frontmatter.loads(file_path.read_text(errors="ignore"))
        return {
            "citekey": post.metadata.get("citekey", citekey),
            "metadata": post.metadata,
            "content": post.content,
            "path": str(file_path),
        }

    def update_bonus(
        self, citekey: str, manual_bonus: float
    ) -> dict[str, float] | None:
        """Update manual_bonus in an existing note and deterministically recompute priority_score."""
        file_path = self._resolve_note_path(citekey)
        with self._note_lock(file_path):
            if not file_path.exists():
                return None

            post = frontmatter.loads(file_path.read_text(errors="ignore"))
            meta = cast(dict[str, Any], post.metadata)
            new_bonus = round(manual_bonus, 1)
            total_citations = int(meta.get("scite_total_citations", 0) or 0)
            year = parse_optional_year(meta.get("year"))
            relevance_score = resolve_relevance_score(
                meta, total_citations=total_citations, year=year
            )

            scores = calculate_priority_score(
                relevance_score=relevance_score,
                total_citations=total_citations,
                year=year,
                manual_bonus=new_bonus,
            )
            post.metadata["relevance_score"] = relevance_score
            post.metadata["manual_bonus"] = new_bonus
            post.metadata["priority_score"] = scores["priority_score"]
            atomic_write_text(file_path, frontmatter.dumps(post) + "\n")
            return {
                "manual_bonus": new_bonus,
                "priority_score": scores["priority_score"],
            }

    def update_citations_and_score(
        self, citekey: str, tallies: dict[str, int] | None = None
    ) -> dict[str, Any] | None:
        """
        Recalculate priority_score (with optional refreshed Scite tallies) and persist
        updated frontmatter only when values changed.
        """
        file_path = self._resolve_note_path(citekey)
        with self._note_lock(file_path):
            if not file_path.exists():
                return None

            post = frontmatter.loads(file_path.read_text(errors="ignore"))
            meta = cast(dict[str, Any], post.metadata)
            old_total = int(meta.get("scite_total_citations", 0) or 0)
            old_priority = float(meta.get("priority_score", 0.0) or 0.0)
            old_bonus = float(meta.get("manual_bonus", 0.0) or 0.0)
            year = parse_optional_year(meta.get("year"))
            relevance_score = resolve_relevance_score(
                meta, total_citations=old_total, year=year
            )

            new_total = (
                int(tallies.get("total", 0) or 0) if tallies is not None else old_total
            )
            scores = calculate_priority_score(
                relevance_score=relevance_score,
                total_citations=new_total,
                year=year,
                manual_bonus=old_bonus,
            )
            new_priority = scores["priority_score"]
            changed = (
                new_total != old_total
                or new_priority != old_priority
                or meta.get("relevance_score") != relevance_score
            )

            if tallies is not None:
                post.metadata["scite_supporting"] = int(
                    tallies.get("supporting", 0) or 0
                )
                post.metadata["scite_contrasting"] = int(
                    tallies.get("contrasting", 0) or 0
                )
                post.metadata["scite_mentioning"] = int(
                    tallies.get("mentioning", 0) or 0
                )
                post.metadata["scite_total_citations"] = new_total

            if changed or tallies is not None:
                post.metadata["relevance_score"] = relevance_score
                post.metadata["priority_score"] = new_priority
                atomic_write_text(file_path, frontmatter.dumps(post) + "\n")

            return {
                "citekey": citekey,
                "total_citations": new_total,
                "priority_score": new_priority,
                "changed": new_total != old_total or new_priority != old_priority,
            }

    def update_status(self, citekey: str, status: str) -> bool:
        """Update read/unread status and status_override in an existing note."""
        file_path = self._resolve_note_path(citekey)
        with self._note_lock(file_path):
            if not file_path.exists():
                return False

            post = frontmatter.loads(file_path.read_text(errors="ignore"))
            post.metadata["status"] = status
            post.metadata["status_override"] = status
            atomic_write_text(file_path, frontmatter.dumps(post) + "\n")
            return True

    def list_all_notes(self) -> list[dict[str, Any]]:
        """List all @citekey.md notes currently stored in 01-Literature/."""
        if not self.lit_dir.exists():
            return []

        notes = []
        for p in self.lit_dir.glob("@*.md"):
            try:
                post = frontmatter.loads(p.read_text(errors="ignore"))
                notes.append(
                    {
                        "citekey": post.metadata.get("citekey", p.stem.lstrip("@")),
                        "title": post.metadata.get("title", p.stem),
                        "year": post.metadata.get("year"),
                        "doi": post.metadata.get("doi"),
                        "status": post.metadata.get("status", "unread"),
                        "scite_contrasting": post.metadata.get("scite_contrasting", 0),
                        "path": str(p),
                    }
                )
            except Exception:
                continue

        notes.sort(key=lambda x: str(x.get("year") or ""), reverse=True)
        return notes
