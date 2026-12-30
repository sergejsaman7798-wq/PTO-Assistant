"""Надёжное локальное сохранение документов объекта."""
from datetime import datetime
import hashlib
import mimetypes
from pathlib import Path
import shutil
import uuid

from . import database as db


class DuplicateDocumentError(Exception):
    def __init__(self, existing_document):
        self.existing_document = existing_document
        super().__init__("Этот файл уже добавлен в выбранный объект.")


def calculate_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _available_destination(target_dir, filename, version_number=None):
    source = Path(filename)
    if version_number and version_number > 1:
        suffix = f"_v{version_number}"
        candidate = target_dir / f"{source.stem}{suffix}{source.suffix}"
        counter = 2
        while candidate.exists():
            candidate = target_dir / f"{source.stem}{suffix}_{counter}{source.suffix}"
            counter += 1
        return candidate
    candidate = target_dir / filename
    if not candidate.exists():
        return candidate
    counter = 2
    while True:
        candidate = target_dir / f"{source.stem}_{counter}{source.suffix}"
        if not candidate.exists():
            return candidate
        counter += 1



def _validated_project_directory(project_id, target_dir, base_document=None):
    """Проверяет, что каталог хранения принадлежит существующему объекту."""
    if isinstance(project_id, bool) or not isinstance(project_id, int) or project_id <= 0:
        raise ValueError("Некорректный идентификатор строительного объекта.")

    if not any(row["id"] == project_id for row in db.list_projects()):
        raise ValueError("Строительный объект не найден. Файл не сохранён.")

    files_root = Path(db.FILES_DIR).resolve()
    candidate = Path(target_dir)
    resolved = candidate.resolve()

    try:
        relative = resolved.relative_to(files_root)
    except ValueError as exc:
        raise ValueError("Каталог документа находится за пределами хранилища объектов.") from exc

    if len(relative.parts) != 1 or not relative.name.startswith(f"{project_id}_"):
        raise ValueError("Каталог хранения не соответствует выбранному строительному объекту.")

    if base_document is not None:
        stored_path = Path(base_document["stored_path"]).resolve()
        try:
            stored_relative = stored_path.relative_to(files_root)
        except ValueError as exc:
            raise ValueError("Исходный документ находится за пределами хранилища объектов.") from exc
        if (len(stored_relative.parts) != 2
                or not stored_relative.parts[0].startswith(f"{project_id}_")
                or stored_path.parent != resolved):
            raise ValueError("Редакцию можно сохранить только в папку исходного документа этого объекта.")

    return resolved


def _find_duplicate_including_legacy(project_id, file_hash):
    """Находит дубль и для старых записей, созданных до хранения SHA-256."""
    duplicate = db.find_document_by_hash(project_id, file_hash)
    if duplicate:
        return duplicate

    # В ранних версиях приложения документы могли сохраниться без контрольной
    # суммы. Восстанавливаем её по фактическому файлу, не по имени/размеру.
    for row in db.list_documents(project_id):
        if row["sha256"]:
            continue
        stored = Path(row["stored_path"])
        if not stored.is_file():
            continue
        try:
            existing_hash = calculate_sha256(stored)
        except OSError:
            continue
        with db.connect() as con:
            con.execute(
                "UPDATE documents SET sha256=? WHERE id=? AND sha256 IS NULL",
                (existing_hash, row["id"]),
            )
        if existing_hash == file_hash:
            return db.find_document_by_hash(project_id, file_hash) or row
    return db.find_document_by_hash(project_id, file_hash)


