"""
Scoping Review Service
----------------------
Persists external .ris/.bib scoping review sessions in a dedicated SQLite WAL
database (`DATA_DIR / ".scoping_reviews.db"`), runs optional Stage A bulk coarse
screening (reusing RisScreeningService batching), runs a Stage B 3–5 paper
look-ahead Paper Q&A queue, and exports wide CSV plus filtered .ris files.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed, wait
import csv
from datetime import datetime, timezone
import io
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any, Literal
import uuid

from ..config import DATA_DIR
from ..models.schemas import QuestionSpec
from .bibliography_parser import (
    BibRecord,
    SourceFormat,
    detect_format,
    parse_bibliography,
    serialize_records_to_ris,
)
from .llm_service import LLMService
from .paper_evidence import PaperEvidence
from .paper_qa import (
    DEFAULT_QA_MODEL,
    answer_paper_questions,
    compute_questions_hash,
    normalize_questions,
)
from .ris_screening_service import (
    DEFAULT_BATCH_CHARS,
    DEFAULT_BATCH_PAPERS,
    DEFAULT_MAX_ABSTRACT_CHARS,
    DEFAULT_RPM,
    GroupName,
    RisPaper,
    build_batch_prompt,
    pack_batches,
    parse_batch_response,
)

logger = logging.getLogger(__name__)

GroupFilter = Literal[
    "all", "related", "uncertain", "unrelated", "relevant_and_uncertain"
]
DecisionName = Literal["pending", "include", "exclude", "maybe"]
ExportDecision = Literal["include", "exclude", "maybe", "no_abstract"]


class ScopingConflictError(RuntimeError):
    """Raised when a conflicting background Stage A screening run is already active."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "scoping-review"


