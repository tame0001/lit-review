from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.config import Settings
from app.dependencies import get_citation_service, get_settings
from app.exceptions import InvalidCitekeyError, LLMUnavailableError
from app.main import app
from app.models.schemas import QuestionSpec
from app.services.citation_service import CitationService
from app.services.index_service import IndexService
from app.services.obsidian_service import ObsidianService
from app.services.paper_evidence import PaperEvidence
from app.services.paper_qa import (
    answer_paper_questions,
    compute_questions_hash,
    normalize_page_label,
    normalize_questions,
    sanitize_quote_text,
)


class TestPaperQaHelpers(unittest.TestCase):
    def test_normalize_page_label_and_sanitize_quote_text(self):
        self.assertEqual(normalize_page_label(14), "p. 14")
        self.assertEqual(normalize_page_label("7"), "p. 7")
        self.assertEqual(normalize_page_label("Page 12-13"), "p. 12-13")
        self.assertEqual(normalize_page_label("[p. 5](zotero://open-pdf/ABC)"), "p. 5")
        self.assertIsNone(normalize_page_label("unknown"))
        self.assertIsNone(normalize_page_label("N/A"))
        self.assertIsNone(normalize_page_label(True))
        self.assertIsNone(normalize_page_label(None))

        self.assertEqual(
            sanitize_quote_text(
                "Key finding ([p. 3](zotero://open-pdf/library/items/X?page=3)) zotero://foo."
            ),
            "Key finding (p. 3)",
        )
        self.assertIsNone(sanitize_quote_text("   "))
        self.assertIsNone(sanitize_quote_text("zotero://only-link"))

    def test_normalize_questions_and_hash(self):
        specs = normalize_questions(
            [
                QuestionSpec(
                    id="q1",
                    question="  What is the study type?  ",
                    options=["Review", "review", "Empirical", "  "],
                ),
                {"id": "q1", "question": "Duplicate ID should be reassigned"},
                {"question": "How many studies were included?"},
            ]
        )
        self.assertEqual([s.id for s in specs], ["q1", "q2", "q3"])
        self.assertEqual(specs[0].question, "What is the study type?")
        self.assertEqual(specs[0].options, ["Review", "Empirical"])

        h1 = compute_questions_hash(specs)
        h2 = compute_questions_hash([s.model_dump() for s in specs])
        self.assertEqual(h1, h2)

        modified = list(specs)
        modified[2] = modified[2].model_copy(update={"guidance": "Integer only"})
        self.assertNotEqual(h1, compute_questions_hash(modified))

    def test_answer_paper_questions_single_call_options_and_fallbacks(self):
        evidence = PaperEvidence(
            key="K1",
            citekey="smith2025",
            title="Crop Stress Review",
            authors=["Smith, A."],
            year=2025,
            personal_notes="",
            highlights="",
            abstract="Reviewed 42 studies.",
            llm_analysis="",
            prepared_full_text="[Page 2]\nWe reviewed 42 studies across maize and wheat.",
            has_notes=False,
            has_full_text=True,
            pdf_truncated=False,
            evidence_source="full-text",
        )
        questions = [
            QuestionSpec(
                id="q1",
                question="What is the study type?",
                options=["Systematic Review", "Empirical Study"],
                allow_other=False,
            ),
            QuestionSpec(
                id="q2",
                question="Which crops were studied?",
                options=["Maize", "Wheat", "Rice"],
                multi_select=True,
                allow_other=True,
            ),
            QuestionSpec(id="q3", question="What is the sample age?"),
            QuestionSpec(
                id="q4",
                question="What is the control group?",
                options=["Untreated", "Irrigated"],
                allow_other=False,
            ),
        ]

        mock_llm = MagicMock()
        mock_llm.chat_json.return_value = {
            "answers": [
                {
                    "question_id": "q1",
                    "answer": "Systematic Review",
                    "selected_options": ["systematic review", "Empirical Study"],
                    "status": "found",
                    "quote": "We reviewed 42 studies ([p. 2](zotero://open-pdf/K1?page=2)).",
                    "page": "2",
                    "source": "full-text",
                },
                {
                    "question_id": "q2",
                    "answer": "",
                    "selected_options": ["maize", "wheat", "Other: Soybean"],
                    "status": "found",
                    "quote": "across maize and wheat.",
                    "page": "Page 2",
                    "source": "full-text",
                },
                # q3 omitted intentionally -> defaults to not_reported
                {
                    "question_id": "q4",
                    "answer": "Not reported",
                    "selected_options": ["Other: Custom"],
                    "status": "found",
                    "quote": "Should be dropped",
                    "page": "p. 3",
                    "source": "full-text",
                },
            ]
        }

        answers = answer_paper_questions(mock_llm, evidence, questions)
        mock_llm.chat_json.assert_called_once()
        self.assertEqual([a.question_id for a in answers], ["q1", "q2", "q3", "q4"])

        self.assertEqual(answers[0].status, "found")
        self.assertEqual(answers[0].selected_options, ["Systematic Review"])
        self.assertEqual(answers[0].page, "p. 2")
        self.assertNotIn("zotero://", answers[0].quote or "")

        self.assertEqual(
            answers[1].selected_options, ["Maize", "Wheat", "Other: Soybean"]
        )
        self.assertEqual(answers[1].answer, "Maize, Wheat, Other: Soybean")
        self.assertEqual(answers[1].page, "p. 2")

        self.assertEqual(answers[2].status, "not_reported")
        self.assertEqual(answers[2].answer, "Not reported")
        self.assertIsNone(answers[2].quote)

        self.assertEqual(answers[3].status, "not_reported")
        self.assertEqual(answers[3].selected_options, [])
        self.assertIsNone(answers[3].quote)
        self.assertIsNone(answers[3].page)

    def test_abstract_only_forces_page_none_and_disallows_other(self):
        evidence = PaperEvidence.from_bib_record(
            title="Abstract Study",
            abstract="This study focuses on barley.",
            year=2024,
        )
        mock_llm = MagicMock()
        mock_llm.chat_json.return_value = {
            "answers": [
                {
                    "question_id": "q1",
                    "answer": "Barley",
                    "selected_options": ["Other: Barley"],
                    "status": "found",
                    "quote": "This study focuses on barley.",
                    "page": "p. 1",
                    "source": "abstract",
                }
            ]
        }

        answers = answer_paper_questions(
            mock_llm,
            evidence,
            [
                QuestionSpec(
                    id="q1",
                    question="Crop?",
                    options=["Maize", "Wheat"],
                    allow_other=False,
                )
            ],
        )
        self.assertEqual(answers[0].source, "abstract")
        self.assertIsNone(answers[0].page)
        self.assertEqual(answers[0].selected_options, [])

    def test_neither_evidence_raises_without_calling_llm(self):
        evidence = PaperEvidence.from_bib_record(title="Empty Record", abstract="")
        mock_llm = MagicMock()
        with self.assertRaises(ValueError):
            answer_paper_questions(
                mock_llm,
                evidence,
                [QuestionSpec(question="What is the study type?")],
            )
        mock_llm.chat_json.assert_not_called()


