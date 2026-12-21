"""
RIS Batch Screening Helpers
---------------------------
Shared Stage A coarse-screening helpers used by ScopingService to pack paper
abstracts into compact LLM batches, build 1-based ID classification prompts,
and defensively parse LLM JSON responses into `related` / `uncertain` / `unrelated`.
"""

from dataclasses import dataclass
import re
from typing import Any, Literal

GroupName = Literal["related", "uncertain", "unrelated"]
VALID_GROUPS: tuple[GroupName, ...] = ("related", "uncertain", "unrelated")

DEFAULT_MODEL = "gemma4:26b-a4b"
DEFAULT_BATCH_PAPERS = 30
DEFAULT_BATCH_CHARS = 48_000
DEFAULT_MAX_ABSTRACT_CHARS = 2_000
DEFAULT_MAX_WORKERS = 10
DEFAULT_RPM = 18

_LOCAL_ID_RE = re.compile(r"^\s*(?:P|\[)?(\d+)\]?\s*$", re.IGNORECASE)
_BATCH_SEPARATOR = "\n---\n"


@dataclass(frozen=True)
class RisPaper:
    record_index: int
    title: str
    abstract: str
    doi: str | None
    output_id: str
    used_title_fallback: bool
    raw_ris: str = ""


def format_paper_entry(
    local_id: int,
    paper: RisPaper,
    max_abstract_chars: int = DEFAULT_MAX_ABSTRACT_CHARS,
) -> str:
    """Format one paper for batched prompt packing with bounded abstract length."""
    abstract = paper.abstract
    if max_abstract_chars > 0 and len(abstract) > max_abstract_chars:
        if max_abstract_chars <= 3:
            abstract = abstract[:max_abstract_chars]
        else:
            abstract = abstract[: max_abstract_chars - 3].rstrip() + "..."
    title = paper.title or "Untitled"
    return f"[{local_id}] Title: {title}\nAbstract: {abstract}"


def pack_batches(
    papers: list[RisPaper],
    max_papers: int = DEFAULT_BATCH_PAPERS,
    max_chars: int = DEFAULT_BATCH_CHARS,
    max_abstract_chars: int = DEFAULT_MAX_ABSTRACT_CHARS,
) -> list[list[RisPaper]]:
    """Greedily pack papers into batches bounded by paper count and char budget."""
    if not papers:
        return []

    paper_cap = max(1, int(max_papers))
    char_cap = max(1, int(max_chars))
    sep_len = len(_BATCH_SEPARATOR)

    batches: list[list[RisPaper]] = []
    current_batch: list[RisPaper] = []
    current_chars = 0

    for paper in papers:
        # Use local_id=len(current_batch)+1 as ID digit width estimate.
        entry_len = len(
            format_paper_entry(
                len(current_batch) + 1,
                paper,
                max_abstract_chars=max_abstract_chars,
            )
        )
        added = entry_len + (sep_len if current_batch else 0)
        if current_batch and (
            len(current_batch) >= paper_cap or current_chars + added > char_cap
        ):
            batches.append(current_batch)
            current_batch = [paper]
            current_chars = len(
                format_paper_entry(
                    1,
                    paper,
                    max_abstract_chars=max_abstract_chars,
                )
            )
        else:
            current_batch.append(paper)
            current_chars += added

    if current_batch:
        batches.append(current_batch)

    return batches


