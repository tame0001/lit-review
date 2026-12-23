"""Background job coordinator for library-wide batch LLM analysis."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import threading
from typing import Any, Literal
import uuid

from ..config import settings
from .llm_service import LLMService
from .sync_service import SyncService

logger = logging.getLogger(__name__)

AnalysisJobStatus = Literal[
    "idle",
    "preparing",
    "running",
    "cancelling",
    "completed",
    "cancelled",
    "failed",
]

_ACTIVE_STATUSES = frozenset({"preparing", "running", "cancelling"})


class AnalysisJobConflictError(RuntimeError):
    """Raised when a batch LLM analysis job is already running."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AnalysisJobService:
    """Thread-safe coordinator allowing at most one active batch LLM analysis run."""

    def __init__(self, sync_service: SyncService, llm_service: LLMService):
        self.sync = sync_service
        self.llm = llm_service
        self._lock = threading.Lock()
        self._cancel_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {
            "status": "idle",
            "job_id": None,
            "force": False,
            "max_workers": 5,
            "total": 0,
            "processed": 0,
            "analyzed": 0,
            "skipped": 0,
            "failed": 0,
            "active_papers": [],
            "last_completed": None,
            "errors": [],
            "warning": None,
            "started_at": None,
            "finished_at": None,
        }

    def _snapshot_unlocked(self) -> dict[str, Any]:
        return {
            **self._state,
            "active_papers": list(self._state["active_papers"]),
            "errors": [dict(err) for err in self._state["errors"]],
        }

    def get_status(self) -> dict[str, Any]:
        """Return a defensive copy of the current batch analysis job snapshot."""
        with self._lock:
            return self._snapshot_unlocked()

    def start(self, force: bool = False, max_workers: int = 5) -> dict[str, Any]:
        """Validate prerequisites and spawn a background batch analysis thread."""
        self.llm._require_api_key()
        workers = max(1, min(10, int(max_workers)))
        active_focuses = settings.get_research_focuses(active_only=True)["focuses"]
        focus_warning = (
            None
            if active_focuses
            else "No active research focuses configured — relevance scores will be 0.0."
        )

        with self._lock:
            if self._state["status"] in _ACTIVE_STATUSES:
                raise AnalysisJobConflictError(
                    "A batch LLM analysis job is already running."
                )

            cancel_event = threading.Event()
            job_id = uuid.uuid4().hex[:12]
            self._cancel_event = cancel_event
            self._state = {
                "status": "preparing",
                "job_id": job_id,
                "force": bool(force),
                "max_workers": workers,
                "total": 0,
                "processed": 0,
                "analyzed": 0,
                "skipped": 0,
                "failed": 0,
                "active_papers": [],
                "last_completed": None,
                "errors": [],
                "warning": focus_warning,
                "started_at": _utc_now(),
                "finished_at": None,
            }
            snapshot = self._snapshot_unlocked()

        thread = threading.Thread(
            target=self._run_job,
            args=(job_id, bool(force), workers, active_focuses, cancel_event),
            name=f"lit-review-analyze-{job_id}",
            daemon=True,
        )
        with self._lock:
            self._thread = thread
        thread.start()
        return snapshot

    def cancel(self) -> dict[str, Any]:
        """Request graceful cancellation of the active batch analysis job."""
        with self._lock:
            if (
                self._state["status"] in ("preparing", "running")
                and self._cancel_event is not None
            ):
                self._cancel_event.set()
                self._state["status"] = "cancelling"
            return self._snapshot_unlocked()

    def _run_job(
        self,
        job_id: str,
        force: bool,
        workers: int,
        active_focuses: list[dict[str, Any]],
        cancel_event: threading.Event,
    ) -> None:
        def on_plan(queued_count: int, skipped_count: int) -> None:
            with self._lock:
                if self._state["job_id"] != job_id:
                    return
                self._state["total"] = queued_count
                self._state["skipped"] = skipped_count
                if self._state["status"] == "preparing":
                    self._state["status"] = "running"

        def on_paper_start(paper: dict[str, Any]) -> None:
            label = str(paper.get("citekey") or paper.get("key") or "unknown")
            with self._lock:
                if self._state["job_id"] != job_id:
                    return
                active: list[str] = self._state["active_papers"]
                if label not in active:
                    active.append(label)

        def on_paper_done(
            paper: dict[str, Any],
            result: dict[str, Any] | None,
            exc: Exception | None,
        ) -> None:
            label = str(paper.get("citekey") or paper.get("key") or "unknown")
            with self._lock:
                if self._state["job_id"] != job_id:
                    return
                active: list[str] = self._state["active_papers"]
                if label in active:
                    active.remove(label)
                self._state["processed"] += 1
                self._state["last_completed"] = label
                if exc is not None:
                    self._state["failed"] += 1
                    self._state["errors"].append(
                        {
                            "key": str(paper.get("key") or ""),
                            "citekey": label,
                            "title": str(paper.get("title") or ""),
                            "error": str(exc),
                        }
                    )
                elif result and result.get("status") == "skipped_already_analyzed":
                    self._state["skipped"] += 1
                elif result and result.get("status") == "cancelled":
                    pass
                else:
                    self._state["analyzed"] += 1

        try:
            self.sync.analyze_library(
                llm=self.llm,
                research_focuses=active_focuses,
                force=force,
                max_workers=workers,
                cancel_event=cancel_event,
                on_plan=on_plan,
                on_paper_start=on_paper_start,
                on_paper_done=on_paper_done,
            )
            with self._lock:
                if self._state["job_id"] != job_id:
                    return
                self._state["active_papers"] = []
                self._state["finished_at"] = _utc_now()
                self._state["status"] = (
                    "cancelled" if cancel_event.is_set() else "completed"
                )
        except Exception as exc:
            logger.exception("Batch LLM analysis job %s failed", job_id)
            with self._lock:
                if self._state["job_id"] != job_id:
                    return
                self._state["active_papers"] = []
                self._state["finished_at"] = _utc_now()
                self._state["status"] = "failed"
                self._state["warning"] = str(exc)
