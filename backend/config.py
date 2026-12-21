import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STORAGE_DIR = PROJECT_ROOT / "storage"
LAKE_DIR = STORAGE_DIR / "lake"
MINUTES_LAKE_DIR = LAKE_DIR / "minutes"
DB_PATH = STORAGE_DIR / "alphareview.db"

DEFAULT_DATAS_DIR = Path(os.environ.get("ALPHAREVIEW_DATAS_DIR", "/Users/hahaha/Desktop/datas"))
SEVEN_ZIP_BIN = os.environ.get("SEVEN_ZIP_BIN", "/opt/homebrew/bin/7zz")


def ensure_dirs() -> None:
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    LAKE_DIR.mkdir(parents=True, exist_ok=True)
    MINUTES_LAKE_DIR.mkdir(parents=True, exist_ok=True)
