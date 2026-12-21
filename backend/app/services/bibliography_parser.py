"""
Bibliography Parser
-------------------
Pure, zero-dependency parser, deduplicator, and RIS serializer for external
`.ris` and `.bib` files used by Scoping Review and RIS Screening.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import html
from pathlib import Path
import re
from typing import Literal

from .index_service import extract_doi_from_text, normalize_doi, normalize_title

SourceFormat = Literal["ris", "bib"]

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
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_BIB_ENTRY_START_RE = re.compile(r"@([a-zA-Z][a-zA-Z0-9_-]*)\s*([{(])")
_BIB_FIELD_NAME_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9_:-]*)\s*=")
_BIB_BARE_VALUE_RE = re.compile(r"([a-zA-Z0-9_:-]+)")

_TITLE_TAGS = ("TI", "T1", "CT", "ST")
_ABSTRACT_TAGS = ("AB", "N2")
_AUTHOR_TAGS = ("AU", "A1", "A2")
_YEAR_TAGS = ("PY", "Y1", "DA")
_DOI_DIRECT_TAGS = ("DO", "DI")
_DOI_FALLBACK_TAGS = ("DO", "DI", "UR", "L1", "M3", "N1", "C3")
_BIB_DOI_FALLBACK_FIELDS = ("url", "note", "howpublished")

_LATEX_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (r"\&", "&"),
    (r"\%", "%"),
    (r"\_", "_"),
    (r"\$", "$"),
    (r"\#", "#"),
    (r"\textendash", "-"),
    (r"\textemdash", "-"),
    ("---", "-"),
    ("--", "-"),
    ("~", " "),
)


@dataclass(frozen=True)
class BibRecord:
    record_index: int
    title: str
    abstract: str
    doi: str | None
    authors: tuple[str, ...] = ()
    year: int | None = None
    source_format: SourceFormat = "ris"
    raw_ris: str = ""


@dataclass(frozen=True)
class BibliographyImportResult:
    eligible: list[BibRecord]
    no_abstract: list[BibRecord]
    total_parsed: int
    duplicates_removed: int


def decode_text_bytes(data: bytes) -> str:
    """Decode bibliography file bytes supporting UTF-8 BOM, cp1252, and latin-1."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def clean_text(raw: str) -> str:
    """Decode HTML entities, strip tags, and collapse whitespace."""
    unescaped = html.unescape(raw)
    without_tags = _HTML_TAG_RE.sub(" ", unescaped)
    return " ".join(without_tags.split())


def is_valid_abstract(abstract: str) -> bool:
    """Return True if the abstract is non-empty and not a known placeholder."""
    normalized = abstract.strip().lower().rstrip(".!")
    return normalized not in PLACEHOLDER_ABSTRACTS


def _parse_year(values: Sequence[str]) -> int | None:
    for val in values:
        match = _YEAR_RE.search(val)
        if match:
            return int(match.group(1))
    return None


def _extract_first_tag_text(record: dict[str, list[str]], tags: tuple[str, ...]) -> str:
    """Return cleaned text for the first present tag in `tags`."""
    for tag in tags:
        values = record.get(tag)
        if not values:
            continue
        joined = clean_text(" ".join(v for v in values if v.strip()))
        if joined:
            return joined
    return ""


def _extract_authors_ris(record: dict[str, list[str]]) -> tuple[str, ...]:
    authors: list[str] = []
    seen: set[str] = set()
    for tag in _AUTHOR_TAGS:
        for raw in record.get(tag, []):
            cleaned = clean_text(raw)
            if not cleaned:
                continue
            key = cleaned.lower()
            if key in seen:
                continue
            seen.add(key)
            authors.append(cleaned)
    return tuple(authors)


def _extract_doi_ris(record: dict[str, list[str]]) -> str | None:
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


