"""
Paper Evidence Loader
---------------------
Shared extraction and formatting of paper evidence (Obsidian notes/highlights,
Zotero PDF full text, abstract/LLM summary, or external bibliography abstracts)
used by Citation Verifier, Claim Checker, Paper Q&A, and Scoping Review.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import re
from typing import Any, Literal

from .llm_service import LLMService
from .obsidian_service import ObsidianService
from .zotero_service import ZoteroService

logger = logging.getLogger(__name__)

EvidenceSource = Literal["full-text", "my-notes", "abstract", "neither"]

HIGHLIGHT_HEADINGS: tuple[str, ...] = (
    "## 🔬 Methods",
    "## 💡 Key Findings",
    "## 📌 Quotes",
    "## 📖 Context",
    "## ⚠️ Limitations & Research Gaps",
    "## ⚪ Other Highlights",
)

DEFAULT_MIN_FULL_TEXT_CHARS = 500
DEFAULT_FETCH_MAX_CHARS = 150_000
DEFAULT_PREPARED_MAX_CHARS = 150_000
_MIDDLE_TRUNCATION_MARKER = "[... middle section truncated ...]"


@dataclass
class PaperEvidence:
    key: str | None
    citekey: str | None
    title: str
    authors: list[str]
    year: int | None
    personal_notes: str
    highlights: str
    abstract: str
    llm_analysis: str
    prepared_full_text: str | None
    has_notes: bool
    has_full_text: bool
    pdf_truncated: bool
    evidence_source: EvidenceSource
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_bib_record(
        cls,
        *,
        title: str,
        abstract: str = "",
        authors: list[str] | None = None,
        year: int | None = None,
        key: str | None = None,
        citekey: str | None = None,
    ) -> PaperEvidence:
        """Construct PaperEvidence from an external .ris/.bib record."""
        clean_title = title.strip() or "Untitled"
        clean_abstract = abstract.strip()
        evidence_source: EvidenceSource = "abstract" if clean_abstract else "neither"
        return cls(
            key=key,
            citekey=citekey,
            title=clean_title,
            authors=list(authors or []),
            year=year,
            personal_notes="",
            highlights="",
            abstract=clean_abstract,
            llm_analysis="",
            prepared_full_text=None,
            has_notes=False,
            has_full_text=False,
            pdf_truncated=False,
            evidence_source=evidence_source,
        )


def parse_note_sections(content: str) -> dict[str, str]:
    """
    Extract abstract, personal notes, Zotero highlights, and LLM analysis
    from an Obsidian literature note body while stripping HTML comments and
    simplifying zotero:// deep links to plain page labels.
    """
    cleaned = re.sub(r"<!--[\s\S]*?-->", "", content)
    cleaned = re.sub(r"\(\[([^\]]+)\]\(zotero://[^)]+\)\)", r"(\1)", cleaned)

    abstract_lines: list[str] = []
    personal_lines: list[str] = []
    in_abstract = False
    in_personal_notes = False
    sections: dict[str, list[str]] = {}
    current_heading: str | None = None

    for raw_line in cleaned.splitlines():
        stripped = raw_line.strip()

        if in_personal_notes:
            if stripped:
                personal_lines.append(raw_line.rstrip())
            continue

        if stripped.startswith("> [!ABSTRACT]"):
            in_abstract = True
            current_heading = None
            continue

        if in_abstract:
            if stripped.startswith(">"):
                line_text = re.sub(r"^>\s?", "", raw_line).strip()
                if line_text:
                    abstract_lines.append(line_text)
                continue
            in_abstract = False

        if raw_line.startswith("## "):
            if stripped == ObsidianService.PERSONAL_NOTES_HEADER:
                in_personal_notes = True
                current_heading = None
            else:
                current_heading = stripped
                sections.setdefault(current_heading, [])
            continue

        if current_heading is not None and stripped:
            sections[current_heading].append(raw_line.rstrip())

    highlight_blocks: list[str] = []
    for heading in HIGHLIGHT_HEADINGS:
        lines = [
            line
            for line in sections.get(heading, [])
            if not re.match(r"^\*No .*\*$", line.strip())
        ]
        if lines:
            highlight_blocks.append(f"{heading}\n" + "\n".join(lines))

    llm_lines: list[str] = []
    for heading, lines in sections.items():
        if heading.startswith("## 🤖 LLM Analysis") and lines:
            llm_lines.extend(lines)

    return {
        "abstract": "\n".join(abstract_lines).strip(),
        "personal_notes": "\n".join(personal_lines).strip(),
        "highlights": "\n\n".join(highlight_blocks).strip(),
        "llm_analysis": "\n".join(llm_lines).strip(),
    }


def load_library_evidence(
    paper: dict[str, Any],
    obs: ObsidianService,
    zot: ZoteroService | None,
    *,
    max_chars: int = DEFAULT_PREPARED_MAX_CHARS,
    fetch_max_chars: int | None = None,
    min_full_text_chars: int = DEFAULT_MIN_FULL_TEXT_CHARS,
) -> PaperEvidence:
    """
    Load and classify available evidence for a library paper from its Obsidian
    note and Zotero PDF full text.
    """
    paper_key = str(paper.get("key") or "")
    citekey = str(paper.get("citekey") or "")
    title = str(paper.get("title") or "Untitled")
    authors = list(paper.get("authors") or [])
    year = paper.get("year")
    warnings: list[str] = []

    note: dict[str, Any] | None = None
    if citekey:
        try:
            note = obs.get_literature_note(citekey)
        except ValueError:
            note = None

    sections = (
        parse_note_sections(str(note.get("content") or ""))
        if note
        else {
            "abstract": "",
            "personal_notes": "",
            "highlights": "",
            "llm_analysis": "",
        }
    )
    abstract = sections["abstract"] or str(paper.get("abstract") or "").strip()
    has_notes = bool(sections["personal_notes"] or sections["highlights"])

    full_text: str | None = None
    fetch_limit = (
        fetch_max_chars
        if fetch_max_chars is not None
        else max(DEFAULT_FETCH_MAX_CHARS, max_chars)
    )
    if paper_key and zot is not None:
        try:
            full_text = zot.get_pdf_full_text(paper_key, max_chars=fetch_limit)
        except Exception as exc:
            logger.warning(
                "Failed to extract PDF full text for %s (%s): %s",
                citekey or paper_key,
                paper_key,
                exc,
            )
            warnings.append(
                f"Could not read PDF full text for @{citekey or paper_key}: {exc}"
            )
            full_text = None

    has_full_text = bool(full_text and len(full_text.strip()) >= min_full_text_chars)
    prepared_full_text: str | None = None
    pdf_truncated = False
    if has_full_text and full_text is not None:
        prepared_full_text = LLMService._prepare_paper_text(
            full_text, max_chars=max_chars
        )
        pdf_truncated = (len(full_text) >= fetch_limit) or (
            _MIDDLE_TRUNCATION_MARKER in prepared_full_text
        )

    if has_full_text:
        evidence_source: EvidenceSource = "full-text"
    elif has_notes:
        evidence_source = "my-notes"
    elif sections["llm_analysis"] or abstract:
        evidence_source = "abstract"
    else:
        evidence_source = "neither"

    return PaperEvidence(
        key=paper_key or None,
        citekey=citekey or None,
        title=title,
        authors=authors,
        year=year,
        personal_notes=sections["personal_notes"],
        highlights=sections["highlights"],
        abstract=abstract,
        llm_analysis=sections["llm_analysis"],
        prepared_full_text=prepared_full_text,
        has_notes=has_notes,
        has_full_text=has_full_text,
        pdf_truncated=pdf_truncated,
        evidence_source=evidence_source,
        warnings=warnings,
    )


def format_evidence_blob(evidence: PaperEvidence) -> str:
    """Format PaperEvidence into a standardized prompt context block."""
    year_label = str(evidence.year) if evidence.year else "n.d."
    header = (
        f"Paper: [@{evidence.citekey}] {evidence.title} ({year_label})"
        if evidence.citekey
        else f"Paper: {evidence.title} ({year_label})"
    )
    parts: list[str] = [header]

    if evidence.has_notes:
        parts.append("[USER NOTES & HIGHLIGHTS — PRIORITIZE]")
        if evidence.personal_notes:
            parts.append(f"Personal Notes:\n{evidence.personal_notes}")
        if evidence.highlights:
            parts.append(f"Highlights:\n{evidence.highlights}")

    if evidence.has_full_text and evidence.prepared_full_text:
        parts.append(f"[FULL-TEXT PDF PAGES]\n{evidence.prepared_full_text}")
    else:
        if evidence.llm_analysis:
            parts.append(f"[LLM SUMMARY]\n{evidence.llm_analysis}")
        if evidence.abstract:
            parts.append(f"[ABSTRACT]\n{evidence.abstract}")

    return "\n\n".join(parts)
