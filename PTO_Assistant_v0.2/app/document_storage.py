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


def store_document(project_id, source_path, target_dir, category="Не классифицирован"):
    """Копирует файл атомарно и удаляет копию, если запись в БД не удалась."""
    source = Path(source_path)
    if not source.is_file():
        raise FileNotFoundError(f"Файл не найден: {source}")

    file_hash = calculate_sha256(source)
    duplicate = db.find_document_by_hash(project_id, file_hash)
    if duplicate:
        raise DuplicateDocumentError(duplicate)

    same_name = db.find_documents_by_name(project_id, source.name)
    root_document_id = None
    version_number = 1
    if same_name:
        latest = same_name[-1]
        root_document_id = latest["version_of_id"] or latest["id"]
        version_number = len(db.list_document_versions(root_document_id)) + 1

    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = _available_destination(target_dir, source.name, version_number if root_document_id else None)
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
            version_of_id=root_document_id,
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
            "version_of_id": root_document_id,
            "version_number": version_number,
        }
    except Exception:
        if temporary.exists():
            temporary.unlink()
        if destination.exists():
            destination.unlink()
        raise
