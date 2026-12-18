"""CLI for high-throughput RIS paper screening against a research theme query."""

from __future__ import annotations

import argparse
from pathlib import Path
import shlex
import sys

_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.ris_screening_service import (  # noqa: E402
    DEFAULT_BATCH_CHARS,
    DEFAULT_BATCH_PAPERS,
    DEFAULT_MAX_ABSTRACT_CHARS,
    DEFAULT_MAX_WORKERS,
    DEFAULT_MODEL,
    DEFAULT_RPM,
    RisScreeningService,
    ScreeningProgress,
    pack_batches,
    parse_ris_file,
)


def _format_duration(seconds: float) -> str:
    total_sec = max(0, int(round(seconds)))
    minutes, secs = divmod(total_sec, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Screen a .ris export against a research theme using Purdue GenAI "
            "(outputs .txt and .ris files for related, uncertain, unrelated, and rejected_no_abstract)."
        )
    )
    parser.add_argument("ris_file", type=Path, help="Path to the input .ris file")

    query_group = parser.add_mutually_exclusive_group(required=True)
    query_group.add_argument(
        "--query",
        type=str,
        help="Research theme / screening criteria text",
    )
    query_group.add_argument(
        "--query-file",
        type=Path,
        help="Path to a text file containing the research theme / screening criteria",
    )

    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for output files (default: output/ris_screen_<ris_stem>)",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_MODEL,
        help=f"Purdue GenAI model ID (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--batch-papers",
        type=int,
        default=DEFAULT_BATCH_PAPERS,
        help=f"Max papers per LLM batch call (default: {DEFAULT_BATCH_PAPERS})",
    )
    parser.add_argument(
        "--batch-chars",
        type=int,
        default=DEFAULT_BATCH_CHARS,
        help=f"Max prompt characters per batch (default: {DEFAULT_BATCH_CHARS})",
    )
    parser.add_argument(
        "--max-abstract-chars",
        type=int,
        default=DEFAULT_MAX_ABSTRACT_CHARS,
        help=f"Max characters per paper abstract (default: {DEFAULT_MAX_ABSTRACT_CHARS})",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_MAX_WORKERS,
        help=f"Parallel worker threads, capped 1..10 (default: {DEFAULT_MAX_WORKERS})",
    )
    parser.add_argument(
        "--rpm",
        type=int,
        default=DEFAULT_RPM,
        help=f"Target requests per minute, clamped 1..20 (default: {DEFAULT_RPM})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional cap on number of abstract-bearing papers to screen",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume an interrupted run from .checkpoint.jsonl in --output-dir",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse .ris, pack batches, and estimate runtime without calling Purdue GenAI",
    )
    return parser


def _resolve_query(args: argparse.Namespace) -> str:
    if args.query is not None:
        query = args.query.strip()
    else:
        if not args.query_file.is_file():
            raise FileNotFoundError(f"Query file not found: {args.query_file}")
        query = args.query_file.read_text(encoding="utf-8").strip()
    if not query:
        raise ValueError("Research theme query cannot be empty.")
    return query


