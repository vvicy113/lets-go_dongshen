"""Lightweight nightly catalyst & review diary API with local stock entity extraction."""
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/review", tags=["review"])


def extract_stocks_from_text(conn: sqlite3.Connection, text: str, trade_date: str = "") -> List[Dict[str, Any]]:
    """Extract mentioned A-share stocks from pasted catalyst/Kaipanla text via code & name matching."""
    if not text or not text.strip():
        return []

    found_codes: List[str] = []
    seen = set()

    # 1. Explicit 6-digit codes
    sym_map: Dict[str, Dict[str, Any]] = {}
    name_rows = conn.execute(
        "SELECT ts_code, symbol, name, industry, board FROM stock_basic WHERE name != ''"
    ).fetchall()
    name_list: List[Dict[str, Any]] = []
    for r in name_rows:
        item = dict(r)
        sym_map[item["symbol"]] = item
        if len(item["name"]) >= 2:
            name_list.append(item)

    for m in re.finditer(r"(?<!\d)(\d{6})(?!\d)", text):
        sym = m.group(1)
        if sym in sym_map and sym_map[sym]["ts_code"] not in seen:
            seen.add(sym_map[sym]["ts_code"])
            found_codes.append(sym_map[sym]["ts_code"])

    # 2. Chinese stock name substring match (sort longest names first to avoid partial shadowing)
    name_list.sort(key=lambda x: len(x["name"]), reverse=True)
    for item in name_list:
        nm = item["name"]
        clean_nm = nm.replace(" ", "")
        if len(clean_nm) >= 3 and (nm in text or clean_nm in text):
            if item["ts_code"] not in seen:
                seen.add(item["ts_code"])
                found_codes.append(item["ts_code"])
        elif len(clean_nm) == 2 and clean_nm in text and not clean_nm.isascii():
            # 2-char names (e.g. 茅台 rarely 2-char, 兰生/海能 etc.)
            if item["ts_code"] not in seen:
                seen.add(item["ts_code"])
                found_codes.append(item["ts_code"])
        if len(found_codes) >= 30:
            break

    if not found_codes:
        return []

    ph = ",".join("?" for _ in found_codes)
    basic_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, symbol, name, industry, board FROM stock_basic WHERE ts_code IN ({ph})",
            found_codes,
        )
    }

    bar_map: Dict[str, dict] = {}
    zt_map: Dict[str, dict] = {}
    zb_map: Dict[str, dict] = {}
    if trade_date:
        bar_map = {
            r["ts_code"]: dict(r)
            for r in conn.execute(
                f"SELECT ts_code, close, pct_chg, amount FROM daily_bars WHERE trade_date=? AND ts_code IN ({ph})",
                [trade_date, *found_codes],
            )
        }
        zt_map = {
            r["ts_code"]: dict(r)
            for r in conn.execute(
                f"SELECT ts_code, lianban_days, reason, kpl_status FROM limit_up_records WHERE trade_date=? AND ts_code IN ({ph})",
                [trade_date, *found_codes],
            )
        }
        zb_map = {
            r["ts_code"]: dict(r)
            for r in conn.execute(
                f"SELECT ts_code, open_time, drawdown_from_high FROM broken_board_records WHERE trade_date=? AND ts_code IN ({ph})",
                [trade_date, *found_codes],
            )
        }

    result = []
    for code in found_codes:
        b = basic_map.get(code, {"ts_code": code, "symbol": code.split(".")[0], "name": code, "industry": ""})
        bar = bar_map.get(code)
        zt = zt_map.get(code)
        zb = zb_map.get(code)
        status_badge = ""
        if zt:
            status_badge = zt.get("kpl_status") or (f"{zt['lianban_days']}板" if zt["lianban_days"] > 1 else "首板")
        elif zb:
            status_badge = "炸板"
        result.append(
            {
                "ts_code": code,
                "symbol": b["symbol"],
                "name": b["name"],
                "industry": b.get("industry") or "",
                "close": bar["close"] if bar else None,
                "pct_chg": round(bar["pct_chg"], 2) if bar else None,
                "status_badge": status_badge,
                "reason": zt["reason"] if zt else "",
            }
        )
    return result


@router.get("/list/history")
def api_review_history(
    q: str = Query("", max_length=64),
    emotion_phase: str = Query(""),
    limit: int = Query(60, ge=5, le=200),
):
    clauses = ["1=1"]
    params: List[Any] = []
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(kaipanla_text LIKE ? OR main_themes_note LIKE ? OR tomorrow_plan LIKE ? OR self_review LIKE ? OR extracted_stocks_json LIKE ?)")
        params.extend([like, like, like, like, like])
    if emotion_phase.strip():
        clauses.append("emotion_phase = ?")
        params.append(emotion_phase.strip())

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT trade_date, emotion_phase, kaipanla_text, main_themes_note,
                   tomorrow_plan, score, kpl_market_score, updated_at
            FROM daily_reviews
            WHERE {' AND '.join(clauses)}
            ORDER BY trade_date DESC
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
        return {"items": [dict(r) for r in rows]}


class ExtractTextPayload(BaseModel):
    text: str
    trade_date: str = ""


@router.post("/extract-stocks")
def api_extract_stocks(payload: ExtractTextPayload):
    with db_session() as conn:
        items = extract_stocks_from_text(conn, payload.text, payload.trade_date)
    return {"items": items}


