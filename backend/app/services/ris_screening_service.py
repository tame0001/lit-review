"""
RIS Screening Service
---------------------
High-throughput screening of .ris exports against a single research theme query
using Purdue GenAI Studio (gemma4:26b-a4b by default).

Design highlights:
- Rejects records lacking an abstract upfront before any LLM call.
- Uses compact 1-based local integer IDs ("1": "related") for minimal output tokens
  and deterministic mapping back to normalized DOI (or title fallback when DOI is absent).
- Packs papers dynamically by paper count and character budget.
- Uses a shared SlidingWindowRateLimiter across worker threads to stay near the
  20 req/min Purdue GenAI cap without bursty stalls.
- Verifies per-paper completeness and re-packs missing/errored items into smaller
  repair batches, with JSONL checkpointing for safe resumption.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import hashlib
import html
import json
import logging
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Literal

from ..atomic_io import atomic_write_text
from .index_service import extract_doi_from_text, normalize_doi
from .llm_service import LLMService, SlidingWindowRateLimiter

logger = logging.getLogger(__name__)

GroupName = Literal["related", "uncertain", "unrelated"]
VALID_GROUPS: tuple[GroupName, ...] = ("related", "uncertain", "unrelated")

DEFAULT_MODEL = "gemma4:26b-a4b"
DEFAULT_BATCH_PAPERS = 30
DEFAULT_BATCH_CHARS = 48_000
DEFAULT_MAX_ABSTRACT_CHARS = 2_000
DEFAULT_MAX_WORKERS = 10
DEFAULT_RPM = 18

PLACEHOLDER_ABSTRACTS = frozenset(
    {
        "",
        "n/a",
        "na",
        "none",
        "no abstract",
        "no abstract available",
        "abstract not available",
        "not available",
        "unavailable",
    }
)

_RIS_TAG_RE = re.compile(r"^([A-Z0-9]{2})\s{1,2}-(?:\s+(.*)|\s*)$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_LOCAL_ID_RE = re.compile(r"^\s*(?:P|\[)?(\d+)\]?\s*$", re.IGNORECASE)

_TITLE_TAGS = ("TI", "T1", "CT", "ST")
_ABSTRACT_TAGS = ("AB", "N2")
_DOI_DIRECT_TAGS = ("DO", "DI")
_DOI_FALLBACK_TAGS = ("DO", "DI", "UR", "L1", "M3", "N1", "C3")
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


@dataclass(frozen=True)
class RisParseResult:
    eligible: list[RisPaper]
    rejected_no_abstract: list[RisPaper]
    total_records: int
    used_title_fallback: int


@dataclass(frozen=True)
class ScreeningProgress:
    phase: Literal["screening", "repair"]
    completed_batches: int
    total_batches: int
    papers_done: int
    papers_total: int
    related: int
    uncertain: int
    unrelated: int
    elapsed_seconds: float
    effective_rpm: float


@dataclass(frozen=True)
class RisScreeningResult:
    related: list[str]
    uncertain: list[str]
    unrelated: list[str]
    rejected_no_abstract: list[str]
    failed: list[str]
    stats: dict[str, Any]


def _clean_text(raw: str) -> str:
    """Decode HTML entities, strip tags, and collapse whitespace."""
    unescaped = html.unescape(raw)
    without_tags = _HTML_TAG_RE.sub(" ", unescaped)
    return " ".join(without_tags.split())


def _is_valid_abstract(abstract: str) -> bool:
    """Return True if the abstract is non-empty and not a known placeholder."""
    normalized = abstract.strip().lower().rstrip(".!")
    return normalized not in PLACEHOLDER_ABSTRACTS


def _extract_first_tag_text(record: dict[str, list[str]], tags: tuple[str, ...]) -> str:
    """Return cleaned text for the first present tag in `tags`."""
    for tag in tags:
        values = record.get(tag)
        if not values:
            continue
        joined = _clean_text(" ".join(v for v in values if v.strip()))
        if joined:
            return joined
    return ""


def _extract_doi(record: dict[str, list[str]]) -> str | None:
    """Extract and normalize a DOI from direct DOI tags or fallback link/note fields."""
    for tag in _DOI_DIRECT_TAGS:
        for val in record.get(tag, []):
            cleaned = val.strip()
            if not cleaned:
                continue
            doi = normalize_doi(cleaned) or extract_doi_from_text(cleaned)
            if doi:
                return doi

    for tag in _DOI_FALLBACK_TAGS:
        for val in record.get(tag, []):
            cleaned = val.strip()
            if not cleaned:
                continue
            doi = extract_doi_from_text(cleaned)
            if doi:
                return doi

    return None


def _build_ris_paper(
    record_index: int, record: dict[str, list[str]], raw_ris: str = ""
) -> RisPaper:
    """Convert raw parsed RIS tag lists into a normalized RisPaper."""
    title = _extract_first_tag_text(record, _TITLE_TAGS)
    raw_abstract = _extract_first_tag_text(record, _ABSTRACT_TAGS)
    abstract = raw_abstract if _is_valid_abstract(raw_abstract) else ""
    doi = _extract_doi(record)

    if doi is not None:
        output_id = doi
        used_title_fallback = False
    elif title:
        output_id = title
        used_title_fallback = True
    else:
        output_id = f"[record #{record_index}: missing DOI and title]"
        used_title_fallback = True

    return RisPaper(
        record_index=record_index,
        title=title,
        abstract=abstract,
        doi=doi,
        output_id=output_id,
        used_title_fallback=used_title_fallback,
        raw_ris=raw_ris,
    )


def parse_ris_text(text: str) -> RisParseResult:
    """
    Parse raw RIS text without deduplication.
    Splits records into `eligible` (has abstract) and `rejected_no_abstract`.
    """
    if text.startswith("\ufeff"):
        text = text[1:]

    raw_records: list[tuple[dict[str, list[str]], list[str]]] = []
    current: dict[str, list[str]] = {}
    current_lines: list[str] = []
    last_tag: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r\n")
        match = _RIS_TAG_RE.match(line)
        if match:
            tag = match.group(1)
            value = (match.group(2) or "").strip()

            if tag == "TY" and current:
                raw_records.append((current, [*current_lines, "ER  -"]))
                current = {}
                current_lines = []
                last_tag = None

            if tag == "ER":
                if current:
                    raw_records.append((current, [*current_lines, line]))
                    current = {}
                    current_lines = []
                last_tag = None
                continue

            current.setdefault(tag, []).append(value)
            current_lines.append(line)
            last_tag = tag
            continue

        stripped = line.strip()
        if stripped and current and last_tag is not None:
            prev = current[last_tag][-1]
            current[last_tag][-1] = f"{prev} {stripped}" if prev else stripped
            current_lines.append(line)

    if current:
        raw_records.append((current, [*current_lines, "ER  -"]))

    eligible: list[RisPaper] = []
    rejected_no_abstract: list[RisPaper] = []
    title_fallback_count = 0

    for idx, (record, raw_lines) in enumerate(raw_records, start=1):
        paper = _build_ris_paper(idx, record, raw_ris="\n".join(raw_lines))
        if paper.abstract:
            eligible.append(paper)
            if paper.used_title_fallback:
                title_fallback_count += 1
        else:
            rejected_no_abstract.append(paper)

    return RisParseResult(
        eligible=eligible,
        rejected_no_abstract=rejected_no_abstract,
        total_records=len(raw_records),
        used_title_fallback=title_fallback_count,
    )


def _decode_ris_bytes(data: bytes) -> str:
    """Decode RIS file bytes supporting UTF-8 BOM, cp1252, and latin-1 fallback."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_ris_file(path: Path) -> RisParseResult:
    """Read and parse a .ris file from disk."""
    raw_bytes = path.read_bytes()
    return parse_ris_text(_decode_ris_bytes(raw_bytes))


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
        # Use local_id=paper_cap as conservative upper bound on ID digit width.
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


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65_536):
            digest.update(chunk)
    return digest.hexdigest()


