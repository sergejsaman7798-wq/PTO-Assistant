from pathlib import Path
from contextlib import contextmanager
import sqlite3
from datetime import datetime

APP_DIR = Path.home() / "Documents" / "ПТО-АССИСТЕНТ"
FILES_DIR = APP_DIR / "Файлы объектов"
DB_PATH = APP_DIR / "pto_assistant.sqlite3"


@contextmanager
def connect():
    APP_DIR.mkdir(parents=True, exist_ok=True)
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _ensure_column(con, table, column, definition):
    columns = {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            customer TEXT DEFAULT '',
            contractor TEXT DEFAULT '',
            address TEXT DEFAULT '',
            section TEXT DEFAULT '',
            status TEXT DEFAULT 'В работе',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            original_name TEXT NOT NULL,
            stored_path TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Не классифицирован',
            added_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            is_deleted INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS note_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            saved_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS document_text (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            locator TEXT NOT NULL,
            text TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_document_text_document ON document_text(document_id);
        CREATE TABLE IF NOT EXISTS drawing_page_analysis (
            document_id INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            schema_version INTEGER NOT NULL,
            result_json TEXT NOT NULL,
            analyzed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS drawing_regions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page_number INTEGER NOT NULL CHECK(page_number >= 1),
            x REAL NOT NULL CHECK(x >= 0 AND x < 1),
            y REAL NOT NULL CHECK(y >= 0 AND y < 1),
            width REAL NOT NULL CHECK(width > 0 AND width <= 1),
            height REAL NOT NULL CHECK(height > 0 AND height <= 1),
            page_width REAL NOT NULL CHECK(page_width > 0),
            page_height REAL NOT NULL CHECK(page_height > 0),
            label TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK(x + width <= 1.000001),
            CHECK(y + height <= 1.000001)
        );
        CREATE INDEX IF NOT EXISTS ix_drawing_regions_document_page
            ON drawing_regions(document_id, page_number, id);
        CREATE TABLE IF NOT EXISTS document_analysis (
            document_id INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            schema_version INTEGER NOT NULL,
            result_json TEXT NOT NULL,
            analyzed_at TEXT NOT NULL
        );
        """)
        _ensure_column(con, "notes", "updated_at", "TEXT")
        _ensure_column(con, "notes", "is_deleted", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(con, "drawing_regions", "polygon_json", "TEXT")
        # Миграция базы версии 0.2: существующие записи и файлы сохраняются.
        _ensure_column(con, "documents", "sha256", "TEXT")
        _ensure_column(con, "documents", "file_size", "INTEGER")
        _ensure_column(con, "documents", "file_extension", "TEXT")
        _ensure_column(con, "documents", "source_modified_at", "TEXT")
        _ensure_column(con, "documents", "mime_type", "TEXT")
        _ensure_column(con, "documents", "version_of_id", "INTEGER REFERENCES documents(id)")
        # Exact duplicates are normally caught by document_storage before insert.
        # Keep a non-unique index because the engineer may explicitly choose
        # to retain an identical file as a separate document.
        con.execute("DROP INDEX IF EXISTS ux_documents_project_sha256")
        con.execute("""
            CREATE INDEX IF NOT EXISTS ix_documents_project_sha256
            ON documents(project_id, sha256) WHERE sha256 IS NOT NULL
        """)
        con.commit()


def list_projects():
    with connect() as con:
        return con.execute("SELECT * FROM projects ORDER BY id DESC").fetchall()


def add_project(name, customer="", contractor="", address="", section=""):
    with connect() as con:
        cur = con.execute(
            "INSERT INTO projects(name,customer,contractor,address,section,created_at) VALUES(?,?,?,?,?,?)",
            (name, customer, contractor, address, section, datetime.now().isoformat(timespec="seconds"))
        )
        con.commit()
        return cur.lastrowid


def delete_project(project_id):
    with connect() as con:
        con.execute("DELETE FROM projects WHERE id=?", (project_id,))
        con.commit()


def list_documents(project_id):
    with connect() as con:
        return con.execute("""
            SELECT d.*,
                (SELECT COUNT(*) FROM documents x
                 WHERE x.id=COALESCE(d.version_of_id,d.id)
                    OR x.version_of_id=COALESCE(d.version_of_id,d.id)) AS version_count,
                (SELECT COUNT(*) FROM documents x
                 WHERE (x.id=COALESCE(d.version_of_id,d.id)
                    OR x.version_of_id=COALESCE(d.version_of_id,d.id))
                   AND x.id<=d.id) AS version_number
            FROM documents d WHERE d.project_id=? ORDER BY d.id DESC
        """, (project_id,)).fetchall()


def find_documents_by_name(project_id, original_name):
    with connect() as con:
        rows = con.execute(
            "SELECT * FROM documents WHERE project_id=? ORDER BY id",
            (project_id,)
        ).fetchall()
        wanted = original_name.casefold()
        return [row for row in rows if row["original_name"].casefold() == wanted]


def list_document_versions(document_id):
    with connect() as con:
        row = con.execute(
            "SELECT id, COALESCE(version_of_id,id) AS root_id FROM documents WHERE id=?",
            (document_id,)
        ).fetchone()
        if not row:
            return []
        root_id = row["root_id"]
        return con.execute(
            "SELECT * FROM documents WHERE id=? OR version_of_id=? ORDER BY id",
            (root_id, root_id)
        ).fetchall()


def find_document_by_hash(project_id, sha256):
    with connect() as con:
        return con.execute(
            "SELECT * FROM documents WHERE project_id=? AND sha256=? LIMIT 1",
            (project_id, sha256)
        ).fetchone()


def add_document(project_id, original_name, stored_path, category="Не классифицирован",
                 sha256=None, file_size=None, file_extension=None,
                 source_modified_at=None, mime_type=None, version_of_id=None):
    with connect() as con:
        cur = con.execute(
            """INSERT INTO documents(
                project_id,original_name,stored_path,category,added_at,
                sha256,file_size,file_extension,source_modified_at,mime_type,version_of_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                project_id, original_name, str(stored_path), category,
                datetime.now().isoformat(timespec="seconds"), sha256,
                file_size, file_extension, source_modified_at, mime_type, version_of_id
            )
        )
        con.commit()
        return cur.lastrowid


def add_note(project_id, body):
    with connect() as con:
        con.execute("INSERT INTO notes(project_id,body,created_at) VALUES(?,?,?)",
                    (project_id, body, datetime.now().isoformat(timespec="seconds")))
        con.commit()


def list_notes(project_id, include_deleted=False):
    with connect() as con:
        if include_deleted:
            return con.execute(
                "SELECT * FROM notes WHERE project_id=? ORDER BY id DESC", (project_id,)
            ).fetchall()
        return con.execute(
            "SELECT * FROM notes WHERE project_id=? AND is_deleted=0 ORDER BY id DESC",
            (project_id,)
        ).fetchall()


def update_note(note_id, body):
    body = str(body).strip()
    if not body:
        raise ValueError("Текст заметки не может быть пустым.")
    with connect() as con:
        row = con.execute(
            "SELECT body FROM notes WHERE id=? AND is_deleted=0", (note_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Заметка не найдена или уже удалена.")
        now = datetime.now().isoformat(timespec="seconds")
        con.execute(
            "INSERT INTO note_history(note_id, body, saved_at) VALUES(?,?,?)",
            (note_id, row["body"], now)
        )
        con.execute(
            "UPDATE notes SET body=?, updated_at=? WHERE id=?",
            (body, now, note_id)
        )


def delete_note(note_id):
    with connect() as con:
        row = con.execute(
            "SELECT body FROM notes WHERE id=? AND is_deleted=0", (note_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Заметка не найдена или уже удалена.")
        now = datetime.now().isoformat(timespec="seconds")
        con.execute(
            "INSERT INTO note_history(note_id, body, saved_at) VALUES(?,?,?)",
            (note_id, row["body"], now)
        )
        con.execute(
            "UPDATE notes SET is_deleted=1, updated_at=? WHERE id=?",
            (now, note_id)
        )


def list_note_history(note_id):
    with connect() as con:
        return con.execute(
            "SELECT * FROM note_history WHERE note_id=? ORDER BY id", (note_id,)
        ).fetchall()
