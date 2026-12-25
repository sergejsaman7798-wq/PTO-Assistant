"""Сводный профиль объекта на основе подтверждённых фрагментов документов."""
from . import database as db
from . import project_analysis

FACT_KEYS = (
    "document_type", "project_codes", "axes", "elevations",
    "materials", "quantities", "work_types",
)


def build_project_profile(project_id):
    """Анализирует документы объекта и собирает факты с указанием исходного файла и места."""
    with db.connect() as con:
        project = con.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone()
        documents = con.execute(
            "SELECT id, original_name FROM documents WHERE project_id=? ORDER BY id",
            (project_id,),
        ).fetchall()
    if project is None:
        raise ValueError("Объект не найден.")

    profile = {
        "project_id": project_id,
        "documents_total": len(documents),
        "documents_analyzed": 0,
        "documents_failed": [],
        "facts": {key: [] for key in FACT_KEYS},
    }
    for document in documents:
        try:
            result = project_analysis.analyze_document(document["id"])
            profile["documents_analyzed"] += 1
            facts = result.get("facts", {})
            document_type = result.get("document_type")
            if document_type and not facts.get("document_type"):
                facts = dict(facts)
                facts["document_type"] = [{
                    "value": document_type,
                    "source_locator": "тип не подтверждён фрагментом",
                    "evidence": "",
                    "confidence": "low",
                }]
            for key in FACT_KEYS:
                for fact in facts.get(key, []):
                    item = dict(fact)
                    item["document_id"] = document["id"]
                    item["document_name"] = document["original_name"]
                    profile["facts"][key].append(item)
        except Exception as exc:
            profile["documents_failed"].append({
                "document_id": document["id"],
                "name": document["original_name"],
                "error": str(exc),
            })
    return profile
