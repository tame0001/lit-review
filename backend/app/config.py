"""
Centralized Configuration & Keyring Reader
------------------------------------------
Reads credentials directly from the Linux system keyring (service: 'lit-review')
managed by standard Linux CLI tools (such as secret-tool or keyring CLI).

Zero secrets or personal cloud directories stored in repository files.
"""

import os
import re
import json
import logging
from datetime import datetime, timezone
import threading
from typing import Any
import keyring
from pathlib import Path
from .atomic_io import atomic_write_text

logger = logging.getLogger(__name__)

KEYRING_SERVICE_NAME = "lit-review"

# Determine repository root directory and shared data directory
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = Path(os.environ.get("LIT_REVIEW_DATA_DIR", str(REPO_ROOT))).resolve()


class Settings:
    def __init__(self):
        # Default to the 'obsidian' symlink in DATA_DIR
        default_vault_path = DATA_DIR / "obsidian"
        self.obsidian_vault_path: str = os.environ.get(
            "OBSIDIAN_VAULT_PATH", str(default_vault_path)
        )
        self.zotero_library_type: str = os.environ.get("ZOTERO_LIBRARY_TYPE", "user")
        self.research_focus_path: Path = DATA_DIR / "research_focus.json"
        self.qa_presets_path: Path = DATA_DIR / "qa_presets.json"
        self._focus_lock = threading.Lock()
        self._presets_lock = threading.Lock()

    def get_research_focuses(self, active_only: bool = False) -> dict[str, Any]:
        """Read all research focuses from research_focus.json."""
        data: dict[str, Any] = {"focuses": [], "updated_at": ""}
        if self.research_focus_path.exists():
            try:
                data = json.loads(self.research_focus_path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.warning(
                    "Failed to read research focus config %s: %s",
                    self.research_focus_path,
                    exc,
                )
        focuses = data.get("focuses", [])
        if active_only:
            focuses = [f for f in focuses if f.get("active", True)]
        return {"focuses": focuses, "updated_at": data.get("updated_at", "")}

    def _save_research_focuses(self, focuses: list[dict[str, Any]]) -> dict[str, Any]:
        data = {
            "focuses": focuses,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        atomic_write_text(self.research_focus_path, json.dumps(data, indent=2) + "\n")
        return data

    def add_research_focus(self, title: str, description: str = "") -> dict[str, Any]:
        """Add (or update) an active research focus by slugified ID."""
        focus_id = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "topic"
        new_entry = {
            "id": focus_id,
            "title": title.strip(),
            "description": description.strip(),
            "active": True,
        }
        with self._focus_lock:
            focuses = self.get_research_focuses()["focuses"]
            # Replace if ID already exists, else append
            updated = [f for f in focuses if f.get("id") != focus_id]
            updated.append(new_entry)
            return self._save_research_focuses(updated)

    def remove_research_focus(self, focus_id: str) -> dict[str, Any]:
        """Remove a completed research focus by ID."""
        with self._focus_lock:
            focuses = self.get_research_focuses()["focuses"]
            remaining = [f for f in focuses if f.get("id") != focus_id]
            return self._save_research_focuses(remaining)

    def set_research_focus_active(
        self, focus_id: str, active: bool
    ) -> dict[str, Any] | None:
        """Toggle a research focus's active state by ID; return None if not found."""
        with self._focus_lock:
            focuses = self.get_research_focuses()["focuses"]
            found = False
            updated: list[dict[str, Any]] = []
            for entry in focuses:
                if entry.get("id") == focus_id:
                    updated.append({**entry, "active": bool(active)})
                    found = True
                else:
                    updated.append(entry)
            if not found:
                return None
            return self._save_research_focuses(updated)

    def get_qa_presets(self) -> dict[str, Any]:
        """Read all shared Q&A question presets from qa_presets.json."""
        data: dict[str, Any] = {"presets": [], "updated_at": ""}
        if self.qa_presets_path.exists():
            try:
                data = json.loads(self.qa_presets_path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.warning(
                    "Failed to read Q&A presets config %s: %s",
                    self.qa_presets_path,
                    exc,
                )
        presets = data.get("presets", [])
        return {"presets": presets, "updated_at": data.get("updated_at", "")}

    def _save_qa_presets(self, presets: list[dict[str, Any]]) -> dict[str, Any]:
        data = {
            "presets": presets,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        atomic_write_text(self.qa_presets_path, json.dumps(data, indent=2) + "\n")
        return data

    def upsert_qa_preset(
        self,
        name: str,
        description: str,
        questions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Create or update a shared Q&A preset by slugified ID."""
        preset_id = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "preset"
        new_entry = {
            "id": preset_id,
            "name": name.strip(),
            "description": description.strip(),
            "questions": questions,
        }
        with self._presets_lock:
            presets = self.get_qa_presets()["presets"]
            updated = [p for p in presets if p.get("id") != preset_id]
            updated.append(new_entry)
            return self._save_qa_presets(updated)

    def remove_qa_preset(self, preset_id: str) -> dict[str, Any] | None:
        """Remove a shared Q&A preset by ID; return None if not found."""
        with self._presets_lock:
            presets = self.get_qa_presets()["presets"]
            remaining = [p for p in presets if p.get("id") != preset_id]
            if len(remaining) == len(presets):
                return None
            return self._save_qa_presets(remaining)

    @property
    def zotero_api_key(self) -> str | None:
        return keyring.get_password(KEYRING_SERVICE_NAME, "ZOTERO_API_KEY")

    @property
    def zotero_library_id(self) -> str | None:
        return keyring.get_password(KEYRING_SERVICE_NAME, "ZOTERO_LIBRARY_ID")

    @property
    def scite_api_key(self) -> str | None:
        return keyring.get_password(KEYRING_SERVICE_NAME, "SCITE_API_KEY")

    @property
    def genai_api_key(self) -> str | None:
        return keyring.get_password(KEYRING_SERVICE_NAME, "GENAI_API_KEY")


settings = Settings()
