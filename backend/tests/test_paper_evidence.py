import unittest
from unittest.mock import MagicMock

from app.services.obsidian_service import ObsidianService
from app.services.paper_evidence import (
    PaperEvidence,
    format_evidence_blob,
    load_library_evidence,
)


def _make_note(
    *,
    abstract: str = "",
    highlights: str = "",
    llm_summary: str = "",
    personal_notes: str = "",
) -> dict[str, str]:
    parts: list[str] = []
    if abstract:
        parts.append(f"> [!ABSTRACT]\n> {abstract}")
    if highlights:
        parts.append(f"## 💡 Key Findings\n{highlights}")
    if llm_summary:
        parts.append(f"## 🤖 LLM Analysis\n{llm_summary}")
    if personal_notes:
        parts.append(f"{ObsidianService.PERSONAL_NOTES_HEADER}\n{personal_notes}")
    return {"content": "\n\n".join(parts)}


class TestPaperEvidence(unittest.TestCase):
    def test_full_text_and_notes_priority(self):
        obs = MagicMock()
        obs.get_literature_note.return_value = _make_note(
            abstract="Short abstract.",
            highlights="- Key point ([p. 2](zotero://open-pdf/library/items/ABC?page=2))",
            personal_notes="Useful benchmark comparison.",
        )
        zot = MagicMock()
        pdf_text = "[Page 1]\n" + ("Method details and results. " * 30)
        zot.get_pdf_full_text.return_value = pdf_text

        paper = {
            "key": "ITEM1",
            "citekey": "smith2025",
            "title": "Benchmark Study",
            "authors": ["Smith, A."],
            "year": 2025,
        }
        evidence = load_library_evidence(paper, obs, zot, max_chars=5_000)

        self.assertEqual(evidence.evidence_source, "full-text")
        self.assertTrue(evidence.has_notes)
        self.assertTrue(evidence.has_full_text)
        self.assertFalse(evidence.pdf_truncated)
        self.assertEqual(evidence.warnings, [])
        self.assertIn("(p. 2)", evidence.highlights)
        self.assertNotIn("zotero://", evidence.highlights)

        blob = format_evidence_blob(evidence)
        self.assertIn("Paper: [@smith2025] Benchmark Study (2025)", blob)
        self.assertIn("[USER NOTES & HIGHLIGHTS — PRIORITIZE]", blob)
        self.assertIn("Personal Notes:\nUseful benchmark comparison.", blob)
        self.assertIn("[FULL-TEXT PDF PAGES]", blob)
        self.assertNotIn("[ABSTRACT]", blob)

    def test_fallback_order_notes_abstract_and_neither(self):
        obs = MagicMock()
        zot = MagicMock()
        zot.get_pdf_full_text.return_value = "Too short PDF"  # < 500 chars

        paper = {
            "key": "ITEM2",
            "citekey": "doe2024",
            "title": "Fallback Paper",
            "authors": [],
            "year": None,
        }

        obs.get_literature_note.return_value = _make_note(
            abstract="Fallback abstract.",
            llm_summary="Concise LLM summary.",
            personal_notes="Important caveat.",
        )
        ev_notes = load_library_evidence(paper, obs, zot)
        self.assertEqual(ev_notes.evidence_source, "my-notes")
        self.assertTrue(ev_notes.has_notes)
        self.assertFalse(ev_notes.has_full_text)
        blob_notes = format_evidence_blob(ev_notes)
        self.assertIn("[LLM SUMMARY]", blob_notes)
        self.assertIn("[ABSTRACT]", blob_notes)

        obs.get_literature_note.return_value = _make_note(abstract="Note abstract.")
        zot.get_pdf_full_text.return_value = None
        ev_note_abs = load_library_evidence(paper, obs, zot)
        self.assertEqual(ev_note_abs.evidence_source, "abstract")
        self.assertEqual(ev_note_abs.abstract, "Note abstract.")

        obs.get_literature_note.return_value = None
        paper_with_abs = {**paper, "abstract": "Index abstract fallback."}
        ev_idx_abs = load_library_evidence(paper_with_abs, obs, zot)
        self.assertEqual(ev_idx_abs.evidence_source, "abstract")
        self.assertEqual(ev_idx_abs.abstract, "Index abstract fallback.")

        ev_none = load_library_evidence(paper, obs, zot)
        self.assertEqual(ev_none.evidence_source, "neither")

    def test_pdf_error_captured_in_warnings(self):
        obs = MagicMock()
        obs.get_literature_note.return_value = _make_note(abstract="Only abstract.")
        zot = MagicMock()
        zot.get_pdf_full_text.side_effect = RuntimeError("PDF reader failed")

        paper = {"key": "BAD1", "citekey": "err2025", "title": "Err Paper"}
        with self.assertLogs("app.services.paper_evidence", level="WARNING"):
            evidence = load_library_evidence(paper, obs, zot)

        self.assertEqual(evidence.evidence_source, "abstract")
        self.assertFalse(evidence.has_full_text)
        self.assertFalse(evidence.pdf_truncated)
        self.assertEqual(len(evidence.warnings), 1)
        self.assertIn("PDF reader failed", evidence.warnings[0])

    def test_pdf_truncated_flags_only_body_or_fetch_cut(self):
        obs = MagicMock()
        obs.get_literature_note.return_value = None
        zot = MagicMock()
        paper = {"key": "LEN1", "citekey": "long2025", "title": "Long Paper"}

        body = "Section text. " * 60
        with_refs = f"{body}\n\nReferences\n" + ("[1] Ref entry.\n" * 40)
        zot.get_pdf_full_text.return_value = with_refs
        ev_refs_only = load_library_evidence(
            paper, obs, zot, max_chars=2_000, fetch_max_chars=10_000
        )
        self.assertTrue(ev_refs_only.has_full_text)
        self.assertFalse(ev_refs_only.pdf_truncated)

        ev_middle_cut = load_library_evidence(
            paper, obs, zot, max_chars=600, fetch_max_chars=10_000
        )
        self.assertTrue(ev_middle_cut.has_full_text)
        self.assertTrue(ev_middle_cut.pdf_truncated)

        zot.get_pdf_full_text.return_value = body
        ev_fetch_cut = load_library_evidence(
            paper, obs, zot, max_chars=5_000, fetch_max_chars=len(body)
        )
        self.assertTrue(ev_fetch_cut.has_full_text)
        self.assertTrue(ev_fetch_cut.pdf_truncated)

    def test_from_bib_record_and_blob_without_citekey(self):
        ev_abs = PaperEvidence.from_bib_record(
            title="  Scoping Title  ",
            abstract="  Summary of 42 studies.  ",
            authors=["Lee, B."],
            year=2023,
        )
        self.assertEqual(ev_abs.evidence_source, "abstract")
        self.assertEqual(ev_abs.title, "Scoping Title")
        self.assertEqual(ev_abs.abstract, "Summary of 42 studies.")
        self.assertFalse(ev_abs.has_notes)
        self.assertFalse(ev_abs.has_full_text)
        self.assertFalse(ev_abs.pdf_truncated)

        blob = format_evidence_blob(ev_abs)
        self.assertTrue(blob.startswith("Paper: Scoping Title (2023)"))
        self.assertNotIn("[@", blob)
        self.assertIn("[ABSTRACT]\nSummary of 42 studies.", blob)

        ev_empty = PaperEvidence.from_bib_record(title="", abstract="   ")
        self.assertEqual(ev_empty.title, "Untitled")
        self.assertEqual(ev_empty.evidence_source, "neither")
