import sys
import unittest
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.normative_registry import get_document, list_documents, validity_status


class NormativeRegistryTests(unittest.TestCase):
    def test_registry_contains_only_records_with_source_and_verification_date(self):
        documents = list_documents()
        self.assertGreaterEqual(len(documents), 3)
        for document in documents:
            self.assertTrue(document["official_url"])
            self.assertEqual(document["metadata_verified_on"], "2026-12-26")
            self.assertEqual(
                document["applicability_policy"],
                "requires_project_and_work_type_review",
            )

    def test_order_344_pr_has_current_amendment_effective_from_march_2026(self):
        document = get_document("ru-minstroy-344-pr-2023")
        self.assertIsNotNone(document)
        self.assertEqual(document["effective_from"], "2023-09-01")
        self.assertEqual(document["effective_until"], "2029-09-01")
        self.assertEqual(document["edition_effective_from"], "2026-03-01")
        self.assertEqual(
            document["amendments"][0]["designation"],
            "Приказ Минстроя России № 369/пр",
        )
        self.assertEqual(
            document["amendments"][0]["effective_from"], "2026-03-01"
        )

    def test_validity_uses_inclusive_start_and_exclusive_end(self):
        document = get_document("ru-minstroy-344-pr-2023")
        self.assertEqual(validity_status(document, "2023-08-31"), "not_yet_effective")
        self.assertEqual(validity_status(document, "2023-09-01"), "active")
        document["metadata_verified_on"] = "2030-01-01"
        self.assertEqual(validity_status(document, "2029-08-31"), "active")
        self.assertEqual(validity_status(document, "2029-09-01"), "expired")

    def test_sp_126_change_2_and_gost_51872_effective_dates_are_recorded(self):
        sp = get_document("sp-126-13330-2017")
        gost = get_document("gost-r-51872-2024")
        self.assertEqual(sp["amendments"][0]["effective_from"], "2025-01-27")
        self.assertEqual(gost["effective_from"], "2024-11-01")
        self.assertEqual(validity_status(sp, "2026-12-26"), "active")
        self.assertEqual(validity_status(gost, "2026-12-26"), "active")

    def test_future_date_after_metadata_verification_requires_refresh(self):
        document = get_document("sp-126-13330-2017")
        self.assertEqual(
            validity_status(document, "2027-01-01"),
            "not_verified_for_date",
        )

    def test_datetime_input_is_normalized_to_date(self):
        document = get_document("gost-r-51872-2024")
        self.assertEqual(
            validity_status(document, datetime(2026, 12, 26, 18, 30)),
            "active",
        )

    def test_registry_returns_defensive_copies(self):
        document = get_document("gost-r-51872-2024")
        document["title"] = "Изменённый текст"
        self.assertNotEqual(get_document("gost-r-51872-2024")["title"], "Изменённый текст")
        documents = list_documents()
        documents[0]["amendments"].clear()
        self.assertTrue(get_document("ru-minstroy-344-pr-2023")["amendments"])

    def test_sp_70_amendment_8_is_current_and_has_exact_effective_date(self):
        document = get_document("sp-70-13330-2012")
        self.assertIsNotNone(document)
        self.assertEqual(document["effective_from"], "2013-07-01")
        self.assertEqual(document["edition_effective_from"], "2026-07-04")
        self.assertEqual(document["amendments"][0]["designation"], "Изменение № 8 к СП 70.13330.2012")
        self.assertEqual(document["amendments"][0]["registration_number"], "353/пр")
        self.assertEqual(document["amendments"][0]["effective_from"], "2026-07-04")
        self.assertEqual(validity_status(document, "2026-07-03"), "active")
        self.assertEqual(validity_status(document, "2026-07-04"), "active")
        self.assertIn("монолитным бетонным", document["scope_summary"])

    def test_unknown_document_returns_none(self):
        self.assertIsNone(get_document("unknown"))


if __name__ == "__main__":
    unittest.main()
