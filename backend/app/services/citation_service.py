"""
Citation Service
----------------
Stage 1 (and later Stage 2) of the Citation Finder pipeline defined in CITATION_FINDER_SPEC.md.
Screens eligible papers (those indexed in SQLite with an existing Obsidian @citekey.md note)
using compact priority-ordered paper cards packed dynamically by character/token budget.
"""

from collections.abc import Sequence
import logging
import re
import threading
import time
from typing import Any, Callable

from ..models.schemas import QuestionSpec
from .index_service import IndexService
from .llm_service import LLMService
from .obsidian_service import ObsidianService
from .paper_evidence import (
    HIGHLIGHT_HEADINGS,
    format_evidence_blob,
    load_library_evidence,
    parse_note_sections,
)
from .paper_qa import (
    answer_paper_questions,
    normalize_page_label,
    sanitize_quote_text,
)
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
    DEFAULT_CLAIM_CHECK_FULL_TEXT_MAX_CHARS = 150_000
    DEFAULT_CLAIM_CHECK_MAX_PAPERS = 10
    DEFAULT_PAPER_QA_FULL_TEXT_MAX_CHARS = 150_000

    _VALID_STANCES = ("supporting", "contrasting", "context", "weak")
    _STANCE_RANK = {"supporting": 4, "contrasting": 3, "context": 2, "weak": 1}
    _VALID_QUOTE_SOURCES = ("my-notes", "full-text", "abstract")
    _CLAIM_CHECK_VALID_SOURCES = ("my-notes", "full-text")
    _CLAIM_RATING_LABELS: dict[int, str] = {
        3: "Strongly Supports",
        2: "Moderately Supports",
        1: "Weakly Supports",
        0: "Neutral / Unrelated",
        -1: "Slightly Contradicts",
        -2: "Moderately Contradicts",
        -3: "Strongly Contradicts",
    }

    _HIGHLIGHT_HEADINGS = HIGHLIGHT_HEADINGS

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
        """Delegate note section parsing to shared paper_evidence helper."""
        return parse_note_sections(content)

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
        """Delegate page label normalization to shared paper_qa helper."""
        return normalize_page_label(raw)

    def _verify_single_paper(
        self, claim: str, paper: dict[str, Any]
    ) -> tuple[dict[str, Any], list[str]]:
        """Stage 2 verification of one paper using notes/highlights and PDF full-text."""
        citekey = str(paper.get("citekey") or "")
        title = str(paper.get("title") or "Untitled")
        authors = paper.get("authors", [])
        year = paper.get("year")
        paper_key = str(paper.get("key") or "")

        evidence = load_library_evidence(
            paper,
            self.obs,
            self._get_zotero() if paper_key else None,
            max_chars=self.DEFAULT_VERIFY_FULL_TEXT_MAX_CHARS,
            fetch_max_chars=150_000,
        )
        has_notes = evidence.has_notes
        evidence_source = evidence.evidence_source
        paper_warnings = evidence.warnings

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

        evidence_blob = format_evidence_blob(evidence)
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
                quote_text = sanitize_quote_text(entry.get("quote"))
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

    @staticmethod
    def _parse_signed_rating(raw: Any) -> int:
        """Defensively parse signed claim-check rating (-3..+3) from ints, floats, or strings."""
        if isinstance(raw, bool):
            return 0
        if isinstance(raw, (int, float)):
            return max(-3, min(3, int(round(raw))))
        if isinstance(raw, str):
            match = re.search(r"([+-]?\s*\d+)", raw.strip())
            if match:
                token = match.group(1).replace(" ", "")
                return max(-3, min(3, int(token)))
        return 0

    def _check_single_paper(
        self, claim: str, paper: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str], bool]:
        """Claim Checker evaluation of one read paper requiring PDF full text."""
        citekey = str(paper.get("citekey") or "")
        title = str(paper.get("title") or "Untitled")
        authors = list(paper.get("authors") or [])
        year = paper.get("year")
        paper_key = str(paper.get("key") or "")
        label = citekey or paper_key or "unknown"

        evidence = load_library_evidence(
            paper,
            self.obs,
            self._get_zotero() if paper_key else None,
            max_chars=self.DEFAULT_CLAIM_CHECK_FULL_TEXT_MAX_CHARS,
            fetch_max_chars=self.DEFAULT_CLAIM_CHECK_FULL_TEXT_MAX_CHARS,
        )
        if not evidence.has_full_text:
            return (
                None,
                [
                    *evidence.warnings,
                    f"Skipped @{label}: PDF full text unavailable or < 500 characters.",
                ],
                True,
            )

        evidence_blob = format_evidence_blob(evidence)
        prompt = f"""You are auditing whether a specific academic paper supports or contradicts a draft manuscript claim or argument.

Target Claim / Argument:
{claim}

Evidence from Paper:
{evidence_blob}

Rating Scale (-3 to +3):
-  3: Strongly Supports — direct, explicit primary evidence confirming the claim
-  2: Moderately Supports — supports the claim meaningfully or with stated conditions
-  1: Weakly Supports — indirect or tangential support / useful partial context
-  0: Neutral / Unrelated — does not address the claim or balances both sides
- -1: Slightly Contradicts — raises minor caveats or edge-case tension
- -2: Moderately Contradicts — conflicts with important aspects of the claim
- -3: Strongly Contradicts — directly refutes or contradicts the claim

Instructions:
- Assign an integer "rating" from -3 to 3 based ONLY on the provided evidence.
- Explain clearly in "reasoning" (2-4 concise sentences) why the paper supports, is neutral toward, or contradicts the claim, noting scope/sample/caveats.
- Extract up to 6 verbatim excerpts across relevant sections (e.g., "Results", "Discussion", "Limitations", "Personal Notes").
- Prioritize [USER NOTES & HIGHLIGHTS] when directly relevant ("source": "my-notes", using its "(p. N)" label).
- Otherwise extract exact verbatim quotes from [FULL-TEXT PDF PAGES] ("source": "full-text", using the nearest preceding "[Page N]" header as "p. N").
- NEVER fabricate quotes and NEVER include URLs or zotero:// links.
- Return ONLY a valid JSON object matching this exact schema:
{{
  "rating": 0,
  "reasoning": "Concise explanation grounded in the paper.",
  "excerpts": [
    {{
      "quote": "Exact verbatim quote from the provided text.",
      "page": "p. N",
      "section": "Results | Discussion | Methods | Limitations | Personal Notes",
      "source": "full-text | my-notes",
      "relevance_note": "1 concise sentence explaining why this excerpt matters."
    }}
  ]
}}
"""

        result = self.llm.chat_json(prompt, temperature=0.1, model=self.model)
        rating = self._parse_signed_rating(result.get("rating"))
        rating_label = self._CLAIM_RATING_LABELS[rating]
        reasoning = str(result.get("reasoning") or "").strip()

        raw_excerpts = result.get("excerpts", [])
        cleaned_excerpts: list[dict[str, Any]] = []
        if isinstance(raw_excerpts, list):
            for entry in raw_excerpts:
                if not isinstance(entry, dict):
                    continue
                quote_text = sanitize_quote_text(entry.get("quote"))
                if not quote_text:
                    continue
                page_label = normalize_page_label(entry.get("page"))
                section = str(entry.get("section") or "").strip()
                raw_src = str(entry.get("source") or "full-text").strip().lower()
                source = (
                    raw_src
                    if raw_src in self._CLAIM_CHECK_VALID_SOURCES
                    else "full-text"
                )
                relevance_note = str(entry.get("relevance_note") or "").strip()
                cleaned_excerpts.append(
                    {
                        "quote": quote_text,
                        "page": page_label,
                        "section": section,
                        "source": source,
                        "relevance_note": relevance_note,
                    }
                )
                if len(cleaned_excerpts) >= 6:
                    break

        return (
            {
                "key": paper_key,
                "citekey": citekey,
                "title": title,
                "authors": authors,
                "year": year,
                "has_notes": evidence.has_notes,
                "pdf_truncated": evidence.pdf_truncated,
                "rating": rating,
                "rating_label": rating_label,
                "reasoning": reasoning,
                "excerpts": cleaned_excerpts,
            },
            evidence.warnings,
            False,
        )

    def check_claim(
        self,
        claim: str,
        paper_keys: list[str],
        max_workers: int = DEFAULT_MAX_WORKERS,
        wave_size: int = DEFAULT_WAVE_SIZE,
        wave_window_seconds: float = DEFAULT_WAVE_WINDOW_SECONDS,
    ) -> dict[str, Any]:
        """
        Claim Checker: Validate `claim` against 1–10 selected READ papers with
        full-text PDFs on a signed -3..+3 support/contradiction scale.
        """
        clean_claim = claim.strip()
        if not clean_claim:
            raise ValueError("Claim cannot be empty.")

        cleaned_ids = [str(k).strip() for k in paper_keys if str(k).strip()]
        if not cleaned_ids:
            raise ValueError("At least one paper key or citekey is required.")
        if len(cleaned_ids) > self.DEFAULT_CLAIM_CHECK_MAX_PAPERS:
            raise ValueError(
                f"At most {self.DEFAULT_CLAIM_CHECK_MAX_PAPERS} papers may be checked per request."
            )

        eligible_papers: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        not_found: list[str] = []
        unread_rejected: list[str] = []

        for identifier in cleaned_ids:
            paper = self._resolve_paper(identifier)
            if not paper:
                not_found.append(identifier)
                continue
            key = str(paper["key"])
            if key in seen_keys:
                continue
            seen_keys.add(key)

            status = str(paper.get("status") or "").strip().lower()
            if status != "read":
                unread_rejected.append(str(paper.get("citekey") or key))
                continue
            eligible_papers.append(paper)

        if not eligible_papers:
            return {
                "claim": clean_claim,
                "papers_checked": 0,
                "not_found": not_found,
                "unread_rejected": unread_rejected,
                "skipped_no_pdf": [],
                "warnings": [],
                "results": [],
            }

        outcomes = self._run_in_waves(
            eligible_papers,
            lambda paper: self._check_single_paper(clean_claim, paper),
            max_workers=max_workers,
            wave_size=wave_size,
            wave_window_seconds=wave_window_seconds,
        )

        checked_results: list[dict[str, Any]] = []
        skipped_no_pdf: list[str] = []
        warnings: list[str] = []
        first_error: Exception | None = None

        for paper, (outcome, exc) in zip(eligible_papers, outcomes):
            label = str(paper.get("citekey") or paper.get("key") or "unknown")
            if exc is not None:
                if first_error is None:
                    first_error = exc
                logger.warning("Claim check failed for @%s: %s", label, exc)
                warnings.append(f"Failed to check @{label}: {exc}")
                continue
            result_dict, paper_warnings, skipped = outcome
            warnings.extend(paper_warnings)
            if skipped or result_dict is None:
                skipped_no_pdf.append(label)
                continue
            checked_results.append(result_dict)

        if not checked_results and not skipped_no_pdf and first_error is not None:
            raise first_error

        ranked = sorted(
            checked_results,
            key=lambda r: (-r["rating"], -int(r["has_notes"])),
        )

        return {
            "claim": clean_claim,
            "papers_checked": len(ranked),
            "not_found": not_found,
            "unread_rejected": unread_rejected,
            "skipped_no_pdf": skipped_no_pdf,
            "warnings": warnings,
            "results": ranked,
        }

    def ask_paper(
        self,
        citekey: str,
        questions: Sequence[QuestionSpec | dict[str, Any]],
    ) -> dict[str, Any] | None:
        """
        Paper Q&A: Answer structured factual questions about a single library paper
        (read or unread, full-text + highlights with abstract fallback, ephemeral).
        Returns None when the paper cannot be found in SQLite or Obsidian.
        """
        clean_citekey = citekey.strip().lstrip("@")
        # Validate citekey format/traversal before lookup (raises InvalidCitekeyError).
        self.obs.note_exists(clean_citekey)

        paper = self._resolve_paper(clean_citekey)
        if not paper:
            note = self.obs.get_literature_note(clean_citekey)
            if not note:
                return None
            metadata = note.get("metadata") or {}
            paper = {
                "key": str(metadata.get("zotero_key") or ""),
                "citekey": clean_citekey,
                "title": str(metadata.get("title") or clean_citekey),
                "authors": list(metadata.get("authors") or []),
                "year": metadata.get("year"),
            }

        paper_key = str(paper.get("key") or "")
        evidence = load_library_evidence(
            paper,
            self.obs,
            self._get_zotero() if paper_key else None,
            max_chars=self.DEFAULT_PAPER_QA_FULL_TEXT_MAX_CHARS,
            fetch_max_chars=self.DEFAULT_PAPER_QA_FULL_TEXT_MAX_CHARS,
        )
        answers = answer_paper_questions(
            self.llm,
            evidence,
            questions,
            model=self.model,
        )

        return {
            "key": evidence.key,
            "citekey": evidence.citekey or clean_citekey,
            "title": evidence.title,
            "evidence_source": evidence.evidence_source,
            "pdf_truncated": evidence.pdf_truncated,
            "warnings": evidence.warnings,
            "answers": [answer.model_dump() for answer in answers],
        }
