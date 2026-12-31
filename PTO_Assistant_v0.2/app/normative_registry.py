"""Проверенный реестр реквизитов нормативных документов.

Реестр фиксирует только подтверждённые метаданные и временные границы.
Он НЕ определяет применимость нормы к конкретному виду работ и не подтверждает
соответствие документа требованиям. Применимость должна проверяться отдельно
по предмету работ, проекту, договору и контексту объекта.
"""
from copy import deepcopy
from datetime import date, datetime


NORMATIVE_DOCUMENTS = (
    {
        "id": "ru-minstroy-344-pr-2023",
        "designation": "Приказ Минстроя России № 344/пр",
        "title": (
            "Об утверждении состава и порядка ведения исполнительной документации "
            "при строительстве, реконструкции, капитальном ремонте объектов "
            "капитального строительства"
        ),
        "document_type": "приказ",
        "issuer": "Минстрой России",
        "adopted_on": "2023-05-16",
        "registered_on": "2023-05-31",
        "registration_number": "73652",
        "published_on": "2023-06-01",
        "effective_from": "2023-09-01",
        "effective_until": "2029-09-01",
        "edition_effective_from": "2026-03-01",
        "edition_note": (
            "Редакция с учётом приказа Минстроя России № 369/пр; "
            "изменение № 369/пр вступило в силу 01.03.2026."
        ),
        "amendments": [
            {
                "designation": "Приказ Минстроя России № 369/пр",
                "adopted_on": "2025-06-23",
                "registered_on": "2025-07-22",
                "registration_number": "83006",
                "effective_from": "2026-03-01",
                "scope": (
                    "Изменяет пункт 5 Порядка ведения исполнительной документации: "
                    "добавлены открытые форматы IFC для цифровых информационных "
                    "моделей и LandXML для инженерной цифровой модели местности."
                ),
                "official_url": (
                    "https://publication.pravo.gov.ru/document/0001202507220009"
                ),
            }
        ],
        "scope_summary": (
            "Состав исполнительной документации и порядок её ведения при "
            "строительстве, реконструкции и капитальном ремонте объектов "
            "капитального строительства."
        ),
        "applicability_policy": "requires_project_and_work_type_review",
        "official_url": "http://publication.pravo.gov.ru/document/0001202306010019",
        "official_text_url": (
            "https://www.mos.ru/upload/documents/files/5546/"
            "4Prikazot16_05_2023N344prObytverjdeniisostavaiporyadkavedeniyaispdokymentacii.pdf"
        ),
        "metadata_verified_on": "2026-12-26",
    },
    {
        "id": "sp-126-13330-2017",
        "designation": "СП 126.13330.2017",
        "title": "Геодезические работы в строительстве",
        "document_type": "свод правил",
        "issuer": "Минстрой России",
        "adopted_on": "2017-10-24",
        "effective_from": "2018-04-25",
        "effective_until": None,
        "edition_effective_from": "2025-01-27",
        "edition_note": (
            "Учтено изменение № 2, введённое в действие 27.01.2025; "
            "карточка Росстандарта указывает статус «Действует»."
        ),
        "amendments": [
            {
                "designation": "Изменение № 2 к СП 126.13330.2017",
                "approved_on": "2024-12-26",
                "registration_number": "930/пр",
                "effective_from": "2025-01-27",
                "scope": (
                    "Актуализированы нормативные ссылки, в том числе замена "
                    "ГОСТ Р 51872-2019 на ГОСТ Р 51872-2024."
                ),
                "official_url": (
                    "https://protect.gost.ru/sp/changesdetails/"
                    "116532c1-95ae-4fa8-9a79-875296632927"
                ),
            }
        ],
        "scope_summary": (
            "Геодезические работы, контроль точности геометрических параметров "
            "строительных конструкций, исполнительные съёмки и схемы в пределах "
            "области применения свода правил."
        ),
        "applicability_policy": "requires_project_and_work_type_review",
        "official_url": (
            "https://protect.gost.ru/sp/details/0874be96-a83f-4e06-b3b3-f3e17ee28984"
        ),
        "metadata_verified_on": "2026-12-26",
    },
    {
        "id": "gost-r-51872-2024",
        "designation": "ГОСТ Р 51872-2024",
        "title": "Документация исполнительная геодезическая. Правила выполнения",
        "document_type": "национальный стандарт",
        "issuer": "Росстандарт",
        "adopted_on": "2024-10-22",
        "order_number": "1479-ст",
        "effective_from": "2024-11-01",
        "effective_until": None,
        "edition_effective_from": "2024-11-01",
        "edition_note": "Введён взамен ГОСТ Р 51872-2019; статус Росстандарта — «Действует».",
        "amendments": [],
        "scope_summary": (
            "Состав, содержание, оформление, контроль, приём и хранение "
            "исполнительной геодезической документации при строительстве, "
            "реконструкции и капитальном ремонте объектов капитального строительства "
            "и сетей инженерно-технического обеспечения."
        ),
        "applicability_policy": "requires_project_and_work_type_review",
        "official_url": (
            "https://protect.gost.ru/gost/details/201cb77e-3cec-42a6-a47e-bad3caac224b"
        ),
        "metadata_verified_on": "2026-12-26",
    },
    {
        "id": "sp-70-13330-2012",
        "designation": "СП 70.13330.2012",
        "title": "Несущие и ограждающие конструкции",
        "document_type": "свод правил",
        "issuer": "Минстрой России",
        "adopted_on": "2012-12-25",
        "approval_number": "109/ГС",
        "effective_from": "2013-07-01",
        "effective_until": None,
        "edition_effective_from": "2026-07-04",
        "edition_note": (
            "Учтено изменение № 8, утверждённое приказом Минстроя России "
            "от 03.06.2026 № 353/пр и введённое в действие 04.07.2026."
        ),
        "amendments": [
            {
                "designation": "Изменение № 8 к СП 70.13330.2012",
                "adopted_on": "2026-06-03",
                "registered_on": "2026-07-22",
                "registration_number": "353/пр",
                "effective_from": "2026-07-04",
                "published_on": "2026-08-03",
                "scope": (
                    "Актуализированы наименования и состав ссылочных нормативных "
                    "документов, включая СП 16, СП 20, СП 25, СП 28, СП 46, "
                    "СП 48, СП 50, СП 130, СП 260 и СП 266; добавлены ГОСТ Р "
                    "58752-2019 и СП 543.1325800.2024; исключён ряд прежних ссылок."
                ),
                "official_url": (
                    "https://protect.gost.ru/sp/changesdetails/"
                    "c1b0a1c8-73c5-480b-a9dc-0ad44d636d09"
                ),
            }
        ],
        "scope_summary": (
            "Производство и приёмка работ по монолитным бетонным и железобетонным "
            "конструкциям, сборным бетонным и железобетонным конструкциям, монтажу "
            "стальных и деревянных конструкций, сварке монтажных соединений, "
            "каменным и армокаменным конструкциям в пределах области применения СП."
        ),
        "applicability_policy": "requires_project_and_work_type_review",
        "official_url": (
            "https://protect.gost.ru/sp/details/2239acf1-711f-4f1f-aaa7-902fa06a8a60"
        ),
        "metadata_verified_on": "2026-12-26",
    },
)


