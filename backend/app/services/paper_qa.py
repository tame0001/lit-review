"""
Paper Q&A Core
--------------
Pure, zero-I/O prompt building, defensive JSON parsing, question hashing, and
quote/page sanitization shared across Citation Verifier, Claim Checker,
Paper Q&A, and Scoping Review.
"""

from __future__ import annotations

from collections.abc import Sequence
import hashlib
import json
import re
from typing import Any, Literal

from ..models.schemas import QuestionAnswer, QuestionSpec
from .llm_service import LLMService
from .paper_evidence import PaperEvidence, format_evidence_blob

DEFAULT_QA_MODEL = "gemma4:26b-a4b"
QaStatus = Literal["found", "partial", "not_reported"]
QuoteSource = Literal["my-notes", "full-text", "abstract"]

VALID_QA_STATUSES: tuple[QaStatus, ...] = ("found", "partial", "not_reported")
VALID_QUOTE_SOURCES: tuple[QuoteSource, ...] = ("my-notes", "full-text", "abstract")

_NOT_REPORTED_ANSWERS = frozenset(
    {
        "",
        "not reported",
        "not stated",
        "not mentioned",
        "not specified",
        "n/a",
        "na",
        "none",
        "unknown",
    }
)


def normalize_page_label(raw: Any) -> str | None:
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


def sanitize_quote_text(raw: Any) -> str | None:
    """Strip zotero:// deep links and markdown wrappers from a verbatim quote."""
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    text = re.sub(r"\(\[([^\]]+)\]\(zotero://[^)]+\)\)", r"(\1)", text)
    text = re.sub(r"zotero://\S+", "", text).strip()
    return text or None


def normalize_questions(
    questions: Sequence[QuestionSpec | dict[str, Any]],
) -> list[QuestionSpec]:
    """Validate questions and assign unique non-empty IDs ('q1', 'q2', ...)."""
    validated: list[QuestionSpec] = [
        q if isinstance(q, QuestionSpec) else QuestionSpec.model_validate(q)
        for q in questions
    ]

    used_ids: set[str] = set()
    requested_ids: list[str | None] = []
    for spec in validated:
        raw_id = (spec.id or "").strip()
        if raw_id and raw_id not in used_ids:
            used_ids.add(raw_id)
            requested_ids.append(raw_id)
        else:
            requested_ids.append(None)

    normalized: list[QuestionSpec] = []
    next_index = 1
    for spec, assigned_id in zip(validated, requested_ids):
        if assigned_id is None:
            while f"q{next_index}" in used_ids:
                next_index += 1
            assigned_id = f"q{next_index}"
            used_ids.add(assigned_id)
            next_index += 1
        normalized.append(spec.model_copy(update={"id": assigned_id}))

    return normalized


def compute_questions_hash(
    questions: Sequence[QuestionSpec | dict[str, Any]],
) -> str:
    """Return a canonical SHA-256 hash of normalized questions for cache invalidation."""
    normalized = normalize_questions(questions)
    payload = [q.model_dump() for q in normalized]
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_qa_prompt(evidence: PaperEvidence, questions: list[QuestionSpec]) -> str:
    """Build a single-call extraction prompt answering all questions against evidence."""
    evidence_blob = format_evidence_blob(evidence)

    question_lines: list[str] = []
    for spec in questions:
        qid = spec.id or ""
        block = [f"- [{qid}] {spec.question}"]
        if spec.options:
            options_str = ", ".join(json.dumps(opt) for opt in spec.options)
            selection_mode = (
                "multiple options allowed"
                if spec.multi_select
                else "choose exactly one"
            )
            other_rule = (
                'or "Other: <brief label>" if none fit'
                if spec.allow_other
                else "use ONLY the listed options (or leave empty if not reported)"
            )
            block.append(
                f"  Allowed options ({selection_mode}; {other_rule}): {options_str}"
            )
        if spec.guidance:
            block.append(f"  Guidance: {spec.guidance}")
        question_lines.append("\n".join(block))

    questions_block = "\n".join(question_lines)

    return f"""You are extracting factual information from an academic paper to answer structured review questions.

Evidence from Paper:
{evidence_blob}

Questions:
{questions_block}

Instructions:
- Answer EVERY question ID listed above using ONLY the provided evidence. Do NOT guess or extrapolate.
- If a fact is absent or cannot be confirmed from the evidence, set:
  "status": "not_reported", "answer": "Not reported", "selected_options": [], "quote": null, "page": null.
- When options are listed for a question:
  - Put exact matching option label(s) in "selected_options" (single item unless multiple options are allowed).
  - If "allow_other" applies and none fit, use "Other: <brief label>".
  - Otherwise keep "selected_options": [].
- When no options are listed, set "selected_options": [] and write a concise factual "answer".
- Provide an exact verbatim supporting "quote" (1-2 sentences) when status is "found" or "partial".
  - Prioritize [USER NOTES & HIGHLIGHTS] ("source": "my-notes", with its "(p. N)" label).
  - Otherwise use [FULL-TEXT PDF PAGES] ("source": "full-text", with the nearest preceding "[Page N]" as "p. N").
  - If only [LLM SUMMARY] or [ABSTRACT] is provided, set "source": "abstract" and "page": null.
- NEVER fabricate quotes and NEVER include URLs or zotero:// links.
- Return ONLY a valid JSON object matching this exact schema:
{{
  "answers": [
    {{
      "question_id": "q1",
      "answer": "Concise factual answer or Not reported",
      "selected_options": [],
      "status": "found | partial | not_reported",
      "quote": "Exact verbatim quote or null",
      "page": "p. N or null",
      "source": "my-notes | full-text | abstract"
    }}
  ]
}}
"""