class TestQaPresetsRouter(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_qa_presets_crud(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_settings = Settings()
            temp_settings.qa_presets_path = Path(tmp) / "qa_presets.json"

            previous = app.dependency_overrides.get(get_settings)
            app.dependency_overrides[get_settings] = lambda: temp_settings
            try:
                empty = self.client.get("/api/config/qa-presets")
                self.assertEqual(empty.status_code, 200)
                self.assertEqual(empty.json()["presets"], [])

                created = self.client.post(
                    "/api/config/qa-presets",
                    json={
                        "name": "Literature Review Check",
                        "description": "Quick check for reviews",
                        "questions": [
                            {
                                "question": "What is the study type?",
                                "options": ["Systematic Review", "Scoping Review"],
                            },
                            {"question": "How many papers were reviewed?"},
                        ],
                    },
                )
                self.assertEqual(created.status_code, 200)
                presets = created.json()["presets"]
                self.assertEqual(len(presets), 1)
                self.assertEqual(presets[0]["id"], "literature-review-check")
                self.assertEqual(
                    [q["id"] for q in presets[0]["questions"]], ["q1", "q2"]
                )

                updated = self.client.post(
                    "/api/config/qa-presets",
                    json={
                        "name": "Literature Review Check",
                        "description": "Updated description",
                        "questions": [
                            {"question": "What databases were searched?"},
                        ],
                    },
                )
                self.assertEqual(updated.status_code, 200)
                self.assertEqual(len(updated.json()["presets"]), 1)
                self.assertEqual(
                    updated.json()["presets"][0]["description"], "Updated description"
                )

                deleted = self.client.delete(
                    "/api/config/qa-presets/literature-review-check"
                )
                self.assertEqual(deleted.status_code, 200)
                self.assertEqual(deleted.json()["presets"], [])

                missing = self.client.delete("/api/config/qa-presets/does-not-exist")
                self.assertEqual(missing.status_code, 404)
            finally:
                if previous is None:
                    app.dependency_overrides.pop(get_settings, None)
                else:
                    app.dependency_overrides[get_settings] = previous


class TestPaperAskEndpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.obs = ObsidianService(self.root / "vault")
        self.idx = IndexService(self.root / "index.db")
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.pop(get_citation_service, None)
        self.tmp.cleanup()

    def _upsert_paper(
        self, key: str, citekey: str, *, status: str = "unread", abstract: str = ""
    ) -> None:
        self.idx.upsert_papers(
            [
                {
                    "key": key,
                    "citekey": citekey,
                    "title": f"Title {citekey}",
                    "authors": ["Doe, J."],
                    "year": 2025,
                    "status": status,
                    "abstract": abstract,
                    "has_obsidian_note": True,
                }
            ]
        )

    def _write_note(
        self,
        citekey: str,
        *,
        frontmatter: str = "",
        abstract: str = "",
        personal_notes: str = "",
    ) -> Path:
        self.obs.lit_dir.mkdir(parents=True, exist_ok=True)
        path = self.obs.lit_dir / f"@{citekey}.md"
        parts: list[str] = []
        if frontmatter:
            parts.append(f"---\n{frontmatter}\n---")
        if abstract:
            parts.append(f"> [!ABSTRACT]\n> {abstract}")
        if personal_notes:
            parts.append(f"{ObsidianService.PERSONAL_NOTES_HEADER}\n{personal_notes}")
        path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
        return path

    def test_ask_paper_unread_full_text_and_non_destructive(self):
        self._upsert_paper("U1", "unreadFull", status="unread")
        note_path = self._write_note(
            "unreadFull",
            abstract="Short abstract.",
            personal_notes="Keep this note untouched.",
        )
        original_note = note_path.read_text(encoding="utf-8")

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.return_value = "x" * 150_000
        mock_llm = MagicMock()
        mock_llm.chat_json.return_value = {
            "answers": [
                {
                    "question_id": "q1",
                    "answer": "Systematic Review",
                    "selected_options": ["Systematic Review"],
                    "status": "found",
                    "quote": "This systematic review synthesizes 30 studies.",
                    "page": "2",
                    "source": "full-text",
                },
                {
                    "question_id": "q2",
                    "answer": "30 studies",
                    "selected_options": [],
                    "status": "found",
                    "quote": "synthesizes 30 studies.",
                    "page": "p. 2",
                    "source": "full-text",
                },
            ]
        }

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        app.dependency_overrides[get_citation_service] = lambda: svc

        resp = self.client.post(
            "/api/papers/unreadFull/ask",
            json={
                "questions": [
                    {
                        "question": "What is the study type?",
                        "options": ["Systematic Review", "Empirical Study"],
                    },
                    {"question": "How many studies were reviewed?"},
                ]
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["citekey"], "unreadFull")
        self.assertEqual(body["evidence_source"], "full-text")
        self.assertTrue(body["pdf_truncated"])
        self.assertEqual(len(body["answers"]), 2)
        self.assertEqual(body["answers"][0]["selected_options"], ["Systematic Review"])
        mock_llm.chat_json.assert_called_once()
        # Ephemeral: Obsidian note on disk is unchanged
        self.assertEqual(note_path.read_text(encoding="utf-8"), original_note)

    def test_ask_paper_abstract_fallback_with_pdf_warning(self):
        self._upsert_paper("A1", "absOnly", status="read")
        self._write_note("absOnly", abstract="We surveyed 120 farmers in Iowa.")

        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.side_effect = RuntimeError("PDF unreadable")
        mock_llm = MagicMock()
        mock_llm.chat_json.return_value = {
            "answers": [
                {
                    "question_id": "q1",
                    "answer": "120 farmers in Iowa",
                    "selected_options": [],
                    "status": "found",
                    "quote": "We surveyed 120 farmers in Iowa.",
                    "page": "p. 1",
                    "source": "abstract",
                }
            ]
        }

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        app.dependency_overrides[get_citation_service] = lambda: svc

        with self.assertLogs("app.services.paper_evidence", level="WARNING"):
            resp = self.client.post(
                "/api/papers/absOnly/ask",
                json={"questions": [{"question": "Who were the participants?"}]},
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["evidence_source"], "abstract")
        self.assertFalse(body["pdf_truncated"])
        self.assertEqual(len(body["warnings"]), 1)
        self.assertIn("PDF unreadable", body["warnings"][0])
        self.assertIsNone(body["answers"][0]["page"])

    def test_ask_paper_obsidian_only_fallback(self):
        self._write_note(
            "vaultOnly",
            frontmatter="title: Vault Only Paper\nyear: 2023\nauthors:\n  - Kim, S.",
            abstract="Only exists in Obsidian.",
        )
        mock_zot = MagicMock()
        mock_llm = MagicMock()
        mock_llm.chat_json.return_value = {
            "answers": [
                {
                    "question_id": "q1",
                    "answer": "Not reported",
                    "status": "not_reported",
                    "source": "abstract",
                }
            ]
        }
        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        app.dependency_overrides[get_citation_service] = lambda: svc

        resp = self.client.post(
            "/api/papers/vaultOnly/ask",
            json={"questions": [{"question": "What is the sample size?"}]},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["title"], "Vault Only Paper")
        self.assertEqual(body["evidence_source"], "abstract")
        mock_zot.get_pdf_full_text.assert_not_called()

    def test_ask_paper_errors_404_400_422_and_503(self):
        self._upsert_paper("N1", "noEvidence", status="unread")
        mock_zot = MagicMock()
        mock_zot.get_pdf_full_text.return_value = None
        mock_llm = MagicMock()

        svc = CitationService(
            index_service=self.idx,
            obsidian_service=self.obs,
            llm_service=mock_llm,
            zotero_service=mock_zot,
        )
        app.dependency_overrides[get_citation_service] = lambda: svc

        # 404: missing paper
        not_found = self.client.post(
            "/api/papers/missingPaper/ask",
            json={"questions": [{"question": "What is the study type?"}]},
        )
        self.assertEqual(not_found.status_code, 404)

        # 422: neither full-text, notes, nor abstract available
        no_ev = self.client.post(
            "/api/papers/noEvidence/ask",
            json={"questions": [{"question": "What is the study type?"}]},
        )
        self.assertEqual(no_ev.status_code, 422)
        mock_llm.chat_json.assert_not_called()

        # 422: empty or > 15 questions
        self.assertEqual(
            self.client.post(
                "/api/papers/noEvidence/ask", json={"questions": []}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/papers/noEvidence/ask",
                json={"questions": [{"question": f"Question {i}?"} for i in range(16)]},
            ).status_code,
            422,
        )

        # 400: invalid citekey / path traversal
        self.assertEqual(
            self.client.post(
                "/api/papers/bad..key/ask",
                json={"questions": [{"question": "What is the study type?"}]},
            ).status_code,
            400,
        )

        # Direct unit check for InvalidCitekeyError
        with self.assertRaises(InvalidCitekeyError):
            svc.ask_paper("../evil", [QuestionSpec(question="What is the study type?")])

        # 503: LLMUnavailableError via centralized handler
        self._upsert_paper("E1", "llmFail", status="read")
        self._write_note("llmFail", abstract="Some abstract.")
        mock_llm.chat_json.side_effect = LLMUnavailableError("GenAI offline")
        err_resp = self.client.post(
            "/api/papers/llmFail/ask",
            json={"questions": [{"question": "What is the study type?"}]},
        )
        self.assertEqual(err_resp.status_code, 503)
