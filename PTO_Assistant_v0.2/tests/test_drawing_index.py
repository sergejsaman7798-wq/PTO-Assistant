import unittest

from app.drawing_index import DrawingIndexError, analyze_drawing_segments


class DrawingIndexTests(unittest.TestCase):
    def test_groups_fragments_by_pdf_page(self):
        result = analyze_drawing_segments([
            {"locator": "страница 2", "text": "Лист КЖ-02"},
            {"locator": "страница 2, таблица 1, строка 1", "text": "Масштаб 1:100"},
            {"locator": "страница 4", "text": "Лист АР-04"},
        ])
        self.assertEqual([page["page_number"] for page in result["pages"]], [2, 4])
        self.assertEqual(len(result["pages"][0]["facts"]), 2)

    def test_extracts_explicit_sheet_number(self):
        result = analyze_drawing_segments([
            {"locator": "страница 1", "text": "Обозначение листа: КЖ-12"}
        ])
        fact = result["pages"][0]["facts"][0]
        self.assertEqual((fact["type"], fact["value"]), ("sheet_number", "КЖ-12"))
        self.assertEqual(fact["status"], "needs_review")

    def test_extracts_title_scale_and_revision(self):
        result = analyze_drawing_segments([{
            "locator": "страница 3",
            "text": "Наименование листа: План фундаментов. Масштаб 1:200. Изм. 2",
        }])
        facts = {(fact["type"], fact["value"]) for fact in result["pages"][0]["facts"]}
        self.assertIn(("title", "План фундаментов"), facts)
        self.assertIn(("scale", "1:200"), facts)
        self.assertIn(("revision", "2"), facts)

    def test_extracts_axes_and_elevations_with_evidence(self):
        result = analyze_drawing_segments([{
            "locator": "страница 5",
            "text": "План в осях А-Б/1-4. Отм. +12.500",
        }])
        facts = {fact["type"]: fact for fact in result["pages"][0]["facts"]}
        self.assertEqual(facts["axis"]["value"], "А-Б/1-4")
        self.assertEqual(facts["elevation"]["value"], "+12.500")
        self.assertIn("Отм.", facts["elevation"]["evidence"])

    def test_duplicate_facts_are_not_repeated_within_page(self):
        result = analyze_drawing_segments([
            {"locator": "страница 1", "text": "Масштаб 1:100"},
            {"locator": "страница 1, таблица 1, строка 2", "text": "Масштаб 1:100"},
        ])
        self.assertEqual(len(result["pages"][0]["facts"]), 1)

    def test_non_page_locators_are_ignored(self):
        result = analyze_drawing_segments([
            {"locator": "абзац 1", "text": "Лист КЖ-02"}
        ])
        self.assertEqual(result["pages"], [])

    def test_groups_single_raster_image_as_page_one(self):
        result = analyze_drawing_segments([
            {"locator": "изображение", "text": "Лист КЖ-08"}
        ])
        self.assertEqual(result["pages"][0]["page_number"], 1)
        self.assertEqual(result["pages"][0]["facts"][0]["value"], "КЖ-08")

    def test_groups_multipage_raster_frames(self):
        result = analyze_drawing_segments([
            {"locator": "кадр 1", "text": "Лист АР-01"},
            {"locator": "кадр 2", "text": "Лист АР-02"},
        ])
        self.assertEqual([p["page_number"] for p in result["pages"]], [1, 2])
        self.assertEqual(
            [p["facts"][0]["value"] for p in result["pages"]], ["АР-01", "АР-02"]
        )

    def test_extracts_title_block_fields_from_separate_table_cells(self):
        result = analyze_drawing_segments([{
            "locator": "страница 7, таблица 1, строка 1",
            "text": "Обозначение листа | КЖ-17 | Наименование листа | План перекрытий | Масштаб | 1:100 | Изм. | 2",
        }])
        facts = {(fact["type"], fact["value"]) for fact in result["pages"][0]["facts"]}
        self.assertIn(("sheet_number", "КЖ-17"), facts)
        self.assertIn(("title", "План перекрытий"), facts)
        self.assertIn(("scale", "1:100"), facts)
        self.assertIn(("revision", "2"), facts)

    def test_table_header_without_values_does_not_create_facts(self):
        result = analyze_drawing_segments([{
            "locator": "страница 1, таблица 1, строка 1",
            "text": "Обозначение листа | Наименование листа | Масштаб | Изм.",
        }])
        self.assertEqual(result["pages"][0]["facts"], [])

    def test_empty_input_is_rejected(self):
        with self.assertRaises(DrawingIndexError):
            analyze_drawing_segments([])


if __name__ == "__main__":
    unittest.main()