class ScopingService:
    DEFAULT_LOOKAHEAD = 5

    def __init__(
        self,
        db_path: Path | None = None,
        llm_service: LLMService | None = None,
        model: str = DEFAULT_QA_MODEL,
        qa_workers: int = 3,
        screening_workers: int = 6,
        screening_rpm: int = DEFAULT_RPM,
    ):
        self.db_path = Path(db_path) if db_path else DATA_DIR / ".scoping_reviews.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.model = model
        self.qa_workers = max(1, min(5, int(qa_workers)))
        self.screening_workers = max(1, min(10, int(screening_workers)))
        self.screening_rpm = max(1, int(screening_rpm))
        self.llm = llm_service or LLMService(model=self.model)

        self._db_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._qa_executor = ThreadPoolExecutor(
            max_workers=self.qa_workers, thread_name_prefix="scoping-qa"
        )
        self._active_futures: set[Future[None]] = set()
        self._screening_active: set[str] = set()
        self._screening_threads: set[threading.Thread] = set()

        self._init_db()
        self.recover_interrupted_jobs()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._db_lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS scoping_sessions (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        source_filename TEXT NOT NULL,
                        source_format TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        screening_query TEXT NOT NULL DEFAULT '',
                        screening_status TEXT NOT NULL DEFAULT 'idle',
                        screening_done INTEGER NOT NULL DEFAULT 0,
                        screening_total INTEGER NOT NULL DEFAULT 0,
                        screening_error TEXT,
                        questions_json TEXT NOT NULL DEFAULT '[]',
                        questions_hash TEXT NOT NULL DEFAULT '',
                        lookahead INTEGER NOT NULL DEFAULT 5,
                        import_stats_json TEXT NOT NULL DEFAULT '{}'
                    );

                    CREATE TABLE IF NOT EXISTS scoping_items (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        record_index INTEGER NOT NULL,
                        doi TEXT,
                        title TEXT NOT NULL,
                        authors_json TEXT NOT NULL DEFAULT '[]',
                        year INTEGER,
                        abstract TEXT NOT NULL DEFAULT '',
                        raw_ris TEXT NOT NULL DEFAULT '',
                        source_format TEXT NOT NULL,
                        is_no_abstract INTEGER NOT NULL DEFAULT 0,
                        screening_group TEXT,
                        qa_status TEXT NOT NULL DEFAULT 'pending',
                        qa_questions_hash TEXT,
                        qa_result_json TEXT NOT NULL DEFAULT '[]',
                        qa_error TEXT,
                        user_decision TEXT NOT NULL DEFAULT 'pending',
                        user_answers_json TEXT NOT NULL DEFAULT '{}',
                        user_note TEXT NOT NULL DEFAULT '',
                        decided_at TEXT,
                        FOREIGN KEY (session_id) REFERENCES scoping_sessions(id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_scoping_items_queue
                        ON scoping_items (
                            session_id,
                            is_no_abstract,
                            screening_group,
                            user_decision,
                            qa_status,
                            record_index
                        );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def recover_interrupted_jobs(self) -> None:
        """Reset any leftover 'running' rows/sessions back to resumable states."""
        with self._db_lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE scoping_items SET qa_status = 'pending' WHERE qa_status = 'running'"
                )
                conn.execute(
                    "UPDATE scoping_sessions SET screening_status = 'idle' WHERE screening_status = 'running'"
                )
                conn.commit()
            finally:
                conn.close()

    def wait_for_idle(self, timeout: float = 10.0) -> None:
        """Wait for active Stage A screening threads and Stage B QA futures to finish."""
        deadline = datetime.now(timezone.utc).timestamp() + timeout
        while True:
            with self._state_lock:
                futures = list(self._active_futures)
                threads = [t for t in self._screening_threads if t.is_alive()]
            if not futures and not threads:
                return
            remaining = max(0.05, deadline - datetime.now(timezone.utc).timestamp())
            if futures:
                wait(futures, timeout=remaining)
            for thread in threads:
                left = max(0.05, deadline - datetime.now(timezone.utc).timestamp())
                thread.join(timeout=left)
            if datetime.now(timezone.utc).timestamp() >= deadline:
                return

    @staticmethod
    def _group_filter_clause(group: GroupFilter) -> tuple[str, list[Any]]:
        if group == "all":
            return "", []
        if group == "relevant_and_uncertain":
            return " AND screening_group IN ('related', 'uncertain')", []
        return " AND screening_group = ?", [group]

    def _compute_counts(
        self, conn: sqlite3.Connection, session_id: str
    ) -> dict[str, int]:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_items,
                SUM(CASE WHEN is_no_abstract = 0 THEN 1 ELSE 0 END) AS eligible,
                SUM(CASE WHEN is_no_abstract = 1 THEN 1 ELSE 0 END) AS no_abstract,
                SUM(CASE WHEN is_no_abstract = 0 AND user_decision = 'pending' THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN user_decision = 'include' THEN 1 ELSE 0 END) AS include,
                SUM(CASE WHEN user_decision = 'exclude' THEN 1 ELSE 0 END) AS exclude,
                SUM(CASE WHEN user_decision = 'maybe' THEN 1 ELSE 0 END) AS maybe,
                SUM(CASE WHEN is_no_abstract = 0 AND screening_group = 'related' THEN 1 ELSE 0 END) AS related,
                SUM(CASE WHEN is_no_abstract = 0 AND screening_group = 'uncertain' THEN 1 ELSE 0 END) AS uncertain,
                SUM(CASE WHEN is_no_abstract = 0 AND screening_group = 'unrelated' THEN 1 ELSE 0 END) AS unrelated,
                SUM(CASE WHEN is_no_abstract = 0 AND screening_group IS NULL THEN 1 ELSE 0 END) AS unscreened,
                SUM(CASE WHEN qa_status = 'done' THEN 1 ELSE 0 END) AS qa_done,
                SUM(CASE WHEN qa_status = 'running' THEN 1 ELSE 0 END) AS qa_running,
                SUM(CASE WHEN qa_status = 'failed' THEN 1 ELSE 0 END) AS qa_failed
            FROM scoping_items
            WHERE session_id = ?
            """,
            (session_id,),
        ).fetchone()
        keys = (
            "total_items",
            "eligible",
            "no_abstract",
            "pending",
            "include",
            "exclude",
            "maybe",
            "related",
            "uncertain",
            "unrelated",
            "unscreened",
            "qa_done",
            "qa_running",
            "qa_failed",
        )
        return {key: int(row[key] or 0) for key in keys}

    def _serialize_session(
        self, conn: sqlite3.Connection, row: sqlite3.Row
    ) -> dict[str, Any]:
        counts = self._compute_counts(conn, str(row["id"]))
        questions = json.loads(str(row["questions_json"] or "[]"))
        import_stats = json.loads(str(row["import_stats_json"] or "{}"))
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "source_filename": str(row["source_filename"]),
            "source_format": str(row["source_format"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "screening_query": str(row["screening_query"] or ""),
            "screening_status": str(row["screening_status"]),
            "screening_done": int(row["screening_done"] or 0),
            "screening_total": int(row["screening_total"] or 0),
            "screening_error": row["screening_error"],
            "questions": questions,
            "questions_hash": str(row["questions_hash"] or ""),
            "lookahead": int(row["lookahead"] or self.DEFAULT_LOOKAHEAD),
            "import_stats": {
                "total_parsed": int(import_stats.get("total_parsed", 0)),
                "duplicates_removed": int(import_stats.get("duplicates_removed", 0)),
                "eligible_count": int(import_stats.get("eligible_count", 0)),
                "no_abstract_count": int(import_stats.get("no_abstract_count", 0)),
            },
            "counts": counts,
        }

    @staticmethod
    def _serialize_item(
        row: sqlite3.Row, current_questions_hash: str
    ) -> dict[str, Any]:
        qa_status = str(row["qa_status"])
        qa_hash = row["qa_questions_hash"]
        qa_stale = bool(
            qa_status == "done"
            and current_questions_hash
            and qa_hash != current_questions_hash
        )
        return {
            "id": int(row["id"]),
            "session_id": str(row["session_id"]),
            "record_index": int(row["record_index"]),
            "doi": row["doi"],
            "title": str(row["title"]),
            "authors": json.loads(str(row["authors_json"] or "[]")),
            "year": row["year"],
            "abstract": str(row["abstract"] or ""),
            "source_format": str(row["source_format"]),
            "is_no_abstract": bool(row["is_no_abstract"]),
            "screening_group": row["screening_group"],
            "qa_status": qa_status,
            "qa_stale": qa_stale,
            "qa_answers": json.loads(str(row["qa_result_json"] or "[]")),
            "qa_error": row["qa_error"],
            "user_decision": str(row["user_decision"]),
            "user_answers": json.loads(str(row["user_answers_json"] or "{}")),
            "user_note": str(row["user_note"] or ""),
            "decided_at": row["decided_at"],
        }

    def create_session(
        self,
        *,
        name: str,
        filename: str = "",
        content: str | None = None,
        content_base64: str | None = None,
        screening_query: str = "",
        questions: Sequence[QuestionSpec | dict[str, Any]] = (),
        lookahead: int = DEFAULT_LOOKAHEAD,
    ) -> dict[str, Any]:
        """Create a scoping review session from uploaded .ris/.bib content."""
        if content_base64 is not None and content_base64.strip():
            try:
                raw_payload: bytes | str = base64.b64decode(
                    content_base64.strip(), validate=True
                )
            except Exception as exc:
                raise ValueError(f"Invalid base64 payload: {exc}") from exc
            probe_text = raw_payload.decode("latin-1")
        elif content is not None and content.strip():
            raw_payload = content
            probe_text = content
        else:
            raise ValueError("Either 'content' or 'content_base64' must be provided.")

        fmt: SourceFormat = detect_format(probe_text, filename=filename)
        parsed = parse_bibliography(raw_payload, filename=filename, dedupe=True)

        normalized_questions = normalize_questions(questions) if questions else []
        questions_hash = (
            compute_questions_hash(normalized_questions) if normalized_questions else ""
        )
        questions_json = json.dumps([q.model_dump() for q in normalized_questions])

        import_stats = {
            "total_parsed": parsed.total_parsed,
            "duplicates_removed": parsed.duplicates_removed,
            "eligible_count": len(parsed.eligible),
            "no_abstract_count": len(parsed.no_abstract),
        }

        session_id = uuid.uuid4().hex[:12]
        now = _utc_now()
        source_filename = filename.strip() or f"upload.{fmt}"
        clamped_lookahead = max(1, min(10, int(lookahead)))

        item_rows: list[tuple[Any, ...]] = []
        for record in parsed.eligible:
            item_rows.append(
                (
                    session_id,
                    record.record_index,
                    record.doi,
                    record.title or "Untitled",
                    json.dumps(list(record.authors)),
                    record.year,
                    record.abstract,
                    record.raw_ris,
                    record.source_format,
                    0,
                    "pending",
                )
            )
        for record in parsed.no_abstract:
            item_rows.append(
                (
                    session_id,
                    record.record_index,
                    record.doi,
                    record.title or "Untitled",
                    json.dumps(list(record.authors)),
                    record.year,
                    "",
                    record.raw_ris,
                    record.source_format,
                    1,
                    "no_abstract",
                )
            )

        with self._db_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO scoping_sessions (
                        id, name, source_filename, source_format, created_at, updated_at,
                        screening_query, screening_status, screening_done, screening_total,
                        questions_json, questions_hash, lookahead, import_stats_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'idle', 0, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        name.strip(),
                        source_filename,
                        fmt,
                        now,
                        now,
                        screening_query.strip(),
                        len(parsed.eligible),
                        questions_json,
                        questions_hash,
                        clamped_lookahead,
                        json.dumps(import_stats),
                    ),
                )
                conn.executemany(
                    """
                    INSERT INTO scoping_items (
                        session_id, record_index, doi, title, authors_json, year,
                        abstract, raw_ris, source_format, is_no_abstract, qa_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    item_rows,
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM scoping_sessions WHERE id = ?", (session_id,)
                ).fetchone()
                assert row is not None
                return self._serialize_session(conn, row)
            finally:
                conn.close()

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._db_lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM scoping_sessions ORDER BY created_at DESC, rowid DESC"
                ).fetchall()
                return [self._serialize_session(conn, row) for row in rows]
            finally:
                conn.close()

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._db_lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM scoping_sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if row is None:
                    return None
                return self._serialize_session(conn, row)
            finally:
                conn.close()

    def update_session(
        self,
        session_id: str,
        *,
        name: str | None = None,
        screening_query: str | None = None,
        questions: Sequence[QuestionSpec | dict[str, Any]] | None = None,
        lookahead: int | None = None,
    ) -> dict[str, Any] | None:
        """Update session metadata or questions (invalidating stale unreviewed look-ahead rows)."""
        with self._db_lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM scoping_sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if row is None:
                    return None

                updates: list[str] = ["updated_at = ?"]
                params: list[Any] = [_utc_now()]

                if name is not None:
                    updates.append("name = ?")
                    params.append(name.strip())
                if screening_query is not None:
                    updates.append("screening_query = ?")
                    params.append(screening_query.strip())
                if lookahead is not None:
                    updates.append("lookahead = ?")
                    params.append(max(1, min(10, int(lookahead))))

                if questions is not None:
                    normalized = normalize_questions(questions) if questions else []
                    new_hash = compute_questions_hash(normalized) if normalized else ""
                    old_hash = str(row["questions_hash"] or "")
                    updates.append("questions_json = ?")
                    params.append(json.dumps([q.model_dump() for q in normalized]))
                    updates.append("questions_hash = ?")
                    params.append(new_hash)
                    if new_hash != old_hash:
                        # Leave already-decided items untouched; reset unreviewed items.
                        conn.execute(
                            """
                            UPDATE scoping_items
                            SET qa_status = 'pending', qa_error = NULL
                            WHERE session_id = ?
                              AND is_no_abstract = 0
                              AND user_decision = 'pending'
                              AND qa_status IN ('done', 'failed')
                              AND COALESCE(qa_questions_hash, '') != ?
                            """,
                            (session_id, new_hash),
                        )

                params.append(session_id)
                conn.execute(
                    f"UPDATE scoping_sessions SET {', '.join(updates)} WHERE id = ?",
                    params,
                )
                conn.commit()
                updated_row = conn.execute(
                    "SELECT * FROM scoping_sessions WHERE id = ?", (session_id,)
                ).fetchone()
                assert updated_row is not None
                return self._serialize_session(conn, updated_row)
            finally:
                conn.close()

    def delete_session(self, session_id: str) -> bool:
        with self._db_lock:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    "DELETE FROM scoping_sessions WHERE id = ?", (session_id,)
                )
                conn.commit()
                return cursor.rowcount > 0
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Stage A — Optional Bulk Coarse Screening
    # ------------------------------------------------------------------

    def start_coarse_screening(
        self, session_id: str, query: str | None = None
    ) -> dict[str, Any] | None:
        """Launch Stage A background coarse screening for a session."""
        acquired = False
        with self._db_lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM scoping_sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if row is None:
                    return None
                saved_query = str(row["screening_query"] or "").strip()
                clean_query = (query if query is not None else saved_query).strip()
                if not clean_query:
                    raise ValueError("Screening query cannot be empty.")

                with self._state_lock:
                    if session_id in self._screening_active:
                        raise ScopingConflictError(
                            f"Coarse screening is already running for session '{session_id}'."
                        )
                    self._screening_active.add(session_id)
                    acquired = True

                if clean_query != saved_query:
                    conn.execute(
                        "UPDATE scoping_items SET screening_group = NULL WHERE session_id = ? AND is_no_abstract = 0",
                        (session_id,),
                    )

                total_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM scoping_items WHERE session_id = ? AND is_no_abstract = 0",
                    (session_id,),
                ).fetchone()
                done_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM scoping_items WHERE session_id = ? AND is_no_abstract = 0 AND screening_group IS NOT NULL",
                    (session_id,),
                ).fetchone()
                total_eligible = int(total_row["cnt"] or 0)
                already_done = int(done_row["cnt"] or 0)

                if already_done >= total_eligible:
                    conn.execute(
                        """
                        UPDATE scoping_sessions
                        SET screening_query = ?, screening_status = 'done',
                            screening_done = ?, screening_total = ?, screening_error = NULL,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            clean_query,
                            already_done,
                            total_eligible,
                            _utc_now(),
                            session_id,
                        ),
                    )
                    conn.commit()
                    with self._state_lock:
                        self._screening_active.discard(session_id)
                    acquired = False
                    return {
                        "session_id": session_id,
                        "screening_status": "done",
                        "screening_total": total_eligible,
                    }

                conn.execute(
                    """
                    UPDATE scoping_sessions
                    SET screening_query = ?, screening_status = 'running',
                        screening_done = ?, screening_total = ?, screening_error = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (clean_query, already_done, total_eligible, _utc_now(), session_id),
                )
                conn.commit()
            except Exception:
                if acquired:
                    with self._state_lock:
                        self._screening_active.discard(session_id)
                raise
            finally:
                conn.close()

        thread = threading.Thread(
            target=self._run_coarse_screening,
            args=(session_id, clean_query),
            daemon=True,
            name=f"scoping-screen-{session_id}",
        )
        with self._state_lock:
            self._screening_threads.add(thread)
        thread.start()

        return {
            "session_id": session_id,
            "screening_status": "running",
            "screening_total": total_eligible,
        }

    def _run_coarse_screening(self, session_id: str, query: str) -> None:
        succeeded_batches = 0
        first_error: str | None = None
        try:
            with self._db_lock:
                conn = self._connect()
                try:
                    rows = conn.execute(
                        """
                        SELECT id, title, abstract, doi
                        FROM scoping_items
                        WHERE session_id = ?
                          AND is_no_abstract = 0
                          AND screening_group IS NULL
                        ORDER BY record_index ASC
                        """,
                        (session_id,),
                    ).fetchall()
                finally:
                    conn.close()

            pending_papers: list[RisPaper] = [
                RisPaper(
                    record_index=int(row["id"]),
                    title=str(row["title"] or ""),
                    abstract=str(row["abstract"] or ""),
                    doi=row["doi"],
                    output_id=str(row["doi"] or row["title"] or row["id"]),
                    used_title_fallback=not bool(row["doi"]),
                )
                for row in rows
            ]

            def run_batch(
                batch: list[RisPaper],
            ) -> tuple[dict[int, GroupName], Exception | None]:
                prompt = build_batch_prompt(
                    query, batch, max_abstract_chars=DEFAULT_MAX_ABSTRACT_CHARS
                )
                try:
                    raw = self.llm.chat_json(prompt, temperature=0.1, model=self.model)
                    parsed = parse_batch_response(raw, len(batch))
                    return (
                        {
                            batch[local_id - 1].record_index: group
                            for local_id, group in parsed.items()
                        },
                        None,
                    )
                except Exception as exc:
                    return {}, exc

            def execute_round(
                items: list[RisPaper], batch_papers: int
            ) -> tuple[list[RisPaper], int]:
                nonlocal first_error
                if not items:
                    return [], 0
                batches = pack_batches(
                    items,
                    max_papers=max(1, batch_papers),
                    max_chars=DEFAULT_BATCH_CHARS,
                    max_abstract_chars=DEFAULT_MAX_ABSTRACT_CHARS,
                )
                classified: dict[int, GroupName] = {}
                ok_count = 0
                with ThreadPoolExecutor(max_workers=self.screening_workers) as pool:
                    futures = [pool.submit(run_batch, batch) for batch in batches]
                    for fut in as_completed(futures):
                        batch_map, exc = fut.result()
                        if exc is not None:
                            if first_error is None:
                                first_error = str(exc)
                            logger.warning(
                                "Scoping Stage A batch failed for %s: %s",
                                session_id,
                                exc,
                            )
                            continue
                        ok_count += 1
                        if batch_map:
                            classified.update(batch_map)
                            self._persist_screening_batch(session_id, batch_map)
                missing = [p for p in items if p.record_index not in classified]
                return missing, ok_count

            remaining, ok = execute_round(pending_papers, DEFAULT_BATCH_PAPERS)
            succeeded_batches += ok
            repair_size = max(1, DEFAULT_BATCH_PAPERS // 2)
            for _ in range(2):
                if not remaining:
                    break
                remaining, ok = execute_round(remaining, repair_size)
                succeeded_batches += ok
                repair_size = max(1, repair_size // 2)

            final_status = (
                "failed"
                if (succeeded_batches == 0 and first_error is not None)
                else "done"
            )
            final_error = first_error if final_status == "failed" else None
            self._finish_screening(session_id, final_status, final_error)
        except Exception as exc:
            logger.exception("Scoping Stage A screening failed for %s", session_id)
            self._finish_screening(session_id, "failed", str(exc))
        finally:
            with self._state_lock:
                self._screening_active.discard(session_id)
                current_thread = threading.current_thread()
                self._screening_threads.discard(current_thread)

    def _persist_screening_batch(
        self, session_id: str, results: dict[int, GroupName]
    ) -> None:
        with self._db_lock:
            conn = self._connect()
            try:
                conn.executemany(
                    "UPDATE scoping_items SET screening_group = ? WHERE id = ? AND session_id = ?",
                    [
                        (group, item_id, session_id)
                        for item_id, group in results.items()
                    ],
                )
                done_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM scoping_items WHERE session_id = ? AND is_no_abstract = 0 AND screening_group IS NOT NULL",
                    (session_id,),
                ).fetchone()
                conn.execute(
                    "UPDATE scoping_sessions SET screening_done = ?, updated_at = ? WHERE id = ?",
                    (int(done_row["cnt"] or 0), _utc_now(), session_id),
                )
                conn.commit()
            finally:
                conn.close()

    def _finish_screening(
        self, session_id: str, status: str, error: str | None
    ) -> None:
        with self._db_lock:
            conn = self._connect()
            try:
                done_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM scoping_items WHERE session_id = ? AND is_no_abstract = 0 AND screening_group IS NOT NULL",
                    (session_id,),
                ).fetchone()
                conn.execute(
                    """
                    UPDATE scoping_sessions
                    SET screening_status = ?, screening_done = ?, screening_error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, int(done_row["cnt"] or 0), error, _utc_now(), session_id),
                )
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Stage B — 3–5 Paper Look-Ahead Q&A Queue
    # ------------------------------------------------------------------

    def _submit_qa_future(
        self,
        session_id: str,
        item_id: int,
        questions: list[QuestionSpec],
        questions_hash: str,
    ) -> None:
        fut = self._qa_executor.submit(
            self._run_qa_item, session_id, item_id, questions, questions_hash
        )
        with self._state_lock:
            self._active_futures.add(fut)

        def _cleanup(done_fut: Future[None]) -> None:
            with self._state_lock:
                self._active_futures.discard(done_fut)

        fut.add_done_callback(_cleanup)

    def _run_qa_item(
        self,
        session_id: str,
        item_id: int,
        questions: list[QuestionSpec],
        questions_hash: str,
    ) -> None:
        try:
            with self._db_lock:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT title, abstract, authors_json, year FROM scoping_items WHERE id = ? AND session_id = ?",
                        (item_id, session_id),
                    ).fetchone()
                finally:
                    conn.close()
            if row is None:
                return

            evidence = PaperEvidence.from_bib_record(
                title=str(row["title"] or ""),
                abstract=str(row["abstract"] or ""),
                authors=json.loads(str(row["authors_json"] or "[]")),
                year=row["year"],
            )
            answers = answer_paper_questions(
                self.llm, evidence, questions, model=self.model
            )
            payload = json.dumps([answer.model_dump() for answer in answers])
            with self._db_lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        UPDATE scoping_items
                        SET qa_status = 'done', qa_questions_hash = ?, qa_result_json = ?, qa_error = NULL
                        WHERE id = ? AND session_id = ?
                        """,
                        (questions_hash, payload, item_id, session_id),
                    )
                    conn.commit()
                finally:
                    conn.close()
        except Exception as exc:
            logger.warning(
                "Scoping QA failed for session=%s item=%s: %s",
                session_id,
                item_id,
                exc,
            )
            with self._db_lock:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE scoping_items SET qa_status = 'failed', qa_error = ? WHERE id = ? AND session_id = ?",
                        (str(exc), item_id, session_id),
                    )
                    conn.commit()
                finally:
                    conn.close()

    def ensure_lookahead(
        self,
        session_id: str,
        *,
        group: GroupFilter = "all",
        count: int | None = None,
    ) -> int:
        """Prefetch up to `lookahead` unreviewed eligible items for Stage B Q&A."""
        group_sql, group_params = self._group_filter_clause(group)
        claimed: list[int] = []
        questions: list[QuestionSpec] = []
        questions_hash = ""

        with self._db_lock:
            conn = self._connect()
            try:
                sess = conn.execute(
                    "SELECT questions_json, questions_hash, lookahead FROM scoping_sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                if sess is None:
                    return 0
                raw_questions = json.loads(str(sess["questions_json"] or "[]"))
                if not raw_questions:
                    return 0
                questions = normalize_questions(raw_questions)
                questions_hash = str(sess["questions_hash"] or "")
                target = max(1, min(10, int(count or sess["lookahead"] or 5)))

                window_rows = conn.execute(
                    f"""
                    SELECT id, qa_status, qa_questions_hash
                    FROM scoping_items
                    WHERE session_id = ?
                      AND is_no_abstract = 0
                      AND user_decision = 'pending'
                      {group_sql}
                    ORDER BY record_index ASC
                    LIMIT ?
                    """,
                    [session_id, *group_params, target],
                ).fetchall()

                for row in window_rows:
                    qa_status = str(row["qa_status"])
                    row_hash = str(row["qa_questions_hash"] or "")
                    needs_run = qa_status == "pending" or (
                        qa_status == "done" and row_hash != questions_hash
                    )
                    if needs_run:
                        claimed.append(int(row["id"]))

                if claimed:
                    placeholders = ",".join("?" for _ in claimed)
                    conn.execute(
                        f"UPDATE scoping_items SET qa_status = 'running', qa_error = NULL WHERE id IN ({placeholders})",
                        claimed,
                    )
                    conn.commit()
            finally:
                conn.close()

        for item_id in claimed:
            self._submit_qa_future(session_id, item_id, questions, questions_hash)
        return len(claimed)

    def get_queue(
        self,
        session_id: str,
        *,
        group: GroupFilter = "all",
        decision: DecisionName | Literal["all"] = "pending",
        include_no_abstract: bool = False,
        limit: int = 10,
        trigger_prefetch: bool = True,
    ) -> dict[str, Any] | None:
        """Fetch the active Stage B review window and kick off look-ahead prefetching."""
        prefetched = 0
        if trigger_prefetch and not include_no_abstract:
            prefetched = self.ensure_lookahead(session_id, group=group)

        group_sql, group_params = self._group_filter_clause(group)
        clauses = ["session_id = ?"]
        params: list[Any] = [session_id]

        if include_no_abstract:
            clauses.append("is_no_abstract = 1")
        else:
            clauses.append("is_no_abstract = 0")

        if decision != "all":
            clauses.append("user_decision = ?")
            params.append(decision)

        where_sql = " AND ".join(clauses) + group_sql
        params.extend(group_params)
        params.append(max(1, min(100, int(limit))))

        with self._db_lock:
            conn = self._connect()
            try:
                sess = conn.execute(
                    "SELECT * FROM scoping_sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if sess is None:
                    return None
                qhash = str(sess["questions_hash"] or "")
                rows = conn.execute(
                    f"""
                    SELECT * FROM scoping_items
                    WHERE {where_sql}
                    ORDER BY record_index ASC
                    LIMIT ?
                    """,
                    params,
                ).fetchall()
                return {
                    "session": self._serialize_session(conn, sess),
                    "items": [self._serialize_item(r, qhash) for r in rows],
                    "prefetched_started": prefetched,
                }
            finally:
                conn.close()

    def decide_item(
        self,
        session_id: str,
        item_id: int,
        *,
        decision: DecisionName,
        user_answers: dict[str, str] | None = None,
        user_note: str | None = None,
        group: GroupFilter = "all",
    ) -> dict[str, Any] | None:
        """Record human decision/edits on an item and advance the look-ahead window."""
        decided_at = _utc_now() if decision != "pending" else None

        with self._db_lock:
            conn = self._connect()
            try:
                sess = conn.execute(
                    "SELECT questions_hash FROM scoping_sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                if sess is None:
                    return None
                qhash = str(sess["questions_hash"] or "")

                existing = conn.execute(
                    "SELECT * FROM scoping_items WHERE id = ? AND session_id = ?",
                    (item_id, session_id),
                ).fetchone()
                if existing is None:
                    return None

                updates = ["user_decision = ?", "decided_at = ?"]
                params: list[Any] = [decision, decided_at]
                if user_answers is not None:
                    updates.append("user_answers_json = ?")
                    params.append(json.dumps(user_answers))
                if user_note is not None:
                    updates.append("user_note = ?")
                    params.append(user_note)
                params.extend([item_id, session_id])

                conn.execute(
                    f"UPDATE scoping_items SET {', '.join(updates)} WHERE id = ? AND session_id = ?",
                    params,
                )
                conn.execute(
                    "UPDATE scoping_sessions SET updated_at = ? WHERE id = ?",
                    (_utc_now(), session_id),
                )
                conn.commit()
            finally:
                conn.close()

        prefetched = self.ensure_lookahead(session_id, group=group)
        group_sql, group_params = self._group_filter_clause(group)

        with self._db_lock:
            conn = self._connect()
            try:
                updated_row = conn.execute(
                    "SELECT * FROM scoping_items WHERE id = ? AND session_id = ?",
                    (item_id, session_id),
                ).fetchone()
                assert updated_row is not None
                next_row = conn.execute(
                    f"""
                    SELECT * FROM scoping_items
                    WHERE session_id = ?
                      AND is_no_abstract = 0
                      AND user_decision = 'pending'
                      {group_sql}
                    ORDER BY record_index ASC
                    LIMIT 1
                    """,
                    [session_id, *group_params],
                ).fetchone()
                return {
                    "item": self._serialize_item(updated_row, qhash),
                    "next_item": (
                        self._serialize_item(next_row, qhash) if next_row else None
                    ),
                    "prefetched_started": prefetched,
                    "counts": self._compute_counts(conn, session_id),
                }
            finally:
                conn.close()

    def rerun_item(self, session_id: str, item_id: int) -> dict[str, Any] | None:
        """Explicitly re-queue a single eligible item for Q&A extraction."""
        with self._db_lock:
            conn = self._connect()
            try:
                sess = conn.execute(
                    "SELECT questions_json, questions_hash FROM scoping_sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                if sess is None:
                    return None
                raw_questions = json.loads(str(sess["questions_json"] or "[]"))
                if not raw_questions:
                    raise ValueError("Add at least one question before running Q&A.")
                questions = normalize_questions(raw_questions)
                qhash = str(sess["questions_hash"] or "")

                row = conn.execute(
                    "SELECT * FROM scoping_items WHERE id = ? AND session_id = ?",
                    (item_id, session_id),
                ).fetchone()
                if row is None:
                    return None
                if bool(row["is_no_abstract"]):
                    raise ValueError(
                        "Cannot run Q&A on a quarantined record without an abstract."
                    )

                conn.execute(
                    "UPDATE scoping_items SET qa_status = 'running', qa_error = NULL WHERE id = ? AND session_id = ?",
                    (item_id, session_id),
                )
                conn.commit()
                updated = conn.execute(
                    "SELECT * FROM scoping_items WHERE id = ? AND session_id = ?",
                    (item_id, session_id),
                ).fetchone()
                assert updated is not None
                serialized = self._serialize_item(updated, qhash)
            finally:
                conn.close()

        self._submit_qa_future(session_id, item_id, questions, qhash)
        return serialized

    # ------------------------------------------------------------------
    # Exports (Wide CSV + Filtered RIS)
    # ------------------------------------------------------------------

    def export_csv(self, session_id: str) -> tuple[str, str] | None:
        """Export full session table as wide CSV (preferring user overrides over LLM answers)."""
        with self._db_lock:
            conn = self._connect()
            try:
                sess = conn.execute(
                    "SELECT name, questions_json FROM scoping_sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                if sess is None:
                    return None
                questions = normalize_questions(
                    json.loads(str(sess["questions_json"] or "[]"))
                )
                rows = conn.execute(
                    "SELECT * FROM scoping_items WHERE session_id = ? ORDER BY record_index ASC",
                    (session_id,),
                ).fetchall()
            finally:
                conn.close()

        header = [
            "record_index",
            "doi",
            "title",
            "authors",
            "year",
            "is_no_abstract",
            "screening_group",
            "user_decision",
            "user_note",
            "qa_status",
        ]
        qids: list[str] = []
        for idx, spec in enumerate(questions, start=1):
            qid = spec.id or f"q{idx}"
            qids.append(qid)
            header.extend([f"{qid}_answer", f"{qid}_status", f"{qid}_quote"])

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(header)

        for row in rows:
            authors = json.loads(str(row["authors_json"] or "[]"))
            qa_answers = json.loads(str(row["qa_result_json"] or "[]"))
            qa_by_id = {
                str(ans.get("question_id") or ""): ans
                for ans in qa_answers
                if isinstance(ans, dict)
            }
            user_answers = json.loads(str(row["user_answers_json"] or "{}"))

            line: list[Any] = [
                int(row["record_index"]),
                row["doi"] or "",
                row["title"] or "",
                "; ".join(authors),
                row["year"] if row["year"] is not None else "",
                int(bool(row["is_no_abstract"])),
                row["screening_group"] or "",
                row["user_decision"] or "pending",
                row["user_note"] or "",
                row["qa_status"] or "",
            ]
            for qid in qids:
                llm_ans = qa_by_id.get(qid, {})
                answer_val = (
                    user_answers[qid]
                    if qid in user_answers and str(user_answers[qid]).strip()
                    else str(llm_ans.get("answer") or "")
                )
                line.extend(
                    [
                        answer_val,
                        str(llm_ans.get("status") or ""),
                        str(llm_ans.get("quote") or ""),
                    ]
                )
            writer.writerow(line)

        filename = f"{_slugify(str(sess['name']))}_scoping.csv"
        return filename, buf.getvalue()

    def export_ris(
        self, session_id: str, *, decision: ExportDecision
    ) -> tuple[str, str] | None:
        """Export filtered records as .ris (lossless for .ris imports, synthesized for .bib)."""
        with self._db_lock:
            conn = self._connect()
            try:
                sess = conn.execute(
                    "SELECT name FROM scoping_sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if sess is None:
                    return None
                if decision == "no_abstract":
                    rows = conn.execute(
                        "SELECT * FROM scoping_items WHERE session_id = ? AND is_no_abstract = 1 ORDER BY record_index ASC",
                        (session_id,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM scoping_items WHERE session_id = ? AND user_decision = ? ORDER BY record_index ASC",
                        (session_id, decision),
                    ).fetchall()
            finally:
                conn.close()

        records: list[BibRecord] = [
            BibRecord(
                record_index=int(row["record_index"]),
                title=str(row["title"] or ""),
                abstract=str(row["abstract"] or ""),
                doi=row["doi"],
                authors=tuple(json.loads(str(row["authors_json"] or "[]"))),
                year=row["year"],
                source_format=row["source_format"],
                raw_ris=str(row["raw_ris"] or ""),
            )
            for row in rows
        ]
        filename = f"{_slugify(str(sess['name']))}_{decision}.ris"
        return filename, serialize_records_to_ris(records)
