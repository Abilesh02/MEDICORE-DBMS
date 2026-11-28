"""Connection helpers and SQL file loading."""
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = ROOT / "sql"
DEFAULT_DB = ROOT / "data" / "medicore.db"
IMAGES_DIR = ROOT / "docs" / "images"
OUTPUT_DIR = ROOT / "output"


def connect(path=DEFAULT_DB):
    """Open a connection with foreign keys enforced."""
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_schema(con):
    """Create tables, triggers and views from the SQL files."""
    for name in ("01_schema.sql", "02_triggers_views.sql"):
        con.executescript((SQL_DIR / name).read_text(encoding="utf-8"))


def load_queries(name="analytics.sql"):
    """Parse '-- name: xxx' blocks into a dict of {name: sql}."""
    text = (SQL_DIR / name).read_text(encoding="utf-8")
    return {n: b.strip() for n, b in re.findall(r"-- name: (\w+)\n(.*?)(?=\n-- name:|\Z)", text, re.S)}


QUERIES = load_queries()
