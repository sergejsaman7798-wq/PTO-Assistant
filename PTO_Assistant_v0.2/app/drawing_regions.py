"""Хранение выделенных инженером областей чертежей."""
from datetime import datetime
import json
import math
from . import database as db


class DrawingRegionError(ValueError):
    """Ошибка проверки или сохранения выделенной области."""


def _positive_id(value, field):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DrawingRegionError(f"Некорректный идентификатор: {field}.")
    return value


def _finite(value, field):
    if isinstance(value, bool):
        raise DrawingRegionError(f"Некорректное значение координаты: {field}.")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DrawingRegionError(f"Некорректное значение координаты: {field}.") from exc
    if not math.isfinite(number):
        raise DrawingRegionError(f"Координата {field} должна быть конечным числом.")
    return number


DRAWING_IMAGE_FORMATS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}


def _require_drawing(con, document_id):
    from pathlib import Path
    row = con.execute(
        "SELECT id, original_name, file_extension FROM documents WHERE id=?",
        (document_id,),
    ).fetchone()
    if row is None:
        raise DrawingRegionError("Документ не найден.")
    extension = str(row["file_extension"] or Path(row["original_name"]).suffix).lower()
    if extension != ".pdf" and extension not in DRAWING_IMAGE_FORMATS:
        raise DrawingRegionError(
            "Области можно сохранять для PDF и растровых сканов "
            "(PNG, JPG, TIFF, BMP). DWG пока не поддерживается."
        )
    return row


def _validate_label(label):
    label = str(label or "").strip()
    if len(label) > 200:
        raise DrawingRegionError("Название области не должно превышать 200 символов.")
    return label


def _orientation(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_intersect(a, b, c, d, eps=1e-10):
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    ):
        return True
    def on_segment(p, q, r):
        return (min(p[0], r[0]) - eps <= q[0] <= max(p[0], r[0]) + eps
                and min(p[1], r[1]) - eps <= q[1] <= max(p[1], r[1]) + eps)
    return (
        (abs(o1) <= eps and on_segment(a, c, b))
        or (abs(o2) <= eps and on_segment(a, d, b))
        or (abs(o3) <= eps and on_segment(c, a, d))
        or (abs(o4) <= eps and on_segment(c, b, d))
    )


def validate_polygon(points):
    """Проверяет замкнутый простой контур в нормализованных координатах."""
    if not isinstance(points, (list, tuple)) or len(points) < 3:
        raise DrawingRegionError("Для контура нужны минимум три различные вершины.")
    normalized = []
    for index, point in enumerate(points):
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise DrawingRegionError(f"Некорректная вершина №{index + 1}.")
        x, y = _finite(point[0], "X"), _finite(point[1], "Y")
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise DrawingRegionError("Вершина контура выходит за границы листа.")
        normalized.append((x, y))
    if len(set(normalized)) < 3:
        raise DrawingRegionError("Для контура нужны минимум три различные вершины.")
    if normalized[0] == normalized[-1]:
        normalized.pop()
    if len(set(normalized)) != len(normalized):
        raise DrawingRegionError("Повторяющиеся вершины нужно удалить или переместить.")
    # Сначала проверяем наложение соседних сторон. Обычная общая вершина
    # допустима, но если две коллинеарные стороны выходят из неё в одном
    # направлении, они частично накладываются друг на друга.
    count = len(normalized)
    for i in range(count):
        previous = normalized[(i - 1) % count]
        current = normalized[i]
        following = normalized[(i + 1) % count]
        if abs(_orientation(previous, current, following)) <= 1e-10:
            first = (previous[0] - current[0], previous[1] - current[1])
            second = (following[0] - current[0], following[1] - current[1])
            if first[0] * second[0] + first[1] * second[1] > 1e-10:
                raise DrawingRegionError(
                    "Соседние стороны контура накладываются друг на друга. Исправь вершины."
                )
    # У "бантика" (bow-tie) знаковая площадь может быть нулевой,
    # но первичная ошибка именно самопересечение.
    for i in range(count):
        a, b = normalized[i], normalized[(i + 1) % count]
        for j in range(i + 1, count):
            # Соседние стороны имеют общую вершину и не считаются самопересечением.
            if j == i or j == (i + 1) % count or (j + 1) % count == i:
                continue
            c, d = normalized[j], normalized[(j + 1) % count]
            if _segments_intersect(a, b, c, d):
                raise DrawingRegionError("Контур пересекает сам себя. Исправь вершины.")
    area2 = sum(
        normalized[i][0] * normalized[(i + 1) % len(normalized)][1]
        - normalized[(i + 1) % len(normalized)][0] * normalized[i][1]
        for i in range(len(normalized))
    )
    if abs(area2) <= 1e-10:
        raise DrawingRegionError("Площадь контура равна нулю: измени положение вершин.")
    return normalized


