from datetime import date, datetime, timezone
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import httpx2

from app.atomic_io import atomic_write_text
from app.config import Settings
from app.exceptions import (
    LLMBadResponseError,
    LLMUnavailableError,
    ZoteroUnavailableError,
)
from app.services.scite_service import SciteService

from app.dependencies import (
    get_analysis_job_service,
    get_index_service,
    get_llm_service,
    get_obsidian_service,
    get_settings,
    get_sync_service,
    get_zotero_service,
)
from app.services.analysis_job_service import (
    AnalysisJobConflictError,
    AnalysisJobService,
)
from app.main import app
from app.services.index_service import (
    IndexService,
    extract_arxiv_id_from_text,
    normalize_arxiv_id,
    normalize_doi,
    normalize_title,
)
from app.services.llm_service import LLMService
from app.services.obsidian_service import ObsidianService
from app.services.scoring import calculate_priority_score, resolve_relevance_score
from app.services.sync_service import SyncService
from app.services.zotero_service import ZoteroService
from app.text_utils import sanitize_utf8


class TestZoteroAndObsidianAudit(unittest.TestCase):
    def test_extract_citekey_with_colons_and_dots(self):
        zot = ZoteroService.__new__(ZoteroService)
        ck = zot._extract_citekey({"extra": "Citation Key: Smith:2024.ai-v2"})
        self.assertEqual(ck, "Smith:2024.ai-v2")

    def test_tag_normalization_in_parse_item(self):
        zot = ZoteroService.__new__(ZoteroService)
        parsed = zot._parse_item(
            {
                "version": 1,
                "data": {
                    "key": "ABC123",
                    "title": "Test Paper",
                    "tags": [{"tag": "machine learning"}, {"tag": "  deep   vision "}],
                },
                "meta": {},
            }
        )
        self.assertEqual(parsed["tags"], ["machine-learning", "deep-vision"])

    def test_get_pdf_annotations_local_uses_paginated_annotation_query(self):
        zot = ZoteroService.__new__(ZoteroService)
        zot.is_local_available = True
        zot._get_pdf_attachments = MagicMock(return_value=[{"data": {"key": "PDF1"}}])
        zot._local_get_paginated = MagicMock(
            return_value=[
                {
                    "data": {
                        "key": "ANN1",
                        "itemType": "annotation",
                        "parentItem": "PDF1",
                        "annotationColor": "#ffd400",
                        "annotationPageLabel": "3",
                        "annotationText": "Key finding",
                    }
                },
                {
                    "data": {
                        "key": "ANN2",
                        "itemType": "annotation",
                        "parentItem": "PDF2",
                        "annotationColor": "#ffd400",
                        "annotationPageLabel": "1",
                        "annotationText": "Other paper finding",
                    }
                },
            ]
        )
        zot._get_children_raw = MagicMock(
            side_effect=AssertionError(
                "Should not call _get_children_raw in local mode"
            )
        )

        annots = zot.get_pdf_annotations("PAPER1")
        self.assertEqual(len(annots), 1)
        self.assertEqual(annots[0]["key"], "ANN1")
        self.assertEqual(annots[0]["category"], "finding")
        zot._local_get_paginated.assert_called_once_with(
            "items", {"itemType": "annotation"}
        )

    def test_get_pdf_annotations_cloud_uses_children(self):
        zot = ZoteroService.__new__(ZoteroService)
        zot.is_local_available = False
        zot._get_pdf_attachments = MagicMock(return_value=[{"data": {"key": "PDF1"}}])
        zot._get_children_raw = MagicMock(
            return_value=[
                {
                    "data": {
                        "key": "ANN1",
                        "itemType": "annotation",
                        "annotationColor": "#ffd400",
                        "annotationPageLabel": "3",
                        "annotationText": "Cloud finding",
                    }
                }
            ]
        )
        zot._local_get_paginated = MagicMock(
            side_effect=AssertionError(
                "Should not call _local_get_paginated in cloud mode"
            )
        )

        annots = zot.get_pdf_annotations("PAPER1")
        self.assertEqual(len(annots), 1)
        self.assertEqual(annots[0]["key"], "ANN1")
        zot._get_children_raw.assert_called_once_with("PDF1")

    def test_get_pdf_annotations_uses_prefetched_map_without_extra_queries(self):
        zot = ZoteroService.__new__(ZoteroService)
        zot.is_local_available = True
        zot._get_pdf_attachments = MagicMock(return_value=[{"data": {"key": "PDF1"}}])
        zot._local_get_paginated = MagicMock(
            side_effect=AssertionError(
                "Should not query annotations when map is provided"
            )
        )
        zot._get_children_raw = MagicMock(
            side_effect=AssertionError("Should not query children when map is provided")
        )

        prefetched = {
            "PDF1": [
                {
                    "data": {
                        "key": "ANN1",
                        "itemType": "annotation",
                        "parentItem": "PDF1",
                        "annotationColor": "#5fb236",
                        "annotationPageLabel": "2",
                        "annotationText": "Method highlight",
                    }
                }
            ]
        }
        annots = zot.get_pdf_annotations("PAPER1", annotations_by_pdf=prefetched)
        self.assertEqual(len(annots), 1)
        self.assertEqual(annots[0]["category"], "method")

    def test_sync_all_changes_prefetches_local_annotations_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = ObsidianService(root / "vault")
            idx = IndexService(root / "index.db")
            zot = MagicMock()
            scite = MagicMock()

            prefetched = {"PDF1": [], "PDF2": []}
            zot.get_changes_since.return_value = (
                [
                    {"key": "K1", "data": {"itemType": "journalArticle"}},
                    {"key": "K2", "data": {"itemType": "journalArticle"}},
                ],
                10,
            )
            zot.get_local_annotations_by_pdf.return_value = prefetched
            zot.get_paper_metadata.side_effect = lambda k: {
                "key": k,
                "citekey": f"ck_{k}",
                "title": f"Title {k}",
                "authors": [],
                "tags": [],
                "collections": [],
            }
            zot.get_pdf_annotations.return_value = []
            zot.get_collections.return_value = []
            zot.get_top_item_keys.return_value = {"K1", "K2"}

            sync = SyncService(
                zotero_service=zot,
                scite_service=scite,
                obsidian_service=obs,
                index_service=idx,
                state_path=root / ".sync_state.json",
            )
            res = sync.sync_all_changes()

            self.assertEqual(res["affected_papers"], 2)
            self.assertEqual(res["deleted_papers"], 0)
            zot.get_local_annotations_by_pdf.assert_called_once_with()
            self.assertEqual(zot.get_pdf_annotations.call_count, 2)
            for call in zot.get_pdf_annotations.call_args_list:
                self.assertIs(call.kwargs["annotations_by_pdf"], prefetched)

    def test_sync_all_changes_isolates_item_failure_saves_state_and_retries_failed_key(
        self,
    ):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = ObsidianService(root / "vault")
            idx = IndexService(root / "index.db")
            state_path = root / ".sync_state.json"

            zot = MagicMock()
            scite = MagicMock()
            scite.get_tallies.return_value = {
                "supporting": 0,
                "contrasting": 0,
                "mentioning": 0,
                "total": 0,
            }

            zot.get_changes_since.return_value = (
                [
                    {"key": "K1", "data": {"itemType": "journalArticle"}},
                    {"key": "K2", "data": {"itemType": "journalArticle"}},
                ],
                15,
            )
            zot.get_top_item_keys.return_value = {"K1", "K2"}
            zot.get_local_annotations_by_pdf.return_value = {}
            zot.get_collections.return_value = []

            fail_k1 = True

            def fake_metadata(k: str):
                if k == "K1" and fail_k1:
                    raise RuntimeError("Zotero timeout on K1")
                return {
                    "key": k,
                    "citekey": f"ck_{k}",
                    "title": f"Paper {k}",
                    "authors": [],
                    "tags": [],
                    "collections": [],
                }

            zot.get_paper_metadata.side_effect = fake_metadata
            zot.get_pdf_annotations.return_value = []

            sync = SyncService(
                zotero_service=zot,
                scite_service=scite,
                obsidian_service=obs,
                index_service=idx,
                state_path=state_path,
            )
            first = sync.sync_all_changes()

            self.assertEqual(first["affected_papers"], 2)
            self.assertEqual([r["key"] for r in first["results"]], ["K2"])
            self.assertEqual(len(first["errors"]), 1)
            self.assertEqual(first["errors"][0]["key"], "K1")
            self.assertIn("Zotero timeout on K1", first["errors"][0]["error"])

            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["last_library_version"], 15)
            self.assertEqual(saved["failed_keys"], ["K1"])

            # Next delta sync has no new changes, yet retries K1 and clears failed_keys
            fail_k1 = False
            zot.get_changes_since.return_value = ([], 16)
            second = sync.sync_all_changes()

            self.assertEqual(second["affected_papers"], 1)
            self.assertEqual([r["key"] for r in second["results"]], ["K1"])
            self.assertEqual(second["errors"], [])
            saved_after = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_after["last_library_version"], 16)
            self.assertNotIn("failed_keys", saved_after)

    def test_obsidian_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            obs = ObsidianService(tmp)
            with self.assertRaises(ValueError):
                obs.get_literature_note("../secret")
            with self.assertRaises(ValueError):
                obs.get_literature_note("foo/bar")

    def test_citekey_collision_disambiguated(self):
        with tempfile.TemporaryDirectory() as tmp:
            obs = ObsidianService(tmp)
            p1 = {"key": "KEY1", "citekey": "smith2024", "title": "Paper 1"}
            p2 = {"key": "KEY2", "citekey": "smith2024", "title": "Paper 2"}

            path1 = obs.create_or_update_literature_note(p1)
            path2 = obs.create_or_update_literature_note(p2)

            self.assertEqual(path1.name, "@smith2024.md")
            self.assertEqual(path2.name, "@smith2024_KEY2.md")
            # Caller dict must not be mutated as a side effect
            self.assertEqual(p2["citekey"], "smith2024")
            self.assertEqual(obs.resolve_citekey(p2), "smith2024_KEY2")
            note2 = obs.get_literature_note("smith2024_KEY2")
            self.assertIsNotNone(note2)
            assert note2 is not None
            self.assertEqual(note2["metadata"]["citekey"], "smith2024_KEY2")

    def test_citekey_with_colon_uses_safe_filename_and_preserves_frontmatter(self):
        with tempfile.TemporaryDirectory() as tmp:
            obs = ObsidianService(tmp)
            paper = {"key": "K1", "citekey": "Smith:2024", "title": "Colon Paper"}
            path = obs.create_or_update_literature_note(paper)

            self.assertEqual(path.name, "@Smith-2024.md")
            note = obs.get_literature_note("Smith:2024")
            self.assertIsNotNone(note)
            assert note is not None
            self.assertEqual(note["metadata"]["citekey"], "Smith:2024")

            for bad_ck in ("foo*bar", "foo?bar", "foo<bar"):
                with self.assertRaises(ValueError):
                    obs.get_literature_note(bad_ck)

    def test_legacy_note_collision_protected_and_matching_paper_backfills_zotero_key(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            obs = ObsidianService(tmp)
            obs.ensure_directories()
            legacy_path = obs.lit_dir / "@smith2024.md"
            legacy_path.write_text(
                "---\n"
                "citekey: smith2024\n"
                "title: Original Paper\n"
                "doi: 10.1000/orig\n"
                "---\n\n"
                "## 📝 My Personal Reading Notes\n"
                "Important legacy note.\n",
                encoding="utf-8",
            )

            different = {
                "key": "KEY2",
                "citekey": "smith2024",
                "title": "Different Paper",
                "doi": "10.1000/other",
            }
            self.assertEqual(obs.resolve_citekey(different), "smith2024_KEY2")
            p2_path = obs.create_or_update_literature_note(different)
            self.assertEqual(p2_path.name, "@smith2024_KEY2.md")
            self.assertIn(
                "Important legacy note.", legacy_path.read_text(encoding="utf-8")
            )

            matching = {
                "key": "KEY1",
                "citekey": "smith2024",
                "title": "Original Paper",
                "doi": "https://doi.org/10.1000/ORIG",
            }
            self.assertEqual(obs.resolve_citekey(matching), "smith2024")
            obs.create_or_update_literature_note(matching)
            loaded = obs.get_literature_note("smith2024")
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded["metadata"]["zotero_key"], "KEY1")

    def test_sync_and_analyze_disambiguate_before_reading_existing_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = ObsidianService(root / "vault")
            idx = IndexService(root / "index.db")

            obs.create_or_update_literature_note(
                {
                    "key": "KEY1",
                    "citekey": "smith2024",
                    "title": "First Paper",
                    "year": 2024,
                    "doi": "10.1000/first",
                },
                scite_metrics={
                    "supporting": 5,
                    "contrasting": 0,
                    "mentioning": 45,
                    "total": 50,
                },
                llm_insights={
                    "method_of_study": "RCT",
                    "key_findings": ["Finding 1"],
                    "limitations": [],
                },
                priority_scores={
                    "relevance_score": 40.0,
                    "priority_score": 85.0,
                    "manual_bonus": 15.0,
                },
            )

            zot = MagicMock()
            zot.get_paper_metadata.return_value = {
                "key": "KEY2",
                "citekey": "smith2024",
                "title": "Second Paper",
                "authors": ["Smith"],
                "year": 2024,
                "doi": "10.1000/second",
                "abstract": "Second paper abstract.",
                "tags": [],
                "collections": [],
            }
            zot.get_pdf_annotations.return_value = []
            zot.get_pdf_full_text.return_value = None

            scite = MagicMock()
            scite.get_tallies.return_value = {
                "supporting": 0,
                "contrasting": 0,
                "mentioning": 1,
                "total": 1,
            }

            sync = SyncService(
                zotero_service=zot,
                scite_service=scite,
                obsidian_service=obs,
                index_service=idx,
                state_path=root / ".sync_state.json",
            )
            sync_res = sync.sync_paper("KEY2", force=True)
            self.assertEqual(sync_res["citekey"], "smith2024_KEY2")
            self.assertEqual(sync_res["status"], "created")

            note2 = obs.get_literature_note("smith2024_KEY2")
            self.assertIsNotNone(note2)
            assert note2 is not None
            self.assertEqual(note2["metadata"]["manual_bonus"], 0.0)
            self.assertEqual(note2["metadata"]["scite_total_citations"], 1)

            mock_llm = MagicMock()
            mock_llm.analyze_paper_content.return_value = {
                "relevance_score": 30.0,
                "matched_focus": "Topic",
                "rationale": "Relevant",
                "method_of_study": "Survey",
                "key_findings": ["Finding 2"],
                "limitations": [],
            }
            mock_llm.calculate_priority_score.side_effect = (
                LLMService.calculate_priority_score
            )
            analyze_res = sync.analyze_paper(
                "KEY2", llm=mock_llm, research_focuses=[{"title": "Topic"}], force=False
            )
            self.assertEqual(analyze_res["status"], "analyzed")
            self.assertEqual(analyze_res["citekey"], "smith2024_KEY2")
            mock_llm.analyze_paper_content.assert_called_once()

    def test_rebuild_from_sources_matches_obsidian_ownership_regardless_of_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = ObsidianService(root / "vault")
            idx = IndexService(root / "index.db")

            obs.create_or_update_literature_note(
                {
                    "key": "KEY2",
                    "citekey": "smith2024",
                    "title": "Paper 2",
                    "year": 2024,
                }
            )

            zot = MagicMock()
            zot.get_read_papers.return_value = [
                {
                    "key": "KEY1",
                    "citekey": "smith2024",
                    "title": "Paper 1",
                    "authors": [],
                    "tags": [],
                    "collections": [],
                },
                {
                    "key": "KEY2",
                    "citekey": "smith2024",
                    "title": "Paper 2",
                    "authors": [],
                    "tags": [],
                    "collections": [],
                },
            ]
            zot.get_collections.return_value = []

            idx.rebuild_from_sources(zot, obs)
            p1 = idx.get_paper_by_key("KEY1")
            p2 = idx.get_paper_by_key("KEY2")
            self.assertIsNotNone(p1)
            self.assertIsNotNone(p2)
            assert p1 is not None and p2 is not None
            self.assertEqual(p2["citekey"], "smith2024")
            self.assertTrue(p2["has_obsidian_note"])
            self.assertEqual(p1["citekey"], "smith2024_KEY1")
            self.assertFalse(p1["has_obsidian_note"])

    def test_bonus_update_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            obs = ObsidianService(tmp)
            paper = {"key": "K1", "citekey": "doe2024", "title": "Paper", "year": 2024}
            scores = LLMService.calculate_priority_score(
                relevance_score=40.0, total_citations=9, year=2024, manual_bonus=0.0
            )
            obs.create_or_update_literature_note(
                paper,
                scite_metrics={
                    "supporting": 1,
                    "contrasting": 0,
                    "mentioning": 1,
                    "total": 9,
                },
                llm_insights={
                    "method_of_study": "Survey",
                    "key_findings": [],
                    "limitations": [],
                },
                priority_scores=scores,
            )
            updated = obs.update_bonus("doe2024", 5.0)
            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertEqual(updated["manual_bonus"], 5.0)
            self.assertEqual(
                updated["priority_score"], round(scores["priority_score"] + 5.0, 1)
            )

    def test_resolve_relevance_score_uses_llm_analyzed_at_year(self):
        # Paper from 2022 analyzed in 2024 had age=2 (recency=10.0) when scored,
        # even if current year makes age > 3 (recency=5.0).
        base_2024 = calculate_priority_score(
            40.0, total_citations=9, year=2022, manual_bonus=5.0, reference_year=2024
        )
        for analyzed_at in ("2024-06-01", date(2024, 6, 1)):
            legacy_meta = {
                "llm_analyzed": True,
                "llm_analyzed_at": analyzed_at,
                "priority_score": base_2024["priority_score"],
                "scite_total_citations": 9,
                "year": 2022,
                "manual_bonus": 5.0,
            }
            self.assertEqual(resolve_relevance_score(legacy_meta), 40.0)

    def test_refresh_citations_delegates_to_obsidian_and_refreshes_nodoi_recency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = ObsidianService(root / "vault")
            idx = IndexService(root / "index.db")
            current_year = datetime.now(timezone.utc).year
            old_year = current_year - 4  # recency_score == 5.0 now

            # 1) Paper with DOI whose citation count increases (0 -> 99 => +23.0)
            obs.create_or_update_literature_note(
                {
                    "key": "K1",
                    "citekey": "withdoi2024",
                    "title": "DOI Paper",
                    "year": current_year,
                    "doi": "10.1000/doi1",
                },
                scite_metrics={
                    "supporting": 0,
                    "contrasting": 0,
                    "mentioning": 0,
                    "total": 0,
                },
                llm_insights={
                    "method_of_study": "RCT",
                    "key_findings": ["F1"],
                    "limitations": [],
                },
                priority_scores={
                    "relevance_score": 40.0,
                    "priority_score": 55.0,
                    "manual_bonus": 0.0,
                },
            )
            # 2) Paper without DOI whose stored priority_score has stale recency (15.0 instead of 5.0)
            obs.create_or_update_literature_note(
                {
                    "key": "K2",
                    "citekey": "nodoi_old",
                    "title": "No DOI Paper",
                    "year": old_year,
                    "doi": None,
                },
                scite_metrics={
                    "supporting": 0,
                    "contrasting": 0,
                    "mentioning": 0,
                    "total": 0,
                },
                llm_insights={
                    "method_of_study": "Survey",
                    "key_findings": ["F2"],
                    "limitations": [],
                },
                priority_scores={
                    "relevance_score": 30.0,
                    "priority_score": 45.0,
                    "manual_bonus": 0.0,
                },
            )
            idx.upsert_papers(
                [
                    {
                        "key": "K1",
                        "citekey": "withdoi2024",
                        "title": "DOI Paper",
                        "year": current_year,
                        "doi": "10.1000/doi1",
                        "has_obsidian_note": True,
                        "relevance_score": 40.0,
                        "priority_score": 55.0,
                    },
                    {
                        "key": "K2",
                        "citekey": "nodoi_old",
                        "title": "No DOI Paper",
                        "year": old_year,
                        "doi": None,
                        "has_obsidian_note": True,
                        "relevance_score": 30.0,
                        "priority_score": 45.0,
                    },
                ]
            )

            scite = MagicMock()
            scite.get_tallies.return_value = {
                "supporting": 10,
                "contrasting": 0,
                "mentioning": 89,
                "total": 99,
            }
            sync = SyncService(
                zotero_service=MagicMock(),
                scite_service=scite,
                obsidian_service=obs,
                index_service=idx,
                state_path=root / ".sync_state.json",
            )
            res = sync.refresh_citations()

            self.assertEqual(res, {"checked": 1, "updated": 2})
            scite.get_tallies.assert_called_once_with("10.1000/doi1")

            doi_row = idx.get_paper_by_citekey("withdoi2024")
            nodoi_row = idx.get_paper_by_citekey("nodoi_old")
            assert doi_row is not None and nodoi_row is not None
            self.assertEqual(doi_row["scite_total_citations"], 99)
            self.assertEqual(doi_row["priority_score"], 78.0)
            self.assertEqual(nodoi_row["priority_score"], 35.0)

    def test_get_read_papers_uses_top_endpoints_without_item_type_filter(self):
        zot = ZoteroService.__new__(ZoteroService)
        zot.is_local_available = True
        zot.cloud_client = None

        raw_sample = [
            {
                "version": 1,
                "data": {
                    "key": "P1",
                    "itemType": "journalArticle",
                    "title": "Main Paper",
                },
                "meta": {},
            },
            {
                "version": 1,
                "data": {
                    "key": "A1",
                    "itemType": "attachment",
                    "title": "Standalone PDF",
                },
                "meta": {},
            },
            {
                "version": 1,
                "data": {"key": "N1", "itemType": "note", "title": "Standalone Note"},
                "meta": {},
            },
            {
                "version": 1,
                "data": {"key": "AN1", "itemType": "annotation", "title": "Annotation"},
                "meta": {},
            },
        ]
        zot._local_get_paginated = MagicMock(return_value=raw_sample)

        # Local library query
        papers = zot.get_read_papers(tag="ml", limit=50)
        self.assertEqual([p["key"] for p in papers], ["P1"])
        zot._local_get_paginated.assert_called_once_with(
            "items/top", {"tag": "ml"}, max_items=50
        )

        # Local collection query forwards tag and hits collections/<key>/items/top
        zot._local_get_paginated.reset_mock()
        papers = zot.get_read_papers(collection_key="COL1", tag="ml", limit=25)
        self.assertEqual([p["key"] for p in papers], ["P1"])
        zot._local_get_paginated.assert_called_once_with(
            "collections/COL1/items/top", {"tag": "ml"}, max_items=25
        )

        # Cloud mode: library (limit <= 100 and limit > 100) + collection
        zot.is_local_available = False
        cloud = MagicMock()
        cloud.top.return_value = [raw_sample[0]]
        cloud.collection_items_top.return_value = [raw_sample[0]]
        cloud.everything.side_effect = lambda res: res
        zot.cloud_client = cloud

        papers = zot.get_read_papers(tag="ml", limit=50)
        self.assertEqual([p["key"] for p in papers], ["P1"])
        cloud.top.assert_called_once_with(limit=50, tag="ml")
        cloud.items.assert_not_called()

        cloud.top.reset_mock()
        papers = zot.get_read_papers(tag="ml", limit=250)
        self.assertEqual([p["key"] for p in papers], ["P1"])
        cloud.top.assert_called_once_with(tag="ml")
        cloud.everything.assert_called_once()

        papers = zot.get_read_papers(collection_key="COL1", tag="ml", limit=25)
        self.assertEqual([p["key"] for p in papers], ["P1"])
        cloud.collection_items_top.assert_called_once_with("COL1", limit=25, tag="ml")
        cloud.collection_items.assert_not_called()

    def test_analyze_library_uses_get_read_papers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zot = MagicMock()
            zot.get_read_papers.return_value = [{"key": "K1"}, {"key": "K2"}]
            zot._get_items_raw.side_effect = AssertionError(
                "Should not call private _get_items_raw"
            )
            zot.get_local_annotations_by_pdf.return_value = {}

            sync = SyncService(
                zotero_service=zot,
                scite_service=MagicMock(),
                obsidian_service=ObsidianService(root / "vault"),
                index_service=IndexService(root / "index.db"),
                state_path=root / ".sync_state.json",
            )
            analyzed_keys: list[str] = []

            def fake_analyze_paper(paper_key: str, **kwargs):
                analyzed_keys.append(paper_key)
                return {"key": paper_key, "status": "analyzed"}

            sync.analyze_paper = fake_analyze_paper  # type: ignore[method-assign]
            llm = MagicMock()
            llm.run_parallel.side_effect = lambda items, fn, max_workers=10: [
                fn(item) for item in items
            ]

            results = sync.analyze_library(
                llm=llm, research_focuses=[{"title": "AI"}], force=False
            )

            zot.get_read_papers.assert_called_once_with(limit=10000)
            self.assertEqual(analyzed_keys, ["K1", "K2"])
            self.assertEqual([r["key"] for r in results], ["K1", "K2"])

    def test_get_top_item_keys_local_and_cloud(self):
        zot = ZoteroService.__new__(ZoteroService)
        zot.is_local_available = True
        zot.cloud_client = None
        zot._local_get = MagicMock(return_value={"K1": 5, "K2": 9})

        local_keys = zot.get_top_item_keys()
        self.assertEqual(local_keys, {"K1", "K2"})
        zot._local_get.assert_called_once_with(
            "items/top", params={"format": "versions"}
        )

        zot.is_local_available = False
        cloud = MagicMock()
        cloud.top.return_value = {"C1": 3, "C2": 8}
        zot.cloud_client = cloud

        cloud_keys = zot.get_top_item_keys()
        self.assertEqual(cloud_keys, {"C1", "C2"})
        cloud.top.assert_called_once_with(format="versions")

    def test_sync_all_changes_and_rebuild_prune_deleted_papers_without_deleting_obsidian_notes(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = ObsidianService(root / "vault")
            idx = IndexService(root / "index.db")

            idx.upsert_papers(
                [
                    {
                        "key": "K1",
                        "citekey": "keep2024",
                        "title": "Kept Paper",
                        "year": 2024,
                    },
                    {
                        "key": "K2",
                        "citekey": "deleted2024",
                        "title": "Deleted Paper",
                        "year": 2024,
                        "has_obsidian_note": True,
                    },
                ]
            )
            obs.ensure_directories()
            deleted_note_path = obs.lit_dir / "@deleted2024.md"
            deleted_note_path.write_text(
                "---\n"
                "zotero_key: K2\n"
                "citekey: deleted2024\n"
                "title: Deleted Paper\n"
                "---\n\n"
                "## 📝 My Personal Reading Notes\n"
                "Keep these notes safe on disk.\n",
                encoding="utf-8",
            )

            zot = MagicMock()
            zot.get_changes_since.return_value = ([], 20)
            zot.get_top_item_keys.return_value = {"K1"}
            zot.get_collections.return_value = []

            sync = SyncService(
                zotero_service=zot,
                scite_service=MagicMock(),
                obsidian_service=obs,
                index_service=idx,
                state_path=root / ".sync_state.json",
            )
            res = sync.sync_all_changes()

            self.assertEqual(res["deleted_papers"], 1)
            self.assertIsNotNone(idx.get_paper_by_key("K1"))
            self.assertIsNone(idx.get_paper_by_key("K2"))
            zot.get_collections.assert_called_once_with()
            self.assertTrue(deleted_note_path.exists())
            self.assertIn(
                "Keep these notes safe on disk.",
                deleted_note_path.read_text(encoding="utf-8"),
            )

            # Full index rebuild also prunes papers absent from Zotero
            idx.upsert_paper(
                {
                    "key": "K_STALE",
                    "citekey": "stale2024",
                    "title": "Stale Paper",
                    "year": 2024,
                }
            )
            zot.get_read_papers.return_value = [
                {
                    "key": "K1",
                    "citekey": "keep2024",
                    "title": "Kept Paper",
                    "year": 2024,
                    "authors": [],
                    "tags": [],
                    "collections": [],
                }
            ]
            count = idx.rebuild_from_sources(zot, obs)
            self.assertEqual(count, 1)
            self.assertIsNotNone(idx.get_paper_by_key("K1"))
            self.assertIsNone(idx.get_paper_by_key("K_STALE"))

    def test_atomic_write_text_replaces_atomically_and_cleans_up_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "nested" / "state.json"

            atomic_write_text(target, '{"v": 1}\n')
            self.assertEqual(target.read_text(encoding="utf-8"), '{"v": 1}\n')
            self.assertEqual([p.name for p in target.parent.iterdir()], ["state.json"])

            with patch("app.atomic_io.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    atomic_write_text(target, '{"v": 2}\n')

            # Original content preserved and temp file cleaned up
            self.assertEqual(target.read_text(encoding="utf-8"), '{"v": 1}\n')
            self.assertEqual([p.name for p in target.parent.iterdir()], ["state.json"])

    def test_obsidian_concurrent_bonus_and_status_updates_do_not_clobber(self):
        with tempfile.TemporaryDirectory() as tmp:
            obs = ObsidianService(tmp)
            obs.create_or_update_literature_note(
                {"key": "K1", "citekey": "race2024", "title": "Race Test", "year": 2024}
            )
            note_path = obs.lit_dir / "@race2024.md"
            note_path.write_text(
                note_path.read_text(encoding="utf-8").replace(
                    "<!-- You can write your personal thoughts, meeting notes, or project ideas here.\n"
                    "     The sync script will NEVER overwrite this section when updating! -->",
                    "Keep this handwritten paragraph safe.",
                ),
                encoding="utf-8",
            )

            errors: list[BaseException] = []

            def bonus_worker():
                try:
                    for i in range(20):
                        obs.update_bonus("race2024", float(i + 1))
                except BaseException as exc:
                    errors.append(exc)

            def status_worker():
                try:
                    for i in range(20):
                        obs.update_status("race2024", "read" if i < 19 else "unread")
                except BaseException as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=bonus_worker)
            t2 = threading.Thread(target=status_worker)
            t1.start()
            t2.start()
            t1.join()
            t2.join()

            self.assertEqual(errors, [])
            note = obs.get_literature_note("race2024")
            self.assertIsNotNone(note)
            assert note is not None
            self.assertEqual(note["metadata"]["manual_bonus"], 20.0)
            self.assertEqual(note["metadata"]["status"], "unread")
            self.assertEqual(note["metadata"]["status_override"], "unread")
            self.assertIn("Keep this handwritten paragraph safe.", note["content"])
            self.assertEqual(
                [p.name for p in obs.lit_dir.iterdir()],
                ["@race2024.md"],
            )


class TestIndexAndRouters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.obs = ObsidianService(self.root / "vault")
        self.idx = IndexService(self.root / "index.db")

        self.idx.upsert_papers(
            [
                {
                    "key": "P1",
                    "citekey": "alpha2024",
                    "title": "Alpha Paper",
                    "authors": ["Alice"],
                    "year": 2024,
                    "tags": ["machine-learning"],
                    "collections": ["COL1"],
                    "has_obsidian_note": False,
                    "status": "unread",
                    "relevance_score": 30.0,
                    "priority_score": 45.0,
                    "manual_bonus": 0.0,
                }
            ]
        )

        app.dependency_overrides[get_obsidian_service] = lambda: self.obs
        app.dependency_overrides[get_index_service] = lambda: self.idx
        app.dependency_overrides[get_zotero_service] = lambda: MagicMock()
        app.dependency_overrides[get_sync_service] = lambda: MagicMock(spec=SyncService)
        app.dependency_overrides[get_llm_service] = lambda: LLMService(
            api_key="test-key"
        )
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.tmp.cleanup()

    def test_sql_json_each_filtering(self):
        rows = self.idx.list_papers(
            collection_key="COL1", tag="machine-learning", status="unread"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["citekey"], "alpha2024")

        empty = self.idx.list_papers(tag="other-tag")
        self.assertEqual(empty, [])

    def test_bonus_and_status_on_paper_without_obsidian_note(self):
        resp = self.client.patch(
            "/api/papers/alpha2024/bonus", json={"manual_bonus": 5.0}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["manual_bonus"], 5.0)

        resp2 = self.client.patch(
            "/api/papers/alpha2024/status", json={"status": "read"}
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()["status"], "read")

        note = self.obs.get_literature_note("alpha2024")
        self.assertIsNotNone(note)
        assert note is not None
        self.assertEqual(note["metadata"]["zotero_key"], "P1")
        self.assertEqual(note["metadata"]["manual_bonus"], 5.0)
        self.assertEqual(note["metadata"]["status"], "read")
        self.assertEqual(note["metadata"]["status_override"], "read")

        row = self.idx.get_paper_by_citekey("alpha2024")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertTrue(row["has_obsidian_note"])
        self.assertEqual(row["manual_bonus"], 5.0)
        self.assertEqual(row["status"], "read")

    def test_triage_on_noteless_paper_persists_across_sync_analyze_and_rebuild(self):
        self.client.patch("/api/papers/alpha2024/bonus", json={"manual_bonus": 10.0})
        self.client.patch("/api/papers/alpha2024/status", json={"status": "read"})

        paper_meta = {
            "key": "P1",
            "citekey": "alpha2024",
            "title": "Alpha Paper",
            "authors": ["Alice"],
            "year": 2024,
            "doi": None,
            "abstract": "Alpha abstract.",
            "tags": ["machine-learning"],
            "collections": ["COL1"],
        }
        zot = MagicMock()
        zot.get_paper_metadata.return_value = paper_meta
        zot.get_pdf_annotations.return_value = []
        zot.get_pdf_full_text.return_value = None
        zot.get_read_papers.return_value = [paper_meta]
        zot.get_collections.return_value = []

        scite = MagicMock()
        scite.get_tallies.return_value = {
            "supporting": 0,
            "contrasting": 0,
            "mentioning": 0,
            "total": 0,
        }

        sync = SyncService(
            zotero_service=zot,
            scite_service=scite,
            obsidian_service=self.obs,
            index_service=self.idx,
            state_path=self.root / ".sync_state.json",
        )

        # 1. Incremental sync with 0 highlights (skipped_unread) must keep triage data
        sync_res = sync.sync_paper("P1", force=False)
        self.assertEqual(sync_res["status"], "skipped_unread")
        row = self.idx.get_paper_by_citekey("alpha2024")
        assert row is not None
        self.assertEqual(row["manual_bonus"], 10.0)
        self.assertEqual(row["status"], "read")

        # 2. LLM analysis must preserve manual_bonus and status_override
        mock_llm = MagicMock()
        mock_llm.analyze_paper_content.return_value = {
            "relevance_score": 40.0,
            "matched_focus": "Topic",
            "rationale": "Relevant",
            "method_of_study": "Survey",
            "key_findings": ["Finding"],
            "limitations": [],
        }
        mock_llm.calculate_priority_score.side_effect = (
            LLMService.calculate_priority_score
        )
        sync.analyze_paper(
            "P1", llm=mock_llm, research_focuses=[{"title": "Topic"}], force=False
        )
        row = self.idx.get_paper_by_citekey("alpha2024")
        assert row is not None
        self.assertEqual(row["manual_bonus"], 10.0)
        self.assertEqual(row["status"], "read")

        # 3. Full SQLite rebuild from Zotero + Obsidian must preserve triage data
        self.idx.rebuild_from_sources(zot, self.obs)
        row = self.idx.get_paper_by_citekey("alpha2024")
        assert row is not None
        self.assertTrue(row["has_obsidian_note"])
        self.assertEqual(row["manual_bonus"], 10.0)
        self.assertEqual(row["status"], "read")

    def test_path_traversal_returns_400(self):
        resp = self.client.patch("/api/papers/..secret/status", json={"status": "read"})
        self.assertEqual(resp.status_code, 400)

    def test_normalizers_doi_arxiv_and_title(self):
        self.assertEqual(
            normalize_doi("https://dx.doi.org/10.1109/CVPR.2024.0001."),
            "10.1109/cvpr.2024.0001",
        )
        self.assertEqual(
            normalize_doi("doi: 10.48550/arXiv.2401.12345v2"),
            "10.48550/arxiv.2401.12345v2",
        )
        self.assertIsNone(normalize_doi("not-a-doi"))

        self.assertEqual(
            normalize_arxiv_id("https://arxiv.org/pdf/2401.12345v3.pdf"),
            "2401.12345",
        )
        self.assertEqual(normalize_arxiv_id("arXiv:hep-th/9901001v1"), "hep-th/9901001")
        self.assertEqual(
            extract_arxiv_id_from_text("10.48550/arXiv.2305.00001v2"),
            "2305.00001",
        )
        self.assertEqual(
            extract_arxiv_id_from_text("See https://arxiv.org/abs/2305.00002v1"),
            "2305.00002",
        )
        self.assertEqual(
            normalize_title("  Deep Learning: A Survey (2024)! "),
            "deep learning a survey 2024",
        )

    def test_lookup_paper_finds_arxiv_via_doi_url_archive_id_and_extra(self):
        self.idx.upsert_papers(
            [
                {
                    "key": "A1",
                    "citekey": "arxiv_doi",
                    "title": "Paper via ArXiv DOI",
                    "doi": "10.48550/arXiv.2401.00001",
                },
                {
                    "key": "A2",
                    "citekey": "arxiv_url",
                    "title": "Paper via ArXiv URL",
                    "doi": "10.1109/CONF.2024.12345",
                    "url": "https://arxiv.org/abs/2401.00002v2",
                },
                {
                    "key": "A3",
                    "citekey": "arxiv_archive",
                    "title": "Paper via Archive ID",
                    "archive_id": "arXiv:2401.00003",
                },
                {
                    "key": "A4",
                    "citekey": "arxiv_extra",
                    "title": "Paper via Extra Field",
                    "extra": "arXiv:2401.00004 [cs.CV]\nCitation Key: arxiv_extra",
                },
            ]
        )

        for idx_num, expected_ck in (
            ("2401.00001", "arxiv_doi"),
            ("2401.00002", "arxiv_url"),
            ("2401.00003", "arxiv_archive"),
            ("2401.00004", "arxiv_extra"),
        ):
            res = self.idx.lookup_paper(arxiv_id=idx_num)
            self.assertTrue(res["found"])
            self.assertEqual(res["match_type"], "arxiv")
            self.assertEqual(res["paper"]["citekey"], expected_ck)

        # Router checks: /ping and /lookup via pasted URL, DOI, and title
        ping = self.client.get("/api/papers/ping")
        self.assertEqual(ping.status_code, 200)
        self.assertEqual(ping.json()["paper_count"], 5)

        by_url = self.client.post(
            "/api/papers/lookup",
            json={"query": "https://arxiv.org/pdf/2401.00002v3.pdf"},
        )
        self.assertEqual(by_url.status_code, 200)
        self.assertEqual(by_url.json()["match_type"], "arxiv")
        self.assertEqual(by_url.json()["paper"]["citekey"], "arxiv_url")

        by_doi = self.client.post(
            "/api/papers/lookup",
            json={"doi": "https://doi.org/10.1109/conf.2024.12345"},
        )
        self.assertEqual(by_doi.status_code, 200)
        self.assertEqual(by_doi.json()["match_type"], "doi")
        self.assertEqual(by_doi.json()["paper"]["citekey"], "arxiv_url")

        by_title = self.client.post(
            "/api/papers/lookup",
            json={"title": "Paper via Extra Field!"},
        )
        self.assertEqual(by_title.status_code, 200)
        self.assertEqual(by_title.json()["match_type"], "title")
        self.assertEqual(by_title.json()["paper"]["citekey"], "arxiv_extra")

    def test_index_migration_backfills_arxiv_id_normalized(self):
        legacy_db = self.root / "legacy.db"
        with sqlite3.connect(legacy_db) as conn:
            conn.execute(
                """
                CREATE TABLE papers (
                    key TEXT PRIMARY KEY,
                    version INTEGER,
                    citekey TEXT NOT NULL,
                    title TEXT NOT NULL,
                    authors_json TEXT NOT NULL DEFAULT '[]',
                    author_short TEXT,
                    year INTEGER,
                    doi TEXT,
                    doi_normalized TEXT,
                    publication TEXT,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    collections_json TEXT NOT NULL DEFAULT '[]',
                    has_obsidian_note INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'unread',
                    relevance_score REAL NOT NULL DEFAULT 0.0,
                    priority_score REAL NOT NULL DEFAULT 0.0,
                    manual_bonus REAL NOT NULL DEFAULT 0.0,
                    llm_analyzed INTEGER NOT NULL DEFAULT 0,
                    llm_analyzed_at TEXT,
                    llm_source TEXT NOT NULL DEFAULT 'neither',
                    scite_total_citations INTEGER NOT NULL DEFAULT 0,
                    title_normalized TEXT,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                INSERT INTO papers (key, citekey, title, doi, doi_normalized, title_normalized, updated_at)
                VALUES ('L1', 'legacy2024', 'Legacy ArXiv Paper', '10.48550/arXiv.2401.12345', '10.48550/arxiv.2401.12345', 'legacy arxiv paper', '2026-01-01T00:00:00+00:00')
                """
            )

        migrated = IndexService(legacy_db)
        res = migrated.lookup_paper(arxiv_id="2401.12345")
        self.assertTrue(res["found"])
        self.assertEqual(res["match_type"], "arxiv")
        self.assertEqual(res["paper"]["citekey"], "legacy2024")

    def test_sync_and_citations_reject_concurrent_runs_and_release_on_error(self):
        started = threading.Event()
        release = threading.Event()
        sync_mock = MagicMock(spec=SyncService)

        def blocking_sync(force_full: bool = False):
            started.set()
            release.wait(timeout=5.0)
            return {
                "previous_version": 1,
                "new_version": 2,
                "changed_raw_items": 0,
                "affected_papers": 0,
                "deleted_papers": 0,
                "results": [],
            }

        sync_mock.sync_all_changes.side_effect = blocking_sync
        app.dependency_overrides[get_sync_service] = lambda: sync_mock

        first_status: list[int] = []

        def run_first():
            resp = self.client.post("/api/sync")
            first_status.append(resp.status_code)

        t = threading.Thread(target=run_first)
        t.start()
        self.assertTrue(started.wait(timeout=2.0))

        # Concurrent sync or citation refresh must be rejected immediately with 409
        dup_sync = self.client.post("/api/sync")
        self.assertEqual(dup_sync.status_code, 409)
        dup_citations = self.client.post("/api/sync/citations")
        self.assertEqual(dup_citations.status_code, 409)

        release.set()
        t.join(timeout=2.0)
        self.assertEqual(first_status, [200])

        # Exception inside refresh_citations still releases the lock
        sync_mock.refresh_citations.side_effect = RuntimeError("scite down")
        err_client = TestClient(app, raise_server_exceptions=False)
        err_resp = err_client.post("/api/sync/citations")
        self.assertEqual(err_resp.status_code, 500)

        sync_mock.sync_all_changes.side_effect = lambda force_full=False: {
            "previous_version": 2,
            "new_version": 3,
            "changed_raw_items": 0,
            "affected_papers": 0,
            "deleted_papers": 0,
            "results": [],
        }
        after_err = self.client.post("/api/sync")
        self.assertEqual(after_err.status_code, 200)

    def test_sync_router_centralized_error_mapping(self):
        sync_mock = MagicMock(spec=SyncService)
        app.dependency_overrides[get_sync_service] = lambda: sync_mock
        app.dependency_overrides[get_llm_service] = lambda: MagicMock(spec=LLMService)

        sync_mock.sync_all_changes.side_effect = ZoteroUnavailableError(
            "Cloud client unavailable."
        )
        self.assertEqual(self.client.post("/api/sync").status_code, 503)

        sync_mock.sync_paper.side_effect = httpx2.ReadTimeout("zotero timeout")
        self.assertEqual(self.client.post("/api/sync/K1").status_code, 504)

        sync_mock.analyze_paper.side_effect = LLMUnavailableError(
            "Missing GENAI_API_KEY"
        )
        self.assertEqual(self.client.post("/api/sync/K1/analyze").status_code, 503)

        sync_mock.analyze_paper.side_effect = LLMBadResponseError("Invalid JSON")
        self.assertEqual(self.client.post("/api/sync/K1/analyze").status_code, 502)

        req = httpx2.Request(
            "POST", "https://genai.rcac.purdue.edu/api/chat/completions"
        )
        rate_resp = httpx2.Response(429, request=req, text="Too Many Requests")
        sync_mock.analyze_paper.side_effect = httpx2.HTTPStatusError(
            "429 Too Many Requests", request=req, response=rate_resp
        )
        self.assertEqual(self.client.post("/api/sync/K1/analyze").status_code, 503)

    def test_llm_extract_json_parse_rating_and_transient_retries(self):
        # Greedy regex would span across the two {...} blocks and fail JSON decoding
        multi = 'Here is prose {"noise": 1} and then {"matches": [{"citekey": "a"}]} trailing {"extra": 2}'
        self.assertEqual(LLMService._extract_json_object(multi), {"noise": 1})
        fenced = 'Sure:\n```json\n{"rating": "4/5", "rationale": "Strong fit"}\n```\nNote {ignored}'
        self.assertEqual(
            LLMService._extract_json_object(fenced),
            {"rating": "4/5", "rationale": "Strong fit"},
        )
        with self.assertRaises(LLMBadResponseError):
            LLMService._extract_json_object("No JSON object here.")

        self.assertEqual(LLMService._parse_rating("4/5"), 4)
        self.assertEqual(LLMService._parse_rating("3.6 out of 5"), 4)
        self.assertEqual(LLMService._parse_rating(9), 5)
        self.assertEqual(LLMService._parse_rating("invalid"), 0)
        self.assertEqual(LLMService._parse_rating(True), 0)

        llm = LLMService(api_key="test-key")
        req = httpx2.Request("POST", f"{llm.BASE_URL}/chat/completions")
        err_503 = httpx2.Response(503, request=req, text="Service Unavailable")
        ok_resp = httpx2.Response(
            200,
            request=req,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"rating": "4/5", "matched_focus": "AI", "rationale": "Good"}'
                        }
                    }
                ]
            },
        )
        with (
            patch.object(
                llm.client,
                "post",
                side_effect=[
                    httpx2.ReadTimeout("timeout"),
                    httpx2.HTTPStatusError("503", request=req, response=err_503),
                    ok_resp,
                ],
            ) as mock_post,
            patch("app.services.llm_service.time.sleep") as mock_sleep,
        ):
            scored = llm.score_paper_relevance(
                "Paper", "Abstract", [{"title": "AI", "description": "desc"}]
            )

        self.assertEqual(mock_post.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)
        self.assertEqual(scored["relevance_score"], 40.0)

    def test_scite_snippet_skip_and_sync_analyze_happy_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = ObsidianService(root / "vault")
            idx = IndexService(root / "index.db")

            with patch("app.services.scite_service.settings") as mock_scite_settings:
                mock_scite_settings.scite_api_key = None
                scite_no_key = SciteService(api_key=None)
            with patch.object(scite_no_key.client, "get") as mock_get:
                self.assertEqual(
                    scite_no_key.get_contrasting_snippets("10.1000/test"), []
                )
                mock_get.assert_not_called()

            zot = MagicMock()
            zot.get_paper_metadata.return_value = {
                "key": "KH1",
                "citekey": "happy2025",
                "title": "Happy Sync Paper",
                "authors": ["Ada Lovelace"],
                "year": 2025,
                "doi": "10.1000/happy",
                "abstract": "Important findings about crops.",
                "tags": ["crop-yield"],
                "collections": [],
            }
            zot.get_pdf_annotations.return_value = [
                {
                    "key": "AN1",
                    "category": "finding",
                    "text": "Yield improved by 12%.",
                    "page": 4,
                    "deep_link": "zotero://open-pdf/library/items/PDF1?page=4",
                    "comment": "",
                }
            ]
            zot.get_pdf_full_text.side_effect = [None, "X" * 600]

            scite = MagicMock()
            scite.get_tallies.return_value = {
                "supporting": 3,
                "contrasting": 1,
                "mentioning": 2,
                "total": 6,
            }
            scite.get_contrasting_snippets.return_value = [
                {
                    "citing_doi": "10.1000/critic",
                    "citing_title": "Critical Followup",
                    "snippet": "Only observed in dry years.",
                }
            ]

            sync = SyncService(
                zotero_service=zot,
                scite_service=scite,
                obsidian_service=obs,
                index_service=idx,
                state_path=root / ".sync_state.json",
            )
            created = sync.sync_paper("KH1", force=False)
            self.assertEqual(created["status"], "created")
            self.assertEqual(created["highlights"], 1)
            scite.get_contrasting_snippets.assert_called_once_with("10.1000/happy")

            # Re-sync without force reuses tallies and skips Scite snippets while preserving them in Obsidian
            scite.get_tallies.reset_mock()
            scite.get_contrasting_snippets.reset_mock()
            updated = sync.sync_paper("KH1", force=False)
            self.assertEqual(updated["status"], "updated")
            scite.get_tallies.assert_not_called()
            scite.get_contrasting_snippets.assert_not_called()
            note_after_resync = obs.get_literature_note("happy2025")
            assert note_after_resync is not None
            self.assertIn("Disputed by Critical Followup", note_after_resync["content"])

            # Analyze happy path: abstract fallback first, then skip, then force with full-text
            mock_llm = MagicMock()
            mock_llm.analyze_paper_content.return_value = {
                "relevance_score": 40.0,
                "matched_focus": "Crops",
                "rationale": "Direct match.",
                "method_of_study": "Field trial.",
                "key_findings": ["12% higher yield"],
                "limitations": ["Single site"],
            }
            analyzed = sync.analyze_paper(
                "KH1", llm=mock_llm, research_focuses=[{"title": "Crops"}], force=False
            )
            self.assertEqual(analyzed["status"], "analyzed")
            self.assertEqual(analyzed["llm_source"], "abstract")

            skipped = sync.analyze_paper(
                "KH1", llm=mock_llm, research_focuses=[{"title": "Crops"}], force=False
            )
            self.assertEqual(skipped["status"], "skipped_already_analyzed")

            forced = sync.analyze_paper(
                "KH1", llm=mock_llm, research_focuses=[{"title": "Crops"}], force=True
            )
            self.assertEqual(forced["status"], "analyzed")
            self.assertEqual(forced["llm_source"], "full-text")

    def test_zotero_refresh_connection_status_logging_and_thread_safety(self):
        zot = ZoteroService.__new__(ZoteroService)
        zot.prefer_local = True
        zot.is_local_available = False
        zot.active_mode = "cloud"
        ok_resp = MagicMock(status_code=200)
        zot.http_client = MagicMock()
        zot.http_client.get.return_value = ok_resp

        with self.assertLogs("app.services.zotero_service", level="INFO"):
            status = zot.refresh_connection_status()
        self.assertEqual(status, {"mode": "local", "local_available": True})
        self.assertTrue(zot.is_local_available)
        self.assertEqual(zot.active_mode, "local")

    def test_patch_research_focus_active_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_settings = Settings()
            temp_settings.research_focus_path = Path(tmp) / "research_focus.json"
            temp_settings.add_research_focus("Remote Sensing", "Crop stress")

            previous = app.dependency_overrides.get(get_settings)
            app.dependency_overrides[get_settings] = lambda: temp_settings
            try:
                toggled = self.client.patch(
                    "/api/config/research-focuses/remote-sensing",
                    json={"active": False},
                )
                self.assertEqual(toggled.status_code, 200)
                focuses = toggled.json()["focuses"]
                self.assertEqual(len(focuses), 1)
                self.assertFalse(focuses[0]["active"])
                self.assertEqual(
                    temp_settings.get_research_focuses(active_only=True)["focuses"],
                    [],
                )

                re_enabled = self.client.patch(
                    "/api/config/research-focuses/remote-sensing",
                    json={"active": True},
                )
                self.assertEqual(re_enabled.status_code, 200)
                self.assertTrue(re_enabled.json()["focuses"][0]["active"])

                missing = self.client.patch(
                    "/api/config/research-focuses/unknown-id",
                    json={"active": False},
                )
                self.assertEqual(missing.status_code, 404)
            finally:
                if previous is None:
                    app.dependency_overrides.pop(get_settings, None)
                else:
                    app.dependency_overrides[get_settings] = previous

    def test_scite_doi_encoding_and_empty_fallback(self):
        scite = SciteService(api_key="test-key")
        self.assertEqual(
            scite.get_tallies(None),
            {"supporting": 0, "contrasting": 0, "mentioning": 0, "total": 0},
        )

        raw_doi = " 10.1000/a#b?c<d>e f "
        encoded_doi = "10.1000/a%23b%3Fc%3Cd%3Ee%20f"

        tallies_resp = MagicMock()
        tallies_resp.status_code = 200
        tallies_resp.json.return_value = {
            "supporting": 1,
            "contrasting": 2,
            "mentioning": 3,
            "total": 6,
        }
        snippets_resp = MagicMock()
        snippets_resp.status_code = 200
        snippets_resp.json.return_value = {"citations": []}

        with patch.object(
            scite.client, "get", side_effect=[tallies_resp, snippets_resp]
        ) as mock_get:
            self.assertEqual(
                scite.get_tallies(raw_doi),
                {"supporting": 1, "contrasting": 2, "mentioning": 3, "total": 6},
            )
            self.assertEqual(scite.get_contrasting_snippets(raw_doi), [])

        self.assertEqual(
            mock_get.call_args_list[0].args[0],
            f"{SciteService.BASE_URL}/tallies/{encoded_doi}",
        )
        self.assertEqual(
            mock_get.call_args_list[1].args[0],
            f"{SciteService.BASE_URL}/citations/{encoded_doi}?classification=contrasting",
        )

    def test_sanitize_utf8_repairs_pairs_and_strips_lone_surrogates(self):
        self.assertEqual(sanitize_utf8("\ud835\udc65"), "𝑥")
        self.assertEqual(sanitize_utf8("a\ud835b"), "ab")
        self.assertEqual(sanitize_utf8("a\udc65b"), "ab")
        self.assertEqual(sanitize_utf8("\udc65\ud835"), "")
        self.assertEqual(sanitize_utf8("\ufeffhello"), "\ufeffhello")
        normal = "café 日本語 𝑥 🧪"
        self.assertEqual(sanitize_utf8(normal), normal)
        self.assertEqual(
            sanitize_utf8("\ud835\udc65 + \ud835").encode("utf-8"),
            "𝑥 + ".encode("utf-8"),
        )

    def test_get_pdf_full_text_sanitizes_surrogates(self):
        zot = ZoteroService.__new__(ZoteroService)
        zot.is_local_available = True
        zot.cloud_client = None
        zot.http_client = MagicMock()
        pdf_resp = MagicMock(status_code=200, content=b"%PDF-fake")
        zot.http_client.get.return_value = pdf_resp

        fake_page = MagicMock()
        fake_page.extract_text.return_value = "var \ud835\udc65 and lone \ud835 end"
        fake_reader = MagicMock(pages=[fake_page])

        with (
            patch.object(
                zot,
                "_get_pdf_attachments",
                return_value=[{"data": {"key": "PDF1"}}],
            ),
            patch(
                "app.services.zotero_service.PdfReader",
                return_value=fake_reader,
            ),
        ):
            full_text = zot.get_pdf_full_text("PAPER1")

        self.assertIsNotNone(full_text)
        assert full_text is not None
        self.assertIn("var 𝑥 and lone  end", full_text)
        full_text.encode("utf-8")

    def test_llm_chat_json_sanitizes_prompt_for_httpx_encoding(self):
        llm = LLMService(api_key="test-key")
        ok_resp = MagicMock()
        ok_resp.raise_for_status.return_value = None
        ok_resp.json.return_value = {
            "choices": [{"message": {"content": '{"ok": true}'}}]
        }
        captured_bytes: list[bytes] = []

        def fake_post(url: str, **kwargs):
            req = httpx2.Request("POST", url, json=kwargs["json"])
            captured_bytes.append(req.content)
            return ok_resp

        with patch.object(llm.client, "post", side_effect=fake_post):
            result = llm._chat_json("check \ud835 and \ud835\udc65")

        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(captured_bytes), 1)
        self.assertIn("𝑥".encode("utf-8"), captured_bytes[0])

    def test_atomic_write_text_sanitizes_utf8_surrogates(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "note.md"
            atomic_write_text(target, "math \ud835\udc65 and lone \ud835")
            written = target.read_text(encoding="utf-8")
            self.assertEqual(written, "math 𝑥 and lone ")

    def test_analyze_library_prefilters_isolates_errors_cancels_and_forwards_limiter(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = ObsidianService(root / "vault")
            obs.create_or_update_literature_note(
                paper_metadata={
                    "key": "DONE1",
                    "citekey": "done2024",
                    "title": "Already Done",
                    "year": 2024,
                },
                llm_insights={
                    "method_of_study": "Survey",
                    "key_findings": ["x"],
                    "limitations": ["y"],
                },
                llm_source="abstract",
                priority_scores={"priority_score": 10.0, "manual_bonus": 0.0},
            )

            zot = MagicMock()
            zot.get_read_papers.return_value = [
                {"key": "DONE1", "citekey": "done2024", "title": "Already Done"},
                {"key": "FAIL1", "citekey": "fail2025", "title": "Broken Paper"},
                {"key": "OK1", "citekey": "ok2025", "title": "Good Paper"},
                {"key": "SKIP1", "citekey": "skip2025", "title": "Cancelled Later"},
            ]
            zot.get_local_annotations_by_pdf.return_value = {}
            zot.get_paper_metadata.side_effect = AssertionError(
                "Should reuse pre-fetched paper metadata when title is present"
            )

            sync = SyncService(
                zotero_service=zot,
                scite_service=MagicMock(),
                obsidian_service=obs,
                index_service=IndexService(root / "index.db"),
                state_path=root / ".sync_state.json",
            )
            cancel_event = threading.Event()
            limiter = object()
            plans: list[tuple[int, int]] = []
            started: list[str] = []
            done_events: list[tuple[str, str | None, bool]] = []

            def fake_analyze_paper(**kwargs):
                key = kwargs["paper_key"]
                self.assertIsNotNone(kwargs["paper"])
                self.assertIs(kwargs["rate_limiter"], limiter)
                if key == "FAIL1":
                    raise RuntimeError("LLM exploded")
                if key == "OK1":
                    cancel_event.set()
                return {
                    "key": key,
                    "citekey": kwargs["paper"]["citekey"],
                    "status": "analyzed",
                }

            sync.analyze_paper = fake_analyze_paper  # type: ignore[method-assign]
            llm = MagicMock()
            llm.run_parallel.side_effect = lambda items, fn, max_workers=5: [
                fn(item) for item in items
            ]

            results = sync.analyze_library(
                llm=llm,
                research_focuses=[{"title": "Focus"}],
                force=False,
                max_workers=12,
                rate_limiter=limiter,  # type: ignore[arg-type]
                cancel_event=cancel_event,
                on_plan=lambda q, s: plans.append((q, s)),
                on_paper_start=lambda p: started.append(str(p["citekey"])),
                on_paper_done=lambda p, res, exc: done_events.append(
                    (
                        str(p["citekey"]),
                        res["status"] if res else None,
                        exc is not None,
                    )
                ),
            )

            self.assertEqual(plans, [(3, 1)])
            self.assertEqual(started, ["fail2025", "ok2025"])
            self.assertEqual(
                done_events,
                [("fail2025", None, True), ("ok2025", "analyzed", False)],
            )
            self.assertEqual(
                [r["status"] for r in results],
                ["skipped_already_analyzed", "failed", "analyzed", "cancelled"],
            )
            self.assertEqual(llm.run_parallel.call_args.kwargs["max_workers"], 10)

    def test_analysis_job_service_lifecycle_conflict_key_check_warning_and_cancel(self):
        # 1) Missing API key fails immediately before starting thread
        llm_missing = MagicMock()
        llm_missing._require_api_key.side_effect = LLMUnavailableError(
            "Missing GENAI_API_KEY"
        )
        svc_missing = AnalysisJobService(
            sync_service=MagicMock(), llm_service=llm_missing
        )
        with self.assertRaises(LLMUnavailableError):
            svc_missing.start()
        self.assertEqual(svc_missing.get_status()["status"], "idle")

        # 2) Happy path with empty active focuses warning + per-paper failure + conflict guard
        gate = threading.Event()
        entered = threading.Event()

        def fake_analyze_library(**kwargs):
            kwargs["on_plan"](2, 1)
            p1 = {"key": "P1", "citekey": "p1", "title": "Paper One"}
            p2 = {"key": "P2", "citekey": "p2", "title": "Paper Two"}
            kwargs["on_paper_start"](p1)
            entered.set()
            gate.wait(timeout=2.0)
            kwargs["on_paper_done"](p1, {"status": "analyzed"}, None)
            kwargs["on_paper_start"](p2)
            kwargs["on_paper_done"](p2, None, RuntimeError("timeout"))
            return []

        sync_mock = MagicMock()
        sync_mock.analyze_library.side_effect = fake_analyze_library
        llm_ok = MagicMock()
        llm_ok._require_api_key.return_value = None
        svc = AnalysisJobService(sync_service=sync_mock, llm_service=llm_ok)

        with patch(
            "app.services.analysis_job_service.settings.get_research_focuses",
            return_value={"focuses": []},
        ):
            started = svc.start(force=False, max_workers=5)
            self.assertEqual(started["status"], "preparing")
            self.assertIn("No active research focuses", started["warning"] or "")
            self.assertTrue(entered.wait(timeout=2.0))

            with self.assertRaises(AnalysisJobConflictError):
                svc.start(force=True)

            running = svc.get_status()
            self.assertEqual(running["status"], "running")
            self.assertEqual(running["total"], 2)
            self.assertEqual(running["skipped"], 1)
            self.assertEqual(running["active_papers"], ["p1"])

            gate.set()
            assert svc._thread is not None
            svc._thread.join(timeout=2.0)

        done = svc.get_status()
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["processed"], 2)
        self.assertEqual(done["analyzed"], 1)
        self.assertEqual(done["skipped"], 1)
        self.assertEqual(done["failed"], 1)
        self.assertEqual(done["errors"][0]["citekey"], "p2")
        self.assertEqual(done["active_papers"], [])

        # 3) Cancel transitions preparing/running -> cancelling -> cancelled
        cancel_entered = threading.Event()

        def cancellable_run(**kwargs):
            kwargs["on_plan"](1, 0)
            cancel_entered.set()
            kwargs["cancel_event"].wait(timeout=2.0)
            return []

        sync_mock.analyze_library.side_effect = cancellable_run
        with patch(
            "app.services.analysis_job_service.settings.get_research_focuses",
            return_value={"focuses": [{"title": "AI"}]},
        ):
            svc.start(force=False)
            self.assertTrue(cancel_entered.wait(timeout=2.0))
            cancelling = svc.cancel()
            self.assertEqual(cancelling["status"], "cancelling")
            assert svc._thread is not None
            svc._thread.join(timeout=2.0)
        self.assertEqual(svc.get_status()["status"], "cancelled")

    def test_batch_analyze_router_precedence_and_status_codes(self):
        jobs_mock = MagicMock()
        sync_mock = MagicMock()
        idle_payload = {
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
        jobs_mock.start.return_value = {
            **idle_payload,
            "status": "preparing",
            "job_id": "abc123",
        }
        jobs_mock.get_status.return_value = idle_payload
        jobs_mock.cancel.return_value = {
            **idle_payload,
            "status": "cancelling",
            "job_id": "abc123",
        }

        prev_jobs = app.dependency_overrides.get(get_analysis_job_service)
        prev_sync = app.dependency_overrides.get(get_sync_service)
        app.dependency_overrides[get_analysis_job_service] = lambda: jobs_mock
        app.dependency_overrides[get_sync_service] = lambda: sync_mock
        try:
            r_start = self.client.post(
                "/api/sync/analyze", json={"force": False, "max_workers": 5}
            )
            self.assertEqual(r_start.status_code, 202)
            self.assertEqual(r_start.json()["status"], "preparing")
            sync_mock.sync_paper.assert_not_called()

            jobs_mock.start.side_effect = AnalysisJobConflictError("already running")
            r_conflict = self.client.post("/api/sync/analyze", json={})
            self.assertEqual(r_conflict.status_code, 409)

            jobs_mock.start.side_effect = LLMUnavailableError("missing key")
            r_missing_key = self.client.post("/api/sync/analyze", json={})
            self.assertEqual(r_missing_key.status_code, 503)

            r_status = self.client.get("/api/sync/analyze/status")
            self.assertEqual(r_status.status_code, 200)
            self.assertEqual(r_status.json()["status"], "idle")

            r_cancel = self.client.post("/api/sync/analyze/cancel")
            self.assertEqual(r_cancel.status_code, 200)
            self.assertEqual(r_cancel.json()["status"], "cancelling")
        finally:
            if prev_jobs is None:
                app.dependency_overrides.pop(get_analysis_job_service, None)
            else:
                app.dependency_overrides[get_analysis_job_service] = prev_jobs
            if prev_sync is None:
                app.dependency_overrides.pop(get_sync_service, None)
            else:
                app.dependency_overrides[get_sync_service] = prev_sync
