"""V1.5 Broker Statement Import & Trading Behavior Attribution API."""
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

from backend.core.ledger_analytics import compute_exec_hash, compute_ledger_analytics, parse_broker_file
from backend.core.stock_utils import normalize_ts_code
from backend.db.sqlite import db_session
from backend.ingestion.ledger_inbox import (
    get_inbox_status,
    insert_trades_dedup,
    parse_trade_screenshot,
    scan_ledger_inbox,
)

router = APIRouter(prefix="/api/ledger", tags=["ledger"])


@router.get("/templates")
def api_list_templates():
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM broker_import_templates ORDER BY id ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["mapping"] = json.loads(d.pop("mapping_json", "{}"))
            except Exception:
                d["mapping"] = {}
            out.append(d)
    return {"items": out}


class TemplatePayload(BaseModel):
    name: str
    mapping: dict


@router.post("/templates")
def api_save_template(payload: TemplatePayload):
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO broker_import_templates (name, mapping_json) VALUES (?, ?)
            ON CONFLICT(name) DO UPDATE SET mapping_json = excluded.mapping_json
            """,
            (payload.name.strip(), json.dumps(payload.mapping, ensure_ascii=False)),
        )
    return {"ok": True}


@router.post("/import-file")
async def api_import_broker_file(
    file: UploadFile = File(...),
    account_id: str = Form("default_ledger"),
    template_id: Optional[int] = Form(None),
    mapping_json: Optional[str] = Form(None),
):
    raw = await file.read()
    mapping = {}
    with db_session() as conn:
        if mapping_json:
            mapping = json.loads(mapping_json)
        elif template_id:
            tr = conn.execute("SELECT mapping_json FROM broker_import_templates WHERE id=?", (template_id,)).fetchone()
            if tr:
                mapping = json.loads(tr["mapping_json"])

        try:
            records = parse_broker_file(raw, file.filename or "trades.csv", mapping)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"交割单解析失败: {exc}")

        if not records:
            raise HTTPException(status_code=400, detail="未识别到有效的买卖成交行，请检查列映射模板")

        res = insert_trades_dedup(conn, records, account_id=account_id)
    return {"ok": True, **res}


@router.get("/inbox/status")
def api_ledger_inbox_status():
    return get_inbox_status()


@router.post("/inbox/scan")
def api_ledger_inbox_scan(account_id: str = Query("default_ledger")):
    with db_session() as conn:
        return scan_ledger_inbox(conn, account_id=account_id)


@router.post("/ocr-screenshot")
async def api_ledger_ocr_screenshot(
    file: UploadFile = File(...),
    default_date: Optional[str] = Form(None),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传的图片为空")
    try:
        with db_session() as conn:
            return parse_trade_screenshot(conn, raw, filename=file.filename or "clipboard.png", default_date=default_date)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"截图识别失败: {exc}")


class BatchTradesPayload(BaseModel):
    account_id: str = "default_ledger"
    items: List[Dict[str, Any]]


@router.post("/trades/batch")
def api_batch_insert_trades(payload: BatchTradesPayload):
    with db_session() as conn:
        res = insert_trades_dedup(conn, payload.items, account_id=payload.account_id)
    return {"ok": True, **res}


class ManualTradePayload(BaseModel):
    account_id: str = "default_ledger"
    trade_date: str
    trade_time: str = ""
    ts_code: str
    name: str = ""
    side: str
    price: float
    qty: int
    fee: float = 0.0
    tax: float = 0.0
    pattern_tag: str = ""
    note: str = ""
    is_planned: int = 1


@router.post("/trades")
def api_add_manual_trade(payload: ManualTradePayload):
    ts_code = normalize_ts_code(payload.ts_code)
    side = "buy" if payload.side.lower() in ("buy", "b", "买") else "sell"
    amount = round(payload.price * payload.qty, 2)
    with db_session() as conn:
        nm = payload.name.strip()
        if not nm:
            r = conn.execute("SELECT name FROM stock_basic WHERE ts_code=?", (ts_code,)).fetchone()
            nm = r["name"] if (r and r["name"]) else ts_code
        cur = conn.execute(
            """
            INSERT INTO trade_executions (
                account_id, trade_date, trade_time, ts_code, name, side,
                price, qty, amount, fee, tax, pattern_tag, note, is_planned
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.account_id,
                payload.trade_date,
                payload.trade_time,
                ts_code,
                nm,
                side,
                payload.price,
                payload.qty,
                amount,
                payload.fee,
                payload.tax,
                payload.pattern_tag.strip(),
                payload.note.strip(),
                1 if payload.is_planned else 0,
            ),
        )
        return {"ok": True, "id": cur.lastrowid}


class TradeUpdatePayload(BaseModel):
    pattern_tag: Optional[str] = None
    note: Optional[str] = None
    is_planned: Optional[int] = None


@router.patch("/trades/{trade_id}")
def api_update_trade(trade_id: int, payload: TradeUpdatePayload):
    with db_session() as conn:
        if payload.pattern_tag is not None:
            conn.execute("UPDATE trade_executions SET pattern_tag=? WHERE id=?", (payload.pattern_tag, trade_id))
        if payload.note is not None:
            conn.execute("UPDATE trade_executions SET note=? WHERE id=?", (payload.note, trade_id))
        if payload.is_planned is not None:
            conn.execute("UPDATE trade_executions SET is_planned=? WHERE id=?", (1 if payload.is_planned else 0, trade_id))
    return {"ok": True}


@router.delete("/trades/{trade_id}")
def api_delete_trade(trade_id: int):
    with db_session() as conn:
        conn.execute("DELETE FROM trade_executions WHERE id=?", (trade_id,))
    return {"ok": True}


@router.get("/trades")
def api_list_trades(account_id: str = Query("default_ledger"), limit: int = Query(200, ge=10, le=1000)):
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT * FROM trade_executions
            WHERE account_id = ?
            ORDER BY trade_date DESC, trade_time DESC, id DESC
            LIMIT ?
            """,
            (account_id, limit),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/analytics")
def api_ledger_analytics(account_id: str = Query("default_ledger")):
    with db_session() as conn:
        return compute_ledger_analytics(conn, account_id=account_id)