def store_document(project_id, source_path, target_dir, category="Не классифицирован", allow_duplicate=False):
    """Копирует файл атомарно и удаляет копию, если запись в БД не удалась."""
    target_dir = _validated_project_directory(project_id, target_dir)
    source = Path(source_path)
    if not source.is_file():
        raise FileNotFoundError(f"Файл не найден: {source}")

    file_hash = calculate_sha256(source)
    if not allow_duplicate:
        duplicate = _find_duplicate_including_legacy(project_id, file_hash)
        if duplicate:
            raise DuplicateDocumentError(duplicate)

    # Совпадение имени не означает новую редакцию. Версии создаются только
    # через store_revision после явного подтверждения инженера.
    root_document_id = None
    version_number = 1

    target_dir.mkdir(parents=True, exist_ok=True)
    destination = _available_destination(target_dir, source.name)
    temporary = target_dir / f".{source.name}.{uuid.uuid4().hex}.part"

    try:
        shutil.copy2(source, temporary)
        if calculate_sha256(temporary) != file_hash:
            raise IOError("Контрольная сумма скопированного файла не совпадает с исходной.")
        temporary.replace(destination)

        stat = source.stat()
        source_modified = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
        mime_type = mimetypes.guess_type(source.name)[0] or "application/octet-stream"

        document_id = db.add_document(
            project_id=project_id,
            original_name=source.name,
            stored_path=destination,
            category=category,
            sha256=file_hash,
            file_size=stat.st_size,
            file_extension=source.suffix.lower(),
            source_modified_at=source_modified,
            mime_type=mime_type,
            version_of_id=None,
        )
        return {
            "id": document_id,
            "original_name": source.name,
            "stored_path": str(destination),
            "sha256": file_hash,
            "file_size": stat.st_size,
            "file_extension": source.suffix.lower(),
            "source_modified_at": source_modified,
            "mime_type": mime_type,
            "version_of_id": None,
            "version_number": version_number,
        }
    except Exception:
        if temporary.exists():
            temporary.unlink()
        if destination.exists():
            destination.unlink()
        raise

def store_revision(project_id, base_document_id, source_path, target_dir):
    """Сохраняет файл как следующую редакцию выбранного документа.

    Имя исходного документа и цепочка редакций наследуются от выбранной записи.
    Содержимое никогда не перезаписывает существующий файл.
    """
    source = Path(source_path)
    if not source.is_file():
        raise FileNotFoundError(f"Файл новой редакции не найден: {source}")

    base = next(
        (row for row in db.list_documents(project_id) if row["id"] == base_document_id),
        None,
    )
    if base is None:
        raise ValueError("Выбранный документ не найден в этом объекте.")

    target_dir = _validated_project_directory(project_id, target_dir, base_document=base)

    expected_extension = str(base["file_extension"] or Path(base["original_name"]).suffix).lower()
    if source.suffix.lower() != expected_extension:
        raise ValueError(
            "Формат новой редакции отличается от исходного документа. "
            f"Ожидается файл {expected_extension or 'того же формата'}."
        )

    file_hash = calculate_sha256(source)
    duplicate = _find_duplicate_including_legacy(project_id, file_hash)
    if duplicate:
        raise DuplicateDocumentError(duplicate)

    # A revision must never be attached to a base file that has changed in
    # storage since its recorded checksum. Legacy bases without a checksum
    # require the same one-time engineer review as other stored documents.
    from . import document_processing
    try:
        document_processing.verify_stored_document(base_document_id)
    except document_processing.DocumentProcessingError as exc:
        raise ValueError(
            "Нельзя создать новую редакцию: исходный документ не прошёл проверку "
            "целостности. Проверь или восстанови исходный файл.\\n" + str(exc)
        ) from exc

    root_id = base["version_of_id"] or base["id"]
    versions = db.list_document_versions(root_id)
    version_number = len(versions) + 1
    target_dir.mkdir(parents=True, exist_ok=True)

    original = Path(base["original_name"])
    candidate = target_dir / f"{original.stem}_v{version_number}{expected_extension}"
    suffix = 2
    while candidate.exists():
        candidate = target_dir / f"{original.stem}_v{version_number}_{suffix}{expected_extension}"
        suffix += 1
    temporary = target_dir / f".{uuid.uuid4().hex}.revision.part"

    try:
        shutil.copy2(source, temporary)
        if calculate_sha256(temporary) != file_hash:
            raise IOError("Контрольная сумма новой редакции не совпадает с исходным файлом.")
        temporary.replace(candidate)
        stat = source.stat()
        source_modified = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
        mime_type = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        document_id = db.add_document(
            project_id=project_id,
            original_name=base["original_name"],
            stored_path=candidate,
            category=base["category"],
            sha256=file_hash,
            file_size=stat.st_size,
            file_extension=expected_extension,
            source_modified_at=source_modified,
            mime_type=mime_type,
            version_of_id=root_id,
        )
        return {
            "id": document_id,
            "original_name": base["original_name"],
            "stored_path": str(candidate),
            "sha256": file_hash,
            "file_size": stat.st_size,
            "file_extension": expected_extension,
            "version_of_id": root_id,
            "version_number": version_number,
        }
    except Exception:
        if temporary.exists():
            temporary.unlink()
        if candidate.exists():
            candidate.unlink()
        raise

