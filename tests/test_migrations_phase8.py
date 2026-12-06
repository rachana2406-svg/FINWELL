import os
import subprocess
import sys
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))


def test_importing_main_does_not_call_create_all():
    # Run in a fresh subprocess with Base.metadata.create_all poisoned and .env access
    # blocked (no-op dotenv stub + open() guard) before importing database or main.
    probe = r"""
import builtins, io, os, sys, types, importlib.metadata
from pathlib import Path

os.environ["SECRET_KEY"] = "test_only_super_strong_jwt_secret_key_64_chars_minimum_abcdef123456"
os.environ["CORS_ORIGINS"] = "http://localhost:5500"
os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "mysql+pymysql://unused_user:unused_pass@127.0.0.1:65432/unused_db"

env_open_attempts = []
orig_open = builtins.open
def guarded_open(file, *args, **kwargs):
    if not isinstance(file, int):
        try:
            name = Path(os.fspath(file)).name
        except TypeError:
            name = ""
        if name == ".env":
            env_open_attempts.append(str(file))
            raise AssertionError(f"Attempted to open .env file in child probe: {file}")
    return orig_open(file, *args, **kwargs)
builtins.open = guarded_open
io.open = guarded_open

dotenv_stub = types.ModuleType("dotenv")
dotenv_stub.load_dotenv = lambda *a, **k: False
dotenv_stub.dotenv_values = lambda *a, **k: {}
sys.modules["dotenv"] = dotenv_stub

mod = types.ModuleType("email_validator")
mod.EmailNotValidError = ValueError
mod.validate_email = lambda e, *a, **k: types.SimpleNamespace(email=e, normalized=e, local_part="u", domain="example.com")
sys.modules["email_validator"] = mod
orig_ver = importlib.metadata.version
importlib.metadata.version = lambda n: "2.2.0" if n in ("email-validator", "email_validator") else orig_ver(n)

import database
def forbid_create_all(*args, **kwargs):
    raise AssertionError("Base.metadata.create_all must not run during main import")
database.Base.metadata.create_all = forbid_create_all

import main
assert main.THRESHOLD == 0.11
assert env_open_attempts == []
print("CHILD_DOTENV_GUARD_ACTIVE")
print(f"CHILD_ENV_OPEN_ATTEMPTS: {len(env_open_attempts)}")
print("IMPORT_OK_WITHOUT_CREATE_ALL")
"""
    res = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert "CHILD_DOTENV_GUARD_ACTIVE" in res.stdout
    assert "CHILD_ENV_OPEN_ATTEMPTS: 0" in res.stdout
    assert "IMPORT_OK_WITHOUT_CREATE_ALL" in res.stdout


def test_alembic_baseline_roundtrip_and_metadata_alignment_sqlite(tmp_path, monkeypatch):
    db_file = tmp_path / "alembic_baseline_test.db"
    sqlite_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", sqlite_url)

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))

    # Upgrade from empty DB to baseline head
    command.upgrade(cfg, "head")

    engine = create_engine(sqlite_url)
    try:
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        assert {"users", "applications", "predictions", "audit_log", "alembic_version"}.issubset(tables)

        # Verify key indexes and foreign keys
        user_idx = {ix["name"] for ix in insp.get_indexes("users")}
        assert {"ix_users_id", "ix_users_username"}.issubset(user_idx)

        app_idx = {ix["name"] for ix in insp.get_indexes("applications")}
        assert {"ix_applications_id", "ix_applications_customer_ref"}.issubset(app_idx)

        pred_fks = {(fk["referred_table"], tuple(fk["constrained_columns"])) for fk in insp.get_foreign_keys("predictions")}
        assert ("applications", ("application_id",)) in pred_fks
        assert ("users", ("predicted_by",)) in pred_fks

        audit_fks = {(fk["referred_table"], tuple(fk["constrained_columns"])) for fk in insp.get_foreign_keys("audit_log")}
        assert ("users", ("user_id",)) in audit_fks

        # Compare migrated DB schema against registered SQLAlchemy Base.metadata
        from backend.models.base import Base
        from backend.models import user, application, prediction, audit_log  # noqa: F401

        with engine.connect() as conn:
            mc = MigrationContext.configure(conn)
            diffs = compare_metadata(mc, Base.metadata)
        assert diffs == [], f"Unexpected metadata drift vs baseline: {diffs}"
    finally:
        engine.dispose()

    # Downgrade to base and verify all 4 tables removed cleanly
    command.downgrade(cfg, "base")
    engine2 = create_engine(sqlite_url)
    try:
        tables_after = set(inspect(engine2).get_table_names())
        for tbl in ("users", "applications", "predictions", "audit_log"):
            assert tbl not in tables_after
    finally:
        engine2.dispose()


