from pathlib import Path
import sqlite3
from datetime import datetime

APP_DIR = Path.home() / "Documents" / "ПТО-АССИСТЕНТ"
FILES_DIR = APP_DIR / "Файлы объектов"
DB_PATH = APP_DIR / "pto_assistant.sqlite3"

def connect():
    APP_DIR.mkdir(parents=True, exist_ok=True)
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con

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
            created_at TEXT NOT NULL
        );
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
        return con.execute("SELECT * FROM documents WHERE project_id=? ORDER BY id DESC", (project_id,)).fetchall()

def add_document(project_id, original_name, stored_path, category="Не классифицирован"):
    with connect() as con:
        con.execute(
            "INSERT INTO documents(project_id,original_name,stored_path,category,added_at) VALUES(?,?,?,?,?)",
            (project_id, original_name, str(stored_path), category, datetime.now().isoformat(timespec="seconds"))
        )
        con.commit()

def add_note(project_id, body):
    with connect() as con:
        con.execute("INSERT INTO notes(project_id,body,created_at) VALUES(?,?,?)",
                    (project_id, body, datetime.now().isoformat(timespec="seconds")))
        con.commit()

def list_notes(project_id):
    with connect() as con:
        return con.execute("SELECT * FROM notes WHERE project_id=? ORDER BY id DESC", (project_id,)).fetchall()
