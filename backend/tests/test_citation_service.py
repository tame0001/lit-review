import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import httpx2

from app.dependencies import (
    get_citation_service,
    get_index_service,
    get_llm_service,
    get_obsidian_service,
    get_zotero_service,
)
from app.exceptions import (
    InvalidCitekeyError,
    LLMBadResponseError,
    LLMUnavailableError,
)
from app.main import app
from app.services.citation_service import CitationService
from app.services.index_service import IndexService
from app.services.llm_service import LLMService
from app.services.obsidian_service import ObsidianService


class TestCitationServiceStage1(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.obs = ObsidianService(self.root / "vault")
        self.idx = IndexService(self.root / "index.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_note_sections_strips_comments_placeholders_and_zotero_urls(self):
        body = """
> [!ABSTRACT]
> Smallholder farms face credit constraints.
> Adoption lags behind commercial farms.

## 🔬 Methods
*No methodology highlights recorded.*

## 💡 Key Findings
- 🟡 *"Credit access raised adoption by 25%"* ([p. 12](zotero://open-pdf/library/items/PDF1?page=12&annotation=ANN1))

## 📌 Quotes
*No quote highlights recorded.*

## 🤖 LLM Analysis (Source: full-text)
- **Method of Study:** Survey of 200 farms.

## 📝 My Personal Reading Notes
<!-- You can write your personal thoughts, meeting notes, or project ideas here.
     The sync script will NEVER overwrite this section when updating! -->
"""
        parsed = CitationService._parse_note_sections(body)
        self.assertEqual(
            parsed["abstract"],
            "Smallholder farms face credit constraints.\nAdoption lags behind commercial farms.",
        )
        self.assertEqual(parsed["personal_notes"], "")
        self.assertIn("## 💡 Key Findings", parsed["highlights"])
        self.assertIn("(p. 12)", parsed["highlights"])
        self.assertNotIn("zotero://", parsed["highlights"])
        self.assertNotIn("Methods", parsed["highlights"])
        self.assertIn("Survey of 200 farms.", parsed["llm_analysis"])

    def test_parse_note_sections_empty_highlights_sets_has_notes_false(self):
        body = """
> [!ABSTRACT]
> Pure abstract paper.

## 🔬 Methods
*No methodology highlights recorded.*

## 💡 Key Findings
*No key finding highlights recorded.*

## 📝 My Personal Reading Notes
<!-- placeholder comment -->
"""
        card = CitationService._build_paper_card(
            {"key": "K1", "citekey": "noNotes2024", "title": "Paper", "year": 2024},
            body,
        )
        self.assertFalse(card["has_notes"])
        self.assertNotIn("[USER NOTES & HIGHLIGHTS", card["card_text"])
        self.assertIn("Abstract:\nPure abstract paper.", card["card_text"])

    def test_parse_note_sections_preserves_subheadings_in_personal_notes(self):
        body = """
> [!ABSTRACT]
> Abstract text.

## 💡 Key Findings
*No key finding highlights recorded.*

## 📝 My Personal Reading Notes
Initial note before subheading.

## Meeting Notes
Discussed limitation with baseline.

## Follow-up Ideas
Test on synthetic dataset.
"""
        parsed = CitationService._parse_note_sections(body)
        self.assertIn("Initial note before subheading.", parsed["personal_notes"])
        self.assertIn("## Meeting Notes", parsed["personal_notes"])
        self.assertIn("Discussed limitation with baseline.", parsed["personal_notes"])
        self.assertIn("## Follow-up Ideas", parsed["personal_notes"])
        self.assertIn("Test on synthetic dataset.", parsed["personal_notes"])

        card = CitationService._build_paper_card(
            {"key": "K2", "citekey": "subhead2024", "title": "Paper", "year": 2024},
            body,
        )
        self.assertTrue(card["has_notes"])
        self.assertIn("## Meeting Notes", card["card_text"])
        self.assertIn("Test on synthetic dataset.", card["card_text"])

    def test_build_paper_card_prioritizes_notes_and_uses_llm_summary_over_abstract(
        self,
    ):
        body = """
> [!ABSTRACT]
> Generic abstract text that should be skipped when LLM summary exists.

## 💡 Key Findings
- 🟡 *"Farmers saved 3 hours/week."* ([p. 4](zotero://open-pdf/library/items/P1?page=4&annotation=A1))

## 🤖 LLM Analysis (Source: full-text)
- **Key Findings:**
  - Time savings averaged 3 hours/week.

## 📝 My Personal Reading Notes
Great empirical paper for Section 2.
"""
        card = CitationService._build_paper_card(
            {"key": "K2", "citekey": "noted2024", "title": "Noted Paper", "year": 2024},
            body,
        )
        self.assertTrue(card["has_notes"])
        self.assertIn("[USER NOTES & HIGHLIGHTS — PRIORITIZE]", card["card_text"])
        self.assertIn(
            "Personal Notes:\nGreat empirical paper for Section 2.", card["card_text"]
        )
        self.assertIn("Highlights:\n## 💡 Key Findings", card["card_text"])
        self.assertIn("LLM Summary:\n- **Key Findings:**", card["card_text"])
        self.assertNotIn("Generic abstract text", card["card_text"])

    def test_pack_batches_respects_char_budget_and_max_papers(self):
        small_cards = [{"citekey": f"p{i}", "card_text": "x" * 100} for i in range(5)]
        batches_by_count = CitationService._pack_batches(
            small_cards, max_chars=50_000, max_papers=2
        )
        self.assertEqual([len(b) for b in batches_by_count], [2, 2, 1])

        heavy_cards = [
            {"citekey": "heavy1", "card_text": "a" * 400},
            {"citekey": "heavy2", "card_text": "b" * 400},
            {"citekey": "light1", "card_text": "c" * 100},
        ]
        batches_by_chars = CitationService._pack_batches(
            heavy_cards, max_chars=550, max_papers=10
        )
        self.assertEqual(
            [[c["citekey"] for c in b] for b in batches_by_chars],
            [
                ["heavy1"],
                ["heavy2", "light1"],
            ],
        )

    def test_screen_citations_filters_dedupes_parses_scores_and_sorts(self):
        # Write 3 Obsidian notes; leave P4 unnoted in SQLite (must be skipped)
        self.obs.create_or_update_literature_note(
            {
                "key": "P1",
                "citekey": "unnotedMatch2023",
                "title": "Paper 1",
                "year": 2023,
            },
            llm_insights={
                "method_of_study": "SLR",
                "key_findings": ["High barrier"],
                "limitations": [],
            },
        )
        self.obs.create_or_update_literature_note(
            {
                "key": "P2",
                "citekey": "notedMatch2024",
                "title": "Paper 2",
                "year": 2024,
            },
            annotations=[
                {
                    "key": "A1",
                    "category": "finding",
                    "page": 5,
                    "text": "Digital literacy limits adoption.",
                    "deep_link": "zotero://open-pdf/library/items/PDF2?page=5&annotation=A1",
                }
            ],
            llm_insights={
                "method_of_study": "Survey",
                "key_findings": ["Literacy gap"],
                "limitations": [],
            },
        )
        self.obs.create_or_update_literature_note(
            {
                "key": "P3",
                "citekey": "strongMatch2022",
                "title": "Paper 3",
                "year": 2022,
            },
            llm_insights={
                "method_of_study": "Case study",
                "key_findings": ["Cost barrier"],
                "limitations": [],
            },
        )

        self.idx.upsert_papers(
            [
                {
                    "key": "P1",
                    "citekey": "unnotedMatch2023",
                    "title": "Paper 1",
                    "year": 2023,
                    "has_obsidian_note": True,
                    "priority_score": 90.0,
                },
                {
                    "key": "P2",
                    "citekey": "notedMatch2024",
                    "title": "Paper 2",
                    "year": 2024,
                    "has_obsidian_note": True,
                    "priority_score": 50.0,
                },
                {
                    "key": "P3",
                    "citekey": "strongMatch2022",
                    "title": "Paper 3",
                    "year": 2022,
                    "has_obsidian_note": True,
                    "priority_score": 60.0,
                },
                {
                    "key": "P4",
                    "citekey": "unsyncedPaper2025",
                    "title": "Unsynced Paper",
                    "year": 2025,
                    "has_obsidian_note": False,
                    "priority_score": 99.0,
                },
            ]
        )

        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(b) for b in items
        ]
        mock_llm.chat_json.return_value = {
            "matches": [
                {
                    "citekey": "@strongMatch2022",
                    "score": "5/5",
                    "rationale": "Direct match.",
                },
                {
                    "citekey": "notedMatch2024",
                    "score": 4,
                    "rationale": "User highlighted literacy.",
                },
                {
                    "citekey": "unnotedMatch2023",
                    "score": "4/5",
                    "rationale": "General review.",
                },
                {
                    "citekey": "hallucinatedKey2099",
                    "score": 5,
                    "rationale": "Fake citekey.",
                },
                {
                    "citekey": "unsyncedPaper2025",
                    "score": 5,
                    "rationale": "Should not be present.",
                },
            ]
        }

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.return_value = None
        service = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        result = service.screen_citations(
            "Smallholder farmers face digital literacy barriers.",
            max_candidates=2,
            max_workers=10,
        )

        self.assertEqual(result["papers_screened"], 3)
        self.assertEqual(result["batches_run"], 1)
        # Rank order: strongMatch2022 (score 5), then notedMatch2024 (score 4, has_notes=True beats unnotedMatch2023)
        self.assertEqual(
            [c["citekey"] for c in result["candidates"]],
            ["strongMatch2022", "notedMatch2024"],
        )
        self.assertEqual(result["candidates"][0]["score"], 5)
        self.assertTrue(result["candidates"][1]["has_notes"])

    def test_screen_citations_rejects_empty_claim(self):
        mock_llm = MagicMock()
        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.return_value = None
        service = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        with self.assertRaises(ValueError):
            service.screen_citations("   ")

    def test_default_model_and_wave_pacing(self):
        with patch("app.services.llm_service.settings") as mock_settings:
            mock_settings.genai_api_key = "test-key"
            default_svc = CitationService(
                index_service=self.idx, obsidian_service=self.obs
            )
            self.assertEqual(default_svc.llm.model, "gemma4:26b-a4b")

        papers = []
        for i in range(5):
            ck = f"wavePaper{i}"
            self.obs.create_or_update_literature_note(
                {"key": f"W{i}", "citekey": ck, "title": f"Wave {i}", "year": 2024},
                llm_insights={
                    "method_of_study": "Survey",
                    "key_findings": ["Finding"],
                    "limitations": [],
                },
            )
            papers.append(
                {
                    "key": f"W{i}",
                    "citekey": ck,
                    "title": f"Wave {i}",
                    "year": 2024,
                    "has_obsidian_note": True,
                    "priority_score": 50.0,
                }
            )
        self.idx.upsert_papers(papers)

        wave_sizes: list[int] = []
        mock_llm = MagicMock()

        def fake_parallel(items, fn, max_workers=10):
            wave_sizes.append(len(items))
            return [fn(b) for b in items]

        mock_llm.run_parallel.side_effect = fake_parallel
        mock_llm.chat_json.return_value = {"matches": []}

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.return_value = None
        service = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        with (
            patch(
                "app.services.citation_service.time.monotonic",
                side_effect=[0.0, 42.0, 100.0, 165.0, 200.0],
            ),
            patch("app.services.citation_service.time.sleep") as mock_sleep,
        ):
            res = service.screen_citations(
                "Agricultural adoption",
                batch_max_papers=1,
                wave_size=2,
                wave_window_seconds=60.0,
            )

        self.assertEqual(res["batches_run"], 5)
        self.assertEqual(wave_sizes, [2, 2, 1])
        # Wave 1 took 42s -> sleeps remaining 18s; wave 2 took 65s -> skips sleep
        mock_sleep.assert_called_once_with(18.0)

        # Stage 2 uses the same elapsed-aware wave helper
        mock_llm.chat_json.return_value = {
            "stance": "context",
            "relevance_score": 2,
            "context_summary": "Context.",
            "quotes": [],
        }
        with (
            patch(
                "app.services.citation_service.time.monotonic",
                side_effect=[0.0, 15.0, 60.0],
            ),
            patch("app.services.citation_service.time.sleep") as mock_sleep_stage2,
        ):
            verify_res = service.verify_citations(
                "Agricultural adoption",
                ["W0", "W1", "W2"],
                wave_size=2,
                wave_window_seconds=60.0,
            )

        self.assertEqual(verify_res["papers_verified"], 3)
        mock_sleep_stage2.assert_called_once_with(45.0)

    def test_chat_json_retries_on_http_400_rate_limit(self):
        llm = LLMService(api_key="test-key")
        req = httpx2.Request("POST", f"{llm.BASE_URL}/chat/completions")
        rate_resp = httpx2.Response(
            400,
            request=req,
            text='{"detail":"Rate limit exceeded. Please try again later."}',
        )
        ok_resp = httpx2.Response(
            200,
            request=req,
            json={"choices": [{"message": {"content": '{"matches": []}'}}]},
        )

        with (
            patch.object(
                llm.client, "post", side_effect=[rate_resp, ok_resp]
            ) as mock_post,
            patch("app.services.llm_service.time.sleep") as mock_sleep,
        ):
            parsed = llm.chat_json("hello")

        self.assertEqual(parsed, {"matches": []})
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once()
        delay = mock_sleep.call_args.args[0]
        self.assertGreaterEqual(delay, 15.0)
        self.assertLessEqual(delay, 20.0)

    def test_llm_chat_json_supports_per_call_model_override(self):
        llm = LLMService(model="qwen3.8:27b", api_key="test-key")
        req = httpx2.Request("POST", f"{llm.BASE_URL}/chat/completions")
        ok_resp = httpx2.Response(
            200,
            request=req,
            json={"choices": [{"message": {"content": '{"ok": true}'}}]},
        )

        with patch.object(llm.client, "post", return_value=ok_resp) as mock_post:
            parsed = llm.chat_json("hello", model="gemma4:26b-a4b")

        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(llm.model, "qwen3.8:27b")
        sent_json = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent_json["model"], "gemma4:26b-a4b")

    def test_stage1_and_stage2_pass_citation_model_override_to_shared_llm(self):
        self.obs.create_or_update_literature_note(
            {
                "key": "KM1",
                "citekey": "model2024",
                "title": "Model Override Paper",
                "year": 2024,
                "abstract": "Abstract for model check.",
            }
        )
        self.idx.upsert_papers(
            [
                {
                    "key": "KM1",
                    "citekey": "model2024",
                    "title": "Model Override Paper",
                    "year": 2024,
                    "has_obsidian_note": True,
                    "priority_score": 40.0,
                }
            ]
        )

        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(b) for b in items
        ]
        mock_llm.chat_json.side_effect = [
            {
                "matches": [
                    {"citekey": "model2024", "score": 4, "rationale": "Relevant."}
                ]
            },
            {
                "stance": "supporting",
                "relevance_score": 4,
                "context_summary": "Supports claim.",
                "quotes": [
                    {
                        "quote": "Abstract for model check.",
                        "page": None,
                        "source": "abstract",
                    }
                ],
            },
        ]
        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.return_value = None

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        svc.screen_citations("Test claim")
        svc.verify_citations("Test claim", ["KM1"])

        self.assertEqual(mock_llm.chat_json.call_count, 2)
        for call in mock_llm.chat_json.call_args_list:
            self.assertEqual(call.kwargs["model"], "gemma4:26b-a4b")

    def test_get_zotero_lazy_init_is_thread_safe(self):
        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=MagicMock(),
        )
        barrier = threading.Barrier(4)
        created_zot = MagicMock()
        results: list[object] = []

        def fake_zotero_ctor():
            return created_zot

        with patch(
            "app.services.citation_service.ZoteroService",
            side_effect=fake_zotero_ctor,
        ) as mock_ctor:

            def worker():
                barrier.wait()
                results.append(svc._get_zotero())

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        mock_ctor.assert_called_once_with()
        self.assertEqual(len(results), 4)
        self.assertTrue(all(r is created_zot for r in results))

    def test_screen_citations_returns_partial_results_with_warnings_and_raises_if_all_fail(
        self,
    ):
        for key, ck in (("KP1", "failBatch2024"), ("KP2", "okBatch2024")):
            self.obs.create_or_update_literature_note(
                {"key": key, "citekey": ck, "title": f"Paper {key}", "year": 2024},
                llm_insights={
                    "method_of_study": "RCT",
                    "key_findings": ["Effect"],
                    "limitations": [],
                },
            )
            self.idx.upsert_paper(
                {
                    "key": key,
                    "citekey": ck,
                    "title": f"Paper {key}",
                    "year": 2024,
                    "has_obsidian_note": True,
                    "priority_score": 50.0,
                }
            )

        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(b) for b in items
        ]
        mock_llm.chat_json.side_effect = [
            ValueError("bad json in batch 1"),
            {
                "matches": [
                    {
                        "citekey": "okBatch2024",
                        "score": 5,
                        "rationale": "Strong match.",
                    }
                ]
            },
        ]

        svc = CitationService(
            index_service=self.idx, obsidian_service=self.obs, llm_service=mock_llm
        )
        with self.assertLogs("app.services.citation_service", level="WARNING"):
            res = svc.screen_citations("RCT outcomes", batch_max_papers=1)

        self.assertEqual(res["batches_run"], 2)
        self.assertEqual([c["citekey"] for c in res["candidates"]], ["okBatch2024"])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("bad json in batch 1", res["warnings"][0])

        mock_llm.chat_json.side_effect = [
            RuntimeError("upstream down"),
            RuntimeError("upstream down"),
        ]
        with self.assertLogs("app.services.citation_service", level="WARNING"):
            with self.assertRaises(RuntimeError):
                svc.screen_citations("RCT outcomes", batch_max_papers=1)