def list_documents():
    """Возвращает копии записей, чтобы вызывающий код не менял реестр."""
    return deepcopy(list(NORMATIVE_DOCUMENTS))


def get_document(document_id):
    """Возвращает копию записи по внутреннему идентификатору или None."""
    for item in NORMATIVE_DOCUMENTS:
        if item["id"] == document_id:
            return deepcopy(item)
    return None


def validity_status(document, as_of):
    """Оценивает только временной статус документа, не его применимость.

    Дата окончания срока действия трактуется как первый день, когда документ
    уже не действует: интервал действия [effective_from, effective_until).
    """
    if not isinstance(document, dict):
        raise TypeError("Ожидается запись нормативного документа.")
    check_date = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if isinstance(check_date, datetime):
        check_date = check_date.date()
    if not isinstance(check_date, date):
        raise TypeError("Дата проверки должна быть date, datetime или ISO-строкой.")

    verified_value = document.get("metadata_verified_on")
    if verified_value:
        verified_on = date.fromisoformat(verified_value)
        if check_date > verified_on:
            return "not_verified_for_date"

    start = date.fromisoformat(document["effective_from"])
    end_value = document.get("effective_until")
    end = date.fromisoformat(end_value) if end_value else None

    if check_date < start:
        return "not_yet_effective"
    if end is not None and check_date >= end:
        return "expired"
    return "active"