def _normalize_selected_options(
    raw_selected: Any,
    spec: QuestionSpec,
) -> list[str]:
    if not spec.options:
        return []

    if isinstance(raw_selected, str):
        items = [raw_selected] if raw_selected.strip() else []
    elif isinstance(raw_selected, list):
        items = [str(item) for item in raw_selected if item is not None]
    else:
        return []

    canonical_by_lower = {opt.lower(): opt for opt in spec.options}
    selected: list[str] = []
    seen: set[str] = set()

    for raw_item in items:
        clean = raw_item.strip()
        if not clean:
            continue
        lower = clean.lower()
        if lower in _NOT_REPORTED_ANSWERS:
            continue
        canonical = canonical_by_lower.get(lower)
        if canonical is not None:
            value = canonical
        elif spec.allow_other:
            value = clean
        else:
            continue

        dedupe_key = value.lower()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        selected.append(value)
        if not spec.multi_select:
            break

    return selected


def parse_qa_response(
    raw: dict[str, Any],
    questions: list[QuestionSpec],
    *,
    default_source: QuoteSource,
) -> list[QuestionAnswer]:
    """Defensively parse LLM JSON output into a 1-to-1 ordered list of QuestionAnswer."""
    raw_answers = raw.get("answers", [])
    by_id: dict[str, dict[str, Any]] = {}
    by_question: dict[str, dict[str, Any]] = {}

    if isinstance(raw_answers, list):
        for entry in raw_answers:
            if not isinstance(entry, dict):
                continue
            qid = str(entry.get("question_id") or "").strip()
            if qid and qid not in by_id:
                by_id[qid] = entry
            qtext = str(entry.get("question") or "").strip().lower()
            if qtext and qtext not in by_question:
                by_question[qtext] = entry

    parsed_answers: list[QuestionAnswer] = []
    for spec in questions:
        qid = spec.id or ""
        entry = by_id.get(qid) or by_question.get(spec.question.lower())
        if entry is None:
            parsed_answers.append(
                QuestionAnswer(
                    question_id=qid,
                    question=spec.question,
                    answer="Not reported",
                    selected_options=[],
                    status="not_reported",
                    quote=None,
                    page=None,
                    source=default_source,
                )
            )
            continue

        raw_status = str(entry.get("status") or "").strip().lower()
        status: QaStatus = (
            raw_status if raw_status in VALID_QA_STATUSES else "not_reported"
        )
        raw_source = str(entry.get("source") or default_source).strip().lower()
        source: QuoteSource = (
            raw_source if raw_source in VALID_QUOTE_SOURCES else default_source
        )

        selected_options = _normalize_selected_options(
            entry.get("selected_options"), spec
        )
        answer_text = str(entry.get("answer") or "").strip()
        if not answer_text and selected_options:
            answer_text = ", ".join(selected_options)

        if status == "not_reported" or (
            answer_text.lower() in _NOT_REPORTED_ANSWERS and not selected_options
        ):
            status = "not_reported"
            answer_text = "Not reported"
            selected_options = []
            quote_text = None
            page_label = None
        else:
            quote_text = sanitize_quote_text(entry.get("quote"))
            page_label = (
                None
                if source == "abstract"
                else normalize_page_label(entry.get("page"))
            )

        parsed_answers.append(
            QuestionAnswer(
                question_id=qid,
                question=spec.question,
                answer=answer_text,
                selected_options=selected_options,
                status=status,
                quote=quote_text,
                page=page_label,
                source=source,
            )
        )

    return parsed_answers


def answer_paper_questions(
    llm: LLMService,
    evidence: PaperEvidence,
    questions: Sequence[QuestionSpec | dict[str, Any]],
    *,
    model: str = DEFAULT_QA_MODEL,
) -> list[QuestionAnswer]:
    """Answer all structured questions for a paper in a single LLM call."""
    normalized = normalize_questions(questions)
    if not normalized:
        raise ValueError("At least one question is required.")
    if evidence.evidence_source == "neither":
        raise ValueError("No evidence available to answer questions for this paper.")

    default_source: QuoteSource = evidence.evidence_source
    prompt = build_qa_prompt(evidence, normalized)
    raw = llm.chat_json(prompt, temperature=0.1, model=model)
    return parse_qa_response(raw, normalized, default_source=default_source)
