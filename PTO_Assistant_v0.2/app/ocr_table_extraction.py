"""Консервативное восстановление строк таблиц по координатам OCR-слов."""
from collections import defaultdict
from statistics import median


def rows_from_tesseract_data(data, page_number, min_columns=4):
    """Преобразует TSV-слова Tesseract в строки только при явных широких разрывах колонок.

    Обычные пробелы между словами сохраняются. Граница колонки ставится лишь
    при большом горизонтальном промежутке; сомнительные строки отбрасываются.
    """
    required = ("text", "left", "top", "width", "height", "block_num", "par_num", "line_num")
    if not isinstance(data, dict) or any(key not in data for key in required):
        return []

    words = []
    char_widths = []
    count = len(data.get("text", []))
    for index in range(count):
        token = str(data["text"][index] or "").strip()
        if not token:
            continue
        try:
            left = int(data["left"][index])
            top = int(data["top"][index])
            width = int(data["width"][index])
            height = int(data["height"][index])
            block = int(data["block_num"][index])
            paragraph = int(data["par_num"][index])
            line = int(data["line_num"][index])
        except (TypeError, ValueError, IndexError):
            continue
        if width <= 0 or height <= 0:
            continue
        words.append((block, paragraph, line, left, top, width, height, token))
        char_widths.append(width / max(1, len(token)))

    if not words:
        return []

    # Порог масштабируется с разрешением скана и размером шрифта.
    gap_threshold = max(20.0, median(char_widths) * 2.8)
    grouped = defaultdict(list)
    for word in words:
        grouped[word[:3]].append(word)

    segments = []
    row_number = 0
    for key in sorted(grouped):
        line_words = sorted(grouped[key], key=lambda item: item[3])
        cells = []
        current = [line_words[0][7]]
        previous_right = line_words[0][3] + line_words[0][5]
        for word in line_words[1:]:
            gap = word[3] - previous_right
            if gap >= gap_threshold:
                cells.append(" ".join(current))
                current = [word[7]]
            else:
                current.append(word[7])
            previous_right = max(previous_right, word[3] + word[5])
        cells.append(" ".join(current))

        if len(cells) < min_columns:
            continue
        row_number += 1
        segments.append({
            "locator": f"страница {page_number}, таблица OCR, строка {row_number}",
            "text": " | ".join(cells),
        })
    return segments
