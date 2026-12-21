import unittest

from app.services.bibliography_parser import (
    BibRecord,
    dedupe_records,
    detect_format,
    parse_bib_records,
    parse_bibliography,
    parse_ris_records,
    serialize_records_to_ris,
    serialize_to_ris,
)


class TestBibliographyParser(unittest.TestCase):
    def test_parse_ris_extracts_authors_year_doi_and_quarantines_placeholders(self):
        ris_text = (
            "TY  - JOUR\n"
            "TI  - Crop <i>Yield</i> Prediction\n"
            "AU  - Smith, Alice\n"
            "AU  - Doe, Bob\n"
            "PY  - 2024/05/01\n"
            "UR  - https://doi.org/10.1000/XYZ.123\n"
            "AB  - First line\n"
            "  continued abstract.\n"
            "ER  - \n\n"
            "TY  - JOUR\n"
            "TI  - Placeholder Abstract Paper\n"
            "AB  - No abstract available.\n"
            "ER  - \n"
        )
        records = parse_ris_records(ris_text)
        self.assertEqual(len(records), 2)
        first, second = records
        self.assertEqual(first.title, "Crop Yield Prediction")
        self.assertEqual(first.authors, ("Smith, Alice", "Doe, Bob"))
        self.assertEqual(first.year, 2024)
        self.assertEqual(first.doi, "10.1000/xyz.123")
        self.assertEqual(first.abstract, "First line continued abstract.")
        self.assertEqual(first.source_format, "ris")
        self.assertIn("TY  - JOUR", first.raw_ris)
        self.assertEqual(second.abstract, "")

        # CP1252 bytes decoded cleanly
        cp1252_bytes = (
            "TY  - JOUR\nTI  - Caf\xe9 Studies\nAB  - Valid summary.\nER  - \n"
        ).encode("cp1252")
        parsed = parse_bibliography(cp1252_bytes, filename="export.ris")
        self.assertEqual(parsed.eligible[0].title, "Café Studies")

    def test_parse_bib_handles_macros_nested_braces_quotes_and_malformed(self):
        bib_text = """
        @comment{ignore this block}
        @preamble{"ignored"}
        @string{jname = "Journal of {AI} & ML"}

        @article{smith2025,
          title = {{Deep} Learning for {CO$_2$} -- A \\& B Review},
          author = {Smith, Alice and Doe, Bob and Lee, Carol},
          year = 2025,
          journal = jname # " Reports",
          url = {https://dx.doi.org/10.1000/BIB.2025},
          abstract = "Reviewed 42 studies across {2018--2024}
            with strong results."
        }

        @article{noabs2024,
          title = "Paper Without Abstract",
          year = {2024},
          abstract = {N/A}
        }

        @article{broken,
          title = {Unterminated
        """
        records = parse_bib_records(bib_text)
        self.assertEqual(len(records), 2)

        first = records[0]
        self.assertEqual(first.title, "Deep Learning for CO$_2$ - A & B Review")
        self.assertEqual(first.authors, ("Smith, Alice", "Doe, Bob", "Lee, Carol"))
        self.assertEqual(first.year, 2025)
        self.assertEqual(first.doi, "10.1000/bib.2025")
        self.assertEqual(
            first.abstract, "Reviewed 42 studies across 2018-2024 with strong results."
        )
        self.assertEqual(first.source_format, "bib")

        self.assertEqual(records[1].title, "Paper Without Abstract")
        self.assertEqual(records[1].abstract, "")

    def test_detect_format_by_extension_and_content(self):
        self.assertEqual(detect_format("", filename="refs.bib"), "bib")
        self.assertEqual(detect_format("", filename="refs.RIS"), "ris")
        self.assertEqual(detect_format("TY  - JOUR\nTI  - Test\nER  -\n"), "ris")
        self.assertEqual(detect_format("@article{k, title={Test}}"), "bib")
        with self.assertRaises(ValueError):
            detect_format("   ")
        with self.assertRaises(ValueError):
            detect_format("plain text without markers")

    def test_dedupe_cross_key_and_quarantine(self):
        r1 = BibRecord(
            record_index=1,
            title="Shared Study Title!",
            abstract="",
            doi=None,
            source_format="bib",
        )
        r2 = BibRecord(
            record_index=2,
            title="Shared Study Title",
            abstract="Full abstract available here.",
            doi="10.1000/SHARED.1",
            source_format="bib",
        )
        r3 = BibRecord(
            record_index=3,
            title="Alternate Title Variant",
            abstract="Short.",
            doi="10.1000/shared.1",
            source_format="ris",
        )
        r4 = BibRecord(
            record_index=4,
            title="Missing Abstract Only",
            abstract="",
            doi="10.1000/NOABS.1",
            source_format="ris",
        )

        deduped, removed = dedupe_records([r1, r2, r3, r4])
        self.assertEqual(removed, 2)
        self.assertEqual(len(deduped), 2)
        self.assertEqual(deduped[0].abstract, "Full abstract available here.")
        self.assertEqual(deduped[1].doi, "10.1000/NOABS.1")

        # Full parse_bibliography pipeline splits eligible vs no_abstract
        bib_dup = """
        @article{a, title={Same Paper}, abstract={}}
        @article{b, title={Same Paper}, doi={10.1000/same}, abstract={Rich abstract.}}
        @article{c, title={Only Title}, doi={10.1000/onlytitle}}
        """
        result = parse_bibliography(bib_dup, filename="refs.bib", dedupe=True)
        self.assertEqual(result.total_parsed, 3)
        self.assertEqual(result.duplicates_removed, 1)
        self.assertEqual(len(result.eligible), 1)
        self.assertEqual(len(result.no_abstract), 1)
        self.assertEqual(result.eligible[0].doi, "10.1000/same")
        self.assertEqual(result.no_abstract[0].doi, "10.1000/onlytitle")

    def test_serialize_to_ris_lossless_and_bib_round_trip(self):
        ris_record = BibRecord(
            record_index=1,
            title="Raw Title",
            abstract="Raw abstract.",
            doi="10.1000/raw",
            source_format="ris",
            raw_ris="TY  - CONF\nTI  - Raw Title\nER  - ",
        )
        self.assertEqual(
            serialize_to_ris(ris_record), "TY  - CONF\nTI  - Raw Title\nER  -"
        )

        bib_record = BibRecord(
            record_index=2,
            title="Bib Title",
            abstract="Synthesized abstract.",
            doi="10.1000/bib",
            authors=("Smith, Alice", "Doe, Bob"),
            year=2025,
            source_format="bib",
        )
        output = serialize_records_to_ris([bib_record])
        reparsed = parse_ris_records(output)
        self.assertEqual(len(reparsed), 1)
        self.assertEqual(reparsed[0].title, "Bib Title")
        self.assertEqual(reparsed[0].authors, ("Smith, Alice", "Doe, Bob"))
        self.assertEqual(reparsed[0].year, 2025)
        self.assertEqual(reparsed[0].doi, "10.1000/bib")
        self.assertEqual(reparsed[0].abstract, "Synthesized abstract.")