def add_region(document_id, page_number, x, y, width, height, page_width, page_height, label=""):
    """Сохраняет прямоугольник в нормализованных координатах страницы (0..1)."""
    document_id = _positive_id(document_id, "документа")
    page_number = _positive_id(page_number, "страницы")
    x, y = _finite(x, "X"), _finite(y, "Y")
    width, height = _finite(width, "ширина"), _finite(height, "высота")
    page_width, page_height = _finite(page_width, "ширина страницы"), _finite(page_height, "высота страницы")
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < width <= 1 and 0 < height <= 1):
        raise DrawingRegionError("Область должна находиться внутри страницы и иметь ненулевой размер.")
    if x + width > 1.000001 or y + height > 1.000001:
        raise DrawingRegionError("Выделенная область выходит за границы страницы.")
    if page_width <= 0 or page_height <= 0:
        raise DrawingRegionError("Размеры страницы должны быть положительными.")
    label = _validate_label(label)
    with db.connect() as con:
        _require_drawing(con, document_id)
        cur = con.execute(
            """INSERT INTO drawing_regions(
                document_id,page_number,x,y,width,height,page_width,page_height,label,created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (document_id,page_number,x,y,width,height,page_width,page_height,label,
             datetime.now().isoformat(timespec="seconds")),
        )
        return cur.lastrowid


def add_polygon_region(document_id, page_number, points, page_width, page_height, label=""):
    """Сохраняет произвольный замкнутый контур; точки заданы относительно листа (0..1)."""
    document_id = _positive_id(document_id, "документа")
    page_number = _positive_id(page_number, "страницы")
    page_width = _finite(page_width, "ширина страницы")
    page_height = _finite(page_height, "высота страницы")
    if page_width <= 0 or page_height <= 0:
        raise DrawingRegionError("Размеры страницы должны быть положительными.")
    polygon = validate_polygon(points)
    label = _validate_label(label)
    xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
    x, y = min(xs), min(ys)
    width, height = max(xs) - x, max(ys) - y
    if width <= 0 or height <= 0:
        raise DrawingRegionError("Контур должен иметь ненулевую ширину и высоту.")
    encoded = json.dumps(polygon, ensure_ascii=False, separators=(",", ":"))
    with db.connect() as con:
        _require_drawing(con, document_id)
        cur = con.execute(
            """INSERT INTO drawing_regions(
                document_id,page_number,x,y,width,height,page_width,page_height,label,created_at,polygon_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (document_id,page_number,x,y,width,height,page_width,page_height,label,
             datetime.now().isoformat(timespec="seconds"),encoded),
        )
        return cur.lastrowid


def list_regions(document_id, page_number=None):
    document_id = _positive_id(document_id, "документа")
    if page_number is not None:
        page_number = _positive_id(page_number, "страницы")
    with db.connect() as con:
        _require_drawing(con, document_id)
        if page_number is None:
            rows = con.execute(
                "SELECT * FROM drawing_regions WHERE document_id=? ORDER BY page_number,id",
                (document_id,),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM drawing_regions WHERE document_id=? AND page_number=? ORDER BY id",
                (document_id,page_number),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            raw = item.get("polygon_json")
            if raw:
                try:
                    item["points"] = validate_polygon(json.loads(raw))
                    item["geometry_type"] = "polygon"
                except (ValueError, TypeError, json.JSONDecodeError):
                    # Повреждённая геометрия не должна ломать просмотр остальных областей.
                    item["points"] = None
                    item["geometry_type"] = "invalid"
            else:
                item["points"] = None
                item["geometry_type"] = "rectangle"
            result.append(item)
        return result


def delete_region(region_id, document_id):
    region_id = _positive_id(region_id, "области")
    document_id = _positive_id(document_id, "документа")
    with db.connect() as con:
        _require_drawing(con, document_id)
        cur = con.execute(
            "DELETE FROM drawing_regions WHERE id=? AND document_id=?",
            (region_id,document_id),
        )
        return cur.rowcount == 1
