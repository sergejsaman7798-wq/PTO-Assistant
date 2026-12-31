"""Хранение выделенных инженером областей PDF-чертежей."""
from datetime import datetime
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
    label = str(label or "").strip()
    if len(label) > 200:
        raise DrawingRegionError("Название области не должно превышать 200 символов.")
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
        return [dict(row) for row in rows]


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