def _format_resume_command(args: argparse.Namespace, output_dir: Path) -> str:
    parts = [
        "uv run python scripts/screen_ris.py",
        shlex.quote(str(args.ris_file)),
    ]
    if args.query is not None:
        parts.extend(["--query", shlex.quote(args.query)])
    else:
        parts.extend(["--query-file", shlex.quote(str(args.query_file))])
    parts.extend(["--output-dir", shlex.quote(str(output_dir))])
    if args.model != DEFAULT_MODEL:
        parts.extend(["--model", shlex.quote(args.model)])
    if args.batch_papers != DEFAULT_BATCH_PAPERS:
        parts.extend(["--batch-papers", str(args.batch_papers)])
    if args.batch_chars != DEFAULT_BATCH_CHARS:
        parts.extend(["--batch-chars", str(args.batch_chars)])
    if args.max_abstract_chars != DEFAULT_MAX_ABSTRACT_CHARS:
        parts.extend(["--max-abstract-chars", str(args.max_abstract_chars)])
    if args.workers != DEFAULT_MAX_WORKERS:
        parts.extend(["--workers", str(args.workers)])
    if args.rpm != DEFAULT_RPM:
        parts.extend(["--rpm", str(args.rpm)])
    if args.limit is not None:
        parts.extend(["--limit", str(args.limit)])
    parts.append("--resume")
    return " ".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if not args.ris_file.is_file():
        print(f"Error: RIS file not found: {args.ris_file}", file=sys.stderr)
        return 1

    if args.limit is not None and args.limit < 1:
        print("Error: --limit must be at least 1.", file=sys.stderr)
        return 1

    try:
        query = _resolve_query(args)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    output_dir: Path = (
        args.output_dir or Path("output") / f"ris_screen_{args.ris_file.stem}"
    )
    clamped_rpm = max(1, min(20, int(args.rpm)))
    clamped_workers = max(1, min(10, int(args.workers)))

    parsed = parse_ris_file(args.ris_file)
    eligible = (
        parsed.eligible[: args.limit]
        if args.limit is not None
        else list(parsed.eligible)
    )
    batches = pack_batches(
        eligible,
        max_papers=args.batch_papers,
        max_chars=args.batch_chars,
        max_abstract_chars=args.max_abstract_chars,
    )
    est_seconds = (len(batches) / clamped_rpm) * 60.0 if batches else 0.0

    print(f"RIS file:              {args.ris_file}")
    print(f"Total records:         {parsed.total_records}")
    print(f"Rejected (no abstract):{len(parsed.rejected_no_abstract)}")
    print(f"Eligible (w/ abstract):{len(parsed.eligible)}")
    if args.limit is not None:
        print(f"Target (--limit):      {len(eligible)}")
    print(f"Title fallback IDs:    {parsed.used_title_fallback}")
    print(
        f"Planned batches:       {len(batches)} "
        f"(<= {args.batch_papers} papers, <= {args.batch_chars} chars)"
    )
    print(
        f"Rate limit / workers:  {clamped_rpm} req/min | {clamped_workers} workers | model={args.model}"
    )
    print(f"Estimated runtime:     ~{_format_duration(est_seconds)}")

    if args.dry_run:
        return 0

    if not eligible:
        print("No eligible papers with abstracts to screen.")

    def _on_progress(progress: ScreeningProgress) -> None:
        pct = (
            (progress.papers_done / progress.papers_total) * 100.0
            if progress.papers_total
            else 100.0
        )
        eta_str = ""
        if (
            progress.effective_rpm > 0
            and progress.completed_batches < progress.total_batches
        ):
            remaining_batches = progress.total_batches - progress.completed_batches
            eta_seconds = (remaining_batches / progress.effective_rpm) * 60.0
            eta_str = f" | ETA {_format_duration(eta_seconds)}"
        label = "Screening" if progress.phase == "screening" else "Repair"
        print(
            f"[{label} Batch {progress.completed_batches}/{progress.total_batches}] "
            f"{progress.papers_done}/{progress.papers_total} ({pct:.1f}%) | "
            f"related={progress.related} uncertain={progress.uncertain} "
            f"unrelated={progress.unrelated} | "
            f"{progress.effective_rpm:.1f} req/min{eta_str}",
            flush=True,
        )

    service = RisScreeningService(model=args.model, max_workers=clamped_workers)
    try:
        result = service.screen_ris_file(
            args.ris_file,
            query,
            output_dir,
            batch_papers=args.batch_papers,
            batch_chars=args.batch_chars,
            max_abstract_chars=args.max_abstract_chars,
            max_workers=clamped_workers,
            rpm=clamped_rpm,
            limit=args.limit,
            resume=args.resume,
            on_progress=_on_progress,
        )
    except KeyboardInterrupt:
        print("\nInterrupted! Progress has been checkpointed.", file=sys.stderr)
        print(
            f"Resume with:\n  {_format_resume_command(args, output_dir)}",
            file=sys.stderr,
        )
        return 130
    except Exception as exc:
        print(f"\nError during screening: {exc}", file=sys.stderr)
        print(
            f"If batches already finished, resume with:\n  {_format_resume_command(args, output_dir)}",
            file=sys.stderr,
        )
        return 1

    print("\nScreening complete:")
    print(
        f"  related:              {len(result.related)} -> "
        f"{output_dir / 'related.txt'}, {output_dir / 'related.ris'}"
    )
    print(
        f"  uncertain:            {len(result.uncertain)} -> "
        f"{output_dir / 'uncertain.txt'}, {output_dir / 'uncertain.ris'}"
    )
    print(
        f"  unrelated:            {len(result.unrelated)} -> "
        f"{output_dir / 'unrelated.txt'}, {output_dir / 'unrelated.ris'}"
    )
    print(
        f"  rejected_no_abstract: {len(result.rejected_no_abstract)} -> "
        f"{output_dir / 'rejected_no_abstract.txt'}, {output_dir / 'rejected_no_abstract.ris'}"
    )
    if result.failed:
        print(
            f"  failed:               {len(result.failed)} -> "
            f"{output_dir / 'failed.txt'}, {output_dir / 'failed.ris'}"
        )
    print(f"  summary:              {output_dir / 'summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
