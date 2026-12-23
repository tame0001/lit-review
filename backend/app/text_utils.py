"""UTF-8 text sanitization helpers for PDF extraction, LLM prompts, and file writes."""


def sanitize_utf8(text: str) -> str:
    """Repair split UTF-16 surrogate pairs (e.g. pypdf math CMaps) and strip unpaired surrogates."""
    return text.encode("utf-16-le", errors="surrogatepass").decode(
        "utf-16-le", errors="ignore"
    )
