"""
create_release_package.py — Build a clean source archive for CreditDefault.

Uses Python's standard library only to write `dist/CreditDefault-clean-source.zip`
while excluding all `.env` and secret files (keeping only `.env.example`), virtual
environments, `.git`, Python caches/bytecode, `dist/`, and nested `.zip` files.

Documented repeat-run behavior:
- By default, if `dist/CreditDefault-clean-source.zip` already exists, the script
  reports the existing archive and exits with status 0 without overwriting it.
- Pass `--overwrite` to safely recreate the archive via an atomic temp file.
"""

from __future__ import annotations

import argparse
import os
import tempfile
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
DIST_DIR = PROJECT_ROOT / "dist"
DEFAULT_OUTPUT = DIST_DIR / "CreditDefault-clean-source.zip"
ARCHIVE_TOP_DIR = "CreditDefault"

EXCLUDED_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".venv",
    "venv",
    "env",
    "ENV",
    "virtualenv",
    "dist",
    "build",
    ".vscode",
    ".idea",
}

EXCLUDED_FILES = {
    ".DS_Store",
    "Thumbs.db",
    "ENNVV.env",
}

EXCLUDED_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".pyd",
    ".zip",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".tmp",
    ".bak",
)


def is_excluded_dir(dir_path: Path) -> bool:
    name = dir_path.name
    if name in EXCLUDED_DIRS or name.endswith(".egg-info"):
        return True
    if (dir_path / "pyvenv.cfg").is_file():
        return True
    return False


def is_excluded_file(file_path: Path) -> bool:
    name = file_path.name
    low = name.lower()

    if name == ".env.example":
        return False

    if name in EXCLUDED_FILES:
        return True

    # Exclude all .env and environment-specific env files at every depth
    if low == ".env" or low.startswith(".env.") or low.endswith(".env"):
        return True

    if low.endswith(EXCLUDED_SUFFIXES) or low.endswith("$py.class") or low.endswith("~") or name.startswith(".tmp_"):
        return True

    return False


def collect_source_files(root: Path) -> list[Path]:
    collected: list[Path] = []
    for current_dir, dirnames, filenames in os.walk(root):
        current_path = Path(current_dir)
        dirnames[:] = sorted(
            d for d in dirnames if not is_excluded_dir(current_path / d)
        )
        for fname in sorted(filenames):
            fpath = current_path / fname
            if not is_excluded_file(fpath):
                collected.append(fpath)
    collected.sort(key=lambda p: p.relative_to(root).as_posix())
    return collected


def verify_archive_entries(archive_path: Path) -> list[str]:
    with zipfile.ZipFile(archive_path, "r") as zf:
        names = zf.namelist()

    for entry in names:
        parts = [p for p in entry.split("/") if p]
        if len(parts) > 1:
            parts_inside = parts[1:]
        else:
            parts_inside = parts
        base = parts_inside[-1] if parts_inside else ""
        low = base.lower()

        for part in parts_inside[:-1]:
            if part in EXCLUDED_DIRS or part.endswith(".egg-info"):
                raise RuntimeError(f"Forbidden directory in archive: {entry}")

        if base != ".env.example" and (
            low == ".env"
            or low.startswith(".env.")
            or low.endswith(".env")
            or low.endswith(EXCLUDED_SUFFIXES)
            or low.endswith("$py.class")
            or low.endswith("~")
            or base.startswith(".tmp_")
            or base in EXCLUDED_FILES
        ):
            raise RuntimeError(f"Forbidden file in archive: {entry}")

    return names


def build_release_archive(
    root: Path = PROJECT_ROOT,
    output_path: Path = DEFAULT_OUTPUT,
    overwrite: bool = False,
) -> tuple[bool, list[str]]:
    if output_path.exists() and not overwrite:
        return False, []

    output_path.parent.mkdir(parents=True, exist_ok=True)
    files = collect_source_files(root)

    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=str(output_path.parent),
        prefix=".tmp_release_",
        suffix=".zip",
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    try:
        with zipfile.ZipFile(
            tmp_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
        ) as zf:
            for fpath in files:
                rel_posix = fpath.relative_to(root).as_posix()
                arcname = f"{ARCHIVE_TOP_DIR}/{rel_posix}"
                zf.write(fpath, arcname=arcname)

        entries = verify_archive_entries(tmp_path)
        os.replace(tmp_path, output_path)
        return True, entries
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a clean source archive without secrets or dev artifacts."
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Recreate dist/CreditDefault-clean-source.zip atomically if it already exists.",
    )
    args = parser.parse_args()

    created, entries = build_release_archive(overwrite=args.overwrite)
    if not created:
        print(
            f"Archive already exists at {DEFAULT_OUTPUT}. "
            "Existing archive left untouched (pass --overwrite to recreate)."
        )
        return 0

    print(f"Created clean source archive: {DEFAULT_OUTPUT} ({len(entries)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