class RisScreeningService:
    """Orchestrates rate-limited batched RIS screening with repair passes and checkpointing."""

    CHECKPOINT_FILENAME = ".checkpoint.jsonl"

    def __init__(
        self,
        llm_service: LLMService | None = None,
        model: str = DEFAULT_MODEL,
        max_workers: int = DEFAULT_MAX_WORKERS,
    ):
        self.model = model
        self.max_workers = max(1, min(10, int(max_workers)))
        self.llm = llm_service or LLMService(
            model=self.model, max_concurrency=self.max_workers
        )

    @staticmethod
    def _load_checkpoint(
        checkpoint_path: Path,
        expected_ris_sha: str,
        expected_query_sha: str,
        expected_limit: int | None,
    ) -> dict[int, GroupName]:
        classifications: dict[int, GroupName] = {}
        meta_seen = False

        for raw_line in checkpoint_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue

            entry_type = entry.get("type")
            if entry_type == "meta":
                meta_seen = True
                if (
                    entry.get("ris_sha256") != expected_ris_sha
                    or entry.get("query_sha256") != expected_query_sha
                    or entry.get("limit") != expected_limit
                ):
                    raise ValueError(
                        "Existing checkpoint does not match this .ris file, query, or --limit. "
                        "Use a different --output-dir or omit --resume to start fresh."
                    )
            elif entry_type == "result":
                record_index = entry.get("record_index")
                group = _parse_group(entry.get("group"))
                if (
                    isinstance(record_index, int)
                    and not isinstance(record_index, bool)
                    and group is not None
                ):
                    classifications[record_index] = group

        if not meta_seen:
            raise ValueError(
                f"Checkpoint file {checkpoint_path} is missing metadata header; omit --resume to restart."
            )

        return classifications

    @staticmethod
    def _init_checkpoint(
        checkpoint_path: Path,
        ris_sha: str,
        query_sha: str,
        limit: int | None,
    ) -> None:
        meta = {
            "type": "meta",
            "ris_sha256": ris_sha,
            "query_sha256": query_sha,
            "limit": limit,
        }
        atomic_write_text(checkpoint_path, json.dumps(meta) + "\n")

    @staticmethod
    def _append_checkpoint(
        checkpoint_path: Path,
        lock: threading.Lock,
        records: list[tuple[int, GroupName]],
    ) -> None:
        if not records:
            return
        payload = "".join(
            json.dumps({"type": "result", "record_index": idx, "group": group}) + "\n"
            for idx, group in records
        )
        with lock:
            with checkpoint_path.open("a", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()

    def screen_ris_file(
        self,
        ris_path: Path,
        query: str,
        output_dir: Path,
        *,
        batch_papers: int = DEFAULT_BATCH_PAPERS,
        batch_chars: int = DEFAULT_BATCH_CHARS,
        max_abstract_chars: int = DEFAULT_MAX_ABSTRACT_CHARS,
        max_workers: int | None = None,
        rpm: int = DEFAULT_RPM,
        limit: int | None = None,
        resume: bool = False,
        max_repair_rounds: int = 2,
        on_progress: Callable[[ScreeningProgress], None] | None = None,
    ) -> RisScreeningResult:
        """Screen a single .ris file against `query` and write grouped identifier files."""
        clean_query = query.strip()
        if not clean_query:
            raise ValueError("Query cannot be empty.")

        workers = max(
            1,
            min(10, int(max_workers if max_workers is not None else self.max_workers)),
        )
        capped_rpm = max(1, min(20, int(rpm)))

        parse_result = parse_ris_file(ris_path)
        eligible = (
            parse_result.eligible[:limit]
            if limit is not None
            else list(parse_result.eligible)
        )

        output_dir.mkdir(parents=True, exist_ok=True)
        checkpoint_path = output_dir / self.CHECKPOINT_FILENAME
        ris_sha = _sha256_file(ris_path)
        query_sha = _sha256_text(clean_query)

        classifications: dict[int, GroupName] = {}
        if resume and checkpoint_path.exists():
            classifications = self._load_checkpoint(
                checkpoint_path,
                expected_ris_sha=ris_sha,
                expected_query_sha=query_sha,
                expected_limit=limit,
            )
        else:
            self._init_checkpoint(
                checkpoint_path,
                ris_sha=ris_sha,
                query_sha=query_sha,
                limit=limit,
            )

        checkpoint_lock = threading.Lock()
        rate_limiter = SlidingWindowRateLimiter(
            max_requests=capped_rpm, window_seconds=60.0
        )

        started_at = time.monotonic()
        llm_calls = 0
        failed_batches = 0

        def _count_groups() -> tuple[int, int, int]:
            rel = sum(1 for g in classifications.values() if g == "related")
            unc = sum(1 for g in classifications.values() if g == "uncertain")
            unr = sum(1 for g in classifications.values() if g == "unrelated")
            return rel, unc, unr

        def _emit_progress(
            phase: Literal["screening", "repair"],
            completed_batches: int,
            total_batches: int,
        ) -> None:
            if on_progress is None:
                return
            elapsed = max(0.001, time.monotonic() - started_at)
            rel, unc, unr = _count_groups()
            on_progress(
                ScreeningProgress(
                    phase=phase,
                    completed_batches=completed_batches,
                    total_batches=total_batches,
                    papers_done=len(classifications),
                    papers_total=len(eligible),
                    related=rel,
                    uncertain=unc,
                    unrelated=unr,
                    elapsed_seconds=elapsed,
                    effective_rpm=(llm_calls / elapsed) * 60.0 if llm_calls else 0.0,
                )
            )

        def _run_batch(batch: list[RisPaper]) -> dict[int, GroupName]:
            prompt = build_batch_prompt(
                clean_query,
                batch,
                max_abstract_chars=max_abstract_chars,
            )
            raw = self.llm.chat_json(
                prompt,
                temperature=0.0,
                model=self.model,
                rate_limiter=rate_limiter,
            )
            parsed = parse_batch_response(raw, expected_count=len(batch))
            return {
                batch[local_id - 1].record_index: group
                for local_id, group in parsed.items()
            }

        def _run_pass(
            papers: list[RisPaper],
            phase: Literal["screening", "repair"],
            pass_batch_papers: int,
            pass_batch_chars: int,
        ) -> None:
            nonlocal llm_calls, failed_batches
            batches = pack_batches(
                papers,
                max_papers=pass_batch_papers,
                max_chars=pass_batch_chars,
                max_abstract_chars=max_abstract_chars,
            )
            if not batches:
                return

            pool_workers = min(workers, len(batches))
            completed_batches = 0
            with ThreadPoolExecutor(max_workers=pool_workers) as executor:
                future_to_batch = {
                    executor.submit(_run_batch, batch): batch for batch in batches
                }
                for future in as_completed(future_to_batch):
                    completed_batches += 1
                    llm_calls += 1
                    try:
                        batch_results = future.result()
                    except Exception as exc:
                        failed_batches += 1
                        logger.warning(
                            "%s batch %d/%d failed: %s",
                            phase,
                            completed_batches,
                            len(batches),
                            exc,
                        )
                        _emit_progress(phase, completed_batches, len(batches))
                        continue

                    newly_saved: list[tuple[int, GroupName]] = []
                    for rec_idx, group in batch_results.items():
                        if rec_idx not in classifications:
                            classifications[rec_idx] = group
                            newly_saved.append((rec_idx, group))
                    self._append_checkpoint(
                        checkpoint_path, checkpoint_lock, newly_saved
                    )
                    _emit_progress(phase, completed_batches, len(batches))

        initial_remaining = [
            paper for paper in eligible if paper.record_index not in classifications
        ]
        _run_pass(initial_remaining, "screening", batch_papers, batch_chars)

        for repair_round in range(max(0, max_repair_rounds)):
            unresolved = [
                paper for paper in eligible if paper.record_index not in classifications
            ]
            if not unresolved:
                break

            if repair_round == 0:
                repair_papers = max(1, batch_papers // 2)
                repair_chars = max(4_000, batch_chars // 2)
            else:
                repair_papers = 1 if len(unresolved) <= 5 else max(1, batch_papers // 4)
                repair_chars = max(4_000, batch_chars // 4)

            _run_pass(unresolved, "repair", repair_papers, repair_chars)

        related_papers: list[RisPaper] = []
        uncertain_papers: list[RisPaper] = []
        unrelated_papers: list[RisPaper] = []
        failed_papers: list[RisPaper] = []

        for paper in eligible:
            group = classifications.get(paper.record_index)
            if group == "related":
                related_papers.append(paper)
            elif group == "uncertain":
                uncertain_papers.append(paper)
            elif group == "unrelated":
                unrelated_papers.append(paper)
            else:
                failed_papers.append(paper)

        related_ids = [p.output_id for p in related_papers]
        uncertain_ids = [p.output_id for p in uncertain_papers]
        unrelated_ids = [p.output_id for p in unrelated_papers]
        failed_ids = [p.output_id for p in failed_papers]
        rejected_papers = parse_result.rejected_no_abstract
        rejected_ids = [p.output_id for p in rejected_papers]

        self._write_output_list(output_dir / "related.txt", related_ids)
        self._write_ris_records(output_dir / "related.ris", related_papers)
        self._write_output_list(output_dir / "uncertain.txt", uncertain_ids)
        self._write_ris_records(output_dir / "uncertain.ris", uncertain_papers)
        self._write_output_list(output_dir / "unrelated.txt", unrelated_ids)
        self._write_ris_records(output_dir / "unrelated.ris", unrelated_papers)
        self._write_output_list(output_dir / "rejected_no_abstract.txt", rejected_ids)
        self._write_ris_records(
            output_dir / "rejected_no_abstract.ris", rejected_papers
        )

        failed_txt_path = output_dir / "failed.txt"
        failed_ris_path = output_dir / "failed.ris"
        if failed_papers:
            self._write_output_list(failed_txt_path, failed_ids)
            self._write_ris_records(failed_ris_path, failed_papers)
        else:
            failed_txt_path.unlink(missing_ok=True)
            failed_ris_path.unlink(missing_ok=True)

        elapsed_seconds = round(time.monotonic() - started_at, 2)
        stats: dict[str, Any] = {
            "ris_file": str(ris_path),
            "query": clean_query,
            "model": self.model,
            "limit": limit,
            "resumed": resume,
            "elapsed_seconds": elapsed_seconds,
            "counts": {
                "total_records": parse_result.total_records,
                "eligible_with_abstract": len(parse_result.eligible),
                "screened_target": len(eligible),
                "rejected_no_abstract": len(rejected_ids),
                "used_title_fallback_in_eligible": parse_result.used_title_fallback,
                "related": len(related_ids),
                "uncertain": len(uncertain_ids),
                "unrelated": len(unrelated_ids),
                "failed": len(failed_ids),
            },
            "api_stats": {
                "llm_calls": llm_calls,
                "failed_batches": failed_batches,
                "target_rpm": capped_rpm,
                "effective_rpm": round((llm_calls / elapsed_seconds) * 60.0, 2)
                if elapsed_seconds > 0 and llm_calls > 0
                else 0.0,
                "batch_papers": batch_papers,
                "batch_chars": batch_chars,
                "max_abstract_chars": max_abstract_chars,
                "workers": workers,
            },
        }
        atomic_write_text(
            output_dir / "summary.json",
            json.dumps(stats, indent=2, ensure_ascii=False) + "\n",
        )

        return RisScreeningResult(
            related=related_ids,
            uncertain=uncertain_ids,
            unrelated=unrelated_ids,
            rejected_no_abstract=rejected_ids,
            failed=failed_ids,
            stats=stats,
        )

    @staticmethod
    def _write_output_list(path: Path, items: list[str]) -> None:
        content = "\n".join(items) + ("\n" if items else "")
        atomic_write_text(path, content)

    @staticmethod
    def _write_ris_records(path: Path, papers: list[RisPaper]) -> None:
        blocks = [paper.raw_ris.strip() for paper in papers if paper.raw_ris.strip()]
        content = "\n\n".join(blocks) + ("\n" if blocks else "")
        atomic_write_text(path, content)
