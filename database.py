"""
database.py
===========
Shared SQLite layer for the whole team project.

This file only does three things:
  1. Opens connections to the SQLite database.
  2. Creates the shared tables (init_db).
  3. Offers small helper functions that ALWAYS use parameterized queries.

It does NOT contain any module feature (assessment, planner, progress).
Each module imports what it needs from here, for example:

    from database import get_connection, fetch_all, execute

Parameterized queries
---------------------
Never build SQL by joining strings with user input. Use "?" placeholders and
pass the values separately. This prevents SQL injection:

    fetch_one("SELECT * FROM students WHERE email = ?", (email,))
"""

import os
import re
import sqlite3
from contextlib import contextmanager

try:
    import psycopg2 as _psycopg2
    DB_ERRORS = (sqlite3.Error, _psycopg2.Error)
except ImportError:
    DB_ERRORS = (sqlite3.Error,)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# The database file location. Override it with the DATABASE_PATH environment
# variable. *.db files are listed in .gitignore, so they are never committed.
DEFAULT_DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(BASE_DIR, "placement.db"))


def _get_database_url(db_path=None):
    """Return a PostgreSQL URL when configured and no local SQLite test path is passed."""
    env_url = os.environ.get("DATABASE_URL", "").strip()
    if not env_url:
        return None
    if db_path is not None and db_path != env_url and db_path != DEFAULT_DB_PATH:
        return None
    if env_url.startswith("postgres://"):
        env_url = "postgresql://" + env_url[len("postgres://"):]
    return env_url


# ---------------------------------------------------------------------------
# Shared schema
#
# students (1) ---< skill_assessments
# students (1) ---< preparation_tasks
# students (1) ---< practice_results
# skill_assessments (1) ---< preparation_tasks   (optional link)
# preparation_tasks (1) ---< practice_results    (optional link)
#
# NOTE: the "students" columns match the ones used in member1/assessment.py,
# so both can create this table without conflict.
# ---------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL UNIQUE,
    branch      TEXT NOT NULL,
    year        INTEGER NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- One row per student per topic, written by the Assessment module.
CREATE TABLE IF NOT EXISTS skill_assessments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id     INTEGER NOT NULL,
    category       TEXT NOT NULL,            -- e.g. Aptitude, Coding
    topic          TEXT NOT NULL,            -- e.g. DBMS
    self_rating    INTEGER CHECK (self_rating BETWEEN 1 AND 5),
    score_percent  REAL    CHECK (score_percent BETWEEN 0 AND 100),
    target_level   REAL    CHECK (target_level BETWEEN 1 AND 5),
    skill_gap      REAL    CHECK (skill_gap >= 0),
    assessed_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);

-- To-do items written by the Planner module.
CREATE TABLE IF NOT EXISTS preparation_tasks (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id           INTEGER NOT NULL,
    skill_assessment_id  INTEGER,            -- optional: which gap this task fixes
    title                TEXT NOT NULL,
    description          TEXT,
    category             TEXT,
    due_date             TEXT,               -- YYYY-MM-DD
    time_slot            TEXT,               -- e.g. '18:00 - 19:30'
    estimated_minutes    INTEGER NOT NULL DEFAULT 60,
    sort_order           INTEGER NOT NULL DEFAULT 0,
    status               TEXT NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending', 'in_progress', 'completed')),
    created_at           TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    completed_at         TEXT,
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    FOREIGN KEY (skill_assessment_id) REFERENCES skill_assessments(id) ON DELETE SET NULL
);

