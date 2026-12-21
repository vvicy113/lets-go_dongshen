"""Data lake layer for on-demand minute bars and future DuckDB/Parquet backtesting."""
from pathlib import Path

from backend.config import MINUTES_LAKE_DIR, ensure_dirs


def minute_cache_path(period: str, ts_code: str, year: int) -> Path:
    ensure_dirs()
    target_dir = MINUTES_LAKE_DIR / period / str(year)
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_code = ts_code.replace(".", "_")
    return target_dir / f"{safe_code}.csv"