def build_batch_prompt(
    query: str,
    batch: list[RisPaper],
    max_abstract_chars: int = DEFAULT_MAX_ABSTRACT_CHARS,
) -> str:
    """Build a compact screening prompt requesting ONLY 1-based ID -> group JSON."""
    entries = [
        format_paper_entry(idx, paper, max_abstract_chars=max_abstract_chars)
        for idx, paper in enumerate(batch, start=1)
    ]
    papers_blob = _BATCH_SEPARATOR.join(entries)
    total = len(batch)

    return f"""You are screening academic paper titles and abstracts against a specific research theme.

Research Theme / Screening Criteria:
{query}

Classification Labels:
- "related": Title and abstract clearly indicate the study addresses the research theme.
- "uncertain": Borderline, tangential, or abstract lacks enough detail to confidently include or exclude; needs human review.
- "unrelated": Clearly outside the research theme or wrong scope/domain.

Instructions:
- Evaluate ALL {total} papers below (numbered 1 through {total}) independently.
- Return ONLY a valid JSON object mapping EVERY integer ID string "1" through "{total}" to "related", "uncertain", or "unrelated".
- Example format: {{"1": "related", "2": "unrelated", "3": "uncertain"}}
- Every ID from 1 to {total} MUST appear exactly once. No explanations, no DOIs, no extra text.

Papers:
{papers_blob}
"""


def _parse_local_id(raw_id: Any, expected_count: int) -> int | None:
    """Parse a 1-based batch ID within 1..expected_count."""
    if isinstance(raw_id, bool):
        return None
    if isinstance(raw_id, int):
        return raw_id if 1 <= raw_id <= expected_count else None
    if isinstance(raw_id, str):
        match = _LOCAL_ID_RE.match(raw_id)
        if not match:
            return None
        value = int(match.group(1))
        return value if 1 <= value <= expected_count else None
    return None


def _parse_group(raw_val: Any) -> GroupName | None:
    """Normalize a classification label into one of VALID_GROUPS."""
    if not isinstance(raw_val, str):
        return None
    cleaned = raw_val.strip().lower()
    if cleaned == "related":
        return "related"
    if cleaned == "uncertain":
        return "uncertain"
    if cleaned == "unrelated":
        return "unrelated"
    return None


def _extract_from_mapping(
    mapping: dict[Any, Any], expected_count: int
) -> dict[int, GroupName]:
    parsed: dict[int, GroupName] = {}
    for key, val in mapping.items():
        local_id = _parse_local_id(key, expected_count)
        group = _parse_group(val)
        if local_id is not None and group is not None:
            parsed[local_id] = group
    return parsed


def _extract_from_list(items: list[Any], expected_count: int) -> dict[int, GroupName]:
    parsed: dict[int, GroupName] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if raw_id is None:
            raw_id = item.get("paper_id")
        if raw_id is None:
            raw_id = item.get("index")
        raw_group = (
            item.get("group")
            or item.get("category")
            or item.get("label")
            or item.get("classification")
            or item.get("status")
        )
        local_id = _parse_local_id(raw_id, expected_count)
        group = _parse_group(raw_group)
        if local_id is not None and group is not None:
            parsed[local_id] = group
    return parsed


def parse_batch_response(
    raw: dict[str, Any], expected_count: int
) -> dict[int, GroupName]:
    """
    Defensively parse LLM JSON output into `{local_id: GroupName}`.
    Supports flat dict, nested `results`/`classifications`/`papers`/`items`,
    list of objects, and grouped arrays (excluding conflicting duplicates).
    """
    if not isinstance(raw, dict) or expected_count <= 0:
        return {}

    flat = _extract_from_mapping(raw, expected_count)
    if flat:
        return flat

    for container_key in ("results", "classifications", "papers", "items"):
        container = raw.get(container_key)
        if isinstance(container, dict):
            nested = _extract_from_mapping(container, expected_count)
            if nested:
                return nested
        elif isinstance(container, list):
            listed = _extract_from_list(container, expected_count)
            if listed:
                return listed

    if any(isinstance(raw.get(group), list) for group in VALID_GROUPS):
        seen_groups: dict[int, set[GroupName]] = {}
        for group in VALID_GROUPS:
            entries = raw.get(group)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                local_id = _parse_local_id(entry, expected_count)
                if local_id is not None:
                    seen_groups.setdefault(local_id, set()).add(group)
        return {
            local_id: next(iter(groups))
            for local_id, groups in seen_groups.items()
            if len(groups) == 1
        }

    return {}