class TestCitationServiceStage2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.obs = ObsidianService(self.root / "vault")
        self.idx = IndexService(self.root / "index.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_normalize_page_label(self):
        norm = CitationService._normalize_page_label
        self.assertEqual(norm(14), "p. 14")
        self.assertEqual(norm("14"), "p. 14")
        self.assertEqual(norm("Page 7"), "p. 7")
        self.assertEqual(norm("p. 12"), "p. 12")
        self.assertEqual(norm("pp. 12-13"), "pp. 12-13")
        self.assertEqual(
            norm("[p. 3](zotero://open-pdf/library/items/X?page=3)"), "p. 3"
        )
        self.assertIsNone(norm("unknown"))
        self.assertIsNone(norm(""))
        self.assertIsNone(norm(None))

    def test_verify_citations_prioritizes_notes_uses_full_text_and_strips_zotero_urls(
        self,
    ):
        self.obs.create_or_update_literature_note(
            {
                "key": "K1",
                "citekey": "gumbi2023",
                "title": "Gumbi Review",
                "year": 2023,
            },
            annotations=[
                {
                    "key": "A1",
                    "category": "finding",
                    "page": 8,
                    "text": "Over 90% of challenges concerned digital literacy.",
                    "deep_link": "zotero://open-pdf/library/items/PDF1?page=8&annotation=A1",
                }
            ],
            llm_insights={
                "method_of_study": "SLR",
                "key_findings": ["Literacy gap"],
                "limitations": [],
            },
        )
        self.obs.create_or_update_literature_note(
            {
                "key": "K2",
                "citekey": "dibbern2024",
                "title": "Dibbern Survey",
                "year": 2024,
            },
            llm_insights={
                "method_of_study": "Survey",
                "key_findings": ["Cost barrier"],
                "limitations": [],
            },
        )
        self.idx.upsert_papers(
            [
                {
                    "key": "K1",
                    "citekey": "gumbi2023",
                    "title": "Gumbi Review",
                    "authors": ["Gumbi"],
                    "year": 2023,
                    "has_obsidian_note": True,
                },
                {
                    "key": "K2",
                    "citekey": "dibbern2024",
                    "title": "Dibbern Survey",
                    "authors": ["Dibbern"],
                    "year": 2024,
                    "has_obsidian_note": True,
                },
            ]
        )

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.side_effect = lambda key, max_chars=150_000: (
            "[Page 1]\nIntroduction text.\n\n[Page 8]\n"
            + ("Detailed digital literacy barriers analysis. " * 20)
            if key == "K1"
            else "[Page 4]\n"
            + ("Infrastructure and credit costs slow farm adoption. " * 20)
        )

        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(p) for p in items
        ]
        mock_llm.chat_json.side_effect = [
            {
                "stance": "context",
                "relevance_score": 4,
                "context_summary": "Provides broader background.",
                "quotes": [
                    {
                        "quote": "Over 90% of challenges concerned digital literacy.",
                        "page": "[p. 8](zotero://open-pdf/library/items/PDF1?page=8)",
                        "source": "my-notes",
                    }
                ],
            },
            {
                "stance": "supporting",
                "relevance_score": 5,
                "context_summary": "Directly tests cost and infrastructure barriers.",
                "quotes": [
                    {
                        "quote": "Infrastructure and credit costs slow farm adoption. zotero://open-pdf/X",
                        "page": 4,
                        "source": "full-text",
                    }
                ],
            },
        ]

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        res = svc.verify_citations(
            "Smallholders face digital literacy and cost barriers.",
            ["@gumbi2023", "K2"],
        )

        self.assertEqual(res["papers_verified"], 2)
        self.assertEqual(res["not_found"], [])
        # Ranked: supporting (dibbern2024) before context (gumbi2023)
        self.assertEqual(
            [r["citekey"] for r in res["results"]], ["dibbern2024", "gumbi2023"]
        )

        dibbern = res["results"][0]
        self.assertEqual(dibbern["quotes"][0]["page"], "p. 4")
        self.assertNotIn("zotero://", dibbern["quotes"][0]["quote"])

        gumbi = res["results"][1]
        self.assertEqual(gumbi["quotes"][0]["page"], "p. 8")
        self.assertEqual(gumbi["quotes"][0]["source"], "my-notes")
        self.assertNotIn("zotero://", str(gumbi["quotes"]))

    def test_verify_citations_resolves_dedupes_not_found_and_neither_fallback(self):
        self.obs.create_or_update_literature_note(
            {
                "key": "K1",
                "citekey": "hasAbs2024",
                "title": "Abstract Only",
                "year": 2024,
            },
            llm_insights={
                "method_of_study": "Review",
                "key_findings": ["Cost matters"],
                "limitations": [],
            },
        )
        self.idx.upsert_papers(
            [
                {
                    "key": "K1",
                    "citekey": "hasAbs2024",
                    "title": "Abstract Only",
                    "year": 2024,
                    "has_obsidian_note": True,
                },
                {
                    "key": "K2",
                    "citekey": "emptyPaper2024",
                    "title": "Empty Paper",
                    "year": 2024,
                    "has_obsidian_note": False,
                },
            ]
        )

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.return_value = None

        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(p) for p in items
        ]
        mock_llm.chat_json.return_value = {
            "stance": "context",
            "relevance_score": "3/5",
            "context_summary": "Summary only.",
            "quotes": [
                {"quote": "Cost matters.", "page": "unknown", "source": "abstract"}
            ],
        }

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        res = svc.verify_citations(
            "Cost barrier",
            ["K1", "@hasAbs2024", "K2", "missingKey"],
        )

        self.assertEqual(res["papers_verified"], 2)
        self.assertEqual(res["not_found"], ["missingKey"])
        # Only K1 hits LLM; K2 has evidence_source == 'neither' and skips LLM
        self.assertEqual(mock_llm.chat_json.call_count, 1)

        abs_res, empty_res = res["results"]
        self.assertEqual(abs_res["citekey"], "hasAbs2024")
        self.assertEqual(abs_res["evidence_source"], "abstract")
        self.assertIsNone(abs_res["quotes"][0]["page"])

        self.assertEqual(empty_res["citekey"], "emptyPaper2024")
        self.assertEqual(empty_res["evidence_source"], "neither")
        self.assertEqual(empty_res["stance"], "weak")
        self.assertEqual(empty_res["quotes"], [])

    def test_verify_citations_validates_inputs(self):
        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=MagicMock(),
            zotero_service=MagicMock(),
        )
        with self.assertRaises(ValueError):
            svc.verify_citations("   ", ["K1"])
        with self.assertRaises(ValueError):
            svc.verify_citations("Valid claim", ["", "  "])

    def test_verify_citations_isolates_paper_failure_surfaces_pdf_warning_and_raises_if_all_fail(
        self,
    ):
        for key, ck in (("KV1", "pdfWarn2024"), ("KV2", "failPaper2024")):
            self.obs.create_or_update_literature_note(
                {
                    "key": key,
                    "citekey": ck,
                    "title": f"Paper {key}",
                    "year": 2024,
                    "abstract": f"Abstract for {ck}.",
                }
            )
            self.idx.upsert_paper(
                {
                    "key": key,
                    "citekey": ck,
                    "title": f"Paper {key}",
                    "year": 2024,
                    "has_obsidian_note": True,
                }
            )

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.side_effect = [
            RuntimeError("corrupt PDF"),
            None,
        ]

        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(p) for p in items
        ]
        mock_llm.chat_json.side_effect = [
            {
                "stance": "supporting",
                "relevance_score": 4,
                "context_summary": "Verified from abstract fallback.",
                "quotes": [
                    {
                        "quote": "Abstract for pdfWarn2024.",
                        "page": None,
                        "source": "abstract",
                    }
                ],
            },
            ValueError("LLM invalid JSON"),
        ]

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        with self.assertLogs("app.services", level="WARNING") as cm:
            res = svc.verify_citations("Test claim", ["KV1", "KV2"])

        self.assertEqual(res["papers_verified"], 1)
        self.assertEqual(res["results"][0]["citekey"], "pdfWarn2024")
        self.assertEqual(res["results"][0]["evidence_source"], "abstract")
        self.assertEqual(len(res["warnings"]), 2)
        self.assertIn("corrupt PDF", res["warnings"][0])
        self.assertIn("LLM invalid JSON", res["warnings"][1])
        self.assertTrue(any("corrupt PDF" in line for line in cm.output))

        # When every paper fails LLM verification, raise rather than silently succeeding
        mock_zot.get_pdf_full_text.side_effect = [None, None]
        mock_llm.chat_json.side_effect = [
            RuntimeError("GenAI offline"),
            RuntimeError("GenAI offline"),
        ]
        with self.assertLogs("app.services.citation_service", level="WARNING"):
            with self.assertRaises(RuntimeError):
                svc.verify_citations("Test claim", ["KV1", "KV2"])


