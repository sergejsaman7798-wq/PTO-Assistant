"""Создание, проверка и безопасное восстановление резервных копий."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import stat
import tempfile
import uuid
import zipfile

from . import database as db

BACKUP_DIR = db.APP_DIR / "Резервные копии"
DATABASE_MEMBER = "database/pto_assistant.sqlite3"
PORTABLE_FILES_PREFIX = "__PTO_FILES_ROOT__/"


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _portable_relative_path(stored_path):
    """Возвращает безопасный путь документа относительно корня файлов объекта."""
    if isinstance(stored_path, str) and stored_path.startswith(PORTABLE_FILES_PREFIX):
        name = stored_path[len(PORTABLE_FILES_PREFIX):]
        relative = PurePosixPath(name)
        if (not name or chr(92) in name or relative.is_absolute()
                or any(part in ("", ".", "..") for part in relative.parts)):
            raise ValueError("В резервной копии обнаружен недопустимый путь документа.")
        return Path(*relative.parts)

    try:
        return Path(stored_path).resolve().relative_to(db.FILES_DIR.resolve())
    except (OSError, ValueError, TypeError):
        raise ValueError("Документ ссылается на файл вне папки документов.")


def _validate_document_files(database_path, files_root):
    """Проверяет, что каждый документ БД имеет файл внутри дерева файлов объекта."""
    files_root = Path(files_root)
    con = sqlite3.connect(str(database_path))
    try:
        rows = con.execute("SELECT id, stored_path FROM documents").fetchall()
    finally:
        con.close()

    for document_id, stored_path in rows:
        try:
            relative = _portable_relative_path(stored_path)
        except ValueError as exc:
            raise ValueError(
                f"Документ №{document_id} ссылается на файл вне папки документов."
            ) from exc
        candidate = files_root / relative
        if not candidate.is_file():
            raise ValueError(
                f"Файл документа №{document_id} отсутствует в резервной копии: {relative}"
            )


def _populate_document_integrity_metadata(database_path, files_root):
    """Заполняет отсутствующие SHA-256 и размеры в переносимом снимке старых БД."""
    con = sqlite3.connect(str(database_path))
    try:
        rows = con.execute(
            "SELECT id, stored_path, sha256, file_size FROM documents"
        ).fetchall()
        for document_id, stored_path, expected_hash, expected_size in rows:
            relative = _portable_relative_path(stored_path)
            source = Path(files_root) / relative
            if not source.is_file():
                raise ValueError(
                    f"Файл документа №{document_id} отсутствует: {relative}"
                )
            actual_size = source.stat().st_size
            actual_hash = _sha256(source)
            if expected_hash and actual_hash.lower() != str(expected_hash).lower():
                raise ValueError(
                    f"Контрольная сумма файла документа №{document_id} не совпадает с базой данных."
                )
            if expected_size is not None and actual_size != expected_size:
                raise ValueError(
                    f"Размер файла документа №{document_id} не совпадает с базой данных."
                )
            if expected_hash is None or expected_size is None:
                con.execute(
                    "UPDATE documents SET sha256=?, file_size=? WHERE id=?",
                    (expected_hash or actual_hash,
                     expected_size if expected_size is not None else actual_size,
                     document_id),
                )
        con.commit()
    finally:
        con.close()


def _make_database_paths_portable(database_path):
    """Заменяет абсолютные пути в снимке БД на пути относительно папки файлов."""
    con = sqlite3.connect(str(database_path))
    try:
        rows = con.execute("SELECT id, stored_path FROM documents").fetchall()
        for document_id, stored_path in rows:
            relative = _portable_relative_path(stored_path)
            con.execute(
                "UPDATE documents SET stored_path=? WHERE id=?",
                (PORTABLE_FILES_PREFIX + relative.as_posix(), document_id),
            )
        con.commit()
    finally:
        con.close()


def _restore_database_paths(database_path):
    """Привязывает переносимые пути архива к папке файлов на этом компьютере."""
    root = db.FILES_DIR.resolve()
    con = sqlite3.connect(str(database_path))
    try:
        rows = con.execute("SELECT id, stored_path FROM documents").fetchall()
        for document_id, stored_path in rows:
            if not (isinstance(stored_path, str) and stored_path.startswith(PORTABLE_FILES_PREFIX)):
                continue
            relative = _portable_relative_path(stored_path)
            destination = (root / relative).resolve()
            try:
                destination.relative_to(root)
            except ValueError as exc:
                raise ValueError("Путь документа выходит за пределы папки объектов.") from exc
            con.execute(
                "UPDATE documents SET stored_path=? WHERE id=?",
                (str(destination), document_id),
            )
        con.commit()
    finally:
        con.close()


def _validate_archived_document_files(archive_path, database_path):
    """Проверяет, что снимок БД и реально записанные файлы в ZIP согласованы."""
    con = sqlite3.connect(str(database_path))
    try:
        rows = con.execute(
            "SELECT id, stored_path, sha256, file_size FROM documents"
        ).fetchall()
    finally:
        con.close()

    with zipfile.ZipFile(archive_path, "r") as archive:
        members = set(archive.namelist())
        for document_id, stored_path, expected_hash, expected_size in rows:
            relative = _portable_relative_path(stored_path)
            member = f"files/{relative.as_posix()}"
            if member not in members:
                raise ValueError(
                    f"Файл документа №{document_id} отсутствует в резервной копии: {relative}"
                )

            digest = hashlib.sha256()
            actual_size = 0
            with archive.open(member, "r") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
                    actual_size += len(chunk)

            if expected_size is not None and actual_size != expected_size:
                raise ValueError(
                    f"Размер файла документа №{document_id} не совпадает со снимком базы."
                )
            if expected_hash and digest.hexdigest() != expected_hash:
                raise ValueError(
                    f"Контрольная сумма файла документа №{document_id} не совпадает со снимком базы."
                )


def _iter_safe_backup_files(files_root):
    """Перечисляет обычные файлы внутри хранилища, запрещая символические ссылки.

    Символическая ссылка внутри папки объектов может указывать за её пределы.
    Архивирование такой ссылки способно незаметно включить в резервную копию
    посторонние пользовательские файлы.
    """
    root = Path(files_root)
    if root.is_symlink():
        raise ValueError("Папка документов не должна быть символической ссылкой.")
    if not root.exists():
        return []
    resolved_root = root.resolve()
    result = []
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(
                f"Резервное копирование остановлено: обнаружена символическая ссылка {path}."
            )
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"Необычный тип элемента в папке документов: {path}")
        try:
            path.resolve().relative_to(resolved_root)
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"Файл выходит за пределы папки документов: {path}"
            ) from exc
        result.append(path)
    return sorted(result)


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

        _validate_document_files(temp_db, db.FILES_DIR)
        _populate_document_integrity_metadata(temp_db, db.FILES_DIR)
        _make_database_paths_portable(temp_db)

        entries = []
        with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.write(temp_db, DATABASE_MEMBER)
            entries.append({"path": DATABASE_MEMBER, "sha256": _sha256(temp_db), "size": temp_db.stat().st_size})

            if db.FILES_DIR.exists():
                for file_path in _iter_safe_backup_files(db.FILES_DIR):
                    relative = file_path.relative_to(db.FILES_DIR).as_posix()
                    archive_name = f"files/{relative}"
                    # Фиксируем состояние исходного файла до архивации и проверяем,
                    # что он не изменился, пока записывался в ZIP.
                    source_hash = _sha256(file_path)
                    source_size = file_path.stat().st_size
                    archive.write(file_path, archive_name)
                    if (_sha256(file_path) != source_hash
                            or file_path.stat().st_size != source_size):
                        raise ValueError(
                            f"Контрольная сумма не совпадает: файл изменился во время резервного копирования: {relative}"
                        )
                    entries.append({
                        "path": archive_name,
                        "sha256": source_hash,
                        "size": source_size,
                    })

            manifest = {
                "format": 1,
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "database": DATABASE_MEMBER,
                "files_count": max(0, len(entries) - 1),
                "entries": entries,
            }
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

        _validate_archived_document_files(temp_zip, temp_db)
        verify_backup(temp_zip)
        temp_zip.replace(archive_path)
        return archive_path
    finally:
        for temporary in (temp_db, temp_zip):
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _safe_member_path(name):
    """Проверяет ZIP-путь с учётом правил Windows до записи на диск."""
    if not isinstance(name, str) or not name or chr(92) in name:
        raise ValueError("В архиве обнаружено недопустимое имя файла.")
    path = PurePosixPath(name)
    if (path.is_absolute() or any(part in ("", ".", "..") for part in path.parts)
            or path.as_posix() != name):
        raise ValueError(f"Недопустимый путь внутри архива: {name}")

    # Запрещаем ADS, управляющие символы, неоднозначные имена и device names Windows.
    forbidden = set('<>:"|?*')
    reserved = {"CON", "PRN", "AUX", "NUL"} | {
        f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)
    }
    for part in path.parts:
        if (any(ord(char) < 32 or char in forbidden for char in part)
                or part.endswith((".", " "))):
            raise ValueError(f"Недопустимое имя файла для Windows: {name}")
        device_name = part.split(".", 1)[0].upper()
        if device_name in reserved:
            raise ValueError(f"Зарезервированное имя устройства Windows в архиве: {name}")

    if name == DATABASE_MEMBER:
        return path
    if not name.startswith("files/") or len(path.parts) < 2:
        raise ValueError(f"Неожиданный элемент резервной копии: {name}")
    return path


def verify_backup(archive_path):
    """Проверяет состав архива, безопасные пути, SQLite и SHA-256 компонентов."""
    with zipfile.ZipFile(archive_path, "r") as archive:
        bad_member = archive.testzip()
        if bad_member:
            raise ValueError(f"Повреждён элемент архива: {bad_member}")
        names = archive.namelist()
        if len(names) != len(set(names)) or "manifest.json" not in names:
            raise ValueError("Архив содержит повторяющиеся элементы или не содержит манифест.")
        for info in archive.infolist():
            if info.filename != "manifest.json":
                _safe_member_path(info.filename)
            mode = (info.external_attr >> 16) & 0xFFFF
            file_type = stat.S_IFMT(mode)
            if info.is_dir() or (file_type and file_type != stat.S_IFREG):
                raise ValueError(
                    f"В архиве обнаружен не обычный файл: {info.filename}"
                )
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        if manifest.get("format") != 1 or manifest.get("database") != DATABASE_MEMBER:
            raise ValueError("Неподдерживаемый формат резервной копии.")
        entries = manifest.get("entries")
        if not isinstance(entries, list) or not entries:
            raise ValueError("В архиве отсутствует список файлов.")
        expected_names = {"manifest.json"}
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("Некорректная запись манифеста.")
            member = entry.get("path")
            _safe_member_path(member)
            if member in seen:
                raise ValueError(f"Повторяющийся путь в манифесте: {member}")
            seen.add(member)
            expected_names.add(member)
            digest = hashlib.sha256()
            actual_size = 0
            with archive.open(member, "r") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
                    actual_size += len(chunk)
            if actual_size != entry.get("size") or digest.hexdigest() != entry.get("sha256"):
                raise ValueError(f"Контрольная сумма не совпадает: {member}")
        if DATABASE_MEMBER not in seen or set(names) != expected_names:
            raise ValueError("Состав архива не соответствует манифесту.")
        if manifest.get("files_count") != sum(1 for name in seen if name.startswith("files/")):
            raise ValueError("Количество файлов в манифесте не совпадает.")
        return manifest


def _validate_database(path):
    """Не допускает замену рабочей БД архивом с повреждённой SQLite-базой."""
    con = sqlite3.connect(str(path))
    try:
        result = con.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise ValueError("База данных в резервной копии повреждена.")
        violations = con.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise ValueError("В базе данных обнаружены нарушенные связи между записями.")
    finally:
        con.close()


def restore_backup(archive_path):
    """Проверяет архив, делает предохранительную копию и заменяет БД/файлы с откатом при ошибке."""
    archive_path = Path(archive_path)
    manifest = verify_backup(archive_path)
    db.APP_DIR.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".restore_stage_", dir=str(db.APP_DIR)))
    token = uuid.uuid4().hex
    old_db = db.APP_DIR / f".restore_previous_{token}.sqlite3"
    old_files = db.APP_DIR / f".restore_previous_files_{token}"
    moved_old_db = moved_old_files = installed_db = installed_files = False

    try:
        staged_db = staging / DATABASE_MEMBER
        staged_files = staging / "files"
        staged_db.parent.mkdir(parents=True, exist_ok=True)
        staged_files.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(archive_path, "r") as archive:
            for entry in manifest["entries"]:
                member = entry["path"]
                relative = _safe_member_path(member)
                target = staging.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member, "r") as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)

        _validate_database(staged_db)
        _validate_document_files(staged_db, staged_files)
        _restore_database_paths(staged_db)
        _validate_database(staged_db)
        safety_backup = create_backup()

        if db.FILES_DIR.exists():
            os.replace(str(db.FILES_DIR), str(old_files))
            moved_old_files = True
        if db.DB_PATH.exists():
            os.replace(str(db.DB_PATH), str(old_db))
            moved_old_db = True

        db.FILES_DIR.parent.mkdir(parents=True, exist_ok=True)
        os.replace(str(staged_files), str(db.FILES_DIR))
        installed_files = True
        os.replace(str(staged_db), str(db.DB_PATH))
        installed_db = True

        # Проверяем, что новая база открывается, прежде чем очищать прежние данные.
        db.init_db()
        # Очистка старого снимка не должна превращать успешное восстановление в ошибку.
        if old_files.exists():
            try:
                shutil.rmtree(old_files)
            except OSError:
                pass
        if old_db.exists():
            try:
                old_db.unlink()
            except OSError:
                pass
        return {"safety_backup": safety_backup, "files_count": manifest["files_count"],
                "created_at": manifest.get("created_at")}
    except Exception:
        # Если установка прервалась, возвращаем прежнюю пару БД + папка документов.
        if installed_db and db.DB_PATH.exists():
            db.DB_PATH.unlink()
        if installed_files and db.FILES_DIR.exists():
            shutil.rmtree(db.FILES_DIR, ignore_errors=True)
        if moved_old_files and old_files.exists():
            os.replace(str(old_files), str(db.FILES_DIR))
        if moved_old_db and old_db.exists():
            os.replace(str(old_db), str(db.DB_PATH))
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        # Не удаляем old_* здесь: при редкой ошибке отката они нужны для ручного восстановления.