@router.get("/{trade_date}")
def api_get_review(trade_date: str):
    with db_session() as conn:
        row = conn.execute("SELECT * FROM daily_reviews WHERE trade_date = ?", (trade_date,)).fetchone()
        if row:
            data = dict(row)
            try:
                data["extracted_stocks"] = json.loads(data.pop("extracted_stocks_json", "[]"))
            except Exception:
                data["extracted_stocks"] = []
        else:
            data = {
                "trade_date": trade_date,
                "emotion_phase": "",
                "kaipanla_text": "",
                "extracted_stocks": [],
                "main_themes_note": "",
                "tomorrow_plan": "",
                "self_review": "",
                "score": None,
                "kpl_market_score": None,
                "kpl_hot_sector_note": "",
                "kpl_hot_stocks_note": "",
                "updated_at": None,
            }

        # Re-hydrate live stock status for extracted stocks if text exists
        combined_text = f"{data.get('kaipanla_text', '')}\n{data.get('main_themes_note', '')}\n{data.get('tomorrow_plan', '')}"
        if combined_text.strip():
            data["extracted_stocks"] = extract_stocks_from_text(conn, combined_text, trade_date)

        # Fetch previous trading day's plan for closed-loop comparison
        prev_row = conn.execute(
            "SELECT trade_date, emotion_phase, tomorrow_plan, main_themes_note FROM daily_reviews WHERE trade_date < ? AND (tomorrow_plan != '' OR main_themes_note != '') ORDER BY trade_date DESC LIMIT 1",
            (trade_date,),
        ).fetchone()
        data["prev_review"] = dict(prev_row) if prev_row else None
        data["plans"] = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM trade_plans WHERE trade_date = ? ORDER BY id ASC", (trade_date,)
            ).fetchall()
        ]
        return data


class TradePlanPayload(BaseModel):
    trade_date: str
    ts_code: str
    name: str = ""
    plan_type: str = "强转强"
    buy_condition: str = ""
    abort_condition: str = ""
    target_position_pct: Optional[float] = None


@router.get("/plans/{trade_date}")
def api_get_plans(trade_date: str):
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM trade_plans WHERE trade_date = ? ORDER BY id ASC", (trade_date,)).fetchall()
    return {"trade_date": trade_date, "items": [dict(r) for r in rows]}


@router.post("/plans")
def api_upsert_plan(payload: TradePlanPayload):
    from backend.core.stock_utils import normalize_ts_code

    code = normalize_ts_code(payload.ts_code)
    with db_session() as conn:
        nm = payload.name.strip()
        if not nm:
            r = conn.execute("SELECT name FROM stock_basic WHERE ts_code=?", (code,)).fetchone()
            nm = r["name"] if (r and r["name"]) else code
        conn.execute(
            """
            INSERT INTO trade_plans (
                trade_date, ts_code, name, plan_type, buy_condition, abort_condition, target_position_pct
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                name=excluded.name,
                plan_type=excluded.plan_type,
                buy_condition=excluded.buy_condition,
                abort_condition=excluded.abort_condition,
                target_position_pct=excluded.target_position_pct
            """,
            (
                payload.trade_date,
                code,
                nm,
                payload.plan_type.strip() or "强转强",
                payload.buy_condition.strip(),
                payload.abort_condition.strip(),
                payload.target_position_pct,
            ),
        )
    return {"ok": True, "ts_code": code, "name": nm}


@router.delete("/plans/{plan_id}")
def api_delete_plan(plan_id: int):
    with db_session() as conn:
        conn.execute("DELETE FROM trade_plans WHERE id = ?", (plan_id,))
    return {"ok": True}


class ReviewSavePayload(BaseModel):
    emotion_phase: str = ""
    kaipanla_text: str = ""
    main_themes_note: str = ""
    tomorrow_plan: str = ""
    self_review: str = ""
    score: Optional[int] = None
    kpl_market_score: Optional[float] = None
    kpl_hot_sector_note: str = ""
    kpl_hot_stocks_note: str = ""


@router.post("/{trade_date}")
def api_save_review(trade_date: str, payload: ReviewSavePayload):
    with db_session() as conn:
        combined = f"{payload.kaipanla_text}\n{payload.main_themes_note}\n{payload.tomorrow_plan}"
        extracted = extract_stocks_from_text(conn, combined, trade_date)
        conn.execute(
            """
            INSERT INTO daily_reviews (
                trade_date, emotion_phase, kaipanla_text, extracted_stocks_json,
                main_themes_note, tomorrow_plan, self_review, score,
                kpl_market_score, kpl_hot_sector_note, kpl_hot_stocks_note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date) DO UPDATE SET
                emotion_phase=excluded.emotion_phase,
                kaipanla_text=excluded.kaipanla_text,
                extracted_stocks_json=excluded.extracted_stocks_json,
                main_themes_note=excluded.main_themes_note,
                tomorrow_plan=excluded.tomorrow_plan,
                self_review=excluded.self_review,
                score=excluded.score,
                kpl_market_score=excluded.kpl_market_score,
                kpl_hot_sector_note=excluded.kpl_hot_sector_note,
                kpl_hot_stocks_note=excluded.kpl_hot_stocks_note,
                updated_at=CURRENT_TIMESTAMP
            """,
            (
                trade_date,
                payload.emotion_phase.strip(),
                payload.kaipanla_text,
                json.dumps(extracted, ensure_ascii=False),
                payload.main_themes_note,
                payload.tomorrow_plan,
                payload.self_review,
                payload.score,
                payload.kpl_market_score,
                payload.kpl_hot_sector_note,
                payload.kpl_hot_stocks_note,
            ),
        )
    return {"ok": True, "trade_date": trade_date, "extracted_stocks": extracted}