class TestCitationRouter(unittest.TestCase):
    def setUp(self):
        self.mock_service = MagicMock(spec=CitationService)
        app.dependency_overrides[get_citation_service] = lambda: self.mock_service
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_openapi_registers_citation_routes(self):
        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertIn("/api/citations/screen", paths)
        self.assertIn("/api/citations/verify", paths)

    def test_screen_endpoint_happy_path(self):
        self.mock_service.screen_citations.return_value = {
            "claim": "Digital literacy limits adoption.",
            "papers_screened": 120,
            "batches_run": 4,
            "candidates": [
                {
                    "key": "K1",
                    "citekey": "gumbi2023",
                    "title": "Gumbi Review",
                    "authors": ["Gumbi"],
                    "year": 2023,
                    "priority_score": 83.4,
                    "has_notes": True,
                    "score": 5,
                    "rationale": "Direct match.",
                }
            ],
        }
        resp = self.client.post(
            "/api/citations/screen",
            json={
                "claim": "  Digital literacy limits adoption.  ",
                "max_candidates": 15,
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["papers_screened"], 120)
        self.assertEqual(data["candidates"][0]["citekey"], "gumbi2023")
        self.mock_service.screen_citations.assert_called_once_with(
            claim="Digital literacy limits adoption.",
            max_candidates=15,
        )

    def test_verify_endpoint_happy_path(self):
        self.mock_service.verify_citations.return_value = {
            "claim": "Cost limits adoption.",
            "papers_verified": 1,
            "not_found": [],
            "results": [
                {
                    "key": "K2",
                    "citekey": "dibbern2024",
                    "title": "Dibbern Survey",
                    "authors": ["Dibbern"],
                    "year": 2024,
                    "has_notes": True,
                    "evidence_source": "my-notes",
                    "stance": "supporting",
                    "score": 5,
                    "context_summary": "Highlights high investment costs.",
                    "quotes": [
                        {
                            "quote": "Economic and financial resources stand out.",
                            "page": "p. 6",
                            "source": "my-notes",
                        }
                    ],
                }
            ],
        }
        resp = self.client.post(
            "/api/citations/verify",
            json={"claim": "Cost limits adoption.", "paper_keys": [" K2 ", "  "]},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["papers_verified"], 1)
        self.assertEqual(data["results"][0]["quotes"][0]["page"], "p. 6")
        self.mock_service.verify_citations.assert_called_once_with(
            claim="Cost limits adoption.",
            paper_keys=["K2"],
        )

    def test_validation_errors_return_422(self):
        r1 = self.client.post("/api/citations/screen", json={"claim": "   "})
        self.assertEqual(r1.status_code, 422)

        r2 = self.client.post(
            "/api/citations/verify",
            json={"claim": "Valid claim", "paper_keys": ["   ", ""]},
        )
        self.assertEqual(r2.status_code, 422)

    def test_error_mapping_for_upstream_failures(self):
        self.mock_service.screen_citations.side_effect = LLMUnavailableError(
            "Missing GENAI_API_KEY"
        )
        self.assertEqual(
            self.client.post(
                "/api/citations/screen", json={"claim": "Test"}
            ).status_code,
            503,
        )

        self.mock_service.screen_citations.side_effect = httpx2.ReadTimeout("timed out")
        self.assertEqual(
            self.client.post(
                "/api/citations/screen", json={"claim": "Test"}
            ).status_code,
            504,
        )

        self.mock_service.verify_citations.side_effect = LLMBadResponseError(
            "Invalid JSON"
        )
        self.assertEqual(
            self.client.post(
                "/api/citations/verify", json={"claim": "Test", "paper_keys": ["K1"]}
            ).status_code,
            502,
        )

        self.mock_service.verify_citations.side_effect = InvalidCitekeyError(
            "Invalid citekey: '../bad'"
        )
        self.assertEqual(
            self.client.post(
                "/api/citations/verify", json={"claim": "Test", "paper_keys": ["K1"]}
            ).status_code,
            400,
        )

        req = httpx2.Request(
            "POST", "https://genai.rcac.purdue.edu/api/chat/completions"
        )
        rate_resp = httpx2.Response(
            400,
            request=req,
            text='{"detail":"Rate limit exceeded. Please try again later."}',
        )
        self.mock_service.verify_citations.side_effect = httpx2.HTTPStatusError(
            "400 Bad Request", request=req, response=rate_resp
        )
        self.assertEqual(
            self.client.post(
                "/api/citations/verify", json={"claim": "Test", "paper_keys": ["K1"]}
            ).status_code,
            503,
        )

        # Generic internal RuntimeError is NOT misclassified as 503 and does not leak details
        self.mock_service.screen_citations.side_effect = RuntimeError("internal bug")
        err_client = TestClient(app, raise_server_exceptions=False)
        err_resp = err_client.post("/api/citations/screen", json={"claim": "Test"})
        self.assertEqual(err_resp.status_code, 500)
        self.assertNotIn("internal bug", err_resp.text)

    def test_get_citation_service_shares_llm_and_zotero_singletons(self):
        factories = (
            get_citation_service,
            get_llm_service,
            get_zotero_service,
            get_index_service,
            get_obsidian_service,
        )
        for fn in factories:
            fn.cache_clear()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                fake_llm = MagicMock()
                fake_zot = MagicMock()
                fake_idx = IndexService(Path(tmp) / "index.db")
                fake_obs = ObsidianService(Path(tmp) / "vault")

                with (
                    patch("app.dependencies.LLMService", return_value=fake_llm),
                    patch("app.dependencies.ZoteroService", return_value=fake_zot),
                    patch("app.dependencies.IndexService", return_value=fake_idx),
                    patch("app.dependencies.ObsidianService", return_value=fake_obs),
                ):
                    citation_svc = get_citation_service()
                    self.assertIs(citation_svc.llm, get_llm_service())
                    self.assertIs(citation_svc.llm, fake_llm)
                    self.assertIs(citation_svc._get_zotero(), get_zotero_service())
                    self.assertIs(citation_svc._get_zotero(), fake_zot)
                    self.assertEqual(citation_svc.model, CitationService.DEFAULT_MODEL)
        finally:
            for fn in factories:
                fn.cache_clear()


class TestClaimChecker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.obs = ObsidianService(self.root / "vault")
        self.idx = IndexService(self.root / "index.db")
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.pop(get_citation_service, None)
        self.tmp.cleanup()

    def _upsert_paper(self, key: str, citekey: str, *, status: str = "read") -> None:
        self.idx.upsert_papers(
            [
                {
                    "key": key,
                    "citekey": citekey,
                    "title": f"Title {citekey}",
                    "authors": ["Doe, J."],
                    "year": 2025,
                    "status": status,
                    "has_obsidian_note": True,
                }
            ]
        )

    def _write_note(self, citekey: str, personal_notes: str = "") -> None:
        note_dir = self.obs.lit_dir
        note_dir.mkdir(parents=True, exist_ok=True)
        body = f"> [!ABSTRACT]\n> Abstract for {citekey}.\n"
        if personal_notes:
            body += f"\n{ObsidianService.PERSONAL_NOTES_HEADER}\n{personal_notes}\n"
        (note_dir / f"@{citekey}.md").write_text(body, encoding="utf-8")

    def test_parse_signed_rating(self):
        self.assertEqual(CitationService._parse_signed_rating(3), 3)
        self.assertEqual(CitationService._parse_signed_rating(-2), -2)
        self.assertEqual(CitationService._parse_signed_rating(1.6), 2)
        self.assertEqual(CitationService._parse_signed_rating("+3"), 3)
        self.assertEqual(CitationService._parse_signed_rating("- 2/3"), -2)
        self.assertEqual(CitationService._parse_signed_rating(-5), -3)
        self.assertEqual(CitationService._parse_signed_rating(9), 3)
        self.assertEqual(CitationService._parse_signed_rating(True), 0)
        self.assertEqual(CitationService._parse_signed_rating("neutral"), 0)
        self.assertEqual(CitationService._parse_signed_rating(None), 0)

    def test_guardrails_unread_and_missing_pdf_never_call_llm(self):
        self._upsert_paper("READ1", "readPdfOk", status="read")
        self._upsert_paper("READ2", "readNoPdf", status="read")
        self._upsert_paper("UNREAD1", "unreadPaper", status="unread")
        self._write_note("readPdfOk", personal_notes="Key finding noted.")
        self._write_note("readNoPdf")
        self._write_note("unreadPaper")

        mock_zot = MagicMock()
        long_pdf = "[Page 1]\n" + ("Detailed empirical result. " * 30)
        mock_zot.get_pdf_full_text.side_effect = lambda key, max_chars=150_000: (
            long_pdf if key == "READ1" else "Short PDF"
        )
        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(i) for i in items
        ]
        mock_llm.chat_json.return_value = {
            "rating": 2,
            "reasoning": "Moderately supports the claim.",
            "excerpts": [],
        }

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        res = svc.check_claim("Test claim", ["READ1", "READ2", "UNREAD1", "MISSING"])

        self.assertEqual(res["papers_checked"], 1)
        self.assertEqual(res["not_found"], ["MISSING"])
        self.assertEqual(res["unread_rejected"], ["unreadPaper"])
        self.assertEqual(res["skipped_no_pdf"], ["readNoPdf"])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("readNoPdf", res["warnings"][0])
        self.assertEqual(mock_llm.chat_json.call_count, 1)
        # Unread paper never fetched from Zotero either
        checked_zot_keys = [
            c.args[0] for c in mock_zot.get_pdf_full_text.call_args_list
        ]
        self.assertNotIn("UNREAD1", checked_zot_keys)

    def test_sorting_labels_excerpts_cap_and_truncation(self):
        self._upsert_paper("C1", "contraPaper", status="read")
        self._upsert_paper("C2", "supportPaper", status="read")
        self._write_note("contraPaper")
        self._write_note("supportPaper", personal_notes="Direct evidence.")

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.side_effect = lambda key, max_chars=150_000: (
            ("x" * 150_000)
            if key == "C2"
            else ("[Page 1]\n" + ("Contra evidence text. " * 30))
        )
        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(i) for i in items
        ]

        many_excerpts = [
            {
                "quote": f"Excerpt {i} ([p. {i}](zotero://open-pdf/C2?page={i})) zotero://x",
                "page": str(i),
                "section": "Results",
                "source": "full-text" if i % 2 == 0 else "abstract",
                "relevance_note": f"Note {i}",
            }
            for i in range(1, 9)
        ]
        mock_llm.chat_json.side_effect = [
            {
                "rating": -2,
                "reasoning": "Conflicts with the claim.",
                "excerpts": [
                    {
                        "quote": "Contrary quote.",
                        "page": "Page 4",
                        "section": "Discussion",
                        "source": "my-notes",
                        "relevance_note": "Shows edge case.",
                    }
                ],
            },
            {
                "rating": 3,
                "reasoning": "Direct strong evidence.",
                "excerpts": many_excerpts,
            },
        ]

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        res = svc.check_claim("Claim X", ["C1", "C2"])

        self.assertEqual(res["papers_checked"], 2)
        self.assertEqual(
            [r["citekey"] for r in res["results"]], ["supportPaper", "contraPaper"]
        )
        top = res["results"][0]
        bottom = res["results"][1]
        self.assertEqual(top["rating"], 3)
        self.assertEqual(top["rating_label"], "Strongly Supports")
        self.assertTrue(top["pdf_truncated"])
        self.assertEqual(len(top["excerpts"]), 6)
        self.assertNotIn("zotero://", top["excerpts"][0]["quote"])
        self.assertEqual(top["excerpts"][0]["source"], "full-text")
        self.assertEqual(top["excerpts"][0]["page"], "p. 1")

        self.assertEqual(bottom["rating"], -2)
        self.assertEqual(bottom["rating_label"], "Moderately Contradicts")
        self.assertFalse(bottom["pdf_truncated"])
        self.assertEqual(bottom["excerpts"][0]["page"], "p. 4")
        self.assertEqual(bottom["excerpts"][0]["source"], "my-notes")

    def test_partial_failure_isolation_and_all_fail_raises(self):
        self._upsert_paper("F1", "okPaper", status="read")
        self._upsert_paper("F2", "failPaper", status="read")
        self._write_note("okPaper")
        self._write_note("failPaper")

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.return_value = "[Page 1]\n" + ("Valid text. " * 60)
        mock_llm = MagicMock()
        mock_llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
            fn(i) for i in items
        ]
        mock_llm.chat_json.side_effect = [
            {"rating": 1, "reasoning": "Weakly supports.", "excerpts": []},
            ValueError("Bad JSON"),
        ]

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        with self.assertLogs("app.services.citation_service", level="WARNING"):
            res = svc.check_claim("Claim Y", ["F1", "F2"])
        self.assertEqual(res["papers_checked"], 1)
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("failPaper", res["warnings"][0])

        mock_llm.chat_json.side_effect = [
            RuntimeError("GenAI offline"),
            RuntimeError("GenAI offline"),
        ]
        with self.assertLogs("app.services.citation_service", level="WARNING"):
            with self.assertRaises(RuntimeError):
                svc.check_claim("Claim Y", ["F1", "F2"])

    def test_check_claim_router_happy_validation_and_error_mapping(self):
        mock_svc = MagicMock()
        mock_svc.check_claim.return_value = {
            "claim": "Draft claim",
            "papers_checked": 1,
            "not_found": [],
            "unread_rejected": ["u1"],
            "skipped_no_pdf": [],
            "warnings": [],
            "results": [
                {
                    "key": "K1",
                    "citekey": "smith2025",
                    "title": "Study",
                    "authors": ["Smith, A."],
                    "year": 2025,
                    "has_notes": True,
                    "pdf_truncated": False,
                    "rating": 2,
                    "rating_label": "Moderately Supports",
                    "reasoning": "Matches conditions.",
                    "excerpts": [
                        {
                            "quote": "Exact text.",
                            "page": "p. 3",
                            "section": "Results",
                            "source": "full-text",
                            "relevance_note": "Direct finding.",
                        }
                    ],
                }
            ],
        }
        app.dependency_overrides[get_citation_service] = lambda: mock_svc

        ok = self.client.post(
            "/api/citations/check",
            json={"claim": "Draft claim", "paper_keys": ["K1"]},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["results"][0]["rating_label"], "Moderately Supports")

        # > 10 papers rejected by schema validation (422)
        too_many = self.client.post(
            "/api/citations/check",
            json={"claim": "Draft claim", "paper_keys": [f"K{i}" for i in range(11)]},
        )
        self.assertEqual(too_many.status_code, 422)

        # Empty claim rejected (422)
        empty_claim = self.client.post(
            "/api/citations/check",
            json={"claim": "   ", "paper_keys": ["K1"]},
        )
        self.assertEqual(empty_claim.status_code, 422)

        # LLMUnavailableError maps to 503 via centralized handler
        mock_svc.check_claim.side_effect = LLMUnavailableError("GenAI down")
        err = self.client.post(
            "/api/citations/check",
            json={"claim": "Draft claim", "paper_keys": ["K1"]},
        )
        self.assertEqual(err.status_code, 503)
