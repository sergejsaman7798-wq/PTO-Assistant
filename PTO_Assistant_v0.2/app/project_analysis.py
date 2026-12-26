"""Детерминированное извлечение реквизитов строительных документов с источниками."""
import json
import re
from . import database as db
from . import document_processing

CLASSIFIERS = {
    "АОСР": ("акт освидетельствования скрытых работ", "аоср", "скрытых работ"),
    "Рабочая документация": ("рабочая документация", "рабочие чертежи", "р.д.", "рд-"),
    "Проектная документация": ("проектная документация", "пояснительная записка", "проект"),
    "Исполнительная схема": ("исполнительная схема", "исполнительный чертёж", "исполнительный чертеж"),
    "КС-2": ("кс-2", "акт о приемке выполненных работ", "акт о приёмке выполненных работ"),
    "Ведомость объёмов": ("ведомость объемов", "ведомость объёмов", "объемы работ", "объёмы работ"),
    "Паспорт / сертификат": ("сертификат соответствия", "паспорт качества", "паспорт изделия"),
    "Журнал работ": ("общий журнал работ", "журнал бетонных работ", "журнал производства работ"),
}
PROJECT_CODE = re.compile(r"(?<![А-ЯA-Z0-9])(?=[А-ЯA-Z0-9./_-]*[A-ZА-Я])(?=[А-ЯA-Z0-9./_-]*\d)[А-ЯA-Z0-9][А-ЯA-Z0-9./_-]{3,}(?![А-ЯA-Z0-9])")
AXIS = re.compile(r"(?i)(?:оси?\s*)?\b([А-ЯA-Z]{1,2}\s*[-–]?\s*\d{1,3}(?:\s*[-–:]\s*[А-ЯA-ZА-Я]?\d{1,3})?)\b")
# Допускаем распространённые формы: "Отм. +12.500", "отметка -0,300".
ELEVATION = re.compile(r"(?i)(?:отм\.?|отметка)\s*([+−-]?\d+(?:[.,]\d+)?)")
QUANTITY = re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*(м3|м³|м2|м²|м\.п\.?|тн|т|кг|шт\.?|компл\.?)(?![А-ЯA-Z])")
MATERIAL_TERMS = ("бетон", "арматур", "кирпич", "раствор", "щебень", "песок", "гидроизоляц", "утеплител", "труба", "кабель", "сталь", "асфальтобетон")

def _fact(value, locator, snippet, confidence):
    return {"value": value, "source_locator": locator, "evidence": snippet[:500], "confidence": confidence}

def analyze_segments(segments, filename=""):
    """Извлекает только явно подтверждённые шаблонами значения; не додумывает пропуски."""
    if not segments:
        raise ValueError("Нет извлечённого текста. Сначала проиндексируйте документ.")
    corpus = " ".join(p["text"] for p in segments).casefold()
    name = str(filename or "").casefold()
    doc_type = None
    matched_term = None
    # Сначала определяем тип по самому раннему подтверждённому фрагменту,
    # а не по порядку словаря классификаторов.
    for part in segments:
        lower = part["text"].casefold()
        candidates = []
        for label, terms in CLASSIFIERS.items():
            for term in terms:
                position = lower.find(term.casefold())
                if position >= 0:
                    candidates.append((position, -len(term), label, term.casefold()))
        if candidates:
            _, _, doc_type, matched_term = min(candidates)
            break
    # Имя файла — только резервная подсказка, не доказательство для факта.
    if doc_type is None:
        for label, terms in CLASSIFIERS.items():
            term = next((t for t in terms if t.casefold() in name), None)
            if term:
                doc_type, matched_term = label, term.casefold()
                break
    facts = {"document_type": [], "project_codes": [], "axes": [], "elevations": [], "materials": [], "quantities": [], "work_types": []}
    seen_work = set()
    for part in segments:
        source_text = part["text"]
        locator = part["locator"]
        lower = source_text.casefold()
        if doc_type and not facts["document_type"]:
            if matched_term and matched_term in lower:
                facts["document_type"].append(_fact(doc_type, locator, source_text, "medium"))
        for match in PROJECT_CODE.finditer(source_text):
            value = match.group(0).strip(" .,/")
            if value and not any(x["value"] == value for x in facts["project_codes"]):
                facts["project_codes"].append(_fact(value, locator, source_text, "medium"))
        for match in AXIS.finditer(source_text):
            value = re.sub(r"\s+", "", match.group(1)).upper()
            if not any(x["value"] == value for x in facts["axes"]):
                facts["axes"].append(_fact(value, locator, source_text, "low"))
        for match in ELEVATION.finditer(source_text):
            value = match.group(1).replace(",", ".").lstrip("+")
            if not any(x["value"] == value for x in facts["elevations"]):
                facts["elevations"].append(_fact(value, locator, source_text, "high"))
        for term in MATERIAL_TERMS:
            if term in lower and not any(x["value"] == term for x in facts["materials"]):
                facts["materials"].append(_fact(term, locator, source_text, "low"))
        for match in QUANTITY.finditer(source_text):
            value = match.group(0).strip()
            if not any(x["value"] == value and x["source_locator"] == locator for x in facts["quantities"]):
                facts["quantities"].append(_fact(value, locator, source_text, "low"))
        for term in ("устройство", "монтаж", "бетонирование", "армирование", "разработка грунта", "укладка"):
            pos = lower.find(term)
            if pos >= 0:
                start, end = max(0, pos - 35), min(len(source_text), pos + len(term) + 65)
                snippet = source_text[start:end].strip()
                key = (locator, term)
                if key not in seen_work:
                    seen_work.add(key)
                    facts["work_types"].append(_fact(snippet, locator, source_text, "low"))
    return {"schema_version": 1, "document_type": doc_type, "facts": facts,
            "notice": "Автоматические совпадения требуют проверки инженером. Неустановленные сведения не заполняются."}

def analyze_document(document_id):
    with db.connect() as con:
        doc = con.execute("SELECT id, original_name FROM documents WHERE id=?", (document_id,)).fetchone()
    if not doc:
        raise ValueError("Документ не найден.")

    # Не доверяем сохранённому индексу: файл мог измениться после предыдущего
    # извлечения. Повторная индексация проверяет SHA-256/размер и атомарно
    # обновляет текст только после успешного извлечения.
    document_processing.index_document(document_id)
    with db.connect() as con:
        rows = con.execute("SELECT locator, text FROM document_text WHERE document_id=? ORDER BY id", (document_id,)).fetchall()
    result = analyze_segments([dict(row) for row in rows], doc["original_name"])
    payload = json.dumps(result, ensure_ascii=False)
    with db.connect() as con:
        con.execute("""INSERT INTO document_analysis(document_id, schema_version, result_json, analyzed_at)
                       VALUES(?, ?, ?, datetime('now'))
                       ON CONFLICT(document_id) DO UPDATE SET schema_version=excluded.schema_version,
                       result_json=excluded.result_json, analyzed_at=excluded.analyzed_at""",
                    (document_id, result["schema_version"], payload))
    return result
