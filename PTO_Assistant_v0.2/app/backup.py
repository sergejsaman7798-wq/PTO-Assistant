"""Создание и проверка автономных резервных копий ПТО-АССИСТЕНТ."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid
import zipfile

from . import database as db

BACKUP_DIR = db.APP_DIR / "Резервные копии"


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_backup():
    """Создаёт ZIP-снимок БД и всех файлов объектов; исходные данные не перемещаются."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive_path = BACKUP_DIR / f"pto_backup_{stamp}_{uuid.uuid4().hex[:6]}.zip"
    temp_db = BACKUP_DIR / f".snapshot_{uuid.uuid4().hex}.sqlite3"
    temp_zip = BACKUP_DIR / f".backup_{uuid.uuid4().hex}.tmp"

    try:
        if not db.DB_PATH.is_file():
            db.init_db()
        source = sqlite3.connect(str(db.DB_PATH))
        target = sqlite3.connect(str(temp_db))
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()

        entries = []
        with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            db_name = "database/pto_assistant.sqlite3"
            archive.write(temp_db, db_name)
            entries.append({"path": db_name, "sha256": _sha256(temp_db), "size": temp_db.stat().st_size})

            if db.FILES_DIR.exists():
                for file_path in sorted(p for p in db.FILES_DIR.rglob("*") if p.is_file()):
                    relative = file_path.relative_to(db.FILES_DIR).as_posix()
                    archive_name = f"files/{relative}"
                    archive.write(file_path, archive_name)
                    entries.append({
                        "path": archive_name,
                        "sha256": _sha256(file_path),
                        "size": file_path.stat().st_size,
                    })

            manifest = {
                "format": 1,
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "database": db_name,
                "files_count": max(0, len(entries) - 1),
                "entries": entries,
            }
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

        temp_zip.replace(archive_path)
        return archive_path
    finally:
        for temporary in (temp_db, temp_zip):
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def verify_backup(archive_path):
    """Проверяет структуру архива и SHA-256 всех сохранённых компонентов."""
    with zipfile.ZipFile(archive_path, "r") as archive:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        for entry in manifest.get("entries", []):
            data = archive.read(entry["path"])
            digest = hashlib.sha256(data).hexdigest()
            if digest != entry["sha256"] or len(data) != entry["size"]:
                raise ValueError(f"Контрольная сумма не совпадает: {entry['path']}")
        if manifest.get("format") != 1 or not manifest.get("database"):
            raise ValueError("Неподдерживаемый формат резервной копии.")
        return manifest
