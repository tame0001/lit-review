"""
FastAPI Backend Application
---------------------------
Run locally:
    uvicorn app.main:app --app-dir backend --reload --port 8000
"""

import os
from pathlib import Path
import tomllib
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx2
from .config import REPO_ROOT
from .dependencies import ObsidianDep, ZoteroDep
from .exceptions import (
    InvalidCitekeyError,
    LLMBadResponseError,
    LLMUnavailableError,
    ZoteroUnavailableError,
)
from .models.schemas import HealthResponse
from .routers import papers, sync, config, citations, scoping


def _load_app_version() -> str:
    """Read the project version directly from root pyproject.toml."""
    pyproject = REPO_ROOT / "pyproject.toml"
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        return str(data["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "0.0.0"


app = FastAPI(
    title="Literature Review Cockpit API",
    description="Backend API bridging Zotero, Scite.ai, and Obsidian.",
    version=_load_app_version(),
)

# Enable CORS for local Angular development server and Caddy local origin
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:4200",
        "http://127.0.0.1:4200",
        "https://lit-review.localhost",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(papers.router)
app.include_router(sync.router)
app.include_router(config.router)
app.include_router(citations.router)
app.include_router(scoping.router)


@app.exception_handler(InvalidCitekeyError)
def handle_invalid_citekey(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(ZoteroUnavailableError)
def handle_zotero_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(LLMUnavailableError)
def handle_llm_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(LLMBadResponseError)
def handle_llm_bad_response(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.exception_handler(httpx2.TimeoutException)
def handle_upstream_timeout(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=504, content={"detail": f"Upstream request timed out: {exc}"}
    )


@app.exception_handler(httpx2.HTTPStatusError)
def handle_upstream_http_status(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, httpx2.HTTPStatusError)
    status = exc.response.status_code
    if status == 429 or (status == 400 and "rate limit" in exc.response.text.lower()):
        return JSONResponse(
            status_code=503,
            content={"detail": "Upstream rate limit reached. Please retry shortly."},
        )
    return JSONResponse(
        status_code=502,
        content={"detail": f"Upstream request failed (HTTP {status})."},
    )


@app.get("/api/health", tags=["system"])
def health_check(zot: ZoteroDep, obs: ObsidianDep) -> HealthResponse:
    """Check API health, Zotero localhost/cloud mode, and Obsidian vault availability."""
    status = zot.refresh_connection_status()
    return HealthResponse(
        status="ok",
        zotero_mode=status["mode"],
        zotero_local_available=status["local_available"],
        obsidian_vault_exists=obs.vault_path.exists(),
        obsidian_vault_path=str(obs.vault_path),
    )


_serve_frontend = os.environ.get("LIT_REVIEW_SERVE_FRONTEND", "").strip().lower() in {
    "1",
    "true",
    "yes",
}
_frontend_dist = Path(
    os.environ.get(
        "LIT_REVIEW_FRONTEND_DIST",
        str(REPO_ROOT / "frontend" / "dist" / "frontend" / "browser"),
    )
)
if _serve_frontend and _frontend_dist.is_dir():
    app.frontend("/", directory=_frontend_dist, fallback="index.html")
