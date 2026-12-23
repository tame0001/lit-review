"""
LLM Service (Purdue GenAI Studio)
---------------------------------
Provides AI-assisted paper screening, prioritization, and research gap extraction
using Purdue RCAC GenAI Studio (https://genai.rcac.purdue.edu/api).
Uses httpx2 for standardized HTTP requests and keyring (settings.genai_api_key) for credentials.

Functionality / Feature List:
1. Initialize & Verify Purdue GenAI Client: [IMPLEMENTED]
   - Connect to https://genai.rcac.purdue.edu/api/models using keyring GENAI_API_KEY.
   - List available hosted models and verify account connectivity.

2. Unread Paper Relevance Scoring: [PENDING]
   - Given a paper's title + abstract and your active research topic,
     score relevance (0-50 pts) and provide a 1-sentence rationale.

3. Structured Extraction from Full-Text / Abstract: [PENDING]
   - Extract methodology, dataset/domain, and explicit limitations/future work
     using a large-context model (e.g. gemma4:26b-a4b or qwen3.8:27b).

4. Cross-Paper Research Gap Synthesis: [PENDING]
   - Synthesize recurring limitations across multiple papers into candidate research gaps.
"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import random
import re
import threading
import time
from typing import Any, Callable
import httpx2
from ..config import settings
from ..exceptions import LLMBadResponseError, LLMUnavailableError
from ..text_utils import sanitize_utf8
from .scoring import calculate_priority_score as _calculate_priority_score


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window rate limiter with shared cooldown support."""

    def __init__(
        self,
        max_requests: int = 18,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.max_requests = max(1, int(max_requests))
        self.window_seconds = max(0.0, float(window_seconds))
        self._clock = clock
        self._sleep = sleep_fn
        self._lock = threading.Lock()
        self._timestamps: deque[float] = deque()
        self._cooldown_until: float = 0.0

    def acquire(self) -> None:
        """Block until a request slot is available within the sliding window."""
        while True:
            wait = 0.0
            with self._lock:
                now = self._clock()
                if now < self._cooldown_until:
                    wait = self._cooldown_until - now
                else:
                    if self.window_seconds > 0:
                        while (
                            self._timestamps
                            and (now - self._timestamps[0]) >= self.window_seconds
                        ):
                            self._timestamps.popleft()
                    else:
                        self._timestamps.clear()

                    if len(self._timestamps) < self.max_requests:
                        self._timestamps.append(now)
                        return

                    wait = max(
                        0.01,
                        (self._timestamps[0] + self.window_seconds) - now,
                    )
            self._sleep(wait)

    def cooldown(self, seconds: float) -> None:
        """Push a shared cooldown deadline so all concurrent callers pause together."""
        if seconds <= 0:
            return
        with self._lock:
            target = self._clock() + seconds
            if target > self._cooldown_until:
                self._cooldown_until = target


class LLMService:
    BASE_URL = "https://genai.rcac.purdue.edu/api"

    def __init__(
        self,
        model: str = "qwen3.8:27b",
        api_key: str | None = None,
        timeout: float = 300.0,
        max_concurrency: int = 10,
    ):
        self.model = model
        self.api_key = api_key or settings.genai_api_key
        self.headers = {
            **({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}),
            "Content-Type": "application/json",
            "Accept-Encoding": "gzip, deflate",
        }
        self.client = httpx2.Client(headers=self.headers, timeout=timeout)
        self.max_concurrency = max(1, min(10, max_concurrency))
        self._concurrency_sem = threading.BoundedSemaphore(self.max_concurrency)

    def _require_api_key(self) -> None:
        if not self.api_key:
            self.api_key = settings.genai_api_key
            if self.api_key:
                self.client.headers["Authorization"] = f"Bearer {self.api_key}"
        if not self.api_key:
            raise LLMUnavailableError(
                "Missing GENAI_API_KEY: Store it in system keyring via "
                "'keyring set lit-review GENAI_API_KEY'."
            )

    def verify_connection(self) -> dict[str, Any]:
        """
        Feature 1: Verify Purdue GenAI Studio connectivity and retrieve available models.
        """
        try:
            self._require_api_key()
            resp = self.client.get(f"{self.BASE_URL}/models")
            resp.raise_for_status()
            payload = resp.json()

            # OpenAI-compatible / OpenWebUI responses typically wrap models under "data"
            raw_models = payload.get(
                "data", payload if isinstance(payload, list) else []
            )
            model_ids = [
                m.get("id") for m in raw_models if isinstance(m, dict) and m.get("id")
            ]

            return {
                "status": "connected",
                "configured_model": self.model,
                "configured_model_available": self.model in model_ids,
                "available_models_count": len(model_ids),
                "available_models": model_ids,
            }
        except Exception as e:
            return {
                "status": "error",
                "message": str(e),
            }

    @staticmethod
    def _extract_json_object(content: str) -> dict[str, Any]:
        """Extract and decode the first balanced JSON object from an LLM response."""
        decoder = json.JSONDecoder()
        candidates: list[str] = []
        fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", content)
        if fenced:
            candidates.append(fenced.group(1))
        candidates.append(content)

        for candidate in candidates:
            start = 0
            while True:
                idx = candidate.find("{", start)
                if idx == -1:
                    break
                try:
                    parsed, _ = decoder.raw_decode(candidate, idx)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    pass
                start = idx + 1

        raise LLMBadResponseError(
            "LLM returned invalid JSON: no valid JSON object found"
        )

    @staticmethod
    def _parse_rating(raw: Any, min_val: int = 0, max_val: int = 5) -> int:
        """Parse numeric or fraction-like ratings (e.g., 4, '4/5') safely and clamp."""
        if isinstance(raw, bool):
            return min_val
        if isinstance(raw, (int, float)):
            value = round(float(raw))
        else:
            match = re.search(r"-?\d+(?:\.\d+)?", str(raw or ""))
            if not match:
                return min_val
            value = round(float(match.group(0)))
        return max(min_val, min(max_val, value))

    def _chat_json(
        self,
        prompt: str,
        temperature: float = 0.1,
        model: str | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> dict[str, Any]:
        """Send a concurrency-capped chat completion request and parse JSON."""
        self._require_api_key()
        body = {
            "model": model or self.model,
            "temperature": temperature,
            "messages": [{"role": "user", "content": sanitize_utf8(prompt)}],
        }
        content = ""
        for attempt in range(3):
            if rate_limiter is not None:
                rate_limiter.acquire()
            try:
                with self._concurrency_sem:
                    resp = self.client.post(
                        f"{self.BASE_URL}/chat/completions", json=body
                    )
                    resp.raise_for_status()
                    content = resp.json()["choices"][0]["message"]["content"].strip()
                break
            except httpx2.TimeoutException:
                if attempt < 2:
                    delay = 2.0 * (2**attempt) + random.uniform(0.0, 1.0)
                    time.sleep(delay)
                    continue
                raise
            except httpx2.HTTPStatusError as e:
                status = e.response.status_code
                is_rate_limit = status == 429 or (
                    status == 400 and "rate limit" in e.response.text.lower()
                )
                is_server_error = status >= 500
                if is_rate_limit:
                    delay = 15.0 * (2**attempt) + random.uniform(0.0, 5.0)
                    if rate_limiter is not None:
                        rate_limiter.cooldown(delay)
                    if attempt < 2:
                        if rate_limiter is None:
                            time.sleep(delay)
                        continue
                elif attempt < 2 and is_server_error:
                    delay = 2.0 * (2**attempt) + random.uniform(0.0, 1.0)
                    time.sleep(delay)
                    continue
                raise

        return self._extract_json_object(content)

    def chat_json(
        self,
        prompt: str,
        temperature: float = 0.1,
        model: str | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> dict[str, Any]:
        """Public wrapper for sending a concurrency-capped JSON chat completion request."""
        return self._chat_json(
            prompt,
            temperature=temperature,
            model=model,
            rate_limiter=rate_limiter,
        )

    def run_parallel(
        self,
        items: list[Any],
        worker_fn: Callable[[Any], Any],
        max_workers: int | None = None,
    ) -> list[Any]:
        """
        Execute `worker_fn` across `items` in parallel, capped at `self.max_concurrency`
        (default <= 10).
        """
        if not items:
            return []
        workers = min(
            len(items), max_workers or self.max_concurrency, self.max_concurrency
        )
        results: list[Any] = [None] * len(items)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_to_idx = {
                executor.submit(worker_fn, item): idx for idx, item in enumerate(items)
            }
            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                results[idx] = future.result()
        return results

    def score_paper_relevance(
        self,
        title: str,
        abstract: str,
        research_focuses: list[dict[str, Any]],
        *,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> dict[str, Any]:
        """
        Feature 2: Score a paper's relevance to active research focuses (0-50 pts).
        Uses Title + Abstract for fast screening.
        Returns: {'relevance_score': float, 'matched_focus': str, 'rationale': str}
        """
        if not research_focuses:
            return {
                "relevance_score": 0.0,
                "matched_focus": "",
                "rationale": "No active research focuses.",
            }

        focus_list = "\n".join(
            f"- {f.get('title')}: {f.get('description', '')}" for f in research_focuses
        )
        prompt = f"""Rate how relevant this academic paper is to ANY of the user's active research focuses.
Active Research Focuses:
{focus_list}

Paper Title: {title}
Paper Abstract: {abstract or "No abstract provided."}

Return ONLY a valid JSON object with these exact keys:
- "rating": integer from 0 to 5 (0 = completely unrelated, 1 = tangential, 3 = moderately relevant, 5 = directly addresses a research focus)
- "matched_focus": string (title of the best-matching research focus, or "None")
- "rationale": string (1 concise sentence explaining why this paper is or is not relevant)
"""
        result = self._chat_json(prompt, temperature=0.1, rate_limiter=rate_limiter)
        rating = self._parse_rating(result.get("rating", 0))
        return {
            "relevance_score": float(rating * 10),
            "matched_focus": result.get("matched_focus", ""),
            "rationale": result.get("rationale", ""),
        }

    @staticmethod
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
        return _calculate_priority_score(
            relevance_score=relevance_score,
            total_citations=total_citations,
            year=year,
            manual_bonus=manual_bonus,
            reference_year=reference_year,
        )

    @staticmethod
    def _prepare_paper_text(text: str, max_chars: int = 35_000) -> str:
        """
        Strip trailing References/Bibliography and, for very long papers, preserve
        both the beginning (Abstract, Intro, Methods, Results) and end (Discussion, Limitations, Conclusion).
        """
        ref_match = re.search(
            r"\n\s*(?:References|Bibliography)\s*\n", text, re.IGNORECASE
        )
        body = text[: ref_match.start()] if ref_match else text
        if len(body) <= max_chars:
            return body
        head = int(max_chars * 0.7)
        tail = max_chars - head
        return f"{body[:head]}\n\n[... middle section truncated ...]\n\n{body[-tail:]}"

    def extract_structured_insights(
        self,
        title: str,
        text: str,
    ) -> dict[str, Any]:
        """
        Feature 3: Extract method of study, key findings, and limitations
        from full-text PDF (or abstract fallback).
        """
        prepared_text = self._prepare_paper_text(text)

        prompt = f"""Analyze the following academic paper and extract structured research insights.
Return ONLY a valid JSON object with these exact keys:
- "method_of_study": string (concise 1-3 sentence summary of study design, sample/dataset, and analytical methods)
- "key_findings": list of strings (3-5 clear, specific findings with quantitative results if present)
- "limitations": list of strings (2-4 explicit limitations, assumptions, or future research gaps noted by the authors)

Paper Title: {title}

Paper Text:
{prepared_text}
"""
        result = self._chat_json(prompt, temperature=0.1)
        return {
            "method_of_study": result.get("method_of_study", ""),
            "key_findings": result.get("key_findings", []),
            "limitations": result.get("limitations", []),
        }

    def analyze_paper_content(
        self,
        title: str,
        text: str,
        research_focuses: list[dict[str, Any]],
        *,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> dict[str, Any]:
        """
        Combined single-request analysis (full-text preferred, abstract fallback):
        scores relevance (0-50 pts) against active research focuses AND extracts
        method_of_study, key_findings, and limitations in one LLM call.
        """
        prepared_text = self._prepare_paper_text(text)
        focus_list = (
            "\n".join(
                f"- {f.get('title')}: {f.get('description', '')}"
                for f in research_focuses
            )
            or "- None provided"
        )

        prompt = f"""Analyze the following academic paper: rate its relevance to the user's active research focuses AND extract structured research insights.

Active Research Focuses:
{focus_list}

Return ONLY a valid JSON object with these exact keys:
- "rating": integer from 0 to 5 (0 = completely unrelated to all focuses, 1 = tangential, 3 = moderately relevant, 5 = directly addresses a research focus)
- "matched_focus": string (title of the best-matching research focus, or "None")
- "rationale": string (1 concise sentence explaining why this paper is or is not relevant)
- "method_of_study": string (concise 1-3 sentence summary of study design, sample/dataset, and analytical methods)
- "key_findings": list of strings (3-5 clear, specific findings with quantitative results if present)
- "limitations": list of strings (2-4 explicit limitations, assumptions, or future research gaps noted by the authors)

Paper Title: {title}

Paper Text:
{prepared_text}
"""
        result = self._chat_json(prompt, temperature=0.1, rate_limiter=rate_limiter)
        rating = self._parse_rating(result.get("rating", 0)) if research_focuses else 0
        return {
            "relevance_score": float(rating * 10),
            "matched_focus": result.get("matched_focus", ""),
            "rationale": result.get("rationale", ""),
            "method_of_study": result.get("method_of_study", ""),
            "key_findings": result.get("key_findings", []),
            "limitations": result.get("limitations", []),
        }

    def synthesize_research_gaps(
        self,
        topic: str,
        paper_limitations: list[dict[str, Any]],
    ) -> str:
        """
        Feature 4: Synthesize recurring limitations across multiple papers into candidate research gaps.
        """
        raise NotImplementedError(
            "Feature 4: Cross-Paper Gap Synthesis not implemented"
        )
