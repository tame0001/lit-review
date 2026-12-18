"""Domain-specific exceptions for clean HTTP error mapping in FastAPI routers."""


class InvalidCitekeyError(ValueError):
    """Raised when a caller supplies an invalid or path-escaping citekey."""


class ZoteroUnavailableError(RuntimeError):
    """Raised when neither local Zotero Desktop nor cloud Zotero credentials work."""


class LLMUnavailableError(RuntimeError):
    """Raised when the upstream Purdue GenAI service is unconfigured or unavailable."""


class LLMBadResponseError(ValueError):
    """Raised when the LLM returns malformed or unparseable JSON."""
