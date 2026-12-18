import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import httpx2

from app.services.llm_service import LLMService, SlidingWindowRateLimiter
from app.services.ris_screening_service import (
    RisPaper,
    RisScreeningService,
    pack_batches,
    parse_batch_response,
    parse_ris_file,
    parse_ris_text,
)


def _load_cli_module():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "screen_ris.py"
    spec = importlib.util.spec_from_file_location("screen_ris", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["screen_ris"] = module
    spec.loader.exec_module(module)
    return module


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


class TestRisParsing(unittest.TestCase):
    def test_parses_tags_multiline_html_doi_fallback_and_no_dedupe(self):
        ris_text = (
            "\ufeffTY  - JOUR\r\n"
            "AU  - Doe, Jane\r\n"
            "PY  - 2024\r\n"
            "JO  - Agricultural Systems\r\n"
            "KW  - adoption\r\n"
            "TI  - Technology Adoption in Smallholder Farming\r\n"
            "AB  - <p>This study examines &amp; models barriers\r\n"
            "      to digital tool adoption.</p>\r\n"
            "DO  - https://doi.org/10.1000/XYZ.1\r\n"
            "ER  -\r\n"
            "TY  - CONF\r\n"
            "T1  - Determinants Without Direct DOI\r\n"
            "N2  - Survey of determinant factors in firms.\r\n"
            "UR  - https://example.org/paper?id=10.5555/ur-doi\r\n"
            "ER  -\r\n"
            "TY  - JOUR\r\n"
            "TI  - Paper With Only Title Identifier\r\n"
            "AB  - Qualitative study on adoption barriers.\r\n"
            "ER  -\r\n"
            "TY  - JOUR\r\n"
            "TI  - Duplicate Entry Should Not Be Deduplicated\r\n"
            "AB  - Second copy kept as requested.\r\n"
            "DO  - 10.1000/xyz.1\r\n"
            "ER  -\r\n"
            "TY  - JOUR\r\n"
            "TI  - Missing Abstract Paper\r\n"
            "DO  - 10.1000/noabs\r\n"
            "ER  -\r\n"
            "TY  - JOUR\r\n"
            "TI  - Placeholder Abstract Without Trailing ER\r\n"
            "AB  - No abstract available.\r\n"
        )
        result = parse_ris_text(ris_text)

        self.assertEqual(result.total_records, 6)
        self.assertEqual(len(result.eligible), 4)
        self.assertEqual(len(result.rejected_no_abstract), 2)
        self.assertEqual(result.used_title_fallback, 1)

        self.assertEqual(result.eligible[0].output_id, "10.1000/xyz.1")
        self.assertEqual(
            result.eligible[0].abstract,
            "This study examines & models barriers to digital tool adoption.",
        )
        self.assertFalse(result.eligible[0].raw_ris.startswith("\ufeff"))
        self.assertIn("AU  - Doe, Jane", result.eligible[0].raw_ris)
        self.assertIn("PY  - 2024", result.eligible[0].raw_ris)
        self.assertIn("JO  - Agricultural Systems", result.eligible[0].raw_ris)
        self.assertIn("KW  - adoption", result.eligible[0].raw_ris)
        self.assertTrue(result.eligible[0].raw_ris.endswith("ER  -"))

        self.assertEqual(result.eligible[1].output_id, "10.5555/ur-doi")
        self.assertEqual(
            result.eligible[2].output_id, "Paper With Only Title Identifier"
        )
        self.assertTrue(result.eligible[2].used_title_fallback)
        # Duplicate record preserved (no deduplication)
        self.assertEqual(result.eligible[3].output_id, "10.1000/xyz.1")

        self.assertEqual(result.rejected_no_abstract[0].output_id, "10.1000/noabs")
        self.assertEqual(
            result.rejected_no_abstract[1].output_id,
            "Placeholder Abstract Without Trailing ER",
        )
        self.assertTrue(
            result.rejected_no_abstract[1].raw_ris.rstrip().endswith("ER  -")
        )

    def test_parse_ris_file_supports_cp1252_fallback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ris_path = Path(tmpdir) / "latin.ris"
            content = (
                "TY  - JOUR\n"
                "TI  - Café Adoption Study\n"
                "AB  - Analysis of café adoption barriers.\n"
                "DO  - 10.1000/cafe\n"
                "ER  -\n"
            ).encode("cp1252")
            ris_path.write_bytes(content)

            parsed = parse_ris_file(ris_path)
            self.assertEqual(len(parsed.eligible), 1)
            self.assertEqual(parsed.eligible[0].title, "Café Adoption Study")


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


class TestRisScreeningService(unittest.TestCase):
    def _write_sample_ris(self, path: Path) -> None:
        path.write_text(
            "\n".join(
                [
                    "TY  - JOUR",
                    "AU  - Smith, Alice",
                    "PY  - 2023",
                    "JO  - Technovation",
                    "KW  - cloud computing",
                    "TI  - Factors of Cloud Adoption",
                    "AB  - Examines determinants and barriers of cloud adoption.",
                    "DO  - 10.1000/a1",
                    "ER  -",
                    "TY  - JOUR",
                    "AU  - Jones, Bob",
                    "TI  - Missing Abstract Record",
                    "DO  - 10.1000/noabs",
                    "ER  -",
                    "TY  - JOUR",
                    "AU  - Lee, Cara",
                    "TI  - Soil Chemistry Without DOI",
                    "AB  - Nitrogen retention in clay soils.",
                    "ER  -",
                    "TY  - JOUR",
                    "AU  - Patel, Dev",
                    "PY  - 2025",
                    "TI  - Borderline Innovation Study",
                    "AB  - Discusses organizational change broadly.",
                    "DO  - 10.1000/a3",
                    "ER  -",
                ]
            ),
            encoding="utf-8",
        )

    def test_screen_ris_file_writes_outputs_and_repairs_missing_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ris_path = root / "sample.ris"
            out_dir = root / "out"
            self._write_sample_ris(ris_path)

            mock_llm = MagicMock(spec=LLMService)
            # First call omits ID "3"; repair call returns ID "1" for the missing paper
            mock_llm.chat_json.side_effect = [
                {"1": "related", "2": "unrelated"},
                {"1": "uncertain"},
            ]

            service = RisScreeningService(llm_service=mock_llm, max_workers=2)
            progress_events = []
            result = service.screen_ris_file(
                ris_path,
                "Technology adoption factors and barriers",
                out_dir,
                batch_papers=10,
                rpm=20,
                on_progress=progress_events.append,
            )

            self.assertEqual(result.related, ["10.1000/a1"])
            self.assertEqual(result.unrelated, ["Soil Chemistry Without DOI"])
            self.assertEqual(result.uncertain, ["10.1000/a3"])
            self.assertEqual(result.rejected_no_abstract, ["10.1000/noabs"])
            self.assertEqual(result.failed, [])
            self.assertEqual(len(progress_events), 2)

            self.assertEqual(
                (out_dir / "related.txt").read_text(encoding="utf-8"),
                "10.1000/a1\n",
            )
            self.assertEqual(
                (out_dir / "unrelated.txt").read_text(encoding="utf-8"),
                "Soil Chemistry Without DOI\n",
            )
            self.assertEqual(
                (out_dir / "uncertain.txt").read_text(encoding="utf-8"),
                "10.1000/a3\n",
            )
            self.assertEqual(
                (out_dir / "rejected_no_abstract.txt").read_text(encoding="utf-8"),
                "10.1000/noabs\n",
            )
            self.assertFalse((out_dir / "failed.txt").exists())
            self.assertFalse((out_dir / "failed.ris").exists())

            related_ris_text = (out_dir / "related.ris").read_text(encoding="utf-8")
            self.assertIn("AU  - Smith, Alice", related_ris_text)
            self.assertIn("PY  - 2023", related_ris_text)
            self.assertIn("JO  - Technovation", related_ris_text)
            self.assertIn("KW  - cloud computing", related_ris_text)
            self.assertEqual(
                [p.output_id for p in parse_ris_file(out_dir / "related.ris").eligible],
                ["10.1000/a1"],
            )
            self.assertEqual(
                [
                    p.output_id
                    for p in parse_ris_file(out_dir / "uncertain.ris").eligible
                ],
                ["10.1000/a3"],
            )
            self.assertEqual(
                [
                    p.output_id
                    for p in parse_ris_file(out_dir / "unrelated.ris").eligible
                ],
                ["Soil Chemistry Without DOI"],
            )
            self.assertEqual(
                [
                    p.output_id
                    for p in parse_ris_file(
                        out_dir / "rejected_no_abstract.ris"
                    ).rejected_no_abstract
                ],
                ["10.1000/noabs"],
            )

            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["counts"]["used_title_fallback_in_eligible"], 1)
            self.assertEqual(summary["api_stats"]["llm_calls"], 2)

    def test_failed_batch_splits_in_repair_and_persistent_failure_writes_failed_txt(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ris_path = root / "sample.ris"
            out_dir = root / "out"
            self._write_sample_ris(ris_path)

            mock_llm = MagicMock(spec=LLMService)
            # Initial batch raises; repair round 1 (size 1) recovers 2 and fails 1;
            # repair round 2 fails the remaining 1.
            mock_llm.chat_json.side_effect = [
                RuntimeError("transient failure"),
                {"1": "related"},
                {"1": "unrelated"},
                RuntimeError("still failing"),
                RuntimeError("persistent failure"),
            ]

            service = RisScreeningService(llm_service=mock_llm, max_workers=1)
            result = service.screen_ris_file(
                ris_path,
                "Technology adoption",
                out_dir,
                batch_papers=3,
                max_workers=1,
                rpm=20,
            )

            self.assertEqual(result.related, ["10.1000/a1"])
            self.assertEqual(result.unrelated, ["Soil Chemistry Without DOI"])
            self.assertEqual(result.failed, ["10.1000/a3"])
            self.assertEqual(
                (out_dir / "failed.txt").read_text(encoding="utf-8"),
                "10.1000/a3\n",
            )
            self.assertEqual(
                [p.output_id for p in parse_ris_file(out_dir / "failed.ris").eligible],
                ["10.1000/a3"],
            )

    def test_resume_skips_completed_papers_and_validates_query_match(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ris_path = root / "sample.ris"
            out_dir = root / "out"
            self._write_sample_ris(ris_path)

            mock_llm = MagicMock(spec=LLMService)
            mock_llm.chat_json.return_value = {"1": "related", "2": "unrelated"}

            service = RisScreeningService(llm_service=mock_llm, max_workers=1)
            first = service.screen_ris_file(
                ris_path,
                "Technology adoption",
                out_dir,
                batch_papers=3,
                max_workers=1,
                rpm=20,
                max_repair_rounds=0,
            )
            self.assertEqual(first.failed, ["10.1000/a3"])
            self.assertTrue((out_dir / "failed.ris").exists())
            self.assertEqual(mock_llm.chat_json.call_count, 1)

            # Mismatched query should fail loudly on resume
            with self.assertRaises(ValueError):
                service.screen_ris_file(
                    ris_path,
                    "Different query",
                    out_dir,
                    resume=True,
                )

            # Matching query resumes only the 1 missing paper
            mock_llm.chat_json.reset_mock()
            mock_llm.chat_json.return_value = {"1": "uncertain"}
            resumed = service.screen_ris_file(
                ris_path,
                "Technology adoption",
                out_dir,
                batch_papers=3,
                max_workers=1,
                rpm=20,
                resume=True,
            )
            self.assertEqual(mock_llm.chat_json.call_count, 1)
            self.assertEqual(resumed.related, ["10.1000/a1"])
            self.assertEqual(resumed.unrelated, ["Soil Chemistry Without DOI"])
            self.assertEqual(resumed.uncertain, ["10.1000/a3"])
            self.assertEqual(resumed.failed, [])
            self.assertFalse((out_dir / "failed.ris").exists())
            self.assertEqual(
                [
                    p.output_id
                    for p in parse_ris_file(out_dir / "uncertain.ris").eligible
                ],
                ["10.1000/a3"],
            )


class TestScreenRisCli(unittest.TestCase):
    def test_cli_dry_run_and_mocked_execution(self):
        cli = _load_cli_module()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ris_path = root / "papers.ris"
            ris_path.write_text(
                "TY  - JOUR\nTI  - T1\nAB  - Abstract 1.\nDO  - 10.1000/1\nER  -\n",
                encoding="utf-8",
            )
            out_dir = root / "out"

            stdout = io.StringIO()
            with patch("sys.stdout", stdout):
                exit_code = cli.main(
                    [
                        str(ris_path),
                        "--query",
                        "Technology adoption",
                        "--output-dir",
                        str(out_dir),
                        "--dry-run",
                    ]
                )
            self.assertEqual(exit_code, 0)
            self.assertIn("Planned batches:       1", stdout.getvalue())
            self.assertFalse(out_dir.exists())

            mock_llm = MagicMock(spec=LLMService)
            mock_llm.chat_json.return_value = {"1": "related"}

            stdout2 = io.StringIO()
            with (
                patch.object(
                    cli,
                    "RisScreeningService",
                    side_effect=lambda **_kw: RisScreeningService(llm_service=mock_llm),
                ),
                patch("sys.stdout", stdout2),
            ):
                exit_code2 = cli.main(
                    [
                        str(ris_path),
                        "--query",
                        "Technology adoption",
                        "--output-dir",
                        str(out_dir),
                    ]
                )
            self.assertEqual(exit_code2, 0)
            self.assertEqual(
                (out_dir / "related.txt").read_text(encoding="utf-8"),
                "10.1000/1\n",
            )
            self.assertEqual(
                [p.output_id for p in parse_ris_file(out_dir / "related.ris").eligible],
                ["10.1000/1"],
            )
            self.assertIn("related.ris", stdout2.getvalue())