def parse_ris_records(text: str) -> list[BibRecord]:
    """Parse raw RIS text into normalized BibRecord items without deduplication."""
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

    records: list[BibRecord] = []
    for idx, (tag_map, raw_lines) in enumerate(raw_records, start=1):
        title = _extract_first_tag_text(tag_map, _TITLE_TAGS)
        raw_abstract = _extract_first_tag_text(tag_map, _ABSTRACT_TAGS)
        abstract = raw_abstract if is_valid_abstract(raw_abstract) else ""
        doi = _extract_doi_ris(tag_map)
        authors = _extract_authors_ris(tag_map)
        year_values = [v for tag in _YEAR_TAGS for v in tag_map.get(tag, [])]
        year = _parse_year(year_values)
        records.append(
            BibRecord(
                record_index=idx,
                title=title,
                abstract=abstract,
                doi=doi,
                authors=authors,
                year=year,
                source_format="ris",
                raw_ris="\n".join(raw_lines),
            )
        )

    return records


def _clean_bibtex_value(raw: str) -> str:
    value = raw
    for src, dst in _LATEX_REPLACEMENTS:
        value = value.replace(src, dst)
    value = value.replace("{", "").replace("}", "")
    return clean_text(value)


def _find_matching_delim(text: str, open_index: int, close_char: str) -> int | None:
    open_char = text[open_index]
    depth = 1
    in_quotes = False
    i = open_index + 1
    length = len(text)

    while i < length:
        ch = text[i]
        if ch == "\\" and i + 1 < length:
            i += 2
            continue
        if ch == '"' and depth == 1:
            in_quotes = not in_quotes
        elif not in_quotes:
            if ch == open_char:
                depth += 1
            elif ch == close_char:
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return None


def _read_bib_value_part(
    body: str, pos: int, macros: dict[str, str]
) -> tuple[str, int] | None:
    length = len(body)
    while pos < length and body[pos].isspace():
        pos += 1
    if pos >= length:
        return None

    ch = body[pos]
    if ch == "{":
        depth = 1
        i = pos + 1
        while i < length:
            cur = body[i]
            if cur == "\\" and i + 1 < length:
                i += 2
                continue
            if cur == "{":
                depth += 1
            elif cur == "}":
                depth -= 1
                if depth == 0:
                    return body[pos + 1 : i], i + 1
            i += 1
        return None

    if ch == '"':
        brace_depth = 0
        i = pos + 1
        while i < length:
            cur = body[i]
            if cur == "\\" and i + 1 < length:
                i += 2
                continue
            if cur == "{":
                brace_depth += 1
            elif cur == "}" and brace_depth > 0:
                brace_depth -= 1
            elif cur == '"' and brace_depth == 0:
                return body[pos + 1 : i], i + 1
            i += 1
        return None

    bare = _BIB_BARE_VALUE_RE.match(body, pos)
    if bare:
        token = bare.group(1)
        resolved = macros.get(token.lower(), token)
        return resolved, bare.end()
    return None


def _parse_bib_fields(
    body: str, macros: dict[str, str], *, skip_citekey: bool
) -> dict[str, str]:
    length = len(body)
    pos = 0
    if skip_citekey:
        while pos < length and body[pos] != ",":
            if body[pos] in ("{", "}"):
                return {}
            pos += 1
        if pos >= length:
            return {}
        pos += 1

    fields: dict[str, str] = {}
    while pos < length:
        while pos < length and body[pos] in " \t\r\n,":
            pos += 1
        if pos >= length:
            break

        field_match = _BIB_FIELD_NAME_RE.match(body, pos)
        if not field_match:
            next_comma = body.find(",", pos)
            if next_comma == -1:
                break
            pos = next_comma + 1
            continue

        field_name = field_match.group(1).lower()
        pos = field_match.end()
        parts: list[str] = []

        while pos < length:
            part = _read_bib_value_part(body, pos, macros)
            if part is None:
                break
            value_part, pos = part
            parts.append(value_part)
            while pos < length and body[pos].isspace():
                pos += 1
            if pos < length and body[pos] == "#":
                pos += 1
                continue
            break

        if parts:
            fields[field_name] = "".join(parts)

        while pos < length and body[pos] != ",":
            pos += 1
        if pos < length and body[pos] == ",":
            pos += 1

    return fields


