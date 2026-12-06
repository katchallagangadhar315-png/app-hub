"""Migration smoke test verifying Alembic upgrade from initial schema and empty DB."""

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect


def test_alembic_upgrade_head_on_clean_db(tmp_path: Path):
    backend_dir = Path(__file__).resolve().parent.parent
    db_file = tmp_path / "fresh_mig.db"
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"

    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    engine = create_engine(env["DATABASE_URL"])
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    engine.dispose()

    expected_tables = {
        "users",
        "user_apps",
        "categories",
        "launch_logs",
        "assistant_actions",
        "chat_messages",
        "audit_logs",
    }
    assert expected_tables.issubset(tables)
    for removed_table in ("groups", "access_requests", "site_settings", "favorites", "apps"):
        assert removed_table not in tables

    user_cols = {c["name"] for c in inspect(create_engine(env["DATABASE_URL"])).get_columns("users")}
    assert "role" not in user_cols
    assert {"id", "email", "name", "ai_confirm_all", "ai_tokens_used_month"}.issubset(user_cols)


def test_alembic_postgresql_offline_sql_generation():
    backend_dir = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["DATABASE_URL"] = "postgres://apphub:pass@localhost:5432/apphub"

    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    sql_out = proc.stdout.lower()
    assert "create table user_apps" in sql_out
    assert "default false" in sql_out
    assert "uq_user_app_lower_url" in sql_out
    assert sql_out.index("drop table apps;") < sql_out.index("drop table categories;")
