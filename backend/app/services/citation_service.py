"""
Citation Service
----------------
Stage 1 (and later Stage 2) of the Citation Finder pipeline defined in CITATION_FINDER_SPEC.md.
Screens eligible papers (those indexed in SQLite with an existing Obsidian @citekey.md note)
using compact priority-ordered paper cards packed dynamically by character/token budget.
"""

import logging
import re
import threading
import time
from typing import Any, Callable

from .index_service import IndexService
from .llm_service import LLMService
from .obsidian_service import ObsidianService
from .zotero_service import ZoteroService

logger = logging.getLogger(__name__)


class CitationService:
    DEFAULT_MODEL = "gemma4:26b-a4b"
    DEFAULT_BATCH_MAX_CHARS = 100_000
    DEFAULT_BATCH_MAX_PAPERS = 80
    DEFAULT_MAX_CARD_CHARS = 6_000
    DEFAULT_MAX_WORKERS = 10
    DEFAULT_WAVE_SIZE = 18
    DEFAULT_WAVE_WINDOW_SECONDS = 60.0
    DEFAULT_VERIFY_FULL_TEXT_MAX_CHARS = 75_000

    _VALID_STANCES = ("supporting", "contrasting", "context", "weak")
    _STANCE_RANK = {"supporting": 4, "contrasting": 3, "context": 2, "weak": 1}
    _VALID_QUOTE_SOURCES = ("my-notes", "full-text", "abstract")

    _HIGHLIGHT_HEADINGS = (
        "## 🔬 Methods",
        "## 💡 Key Findings",
        "## 📌 Quotes",
        "## 📖 Context",
        "## ⚠️ Limitations & Research Gaps",
        "## ⚪ Other Highlights",
    )

    def __init__(
        self,
        index_service: IndexService | None = None,
        obsidian_service: ObsidianService | None = None,
        llm_service: LLMService | None = None,
        zotero_service: ZoteroService | None = None,
        model: str | None = None,
    ):
        self.idx = index_service or IndexService()
        self.obs = obsidian_service or ObsidianService()
        self.model = model or self.DEFAULT_MODEL
        self.llm = llm_service or LLMService(model=self.model)
        self._zot: ZoteroService | None = zotero_service
        self._zot_lock = threading.Lock()

    def _run_in_waves(
        self,
        items: list[Any],
        worker_fn: Callable[[Any], Any],
        *,
        max_workers: int,
        wave_size: int,
        wave_window_seconds: float,
    ) -> list[tuple[Any, Exception | None]]:
        """Run `worker_fn` across items in rate-limited waves, capturing per-item errors."""
        workers = max(1, min(max_workers, self.DEFAULT_MAX_WORKERS))
        step = max(1, wave_size)

        def safe_worker(item: Any) -> tuple[Any, Exception | None]:
            try:
                return worker_fn(item), None
            except Exception as exc:
                return None, exc

        results: list[tuple[Any, Exception | None]] = []
        for start in range(0, len(items), step):
            wave_started = time.monotonic()
            wave = items[start : start + step]
            results.extend(
                self.llm.run_parallel(wave, safe_worker, max_workers=workers)
            )
            has_more_waves = (start + step) < len(items)
            if has_more_waves and wave_window_seconds > 0:
                remaining = wave_window_seconds - (time.monotonic() - wave_started)
                if remaining > 0:
                    time.sleep(remaining)
        return results

    def _get_zotero(self) -> ZoteroService:
        """Lazily initialize ZoteroService in a thread-safe manner when Stage 2 needs PDF full-text."""
        if self._zot is None:
            with self._zot_lock:
                if self._zot is None:
                    self._zot = ZoteroService()
        return self._zot

    @staticmethod
    def _parse_note_sections(content: str) -> dict[str, str]:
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
        for heading in CitationService._HIGHLIGHT_HEADINGS:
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

    @classmethod
    def _build_paper_card(
        cls,
        paper: dict[str, Any],
        note_content: str,
        max_chars: int = DEFAULT_MAX_CARD_CHARS,
    ) -> dict[str, Any]:
        """
        Build a compact screening card prioritizing user notes/highlights over
        LLM summary and falling back to Abstract when no LLM summary exists.
        """
        sections = cls._parse_note_sections(note_content)
        has_notes = bool(sections["personal_notes"] or sections["highlights"])

        citekey = str(paper.get("citekey", "unknown"))
        title = str(paper.get("title") or "Untitled")
        year = paper.get("year")
        year_label = str(year) if year else "n.d."

        parts: list[str] = [f"[@{citekey}] {title} ({year_label})"]

        if has_notes:
            parts.append("[USER NOTES & HIGHLIGHTS — PRIORITIZE]")
            if sections["personal_notes"]:
                parts.append(f"Personal Notes:\n{sections['personal_notes']}")
            if sections["highlights"]:
                parts.append(f"Highlights:\n{sections['highlights']}")

        if sections["llm_analysis"]:
            parts.append(f"LLM Summary:\n{sections['llm_analysis']}")
        elif sections["abstract"]:
            parts.append(f"Abstract:\n{sections['abstract']}")

        card_text = "\n\n".join(parts)
        if len(card_text) > max_chars:
            suffix = "\n... [truncated]"
            cutoff = max(0, max_chars - len(suffix))
            card_text = card_text[:cutoff].rstrip() + suffix

        return {
            "key": paper.get("key", ""),
            "citekey": citekey,
            "title": title,
            "authors": paper.get("authors", []),
            "year": year,
            "priority_score": float(paper.get("priority_score", 0.0) or 0.0),
            "has_notes": has_notes,
            "card_text": card_text,
        }

    @staticmethod
    def _pack_batches(
        cards: list[dict[str, Any]],
        max_chars: int = DEFAULT_BATCH_MAX_CHARS,
        max_papers: int = DEFAULT_BATCH_MAX_PAPERS,
    ) -> list[list[dict[str, Any]]]:
        """Dynamically pack cards into batches bounded by character budget and paper count."""
        if not cards:
            return []

        separator_len = len("\n---\n")
        batches: list[list[dict[str, Any]]] = []
        current_batch: list[dict[str, Any]] = []
        current_chars = 0

        for card in cards:
            card_len = len(card["card_text"])
            added_chars = card_len + (separator_len if current_batch else 0)
            if current_batch and (
                current_chars + added_chars > max_chars
                or len(current_batch) >= max_papers
            ):
                batches.append(current_batch)
                current_batch = [card]
                current_chars = card_len
            else:
                current_batch.append(card)
                current_chars += added_chars

        if current_batch:
            batches.append(current_batch)

        return batches

    @staticmethod
    def _parse_score(raw: Any) -> int:
        """Defensively parse integer relevance rating (0..5) from ints, floats, or strings like '4/5'."""
        if isinstance(raw, bool):
            return 0
        if isinstance(raw, (int, float)):
            return max(0, min(5, int(round(raw))))
        if isinstance(raw, str):
            match = re.search(r"([0-5])", raw.strip())
            if match:
                return int(match.group(1))
        return 0

    def _screen_batch(
        self, claim: str, batch: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Ask the LLM to score and select candidate papers from one batch against the claim."""
        cards_by_citekey = {card["citekey"]: card for card in batch}
        cards_blob = "\n---\n".join(card["card_text"] for card in batch)

        prompt = f"""You are screening academic papers to find the best citations for a manuscript statement or claim.

Target Claim / Context:
{claim}

Instructions:
- Evaluate every paper card below against the target claim.
- Give extra attention to papers marked [USER NOTES & HIGHLIGHTS — PRIORITIZE] when their notes or highlights relate to the claim.
- Include ONLY papers with relevance score >= 2 (on a 1-5 scale, where 2 = useful background/context, 3 = moderately relevant, 4 = strong support or contrast, 5 = direct primary citation).
- Use the exact citekey shown in [@citekey] (without the '@' prefix).
- Return ONLY a valid JSON object of the form:
{{"matches": [{{"citekey": "...", "score": 1-5, "rationale": "1 concise sentence"}}]}}
- If no papers in this batch match, return {{"matches": []}}.

Paper Cards:
{cards_blob}
"""

        result = self.llm.chat_json(prompt, temperature=0.1, model=self.model)
        raw_matches = result.get("matches", [])
        if not isinstance(raw_matches, list):
            return []

        deduped: dict[str, dict[str, Any]] = {}
        for entry in raw_matches:
            if not isinstance(entry, dict):
                continue
            raw_ck = str(entry.get("citekey") or "").strip().lstrip("@")
            card = cards_by_citekey.get(raw_ck)
            if card is None:
                continue

            score = self._parse_score(entry.get("score"))
            if score < 2:
                continue

            rationale = str(entry.get("rationale") or "").strip()
            candidate = {
                "key": card["key"],
                "citekey": card["citekey"],
                "title": card["title"],
                "authors": card["authors"],
                "year": card["year"],
                "priority_score": card["priority_score"],
                "has_notes": card["has_notes"],
                "score": score,
                "rationale": rationale,
            }
            existing = deduped.get(raw_ck)
            if existing is None or candidate["score"] > existing["score"]:
                deduped[raw_ck] = candidate

        return list(deduped.values())

    def screen_citations(
        self,
        claim: str,
        max_candidates: int = 20,
        max_workers: int = DEFAULT_MAX_WORKERS,
        batch_max_chars: int = DEFAULT_BATCH_MAX_CHARS,
        batch_max_papers: int = DEFAULT_BATCH_MAX_PAPERS,
        wave_size: int = DEFAULT_WAVE_SIZE,
        wave_window_seconds: float = DEFAULT_WAVE_WINDOW_SECONDS,
    ) -> dict[str, Any]:
        """
        Stage 1: Screen all indexed papers that have an Obsidian note against `claim`
        using dynamically packed batches in parallel waves to respect rate limits.
        """
        clean_claim = claim.strip()
        if not clean_claim:
            raise ValueError("Claim cannot be empty.")

        indexed_papers = self.idx.list_papers(limit=10_000)
        eligible = [p for p in indexed_papers if p.get("has_obsidian_note") is True]

        cards: list[dict[str, Any]] = []
        for paper in eligible:
            citekey = str(paper.get("citekey") or "")
            if not citekey:
                continue
            try:
                note = self.obs.get_literature_note(citekey)
            except ValueError:
                continue
            if not note:
                continue
            cards.append(self._build_paper_card(paper, str(note.get("content") or "")))

        batches = self._pack_batches(
            cards,
            max_chars=batch_max_chars,
            max_papers=batch_max_papers,
        )
        if not batches:
            return {
                "claim": clean_claim,
                "papers_screened": len(cards),
                "batches_run": 0,
                "candidates": [],
                "warnings": [],
            }

        outcomes = self._run_in_waves(
            batches,
            lambda batch: self._screen_batch(clean_claim, batch),
            max_workers=max_workers,
            wave_size=wave_size,
            wave_window_seconds=wave_window_seconds,
        )

        warnings: list[str] = []
        first_error: Exception | None = None
        succeeded_batches = 0
        merged_by_citekey: dict[str, dict[str, Any]] = {}
        for batch_num, (batch_matches, exc) in enumerate(outcomes, start=1):
            if exc is not None:
                if first_error is None:
                    first_error = exc
                logger.warning(
                    "Stage 1 screening batch %d/%d failed: %s",
                    batch_num,
                    len(batches),
                    exc,
                )
                warnings.append(f"Batch {batch_num}/{len(batches)} failed: {exc}")
                continue

            succeeded_batches += 1
            if not batch_matches:
                continue
            for match in batch_matches:
                ck = match["citekey"]
                existing = merged_by_citekey.get(ck)
                if existing is None or match["score"] > existing["score"]:
                    merged_by_citekey[ck] = match

        if succeeded_batches == 0 and first_error is not None:
            raise first_error

        ranked = sorted(
            merged_by_citekey.values(),
            key=lambda m: (-m["score"], -int(m["has_notes"]), -m["priority_score"]),
        )

        return {
            "claim": clean_claim,
            "papers_screened": len(cards),
            "batches_run": len(batches),
            "candidates": ranked[:max_candidates],
            "warnings": warnings,
        }

    def _resolve_paper(self, identifier: str) -> dict[str, Any] | None:
        """Resolve a Zotero item key or @citekey against the SQLite paper index."""
        clean = identifier.strip().lstrip("@")
        if not clean:
            return None
        return self.idx.get_paper_by_key(clean) or self.idx.get_paper_by_citekey(clean)

    @staticmethod
    def _normalize_page_label(raw: Any) -> str | None:
        """Normalize page references into plain labels like 'p. 14' without links."""
        if raw is None or isinstance(raw, bool):
            return None
        text = str(raw).strip()
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text).strip()
        if not text or text.lower() in ("unknown", "n/a", "none", "null", "-"):
            return None
        if text.isdigit():
            return f"p. {text}"
        page_match = re.match(r"^page\s+(\d.*)$", text, re.IGNORECASE)
        if page_match:
            return f"p. {page_match.group(1).strip()}"
        return text

    def _verify_single_paper(
        self, claim: str, paper: dict[str, Any]
    ) -> tuple[dict[str, Any], list[str]]:
        """Stage 2 verification of one paper using notes/highlights and PDF full-text."""
        citekey = str(paper.get("citekey") or "")
        title = str(paper.get("title") or "Untitled")
        authors = paper.get("authors", [])
        year = paper.get("year")
        year_label = str(year) if year else "n.d."
        paper_warnings: list[str] = []

        note: dict[str, Any] | None = None
        if citekey:
            try:
                note = self.obs.get_literature_note(citekey)
            except ValueError:
                note = None

        sections = (
            self._parse_note_sections(str(note.get("content") or ""))
            if note
            else {
                "abstract": "",
                "personal_notes": "",
                "highlights": "",
                "llm_analysis": "",
            }
        )
        has_notes = bool(sections["personal_notes"] or sections["highlights"])

        full_text: str | None = None
        paper_key = str(paper.get("key") or "")
        if paper_key:
            try:
                full_text = self._get_zotero().get_pdf_full_text(
                    paper_key, max_chars=150_000
                )
            except Exception as exc:
                logger.warning(
                    "Failed to extract PDF full text for %s (%s): %s",
                    citekey or paper_key,
                    paper_key,
                    exc,
                )
                paper_warnings.append(
                    f"Could not read PDF full text for @{citekey or paper_key}: {exc}"
                )
                full_text = None

        has_full_text = bool(full_text and len(full_text.strip()) >= 500)
        if has_full_text:
            evidence_source = "full-text"
        elif has_notes:
            evidence_source = "my-notes"
        elif sections["llm_analysis"] or sections["abstract"]:
            evidence_source = "abstract"
        else:
            evidence_source = "neither"

        if evidence_source == "neither":
            return (
                {
                    "key": paper_key,
                    "citekey": citekey,
                    "title": title,
                    "authors": authors,
                    "year": year,
                    "has_notes": has_notes,
                    "evidence_source": "neither",
                    "stance": "weak",
                    "score": 0,
                    "context_summary": "No PDF full-text, notes, or abstract available for verification.",
                    "quotes": [],
                },
                paper_warnings,
            )

        evidence_parts: list[str] = [f"Paper: [@{citekey}] {title} ({year_label})"]
        if has_notes:
            evidence_parts.append("[USER NOTES & HIGHLIGHTS — PRIORITIZE]")
            if sections["personal_notes"]:
                evidence_parts.append(f"Personal Notes:\n{sections['personal_notes']}")
            if sections["highlights"]:
                evidence_parts.append(f"Highlights:\n{sections['highlights']}")

        if has_full_text and full_text is not None:
            prepared = LLMService._prepare_paper_text(
                full_text, max_chars=self.DEFAULT_VERIFY_FULL_TEXT_MAX_CHARS
            )
            evidence_parts.append(f"[FULL-TEXT PDF PAGES]\n{prepared}")
        else:
            if sections["llm_analysis"]:
                evidence_parts.append(f"[LLM SUMMARY]\n{sections['llm_analysis']}")
            if sections["abstract"]:
                evidence_parts.append(f"[ABSTRACT]\n{sections['abstract']}")

        evidence_blob = "\n\n".join(evidence_parts)
        prompt = f"""You are verifying whether this academic paper should be cited for the target manuscript claim, and extracting exact verbatim quotes with page numbers so the author can read and confirm.

Target Claim / Context:
{claim}

Evidence from Paper:
{evidence_blob}

Instructions:
- Classify the paper's stance toward the claim as one of: "supporting", "contrasting", "context", or "weak".
- Rate relevance from 1 to 5 (5 = direct primary citation).
- Prioritize quotes from [USER NOTES & HIGHLIGHTS] when directly relevant ("source": "my-notes", using its "(p. N)" label).
- Otherwise extract exact verbatim sentences (1-3 sentences each) from [FULL-TEXT PDF PAGES], using the nearest preceding "[Page N]" header as "p. N" ("source": "full-text"). If only summary/abstract is provided, set "page": null and "source": "abstract".
- Return 1-3 of the strongest verbatim quotes (or [] if stance is "weak").
- NEVER fabricate quotes and NEVER include URLs or zotero:// links.
- Return ONLY a valid JSON object with these exact keys:
{{
  "stance": "supporting | contrasting | context | weak",
  "relevance_score": 1,
  "context_summary": "1-3 concise sentences explaining how this paper fits the claim and key study context (sample, region, caveats).",
  "quotes": [
    {{
      "quote": "Exact verbatim quote from the provided text.",
      "page": "p. N",
      "source": "my-notes | full-text | abstract"
    }}
  ]
}}
"""

        result = self.llm.chat_json(prompt, temperature=0.1, model=self.model)
        raw_stance = str(result.get("stance") or "weak").strip().lower()
        stance = raw_stance if raw_stance in self._VALID_STANCES else "weak"
        score = self._parse_score(result.get("relevance_score"))
        context_summary = str(result.get("context_summary") or "").strip()

        raw_quotes = result.get("quotes", [])
        cleaned_quotes: list[dict[str, Any]] = []
        default_source = (
            evidence_source
            if evidence_source in self._VALID_QUOTE_SOURCES
            else "abstract"
        )
        if isinstance(raw_quotes, list):
            for entry in raw_quotes:
                if not isinstance(entry, dict):
                    continue
                quote_text = str(entry.get("quote") or "").strip()
                quote_text = re.sub(
                    r"\(\[([^\]]+)\]\(zotero://[^)]+\)\)", r"(\1)", quote_text
                )
                quote_text = re.sub(r"zotero://\S+", "", quote_text).strip()
                if not quote_text:
                    continue

                page_label = self._normalize_page_label(entry.get("page"))
                raw_src = str(entry.get("source") or default_source).strip().lower()
                source = (
                    raw_src if raw_src in self._VALID_QUOTE_SOURCES else default_source
                )

                cleaned_quotes.append(
                    {
                        "quote": quote_text,
                        "page": page_label,
                        "source": source,
                    }
                )
                if len(cleaned_quotes) >= 4:
                    break

        return (
            {
                "key": paper_key,
                "citekey": citekey,
                "title": title,
                "authors": authors,
                "year": year,
                "has_notes": has_notes,
                "evidence_source": evidence_source,
                "stance": stance,
                "score": score,
                "context_summary": context_summary,
                "quotes": cleaned_quotes,
            },
            paper_warnings,
        )

    def verify_citations(
        self,
        claim: str,
        paper_keys: list[str],
        max_workers: int = DEFAULT_MAX_WORKERS,
        wave_size: int = DEFAULT_WAVE_SIZE,
        wave_window_seconds: float = DEFAULT_WAVE_WINDOW_SECONDS,
    ) -> dict[str, Any]:
        """
        Stage 2: Deeply verify selected papers against `claim` using notes/highlights
        and Zotero PDF full-text, returning stance, context, and verbatim quotes with pages.
        """
        clean_claim = claim.strip()
        if not clean_claim:
            raise ValueError("Claim cannot be empty.")

        cleaned_ids = [str(k).strip() for k in paper_keys if str(k).strip()]
        if not cleaned_ids:
            raise ValueError("At least one paper key or citekey is required.")

        resolved_papers: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        not_found: list[str] = []

        for identifier in cleaned_ids:
            paper = self._resolve_paper(identifier)
            if not paper:
                not_found.append(identifier)
                continue
            key = str(paper["key"])
            if key not in seen_keys:
                seen_keys.add(key)
                resolved_papers.append(paper)

        if not resolved_papers:
            return {
                "claim": clean_claim,
                "papers_verified": 0,
                "not_found": not_found,
                "results": [],
                "warnings": [],
            }

        outcomes = self._run_in_waves(
            resolved_papers,
            lambda paper: self._verify_single_paper(clean_claim, paper),
            max_workers=max_workers,
            wave_size=wave_size,
            wave_window_seconds=wave_window_seconds,
        )

        verified_results: list[dict[str, Any]] = []
        warnings: list[str] = []
        first_error: Exception | None = None
        for paper, (outcome, exc) in zip(resolved_papers, outcomes):
            label = str(paper.get("citekey") or paper.get("key") or "unknown")
            if exc is not None:
                if first_error is None:
                    first_error = exc
                logger.warning("Stage 2 verification failed for @%s: %s", label, exc)
                warnings.append(f"Failed to verify @{label}: {exc}")
                continue
            result_dict, paper_warnings = outcome
            verified_results.append(result_dict)
            warnings.extend(paper_warnings)

        if not verified_results and first_error is not None:
            raise first_error

        ranked = sorted(
            verified_results,
            key=lambda r: (
                -self._STANCE_RANK.get(r["stance"], 0),
                -r["score"],
                -int(r["has_notes"]),
            ),
        )

        return {
            "claim": clean_claim,
            "papers_verified": len(ranked),
            "not_found": not_found,
            "results": ranked,
            "warnings": warnings,
        }
