"""Локальный геометрический анализ листов чертежей без облачных сервисов.

Модуль выделяет только геометрические кандидаты (линии и прямоугольные контуры).
Он не определяет назначение узла, материал, объём работ или соответствие проекту.
Все координаты нормализованы относительно исходного изображения.
"""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps


class DrawingGeometryError(ValueError):
    """Ошибка подготовки изображения к геометрическому анализу."""


def _load_grayscale(image):
    if isinstance(image, (str, Path)):
        try:
            with Image.open(image) as opened:
                gray = np.asarray(ImageOps.exif_transpose(opened).convert("L"))
        except Exception as exc:
            raise DrawingGeometryError(f"Не удалось открыть изображение чертежа: {exc}") from exc
    elif isinstance(image, Image.Image):
        try:
            gray = np.asarray(ImageOps.exif_transpose(image).convert("L"))
        except Exception as exc:
            raise DrawingGeometryError(f"Не удалось подготовить изображение чертежа: {exc}") from exc
    else:
        raise DrawingGeometryError("Для анализа требуется путь к изображению или объект PIL.Image.")
    if gray.ndim != 2 or gray.size == 0:
        raise DrawingGeometryError("Изображение чертежа пустое или имеет неподдерживаемый формат.")
    height, width = gray.shape
    if width < 64 or height < 64:
        raise DrawingGeometryError("Разрешение изображения слишком мало для геометрического анализа.")
    return gray, width, height


def _normal_rect(x, y, width, height, page_width, page_height):
    return {
        "x": round(x / page_width, 6),
        "y": round(y / page_height, 6),
        "width": round(width / page_width, 6),
        "height": round(height / page_height, 6),
    }


def analyze_drawing_image(image, max_dimension=2400):
    """Возвращает кандидаты линий и замкнутых прямоугольных контуров.

    Вход: путь или PIL.Image. Анализ CPU-only; исходное изображение не изменяется.
    """
    if isinstance(max_dimension, bool) or not isinstance(max_dimension, int) or max_dimension < 256:
        raise DrawingGeometryError("max_dimension должен быть целым числом не меньше 256.")
    gray, original_width, original_height = _load_grayscale(image)
    scale = min(1.0, max_dimension / max(original_width, original_height))
    if scale < 1.0:
        work_width = max(1, round(original_width * scale))
        work_height = max(1, round(original_height * scale))
        gray = cv2.resize(gray, (work_width, work_height), interpolation=cv2.INTER_AREA)
    else:
        work_width, work_height = original_width, original_height

    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV, 31, 12,
    )
    min_line_length = max(30, round(min(work_width, work_height) * 0.035))
    horizontal_kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (max(15, work_width // 35), 1)
    )
    vertical_kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (1, max(15, work_height // 35))
    )
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, horizontal_kernel)
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vertical_kernel)
    line_mask = cv2.bitwise_or(horizontal, vertical)

    lines = []
    for orientation, mask in (("horizontal", horizontal), ("vertical", vertical)):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, width, height = cv2.boundingRect(contour)
            length = width if orientation == "horizontal" else height
            if length < min_line_length:
                continue
            if orientation == "horizontal" and height > max(8, work_height * 0.015):
                continue
            if orientation == "vertical" and width > max(8, work_width * 0.015):
                continue
            lines.append({
                "type": "line",
                "orientation": orientation,
                "bounds": _normal_rect(x, y, width, height, work_width, work_height),
                "length_ratio": round(length / (work_width if orientation == "horizontal" else work_height), 6),
                "confidence": "medium",
                "status": "needs_review",
                "evidence": "Линейный фрагмент выделен морфологическим анализом изображения.",
            })

    contours, _ = cv2.findContours(line_mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    rectangles = []
    seen = set()
    for contour in contours:
        perimeter = cv2.arcLength(contour, True)
        if perimeter <= 0:
            continue
        approx = cv2.approxPolyDP(contour, 0.018 * perimeter, True)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue
        x, y, width, height = cv2.boundingRect(approx)
        area_ratio = (width * height) / float(work_width * work_height)
        if width < 12 or height < 12 or not 0.0002 <= area_ratio <= 0.45:
            continue
        aspect = width / float(height)
        if aspect < 0.08 or aspect > 12:
            continue
        key = (round(x / 8), round(y / 8), round(width / 8), round(height / 8))
        if key in seen:
            continue
        seen.add(key)
        rectangles.append({
            "type": "rectangular_contour",
            "bounds": _normal_rect(x, y, width, height, work_width, work_height),
            "area_ratio": round(area_ratio, 6),
            "confidence": "low",
            "status": "needs_review",
            "evidence": "Обнаружен замкнутый четырёхугольный контур; назначение не определялось.",
        })

    return {
        "schema_version": 1,
        "image_size": {"width": original_width, "height": original_height},
        "analysis_size": {"width": work_width, "height": work_height},
        "lines": sorted(lines, key=lambda item: (item["orientation"], item["bounds"]["y"], item["bounds"]["x"])),
        "rectangular_contours": sorted(rectangles, key=lambda item: (item["bounds"]["y"], item["bounds"]["x"])),
        "notice": (
            "Это геометрические кандидаты, а не распознанные конструктивные элементы. "
            "Проверь каждый результат по исходному листу; автоматическое подтверждение не выполняется."
        ),
    }