def parse_bib_records(text: str) -> list[BibRecord]:
    """Parse raw BibTeX (.bib) text into normalized BibRecord items without deduplication."""
    if text.startswith("\ufeff"):
        text = text[1:]

    macros: dict[str, str] = {}
    records: list[BibRecord] = []
    pos = 0
    length = len(text)
    record_index = 0

    while pos < length:
        match = _BIB_ENTRY_START_RE.search(text, pos)
        if not match:
            break

        entry_type = match.group(1).lower()
        open_char = match.group(2)
        close_char = "}" if open_char == "{" else ")"
        open_index = match.end() - 1
        close_index = _find_matching_delim(text, open_index, close_char)
        if close_index is None:
            pos = match.end()
            continue

        body = text[open_index + 1 : close_index]
        pos = close_index + 1

        if entry_type in ("comment", "preamble"):
            continue

        if entry_type == "string":
            string_fields = _parse_bib_fields(body, macros, skip_citekey=False)
            for key, val in string_fields.items():
                macros[key.lower()] = val
            continue

        fields = _parse_bib_fields(body, macros, skip_citekey=True)
        if not fields:
            continue

        record_index += 1
        title = _clean_bibtex_value(fields.get("title", ""))
        raw_abstract = _clean_bibtex_value(fields.get("abstract", ""))
        abstract = raw_abstract if is_valid_abstract(raw_abstract) else ""

        doi: str | None = None
        raw_doi = _clean_bibtex_value(fields.get("doi", ""))
        if raw_doi:
            doi = normalize_doi(raw_doi) or extract_doi_from_text(raw_doi)
        if doi is None:
            for field_name in _BIB_DOI_FALLBACK_FIELDS:
                candidate = _clean_bibtex_value(fields.get(field_name, ""))
                if candidate:
                    doi = extract_doi_from_text(candidate)
                    if doi:
                        break

        raw_author = fields.get("author", "")
        authors: list[str] = []
        seen_authors: set[str] = set()
        if raw_author:
            for chunk in re.split(r"\s+and\s+", raw_author, flags=re.IGNORECASE):
                cleaned_author = _clean_bibtex_value(chunk)
                if not cleaned_author:
                    continue
                akey = cleaned_author.lower()
                if akey in seen_authors:
                    continue
                seen_authors.add(akey)
                authors.append(cleaned_author)

        year_raw = fields.get("year") or fields.get("date") or ""
        year = _parse_year([year_raw]) if year_raw else None

        records.append(
            BibRecord(
                record_index=record_index,
                title=title,
                abstract=abstract,
                doi=doi,
                authors=tuple(authors),
                year=year,
                source_format="bib",
                raw_ris="",
            )
        )

    return records


def detect_format(text: str, filename: str = "") -> SourceFormat:
    """Detect bibliography format from filename extension or content."""
    ext = Path(filename).suffix.lower() if filename else ""
    if ext == ".bib":
        return "bib"
    if ext == ".ris":
        return "ris"

    stripped = text.lstrip("\ufeff \t\r\n")
    if not stripped:
        raise ValueError("Bibliography file is empty.")

    if re.search(r"^[A-Z0-9]{2}\s{1,2}-", stripped, re.MULTILINE):
        return "ris"
    if _BIB_ENTRY_START_RE.search(stripped):
        return "bib"

    raise ValueError("Could not detect bibliography format (expected .ris or .bib).")


def _record_rank(record: BibRecord) -> tuple[int, int, int, int, int]:
    return (
        1 if record.abstract else 0,
        1 if record.doi else 0,
        len(record.abstract),
        1 if record.raw_ris else 0,
        -record.record_index,
    )


