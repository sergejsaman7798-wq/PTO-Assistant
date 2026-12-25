"""Консервативное восстановление строк таблиц по координатам OCR-слов."""
from statistics import median


def rows_from_tesseract_data(data, page_number, min_columns=4):
    """Преобразует TSV-слова Tesseract в строки по вертикальному положению.

    Tesseract может назначить ячейки одной визуальной строки разным блокам.
    Поэтому блоки/абзацы не используются как границы строк: слова группируются
    по координате центра строки, а колонки разделяются только широкими пробелами.
    """
    required = ("text", "left", "top", "width", "height")
    if not isinstance(data, dict) or any(key not in data for key in required):
        return []

    words = []
    char_widths = []
    heights = []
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
        except (TypeError, ValueError, IndexError):
            continue
        if width <= 0 or height <= 0:
            continue
        center_y = top + height / 2.0
        words.append((center_y, left, top, width, height, token))
        char_widths.append(width / max(1, len(token)))
        heights.append(height)

    if not words:
        return []

    # Порог зависит от масштаба скана и высоты символов.
    gap_threshold = max(20.0, median(char_widths) * 2.8)
    line_tolerance = max(5.0, median(heights) * 0.65)

    # Сначала собираем слова по близкой вертикальной координате центра.
    line_groups = []
    for word in sorted(words, key=lambda item: (item[0], item[1])):
        center_y = word[0]
        matching_group = None
        best_distance = None
        for group in reversed(line_groups):
            group_center = median(item[0] for item in group)
            distance = abs(center_y - group_center)
            if distance <= line_tolerance and (best_distance is None or distance < best_distance):
                matching_group = group
                best_distance = distance
            if center_y - group_center > line_tolerance:
                break
        if matching_group is None:
            line_groups.append([word])
        else:
            matching_group.append(word)

    segments = []
    row_number = 0
    for line_words in line_groups:
        line_words.sort(key=lambda item: item[1])
        cells = []
        current = [line_words[0][5]]
        previous_right = line_words[0][1] + line_words[0][3]
        for word in line_words[1:]:
            left, width, token = word[1], word[3], word[5]
            gap = left - previous_right
            if gap >= gap_threshold:
                cells.append(" ".join(current))
                current = [token]
            else:
                current.append(token)
            previous_right = max(previous_right, left + width)
        cells.append(" ".join(current))

        if len(cells) < min_columns:
            continue
        row_number += 1
        segments.append({
            "locator": f"страница {page_number}, таблица OCR, строка {row_number}",
            "text": " | ".join(cells),
        })
    return segments