def test_alembic_offline_mysql_sql_generation(monkeypatch, capsys):
    # Offline --sql mode renders MySQL DDL without connecting to any MySQL server
    monkeypatch.setenv("DATABASE_URL", "mysql+pymysql://placeholder:placeholder@localhost:3306/credit_risk_db")
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))

    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["0001_baseline_schema"]

    command.upgrade(cfg, "head", sql=True)
    sql_out = capsys.readouterr().out
    for tbl in ("CREATE TABLE users", "CREATE TABLE applications", "CREATE TABLE predictions", "CREATE TABLE audit_log"):
        assert tbl in sql_out
    assert "alembic_version" in sql_out


def test_alembic_import_path_does_not_load_dotenv_or_database(tmp_path):
    db_file = tmp_path / "alembic_no_dotenv.db"
    sqlite_url = f"sqlite:///{db_file.as_posix()}"

    probe = rf"""
import builtins, os, sys

orig_import = builtins.__import__
def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    top = name.split(".", 1)[0]
    if top in ("dotenv", "database"):
        raise AssertionError(f"Forbidden import during Alembic execution: {{name}}")
    return orig_import(name, globals, locals, fromlist, level)

builtins.__import__ = guarded_import

os.environ["DATABASE_URL"] = {sqlite_url!r}

from alembic import command
from alembic.config import Config

cfg = Config("alembic.ini")
cfg.set_main_option("script_location", "alembic")
command.upgrade(cfg, "head")
command.current(cfg)
command.downgrade(cfg, "base")

assert "dotenv" not in sys.modules, "alembic must not import python-dotenv"
assert "database" not in sys.modules, "alembic must not import database.py"
print("ALEMBIC_NO_DOTENV_NO_DATABASE_OK")
"""
    clean_env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    clean_env["PYTHON_DOTENV_DISABLED"] = "1"
    res = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=PROJECT_ROOT,
        env=clean_env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert "ALEMBIC_NO_DOTENV_NO_DATABASE_OK" in res.stdout


def test_alembic_requires_explicit_database_url_without_dotenv_or_ini_fallback(tmp_path):
    unused_db = tmp_path / "should_not_exist.db"
    unused_url = f"sqlite:///{unused_db.as_posix()}"

    probe = rf"""
import os, sys, types

os.environ.pop("DATABASE_URL", None)

fake_dotenv = types.ModuleType("dotenv")
def forbid_load_dotenv(*args, **kwargs):
    raise AssertionError("load_dotenv() must not be called when DATABASE_URL is missing")
fake_dotenv.load_dotenv = forbid_load_dotenv
sys.modules["dotenv"] = fake_dotenv

from alembic import command
from alembic.config import Config

cfg = Config("alembic.ini")
cfg.set_main_option("script_location", "alembic")
cfg.set_main_option("sqlalchemy.url", {unused_url!r})

try:
    command.upgrade(cfg, "head")
except RuntimeError as exc:
    msg = str(exc)
    assert "DATABASE_URL" in msg
    assert "should_not_exist" not in msg
    assert "database" not in sys.modules
    print("MISSING_DATABASE_URL_REJECTED_OK")
else:
    raise AssertionError("Expected RuntimeError when DATABASE_URL is unset")
"""
    clean_env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    clean_env["PYTHON_DOTENV_DISABLED"] = "1"
    res = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=PROJECT_ROOT,
        env=clean_env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert "MISSING_DATABASE_URL_REJECTED_OK" in res.stdout
    assert not unused_db.exists()


def test_migration_files_and_docs_have_no_create_all_or_secrets():
    main_txt = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
    seed_txt = (PROJECT_ROOT / "seed_monthly_data.py").read_text(encoding="utf-8")
    req_txt = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
    ini_txt = (PROJECT_ROOT / "alembic.ini").read_text(encoding="utf-8")
    env_txt = (PROJECT_ROOT / "alembic" / "env.py").read_text(encoding="utf-8")
    readme_txt = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    assert "create_all(" not in main_txt
    assert "create_all(" not in seed_txt
    assert "alembic" in req_txt.lower()
    assert "sqlalchemy.url =" in ini_txt
    assert "mysql+pymysql://" not in ini_txt
    assert "load_dotenv" not in env_txt
    assert "import database" not in env_txt
    assert "from database" not in env_txt
    assert 'get_main_option("sqlalchemy.url")' not in env_txt

    for model_name in ("user.py", "application.py", "prediction.py", "audit_log.py"):
        model_txt = (PROJECT_ROOT / "backend" / "models" / model_name).read_text(encoding="utf-8")
        assert "from backend.models.base import Base" in model_txt
        assert "from database import Base" not in model_txt

    assert "alembic current" in readme_txt
    assert "alembic history --verbose" in readme_txt
    assert "alembic upgrade head" in readme_txt
    assert "alembic stamp 0001_baseline_schema" in readme_txt
    assert "SQLite checks do not prove MySQL compatibility" in readme_txt