-- Practice attempts, used by the Progress module for charts.
CREATE TABLE IF NOT EXISTS practice_results (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id        INTEGER NOT NULL,
    task_id           INTEGER,               -- optional: the task this practice belongs to
    category          TEXT NOT NULL,
    topic             TEXT,
    score             REAL NOT NULL CHECK (score >= 0),
    max_score         REAL NOT NULL CHECK (max_score > 0),
    duration_minutes  INTEGER CHECK (duration_minutes >= 0),
    practiced_at      TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    FOREIGN KEY (task_id) REFERENCES preparation_tasks(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS user_logins (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id            INTEGER,
    full_name             TEXT NOT NULL,
    gmail                 TEXT NOT NULL UNIQUE,
    university_name       TEXT NOT NULL,
    verifier_email        TEXT,
    verification_code     TEXT,
    verification_token    TEXT,
    verification_sent_to  TEXT,
    delivery_mode         TEXT NOT NULL DEFAULT 'local_preview'
                          CHECK (delivery_mode IN ('gmail_smtp', 'local_preview')),
    status                TEXT NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending', 'verified')),
    sent_at               TEXT,
    verified_at           TEXT,
    current_streak        INTEGER NOT NULL DEFAULT 0,
    best_streak           INTEGER NOT NULL DEFAULT 0,
    last_login_date       TEXT,
    last_streak_at        TEXT,
    total_login_days      INTEGER NOT NULL DEFAULT 0,
    created_at            TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS ai_question_sets (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id    INTEGER NOT NULL,
    category_key  TEXT NOT NULL,
    topic_focus   TEXT,
    difficulty    TEXT NOT NULL DEFAULT 'standard',
    model_name    TEXT NOT NULL DEFAULT 'gemini-4-hydrogen',
    questions_json TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS company_ai_tests (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id     INTEGER,
    company_slug   TEXT NOT NULL,
    company_name   TEXT NOT NULL,
    model_name     TEXT NOT NULL DEFAULT 'gemini-4-hydrogen',
    questions_json TEXT NOT NULL,
    score          INTEGER,
    max_score      INTEGER,
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS ai_interview_sessions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id       INTEGER,
    role_title       TEXT NOT NULL,
    focus_topic      TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL DEFAULT 20,
    current_topic    TEXT NOT NULL,
    topic_step       INTEGER NOT NULL DEFAULT 1,
    topic_max_steps  INTEGER NOT NULL DEFAULT 2,
    status           TEXT NOT NULL DEFAULT 'active'
                     CHECK (status IN ('active', 'completed')),
    started_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    ended_at         TEXT,
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS ai_interview_turns (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         INTEGER NOT NULL,
    turn_number        INTEGER NOT NULL,
    speaker            TEXT NOT NULL CHECK (speaker IN ('nova', 'user')),
    topic              TEXT NOT NULL,
    content            TEXT NOT NULL,
    highlighted_phrase TEXT,
    elapsed_seconds    INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (session_id) REFERENCES ai_interview_sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ai_interview_reports (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         INTEGER NOT NULL UNIQUE,
    overall_score      INTEGER NOT NULL CHECK (overall_score BETWEEN 0 AND 100),
    confidence_score   INTEGER NOT NULL CHECK (confidence_score BETWEEN 0 AND 100),
    clarity_score      INTEGER NOT NULL CHECK (clarity_score BETWEEN 0 AND 100),
    presence_score     INTEGER NOT NULL CHECK (presence_score BETWEEN 0 AND 100),
    topic_depth_json   TEXT NOT NULL,
    fixes_json         TEXT NOT NULL,
    moments_json       TEXT NOT NULL,
    summary            TEXT NOT NULL,
    created_at         TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (session_id) REFERENCES ai_interview_sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_skill_assessments_student ON skill_assessments(student_id);
CREATE INDEX IF NOT EXISTS idx_preparation_tasks_student ON preparation_tasks(student_id);
CREATE INDEX IF NOT EXISTS idx_preparation_tasks_status  ON preparation_tasks(status);
CREATE INDEX IF NOT EXISTS idx_practice_results_student  ON practice_results(student_id);
CREATE INDEX IF NOT EXISTS idx_user_logins_gmail         ON user_logins(gmail);
CREATE INDEX IF NOT EXISTS idx_ai_question_sets_student  ON ai_question_sets(student_id);
CREATE INDEX IF NOT EXISTS idx_company_ai_tests_slug     ON company_ai_tests(company_slug);
CREATE INDEX IF NOT EXISTS idx_ai_interview_sessions_std ON ai_interview_sessions(student_id);
CREATE INDEX IF NOT EXISTS idx_ai_interview_turns_sess   ON ai_interview_turns(session_id);
"""

# Names of the tables created above (handy for checks and documentation).
TABLE_NAMES = (
    "students",
    "skill_assessments",
    "preparation_tasks",
    "practice_results",
    "user_logins",
    "ai_question_sets",
    "company_ai_tests",
    "ai_interview_sessions",
    "ai_interview_turns",
    "ai_interview_reports",
)


# ---------------------------------------------------------------------------
# PostgreSQL compatibility helpers
# ---------------------------------------------------------------------------
def _translate_sql(sql):
    """Translate SQLite-style SQL (? placeholders, datetime('now', 'localtime')) to PostgreSQL."""
    sql = re.sub(
        r"datetime\(\s*'now'\s*,\s*'localtime'\s*\)",
        "TO_CHAR(CURRENT_TIMESTAMP, 'YYYY-MM-DD HH24:MI:SS')",
        sql,
        flags=re.IGNORECASE,
    )
    out = []
    in_single = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PgCursorWrapper:
    def __init__(self, cur):
        self._cur = cur
        self.lastrowid = None

    @property
    def rowcount(self):
        return self._cur.rowcount

    def execute(self, sql, params=()):
        pg_sql = _translate_sql(sql)
        stripped = pg_sql.lstrip()
        is_insert = stripped.upper().startswith("INSERT ")
        has_returning = "RETURNING " in stripped.upper()
        if is_insert and not has_returning:
            pg_sql = pg_sql.rstrip().rstrip(";") + " RETURNING id"
            self._cur.execute(pg_sql, params or ())
            row = self._cur.fetchone()
            self.lastrowid = row["id"] if row and "id" in row else None
        else:
            self._cur.execute(pg_sql, params or ())
            self.lastrowid = None
        return self

    def fetchall(self):
        return self._cur.fetchall()

    def fetchone(self):
        return self._cur.fetchone()

    def __iter__(self):
        return iter(self._cur)


class _PgConnectionWrapper:
    is_postgres = True

    def __init__(self, dsn):
        import psycopg2
        import psycopg2.extras

        self._conn = psycopg2.connect(
            dsn,
            cursor_factory=psycopg2.extras.RealDictCursor,
            connect_timeout=15,
        )

    def cursor(self):
        return _PgCursorWrapper(self._conn.cursor())

    def execute(self, sql, params=()):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def executescript(self, script):
        pg_script = script.replace(
            "INTEGER PRIMARY KEY AUTOINCREMENT",
            "SERIAL PRIMARY KEY",
        )
        pg_script = _translate_sql(pg_script)
        with self._conn.cursor() as cur:
            for stmt in pg_script.split(";"):
                stmt = stmt.strip()
                if stmt:
                    cur.execute(stmt)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------
def get_connection(db_path=None):
    """Open a connection. Rows can be used like dictionaries: row["name"]."""
    dsn = _get_database_url(db_path)
    if dsn:
        return _PgConnectionWrapper(dsn)
    conn = sqlite3.connect(db_path or DEFAULT_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite needs this for every connection
    return conn


@contextmanager
def db_session(db_path=None):
    """
    Open a connection, commit if everything worked, roll back on error and
    always close it:

        with db_session() as conn:
            conn.execute("INSERT INTO students (...) VALUES (?, ?, ?, ?)", values)
    """
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path=None):
    """Create all shared tables and apply safe additive column migrations."""
    with db_session(db_path) as conn:
        is_pg = getattr(conn, "is_postgres", False)
        if is_pg:
            conn.execute("SELECT pg_advisory_lock(847291)")
        try:
            conn.executescript(SCHEMA)
            _ensure_columns(
                conn,
                "user_logins",
                (
                    ("current_streak", "INTEGER NOT NULL DEFAULT 0"),
                    ("best_streak", "INTEGER NOT NULL DEFAULT 0"),
                    ("last_login_date", "TEXT"),
                    ("last_streak_at", "TEXT"),
                    ("total_login_days", "INTEGER NOT NULL DEFAULT 0"),
                ),
            )
            _ensure_columns(
                conn,
                "preparation_tasks",
                (
                    ("time_slot", "TEXT"),
                    ("estimated_minutes", "INTEGER NOT NULL DEFAULT 60"),
                    ("sort_order", "INTEGER NOT NULL DEFAULT 0"),
                ),
            )
        finally:
            if is_pg:
                conn.execute("SELECT pg_advisory_unlock(847291)")


def _ensure_columns(conn, table_name, columns):
    """Safely add missing additive columns to an existing table."""
    if getattr(conn, "is_postgres", False):
        existing_cols = {
            row["column_name"]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ?",
                (table_name,),
            ).fetchall()
        }
    else:
        existing_cols = {
            row["name"]
            for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        }
    for col_name, col_def in columns:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


# ---------------------------------------------------------------------------
# Small parameterized query helpers
# ---------------------------------------------------------------------------
def fetch_all(sql, params=(), db_path=None):
    """Run a SELECT and return a list of rows."""
    with db_session(db_path) as conn:
        return conn.execute(sql, params).fetchall()


def fetch_one(sql, params=(), db_path=None):
    """Run a SELECT and return the first row, or None."""
    with db_session(db_path) as conn:
        return conn.execute(sql, params).fetchone()


def execute(sql, params=(), db_path=None):
    """
    Run an INSERT / UPDATE / DELETE.
    Returns the new row id for INSERT, otherwise the number of rows changed.
    """
    with db_session(db_path) as conn:
        cur = conn.execute(sql, params)
        return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount


def list_tables(db_path=None):
    """Names of all tables in the database (used to check the setup)."""
    if _get_database_url(db_path):
        rows = fetch_all(
            "SELECT table_name AS name FROM information_schema.tables WHERE table_schema = ? ORDER BY table_name",
            ("public",),
            db_path,
        )
    else:
        rows = fetch_all(
            "SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE ? ORDER BY name",
            ("table", "sqlite_%"),
            db_path,
        )
    return [r["name"] for r in rows]


if __name__ == "__main__":
    # Running "python database.py" just creates the database and lists the tables.
    init_db()
    print("Database ready at:", DEFAULT_DB_PATH)
    print("Tables:", ", ".join(list_tables()))