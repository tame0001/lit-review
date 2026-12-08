import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.dependencies import (
    get_index_service,
    get_llm_service,
    get_obsidian_service,
    get_sync_service,
    get_zotero_service,
)
from app.main import app
from app.services.index_service import IndexService
from app.services.llm_service import LLMService
from app.services.obsidian_service import ObsidianService
from app.services.sync_service import SyncService
from app.services.zotero_service import ZoteroService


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

            sync = SyncService(
                zotero_service=zot,
                scite_service=scite,
                obsidian_service=obs,
                index_service=idx,
                state_path=root / ".sync_state.json",
            )
            res = sync.sync_all_changes()

            self.assertEqual(res["affected_papers"], 2)
            zot.get_local_annotations_by_pdf.assert_called_once_with()
            self.assertEqual(zot.get_pdf_annotations.call_count, 2)
            for call in zot.get_pdf_annotations.call_args_list:
                self.assertIs(call.kwargs["annotations_by_pdf"], prefetched)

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
            self.assertEqual(p2["citekey"], "smith2024_KEY2")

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
            updated = obs.update_bonus(
                "doe2024", 5.0, LLMService.calculate_priority_score
            )
            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertEqual(updated["manual_bonus"], 5.0)
            self.assertEqual(
                updated["priority_score"], round(scores["priority_score"] + 5.0, 1)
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
        app.dependency_overrides[get_llm_service] = lambda: LLMService(api_key=None)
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

    def test_path_traversal_returns_400(self):
        resp = self.client.patch("/api/papers/..secret/status", json={"status": "read"})
        self.assertEqual(resp.status_code, 400)
