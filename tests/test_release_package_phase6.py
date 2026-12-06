import hashlib
import zipfile
from pathlib import Path

import create_release_package as pkg

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_clean_release_packaging_excludes_secrets_caches_and_archives(tmp_path):
    (tmp_path / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET_KEY=dummy\n", encoding="utf-8")
    (tmp_path / ".env.production").write_text("SECRET_KEY=dummy\n", encoding="utf-8")
    (tmp_path / "ENNVV.env").write_text("DATABASE_URL=dummy\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("SECRET_KEY=CHANGE_ME\n", encoding="utf-8")
    (tmp_path / "bfu.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)

    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "backend" / ".env.local").write_text("SECRET_KEY=dummy\n", encoding="utf-8")
    (tmp_path / "backend" / "__pycache__").mkdir()
    (tmp_path / "backend" / "__pycache__" / "app.cpython-313.pyc").write_bytes(b"pyc")

    (tmp_path / "venv" / "Lib").mkdir(parents=True)
    (tmp_path / "venv" / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (tmp_path / ".pytest_cache").mkdir()
    (tmp_path / ".pytest_cache" / "README.md").write_text("cache\n", encoding="utf-8")

    out_zip = tmp_path / "dist" / "CreditDefault-clean-source.zip"

    # First run creates archive
    created, entries = pkg.build_release_archive(root=tmp_path, output_path=out_zip, overwrite=False)
    assert created is True
    assert out_zip.exists()

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = zf.namelist()

    assert "CreditDefault/main.py" in names
    assert "CreditDefault/.env.example" in names
    assert "CreditDefault/backend/app.py" in names

    forbidden_substrings = [
        "/.env",
        ".env.production",
        ".env.local",
        "ENNVV.env",
        "bfu.zip",
        "venv/",
        ".git/",
        "__pycache__",
        ".pytest_cache",
        ".pyc",
        "dist/",
    ]
    for name in names:
        if name == "CreditDefault/.env.example":
            continue
        for bad in forbidden_substrings:
            assert bad not in name, f"Unexpected excluded entry in archive: {name}"

    # Second run without overwrite safely reports existing archive without overwriting
    mtime_before = out_zip.stat().st_mtime_ns
    created_again, _ = pkg.build_release_archive(root=tmp_path, output_path=out_zip, overwrite=False)
    assert created_again is False
    assert out_zip.stat().st_mtime_ns == mtime_before

    # Overwrite run safely recreates archive
    created_overwrite, entries_overwrite = pkg.build_release_archive(root=tmp_path, output_path=out_zip, overwrite=True)
    assert created_overwrite is True
    assert entries_overwrite == entries


def test_project_release_collection_and_archive_audit(tmp_path):
    # Verify .venv and temporary files are excluded alongside secrets/caches/archives
    (tmp_path / "main.py").write_text("ok = True\n", encoding="utf-8")
    (tmp_path / ".venv" / "Lib").mkdir(parents=True)
    (tmp_path / ".venv" / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    (tmp_path / ".venv" / "Lib" / "site.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "scratch.tmp").write_text("temp\n", encoding="utf-8")
    (tmp_path / ".tmp_work").write_text("temp\n", encoding="utf-8")
    rels_tmp = {p.relative_to(tmp_path).as_posix() for p in pkg.collect_source_files(tmp_path)}
    assert rels_tmp == {"main.py"}

    # Verify live project collection includes all required app, model, docs, and Analytics artifacts
    collected_rels = {p.relative_to(PROJECT_ROOT).as_posix() for p in pkg.collect_source_files(PROJECT_ROOT)}
    required_entries = {
        "main.py",
        "database.py",
        "requirements.txt",
        "MODEL_FREEZE.md",
        "README.md",
        ".env.example",
        "credit_default_model.pkl",
        "backend/model_config.py",
        "backend/routers/analytics.py",
        "frontend/analytics.html",
        "frontend/js/analytics.js",
        "application_train.csv",
        "classifier_comparison_summary.csv",
        "classifier_comparison_all_scenarios.csv",
        "classifier_comparison_threshold_curves.csv",
        "classifier_comparison_metadata.json",
        "classifier_comparison_subgroup_metrics.csv",
        "classifier_comparison_subgroup_metadata.json",
        "classifier_comparison_holdout_summary.csv",
        "classifier_comparison_holdout_subgroup_metrics.csv",
        "CLASSIFIER_COMPARISON_HOLDOUT_NOTE.md",
        "phase3_exposure_cost_results_all_scenarios.csv",
        "phase3_exposure_cost_scenario_pivot.csv",
        "phase3_exposure_primary_threshold_curves.csv",
        "phase3_exposure_thresholds_by_scenario.csv",
    }
    missing = sorted(required_entries - collected_rels)
    assert not missing, f"Missing required release files: {missing}"

    for rel in collected_rels:
        assert not rel.startswith((".venv/", "venv/", "dist/", "__pycache__/", ".pytest_cache/", ".git/"))
        assert rel != ".env"
        assert not rel.endswith((".zip", ".pyc", ".tmp", ".bak"))

    # If built archive exists, audit its entries and verify frozen model SHA-256 inside the ZIP
    if pkg.DEFAULT_OUTPUT.is_file():
        entries = set(pkg.verify_archive_entries(pkg.DEFAULT_OUTPUT))
        for req in required_entries:
            assert f"CreditDefault/{req}" in entries, f"Missing in ZIP: CreditDefault/{req}"
        assert "CreditDefault/.env" not in entries
        with zipfile.ZipFile(pkg.DEFAULT_OUTPUT, "r") as zf:
            zip_model_sha = hashlib.sha256(zf.read("CreditDefault/credit_default_model.pkl")).hexdigest()
        disk_model_sha = hashlib.sha256((PROJECT_ROOT / "credit_default_model.pkl").read_bytes()).hexdigest()
        assert zip_model_sha == disk_model_sha == "f8a456c3e17106f3bf738151af92f6c43e3b7a6d7108e1ccb25699b4f5e2ad58"
