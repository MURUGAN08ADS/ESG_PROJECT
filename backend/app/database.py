import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


DATA_DIR = Path(os.getenv("ESG_DATA_DIR", "data")).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
DATABASE_PATH = Path(os.getenv("ESG_DATABASE_PATH", str(DATA_DIR / "esg.sqlite3")))
CHECKPOINT_DATABASE_PATH = Path(
    os.getenv("ESG_CHECKPOINT_DATABASE_PATH", str(DATA_DIR / "langgraph-checkpoints.sqlite3"))
)


def connect():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def db():
    connection = connect()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, filename TEXT NOT NULL, content_type TEXT NOT NULL,
                stored_path TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
                company TEXT, reporting_period TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS evidence (
                id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id),
                source_ref TEXT NOT NULL, content TEXT NOT NULL, content_hash TEXT NOT NULL,
                created_at TEXT NOT NULL, UNIQUE(document_id, source_ref, content_hash)
            );
            CREATE TABLE IF NOT EXISTS metric_records (
                id TEXT PRIMARY KEY, evidence_id TEXT NOT NULL REFERENCES evidence(id),
                metric TEXT NOT NULL, value TEXT NOT NULL, unit TEXT, reporting_period TEXT,
                facility TEXT, boundary TEXT, actual_estimated TEXT,
                confidence REAL NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS questionnaires (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS questions (
                id TEXT PRIMARY KEY, questionnaire_id TEXT NOT NULL REFERENCES questionnaires(id),
                question TEXT NOT NULL, position INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS workflows (
                id TEXT PRIMARY KEY, objective TEXT NOT NULL,
                questionnaire_id TEXT NOT NULL REFERENCES questionnaires(id),
                company TEXT, reporting_period TEXT,
                status TEXT NOT NULL, checkpoint TEXT NOT NULL, state_json TEXT NOT NULL,
                error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT NOT NULL REFERENCES workflows(id),
                agent_id TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT NOT NULL,
                ended_at TEXT, duration_ms INTEGER, error TEXT, retry_count INTEGER NOT NULL DEFAULT 0,
                logs TEXT NOT NULL DEFAULT '', output_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS answers (
                id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL REFERENCES workflows(id),
                question_id TEXT NOT NULL REFERENCES questions(id), answer TEXT NOT NULL,
                evidence_ids TEXT NOT NULL, confidence REAL NOT NULL, status TEXT NOT NULL,
                verification TEXT NOT NULL, reporting_period TEXT, unit TEXT
            );
            CREATE TABLE IF NOT EXISTS calculations (
                id TEXT PRIMARY KEY, workflow_id TEXT REFERENCES workflows(id),
                metric TEXT NOT NULL, inputs_json TEXT NOT NULL, formula TEXT NOT NULL,
                result REAL NOT NULL, unit TEXT NOT NULL, factor_source TEXT NOT NULL,
                factor_version TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'calculated',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS llm_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT NOT NULL REFERENCES workflows(id),
                provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL,
                input_tokens INTEGER, output_tokens INTEGER,
                latency_ms INTEGER NOT NULL, estimated_cost REAL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS conflicts (
                id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL REFERENCES workflows(id),
                question_id TEXT NOT NULL REFERENCES questions(id), evidence_ids TEXT NOT NULL,
                reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'needs_review'
            );
            CREATE TABLE IF NOT EXISTS reports (
                id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL REFERENCES workflows(id),
                content_json TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS approval_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
                comments TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_evidence_hash ON evidence(content_hash);
            CREATE INDEX IF NOT EXISTS idx_metrics_evidence ON metric_records(evidence_id);
            CREATE INDEX IF NOT EXISTS idx_agent_runs_workflow ON agent_runs(workflow_id, id);
            CREATE INDEX IF NOT EXISTS idx_answers_workflow ON answers(workflow_id);
            """
        )
        _ensure_column(connection, "documents", "company", "TEXT")
        _ensure_column(connection, "documents", "reporting_period", "TEXT")
        _ensure_column(connection, "workflows", "company", "TEXT")
        _ensure_column(connection, "workflows", "reporting_period", "TEXT")
        _ensure_column(connection, "agent_runs", "output_json", "TEXT NOT NULL DEFAULT '{}'")
        _ensure_column(connection, "answers", "reporting_period", "TEXT")
        _ensure_column(connection, "answers", "unit", "TEXT")
        _ensure_column(connection, "llm_calls", "provider", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "metric_records", "boundary", "TEXT")
        _ensure_column(connection, "metric_records", "actual_estimated", "TEXT")
        _ensure_column(connection, "calculations", "status", "TEXT NOT NULL DEFAULT 'calculated'")


def _ensure_column(connection, table, column, column_type):
    existing = {
        row["name"] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in existing:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")


def json_value(value):
    return json.dumps(value, ensure_ascii=False)