def dedupe_records(records: Sequence[BibRecord]) -> tuple[list[BibRecord], int]:
    """
    Deduplicate records by normalized DOI and normalized title (cross-linked),
    keeping the richest record when duplicates collide.
    """
    slots: list[BibRecord | None] = []
    doi_to_slot: dict[str, int] = {}
    title_to_slot: dict[str, int] = {}
    duplicates_removed = 0

    for record in records:
        norm_doi = normalize_doi(record.doi) if record.doi else None
        norm_title = normalize_title(record.title) if record.title else None

        matched_slots: set[int] = set()
        if norm_doi and norm_doi in doi_to_slot:
            matched_slots.add(doi_to_slot[norm_doi])
        if norm_title and norm_title in title_to_slot:
            matched_slots.add(title_to_slot[norm_title])

        if not matched_slots:
            slot_idx = len(slots)
            slots.append(record)
            if norm_doi:
                doi_to_slot[norm_doi] = slot_idx
            if norm_title:
                title_to_slot[norm_title] = slot_idx
            continue

        duplicates_removed += 1
        target_slot = min(matched_slots)
        winner = slots[target_slot]
        assert winner is not None

        for other_slot in sorted(matched_slots):
            if other_slot == target_slot:
                continue
            other = slots[other_slot]
            if other is not None and _record_rank(other) > _record_rank(winner):
                winner = other
            slots[other_slot] = None
            for mapping in (doi_to_slot, title_to_slot):
                for key, idx in list(mapping.items()):
                    if idx == other_slot:
                        mapping[key] = target_slot

        if _record_rank(record) > _record_rank(winner):
            winner = record

        slots[target_slot] = winner
        for key in (norm_doi,):
            if key:
                doi_to_slot[key] = target_slot
        for key in (norm_title,):
            if key:
                title_to_slot[key] = target_slot

    deduped = [item for item in slots if item is not None]
    return deduped, duplicates_removed


def parse_bibliography(
    data: bytes | str,
    *,
    filename: str = "",
    dedupe: bool = True,
) -> BibliographyImportResult:
    """Parse a .ris or .bib payload, optionally deduplicate, and quarantine missing abstracts."""
    text = decode_text_bytes(data) if isinstance(data, bytes) else data
    fmt = detect_format(text, filename=filename)
    parsed = parse_ris_records(text) if fmt == "ris" else parse_bib_records(text)
    total_parsed = len(parsed)

    if dedupe:
        records, duplicates_removed = dedupe_records(parsed)
    else:
        records, duplicates_removed = parsed, 0

    eligible: list[BibRecord] = []
    no_abstract: list[BibRecord] = []
    for record in records:
        if record.abstract:
            eligible.append(record)
        else:
            no_abstract.append(record)

    return BibliographyImportResult(
        eligible=eligible,
        no_abstract=no_abstract,
        total_parsed=total_parsed,
        duplicates_removed=duplicates_removed,
    )


def serialize_to_ris(record: BibRecord) -> str:
    """Serialize a BibRecord to RIS (lossless raw_ris when available, synthesized otherwise)."""
    if record.raw_ris.strip():
        return record.raw_ris.strip()

    lines = ["TY  - JOUR"]
    if record.title:
        lines.append(f"TI  - {clean_text(record.title)}")
    for author in record.authors:
        cleaned_author = clean_text(author)
        if cleaned_author:
            lines.append(f"AU  - {cleaned_author}")
    if record.year is not None:
        lines.append(f"PY  - {record.year}")
    if record.doi:
        lines.append(f"DO  - {record.doi}")
    if record.abstract:
        lines.append(f"AB  - {clean_text(record.abstract)}")
    lines.append("ER  - ")
    return "\n".join(lines)


def serialize_records_to_ris(records: Sequence[BibRecord]) -> str:
    """Serialize a sequence of BibRecords into a single .ris file body."""
    blocks = [serialize_to_ris(record) for record in records]
    blocks = [b for b in blocks if b]
    return ("\n\n".join(blocks) + "\n") if blocks else ""
