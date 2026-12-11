"""
Priority Scoring & Legacy Relevance Inference
---------------------------------------------
Single source of truth for paper priority scoring:
  priority_score = relevance (0-50) + citations (0-35) + recency (0-15) + manual_bonus
"""

from collections.abc import Mapping
from datetime import date, datetime, timezone
import math
import re
from typing import Any

_YEAR_RE = re.compile(r"(19\d\d|20\d\d)")


def parse_optional_year(value: object) -> int | None:
    """Parse an integer 4-digit year from an int, date/datetime, or date string."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, date):
        return value.year
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        match = _YEAR_RE.search(value.strip())
        return int(match.group(1)) if match else None
    return None


def calculate_priority_score(
    relevance_score: float,
    total_citations: int = 0,
    year: int | None = None,
    manual_bonus: float = 0.0,
    reference_year: int | None = None,
) -> dict[str, float]:
    """
    Calculate total priority score (high-to-low ranking, no tiers):
    total = relevance (0-50) + citations (0-35) + recency (0-15) + manual_bonus
    """
    citation_score = min(35.0, round(11.5 * math.log10(max(0, total_citations) + 1), 1))

    recency_score = 0.0
    if year:
        current_year = (
            reference_year
            if reference_year is not None
            else datetime.now(timezone.utc).year
        )
        age = max(0, current_year - year)
        if age <= 1:
            recency_score = 15.0
        elif age <= 3:
            recency_score = 10.0
        elif age <= 5:
            recency_score = 5.0

    total = round(relevance_score + citation_score + recency_score + manual_bonus, 1)
    return {
        "priority_score": total,
        "relevance_score": relevance_score,
        "citation_score": citation_score,
        "recency_score": recency_score,
        "manual_bonus": manual_bonus,
    }


def resolve_relevance_score(
    meta: Mapping[str, Any],
    *,
    total_citations: int | None = None,
    year: int | None = None,
) -> float:
    """
    Return stored `relevance_score`, or infer it for legacy notes using the year
    from `llm_analyzed_at` so cross-year recency shifts do not distort relevance.
    """
    if "relevance_score" in meta and meta.get("relevance_score") is not None:
        return float(meta["relevance_score"] or 0.0)
    if not meta.get("llm_analyzed"):
        return 0.0

    old_total = (
        total_citations
        if total_citations is not None
        else int(meta.get("scite_total_citations", 0) or 0)
    )
    resolved_year = year if year is not None else parse_optional_year(meta.get("year"))
    old_priority = float(meta.get("priority_score", 0.0) or 0.0)
    old_bonus = float(meta.get("manual_bonus", 0.0) or 0.0)
    analyzed_year = parse_optional_year(meta.get("llm_analyzed_at"))

    base = calculate_priority_score(
        0.0,
        total_citations=old_total,
        year=resolved_year,
        manual_bonus=0.0,
        reference_year=analyzed_year,
    )
    inferred = round(old_priority - base["priority_score"] - old_bonus, 1)
    return min(50.0, max(0.0, inferred))
