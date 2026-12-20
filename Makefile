.PHONY: help backend frontend dev sync analyze citations screen-ris test check bump deploy

WORKERS ?= 5

help:
	@echo "Available commands:"
	@echo "  make backend    - Start FastAPI backend server (http://localhost:8000)"
	@echo "  make frontend   - Start Angular frontend dev server (http://localhost:4200)"
	@echo "  make dev        - Run both backend and frontend concurrently"
	@echo "  make sync       - Run Zotero -> Scite -> Obsidian incremental delta sync"
	@echo "  make analyze    - Run LLM pipeline on unanalyzed papers"
	@echo "  make citations  - Refresh Scite citation counts and recalculate priority scores"
	@echo "  make screen-ris - Screen a .ris export against a theme query (RIS=... QUERY=... | QUERY_FILE=...)"
	@echo "  make test       - Run backend, frontend, and extension unit tests"
	@echo "  make check      - Run backend, frontend, and extension lint/format/type checks"
	@echo "  make bump V=X.Y.Z - Bump unified version across pyproject.toml, frontend, and extension"
	@echo "  make deploy     - Checkout latest GitHub release tag into ~/.local/share/local-services/lit-review and restart service (optional REF=...)"

backend:
	uv run uvicorn app.main:app --app-dir backend --reload --port 8000

frontend:
	@if [ ! -d "frontend" ]; then \
		echo "Error: 'frontend/' directory does not exist yet. Scaffold Angular first."; \
		exit 1; \
	fi
	cd frontend && npm start

dev:
	@if [ ! -d "frontend" ]; then \
		echo "Frontend not scaffolded yet; starting backend only..."; \
		$(MAKE) backend; \
	else \
		trap 'kill 0' SIGINT; \
		$(MAKE) backend & \
		$(MAKE) frontend & \
		wait; \
	fi

sync:
	PYTHONPATH=backend uv run python -c "from app.services.sync_service import SyncService; print(SyncService().sync_all_changes())"

analyze:
	PYTHONPATH=backend uv run python -c "from collections import Counter; from app.services.sync_service import SyncService; from app.services.llm_service import LLMService; res = SyncService().analyze_library(LLMService(), force=False, max_workers=$(WORKERS)); print('Summary:', dict(Counter(r['status'] for r in res)))"

citations:
	PYTHONPATH=backend uv run python -c "from app.services.sync_service import SyncService; print(SyncService().refresh_citations())"

screen-ris:
	@if [ -z "$(RIS)" ] || { [ -z "$(QUERY)" ] && [ -z "$(QUERY_FILE)" ]; }; then \
		echo "Usage: make screen-ris RIS=path/to/file.ris QUERY='...' [OUT=output/dir] [ARGS='--dry-run']"; \
		echo "   or: make screen-ris RIS=path/to/file.ris QUERY_FILE=theme.txt [OUT=output/dir] [ARGS='--resume']"; \
		exit 1; \
	fi
	uv run python scripts/screen_ris.py "$(RIS)" \
		$(if $(QUERY),--query "$(QUERY)",--query-file "$(QUERY_FILE)") \
		$(if $(OUT),--output-dir "$(OUT)",) \
		$(ARGS)

test:
	PYTHONPATH=backend uv run python -m unittest discover -s backend/tests -v
	cd frontend && npm test -- --watch=false
	node --test extension/tests/extract.test.js

check:
	uv run ruff check backend
	uv run ruff format --check backend
	uv run pyright
	cd frontend && npm run lint && npm run format:check
	node --check extension/shared/extract-utils.js && node --check extension/content/extractor.js

bump:
	@if [ -z "$(V)" ]; then \
		echo "Usage: make bump V=0.2.0"; \
		exit 1; \
	fi
	uv run python scripts/bump_version.py "$(V)"

deploy:
	uv run --no-sync python scripts/deploy.py $(if $(REF),--ref "$(REF)",)
