import unittest
from unittest.mock import MagicMock, patch

import httpx2

from app.services.llm_service import LLMService, SlidingWindowRateLimiter
from app.services.ris_screening_service import (
    RisPaper,
    pack_batches,
    parse_batch_response,
)


class TestSlidingWindowRateLimiter(unittest.TestCase):
    def test_enforces_max_requests_and_slides_window(self):
        now = 100.0
        sleeps: list[float] = []

        def fake_clock() -> float:
            return now

        def fake_sleep(seconds: float) -> None:
            nonlocal now
            sleeps.append(round(seconds, 4))
            now += seconds

        limiter = SlidingWindowRateLimiter(
            max_requests=3,
            window_seconds=60.0,
            clock=fake_clock,
            sleep_fn=fake_sleep,
        )

        limiter.acquire()
        now += 1.0
        limiter.acquire()
        now += 1.0
        limiter.acquire()
        self.assertEqual(sleeps, [])

        # 4th call at t=102.0 must wait until oldest (100.0) + 60.0 = 160.0 -> 58.0s
        limiter.acquire()
        self.assertEqual(sleeps, [58.0])
        self.assertEqual(now, 160.0)

    def test_cooldown_blocks_until_deadline(self):
        now = 10.0
        sleeps: list[float] = []

        def fake_clock() -> float:
            return now

        def fake_sleep(seconds: float) -> None:
            nonlocal now
            sleeps.append(round(seconds, 4))
            now += seconds

        limiter = SlidingWindowRateLimiter(
            max_requests=10,
            window_seconds=60.0,
            clock=fake_clock,
            sleep_fn=fake_sleep,
        )

        limiter.cooldown(15.0)
        limiter.acquire()
        self.assertEqual(sleeps, [15.0])
        self.assertEqual(now, 25.0)

    def test_llm_chat_json_uses_rate_limiter_and_triggers_cooldown_on_429(self):
        llm = LLMService(api_key="test-key")
        rate_limiter = MagicMock(spec=SlidingWindowRateLimiter)

        req = httpx2.Request(
            "POST", "https://genai.rcac.purdue.edu/api/chat/completions"
        )
        resp_429 = httpx2.Response(429, request=req, text="Too Many Requests")
        err_429 = httpx2.HTTPStatusError("rate limited", request=req, response=resp_429)

        ok_resp = MagicMock()
        ok_resp.raise_for_status.return_value = None
        ok_resp.json.return_value = {
            "choices": [{"message": {"content": '{"1": "related"}'}}]
        }

        with (
            patch.object(llm.client, "post", side_effect=[err_429, ok_resp]),
            patch("app.services.llm_service.random.uniform", return_value=2.0),
        ):
            result = llm.chat_json(
                "prompt",
                temperature=0.0,
                rate_limiter=rate_limiter,
            )

        self.assertEqual(result, {"1": "related"})
        self.assertEqual(rate_limiter.acquire.call_count, 2)
        rate_limiter.cooldown.assert_called_once_with(17.0)


class TestBatchPackingAndResponseParsing(unittest.TestCase):
    def test_pack_batches_respects_paper_char_and_abstract_caps(self):
        papers = [
            RisPaper(
                record_index=i,
                title=f"Paper {i}",
                abstract="A" * 500,
                doi=f"10.1000/{i}",
                output_id=f"10.1000/{i}",
                used_title_fallback=False,
            )
            for i in range(1, 6)
        ]

        # Max 2 papers per batch
        by_count = pack_batches(
            papers, max_papers=2, max_chars=50_000, max_abstract_chars=200
        )
        self.assertEqual([len(b) for b in by_count], [2, 2, 1])

        # Char budget forces 1 paper per batch after truncation (100 char abstract)
        by_chars = pack_batches(
            papers, max_papers=10, max_chars=150, max_abstract_chars=80
        )
        self.assertEqual(len(by_chars), 5)

    def test_parse_batch_response_handles_multiple_shapes_and_conflicts(self):
        self.assertEqual(
            parse_batch_response(
                {"1": "related", "P2": "UNCERTAIN", "[3]": "unrelated"}, 3
            ),
            {1: "related", 2: "uncertain", 3: "unrelated"},
        )
        self.assertEqual(
            parse_batch_response(
                {"results": {"1": "related", "99": "related", "2": "bogus"}}, 2
            ),
            {1: "related"},
        )
        self.assertEqual(
            parse_batch_response(
                {
                    "items": [
                        {"id": 1, "group": "related"},
                        {"paper_id": "2", "classification": "unrelated"},
                    ]
                },
                2,
            ),
            {1: "related", 2: "unrelated"},
        )
        # Grouped arrays: ID 2 appears in both related and unrelated -> excluded for repair
        self.assertEqual(
            parse_batch_response(
                {"related": [1, 2], "uncertain": [3], "unrelated": [2]}, 3
            ),
            {1: "related", 3: "uncertain"},
        )
