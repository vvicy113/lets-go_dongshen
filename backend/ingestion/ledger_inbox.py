"""
Zero-Manual Ledger Ingestion Engine:
  1. Watch Folder Auto-Import (`storage/inbox_ledger/`): drop Tonghuashun / broker CSV/XLS exports
     -> auto-parsed, deduplicated via `exec_hash`, inserted into `trade_executions`, archived to `processed/`.
  2. Screenshot Paste OCR (macOS offline Apple Vision `VNRecognizeTextRequest`, zh-Hans + en-US):
     paste a Tonghuashun '当日成交' / '历史成交' screenshot -> auto-match stock names/codes against
     `stock_basic`, cross-check price & lot qty, return editable preview rows for 1-click batch commit.
"""
import datetime
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.config import STORAGE_DIR, ensure_dirs
from backend.core.ledger_analytics import compute_exec_hash, parse_broker_file
from backend.core.stock_utils import normalize_ts_code

INBOX_DIR = STORAGE_DIR / "inbox_ledger"
PROCESSED_DIR = INBOX_DIR / "processed"
FAILED_DIR = INBOX_DIR / "failed"
OCR_CACHE_DIR = STORAGE_DIR / "cache"
OCR_BIN_PATH = OCR_CACHE_DIR / "vision_ocr_bin"

SUPPORTED_EXTS = {".csv", ".xls", ".xlsx", ".tsv", ".txt"}

SWIFT_OCR_SOURCE = r"""
import Foundation
import Vision
import AppKit

guard CommandLine.arguments.count > 1 else {
    fputs("Usage: vision_ocr <image_path>\n", stderr)
    exit(1)
}
let path = CommandLine.arguments[1]
guard let nsImage = NSImage(contentsOfFile: path),
      let cgImage = nsImage.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    fputs("Failed to load image\n", stderr)
    exit(2)
}

var output: [[String: Any]] = []
let request = VNRecognizeTextRequest { req, err in
    if let err = err {
        fputs("OCR error: \(err)\n", stderr)
        return
    }
    guard let obs = req.results as? [VNRecognizedTextObservation] else { return }
    for o in obs {
        if let top = o.topCandidates(1).first {
            let box = o.boundingBox
            output.append([
                "text": top.string,
                "x": Double(box.origin.x),
                "y": Double(1.0 - box.origin.y - box.size.height),
                "w": Double(box.size.width),
                "h": Double(box.size.height),
                "conf": Double(top.confidence),
            ])
        }
    }
}
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
request.usesLanguageCorrection = true

let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
do {
    try handler.perform([request])
    let data = try JSONSerialization.data(withJSONObject: output, options: [])
    if let str = String(data: data, encoding: .utf8) {
        print(str)
    }
} catch {
    fputs("Perform error: \(error)\n", stderr)
    exit(3)
}
"""


def ensure_inbox_dirs() -> None:
    ensure_dirs()
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    FAILED_DIR.mkdir(parents=True, exist_ok=True)


def insert_trades_dedup(
    conn: sqlite3.Connection,
    records: List[Dict[str, Any]],
    account_id: str = "default_ledger",
) -> Dict[str, int]:
    """Insert trade executions idempotently using deterministic `exec_hash`."""
    if not records:
        return {"imported": 0, "skipped_duplicates": 0}

    name_map = dict(conn.execute("SELECT ts_code, name FROM stock_basic WHERE name != ''").fetchall())
    imported = 0
    skipped = 0

    for r in records:
        ts_code = normalize_ts_code(str(r.get("ts_code") or ""))
        if not ts_code:
            continue
        td = str(r.get("trade_date") or "").strip()[:10]
        tt = str(r.get("trade_time") or "").strip()[:8]
        side = str(r.get("side") or "").strip().lower()
        if side not in ("buy", "sell"):
            continue
        price = round(abs(float(r.get("price") or 0.0)), 3)
        qty = int(round(abs(float(r.get("qty") or 0))))
        if not td or price <= 0 or qty <= 0:
            continue
        amount = round(abs(float(r.get("amount") or (price * qty))), 2)
        fee = round(abs(float(r.get("fee") or 0.0)), 2)
        tax = round(abs(float(r.get("tax") or 0.0)), 2)
        name = str(r.get("name") or "").strip() or name_map.get(ts_code, ts_code)
        pattern_tag = str(r.get("pattern_tag") or "").strip()
        note = str(r.get("note") or "").strip()
        is_planned = int(r.get("is_planned", 1))
        eh = compute_exec_hash(account_id, td, tt, ts_code, side, price, qty)

        cur = conn.execute(
            """
            INSERT OR IGNORE INTO trade_executions (
                account_id, trade_date, trade_time, ts_code, name, side,
                price, qty, amount, fee, tax, pattern_tag, note, is_planned, exec_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (account_id, td, tt, ts_code, name, side, price, qty, amount, fee, tax, pattern_tag, note, is_planned, eh),
        )
        if cur.rowcount > 0:
            imported += 1
        else:
            skipped += 1

    conn.commit()
    return {"imported": imported, "skipped_duplicates": skipped}


def get_inbox_status() -> Dict[str, Any]:
    ensure_inbox_dirs()
    pending = sorted(
        [
            {"name": p.name, "size": p.stat().st_size, "modified": datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")}
            for p in INBOX_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS and not p.name.startswith(".")
        ],
        key=lambda x: x["name"],
    )
    processed = sorted(
        [
            {"name": p.name, "size": p.stat().st_size, "modified": datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")}
            for p in PROCESSED_DIR.iterdir()
            if p.is_file() and not p.name.startswith(".")
        ],
        key=lambda x: x["modified"],
        reverse=True,
    )[:10]
    return {
        "inbox_dir": str(INBOX_DIR),
        "pending_count": len(pending),
        "pending_files": pending,
        "processed_recent": processed,
    }


def scan_ledger_inbox(
    conn: sqlite3.Connection,
    account_id: str = "default_ledger",
) -> Dict[str, Any]:
    """Scan `storage/inbox_ledger/` and auto-import all pending broker CSV/XLS statements."""
    ensure_inbox_dirs()
    candidates = sorted(
        [
            p
            for p in INBOX_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS and not p.name.startswith(".")
        ],
        key=lambda p: p.stat().st_mtime,
    )
    if not candidates:
        return {
            "ok": True,
            "inbox_dir": str(INBOX_DIR),
            "files_processed": 0,
            "imported": 0,
            "skipped_duplicates": 0,
            "details": [],
        }

    # Try saved broker templates + default fallback mapping
    templates = []
    for r in conn.execute("SELECT name, mapping_json FROM broker_import_templates ORDER BY id ASC").fetchall():
        try:
            templates.append((r["name"], json.loads(r["mapping_json"])))
        except Exception:
            pass
    templates.append(("auto_default", {}))

    total_imp = 0
    total_skip = 0
    details = []
    ts_prefix = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    for p in candidates:
        raw = p.read_bytes()
        parsed_rows: List[Dict[str, Any]] = []
        used_tpl = ""
        last_err = ""
        for tname, mapping in templates:
            try:
                rows = parse_broker_file(raw, p.name, mapping)
                if rows:
                    parsed_rows = rows
                    used_tpl = tname
                    break
            except Exception as exc:
                last_err = str(exc)

        if parsed_rows:
            res = insert_trades_dedup(conn, parsed_rows, account_id=account_id)
            total_imp += res["imported"]
            total_skip += res["skipped_duplicates"]
            dest = PROCESSED_DIR / f"{ts_prefix}_{p.name}"
            shutil.move(str(p), str(dest))
            details.append(
                {
                    "file": p.name,
                    "status": "ok",
                    "template": used_tpl,
                    "imported": res["imported"],
                    "skipped_duplicates": res["skipped_duplicates"],
                }
            )
        else:
            dest = FAILED_DIR / f"{ts_prefix}_{p.name}"
            shutil.move(str(p), str(dest))
            details.append(
                {
                    "file": p.name,
                    "status": "failed",
                    "error": last_err or "未识别到有效买卖成交行",
                }
            )

    return {
        "ok": True,
        "inbox_dir": str(INBOX_DIR),
        "files_processed": len(candidates),
        "imported": total_imp,
        "skipped_duplicates": total_skip,
        "details": details,
    }


def _ensure_vision_ocr_binary() -> Optional[Path]:
    """Compile the tiny macOS Apple Vision OCR helper once into `storage/cache/vision_ocr_bin`."""
    ensure_dirs()
    OCR_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if OCR_BIN_PATH.exists():
        return OCR_BIN_PATH
    swift_file = OCR_CACHE_DIR / "vision_ocr.swift"
    swift_file.write_text(SWIFT_OCR_SOURCE, encoding="utf-8")
    proc = subprocess.run(
        ["swiftc", "-O", str(swift_file), "-o", str(OCR_BIN_PATH)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode == 0 and OCR_BIN_PATH.exists():
        return OCR_BIN_PATH
    return None


def run_macos_vision_ocr(image_bytes: bytes, suffix: str = ".png") -> List[Dict[str, Any]]:
    """Run offline macOS Apple Vision OCR (Chinese + English) returning bounding-boxed text."""
    bin_path = _ensure_vision_ocr_binary()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
        tf.write(image_bytes)
        tmp_path = Path(tf.name)
    try:
        if bin_path:
            cmd = [str(bin_path), str(tmp_path)]
        else:
            swift_file = OCR_CACHE_DIR / "vision_ocr.swift"
            swift_file.write_text(SWIFT_OCR_SOURCE, encoding="utf-8")
            cmd = ["swift", str(swift_file), str(tmp_path)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError(proc.stderr.strip() or "Apple Vision OCR 执行失败")
        return json.loads(proc.stdout)
    finally:
        tmp_path.unlink(missing_ok=True)


def parse_trade_screenshot(
    conn: sqlite3.Connection,
    image_bytes: bytes,
    filename: str = "clipboard.png",
    default_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parse a pasted Tonghuashun / broker trade screenshot using offline macOS Apple Vision OCR,
    cross-matching every candidate row against `stock_basic` & recent closing prices.
    """
    suffix = Path(filename).suffix.lower() or ".png"
    if suffix not in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"):
        suffix = ".png"

    ocr_boxes = run_macos_vision_ocr(image_bytes, suffix=suffix)
    if not ocr_boxes:
        return {"ok": False, "message": "未在截图中识别到文字内容", "candidates": [], "raw_lines": []}

    # Group OCR boxes into visual lines by vertical center y
    ocr_boxes.sort(key=lambda b: (b["y"], b["x"]))
    lines: List[List[Dict[str, Any]]] = []
    for box in ocr_boxes:
        cy = box["y"] + box["h"] * 0.5
        placed = False
        for ln in lines:
            ref_y = ln[0]["y"] + ln[0]["h"] * 0.5
            tol = max(0.018, ln[0]["h"] * 0.65)
            if abs(cy - ref_y) <= tol:
                ln.append(box)
                placed = True
                break
        if not placed:
            lines.append([box])

    raw_lines: List[str] = []
    for ln in lines:
        ln.sort(key=lambda b: b["x"])
        raw_lines.append("  ".join(b["text"].strip() for b in ln if b["text"].strip()))

    # Build fast lookup maps from stock_basic
    sym_to_stock: Dict[str, Tuple[str, str]] = {}
    name_to_stock: Dict[str, Tuple[str, str]] = {}
    for r in conn.execute("SELECT ts_code, symbol, name FROM stock_basic WHERE name != ''").fetchall():
        code = str(r["ts_code"]).upper()
        sym = str(r["symbol"] or code.split(".")[0]).zfill(6)
        nm = str(r["name"]).strip()
        sym_to_stock[sym] = (code, nm)
        if len(nm) >= 2:
            name_to_stock[nm] = (code, nm)
            clean_nm = nm.replace(" ", "").replace("*ST", "").replace("ST", "")
            if len(clean_nm) >= 3 and clean_nm not in name_to_stock:
                name_to_stock[clean_nm] = (code, nm)

    # Sort names longest-first for substring matching
    sorted_names = sorted(name_to_stock.keys(), key=len, reverse=True)

    # Detect global date in header if present
    fallback_date = default_date or datetime.date.today().isoformat()
    date_re = re.compile(r"(202\d)[-/\.](\d{1,2})[-/\.](\d{1,2})|(202\d)(\d{2})(\d{2})")
    short_date_re = re.compile(r"(?<!\d)(\d{2})[-/](\d{2})(?!\d)")
    time_re = re.compile(r"\b(\d{2}:\d{2}(?::\d{2})?)\b")

    def _extract_date(text: str) -> Optional[str]:
        m = date_re.search(text)
        if m:
            if m.group(1):
                return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            return f"{m.group(4)}-{m.group(5)}-{m.group(6)}"
        m2 = short_date_re.search(text)
        if m2:
            mm, dd = int(m2.group(1)), int(m2.group(2))
            if 1 <= mm <= 12 and 1 <= dd <= 31:
                return f"{fallback_date[:4]}-{mm:02d}-{dd:02d}"
        return None

    global_date = fallback_date
    for ln in raw_lines[:5]:
        d0 = _extract_date(ln)
        if d0:
            global_date = d0
            break

    # Extract candidate trade executions (handle both single-row desktop tables & 2-line mobile Tonghuashun cards)
    candidates: List[Dict[str, Any]] = []
    i = 0
    while i < len(raw_lines):
        line = raw_lines[i]
        # Try matching stock code or stock name in this line
        matched_stock: Optional[Tuple[str, str]] = None
        for m_code in re.finditer(r"(?<!\d)(\d{6})(?!\d)", line):
            sym = m_code.group(1)
            if sym in sym_to_stock:
                matched_stock = sym_to_stock[sym]
                break
        if not matched_stock:
            compact_line = line.replace(" ", "")
            for nm in sorted_names:
                if nm in compact_line:
                    matched_stock = name_to_stock[nm]
                    break

        if not matched_stock:
            i += 1
            continue

        # Combine with next line if current line looks like a 2-row card (missing price or qty or side)
        chunk = line
        consumed_next = False
        has_side = any(k in chunk for k in ("买", "卖", "证券买", "证券卖"))
        nums_here = re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", chunk)
        if (not has_side or len(nums_here) < 2) and i + 1 < len(raw_lines):
            # Make sure next line doesn't belong to a DIFFERENT stock
            nxt = raw_lines[i + 1]
            nxt_is_other = False
            for m_c in re.finditer(r"(?<!\d)(\d{6})(?!\d)", nxt):
                if m_c.group(1) in sym_to_stock and sym_to_stock[m_c.group(1)][0] != matched_stock[0]:
                    nxt_is_other = True
                    break
            if not nxt_is_other:
                chunk = f"{line}  {nxt}"
                consumed_next = True

        ts_code, stock_name = matched_stock
        side = "sell" if any(k in chunk for k in ("卖出", "证券卖", "卖")) else ("buy" if any(k in chunk for k in ("买入", "证券买", "买")) else "buy")
        row_date = _extract_date(chunk) or global_date
        tm_m = time_re.search(chunk)
        row_time = tm_m.group(1) if tm_m else ""

        # Strip date, time, and 6-digit stock code before extracting price & qty numbers
        cleaned = date_re.sub(" ", chunk)
        cleaned = time_re.sub(" ", cleaned)
        cleaned = re.sub(r"(?<!\d)" + re.escape(ts_code.split(".")[0]) + r"(?!\d)", " ", cleaned)
        raw_nums = []
        for nm_s in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", cleaned):
            try:
                v = float(nm_s.replace(",", ""))
                if v > 0:
                    raw_nums.append((nm_s, v))
            except ValueError:
                pass

        # Fetch reference recent close for this stock to pick the exact trade price cleanly!
        ref_row = conn.execute(
            "SELECT close FROM daily_bars WHERE ts_code = ? ORDER BY trade_date DESC LIMIT 1",
            (ts_code,),
        ).fetchone()
        ref_close = float(ref_row["close"]) if (ref_row and ref_row["close"]) else None

        price = 0.0
        qty = 0
        # 1. Pick qty: integer >= 100 divisible by 100 (most A-share trades!)
        qty_cands = [int(round(v)) for s, v in raw_nums if "." not in s and v >= 100 and int(round(v)) % 100 == 0 and v <= 10_000_000]
        if qty_cands:
            qty = qty_cands[0]
        # 2. Pick price: closest number to ref_close (within 0.4x ~ 2.5x) or decimal number < 2000
        price_cands = [v for s, v in raw_nums if v != qty and 0.5 <= v <= 3000.0]
        if ref_close and price_cands:
            near = [v for v in price_cands if ref_close * 0.45 <= v <= ref_close * 2.2]
            if near:
                price = min(near, key=lambda v: abs(v - ref_close))
        if price <= 0:
            dec_cands = [v for s, v in raw_nums if "." in s and v != qty and 0.5 <= v <= 3000.0]
            if dec_cands:
                price = dec_cands[0]
            elif price_cands:
                price = price_cands[0]

        # If qty still missing, infer from amount / price if an amount-like number exists
        if qty <= 0 and price > 0:
            for s, v in raw_nums:
                if v > price * 50:
                    est = int(round(v / price / 100.0)) * 100
                    if est >= 100:
                        qty = est
                        break

        if price > 0 or qty > 0:
            qty_final = qty if qty > 0 else 100
            price_final = round(price if price > 0 else (ref_close or 0.0), 3)
            amt = round(price_final * qty_final, 2)
            # Estimate standard commission (0.025%, min 5) + stamp tax (0.05% sell-only)
            est_fee = round(max(5.0, amt * 0.00025), 2) if amt > 0 else 0.0
            est_tax = round(amt * 0.0005, 2) if (side == "sell" and amt > 0) else 0.0
            candidates.append(
                {
                    "trade_date": row_date,
                    "trade_time": row_time,
                    "ts_code": ts_code,
                    "name": stock_name,
                    "side": side,
                    "price": price_final,
                    "qty": qty_final,
                    "amount": amt,
                    "fee": est_fee,
                    "tax": est_tax,
                    "pattern_tag": "未分类",
                    "note": "截图OCR导入",
                    "raw_line": chunk[:120],
                }
            )
        i += 2 if consumed_next else 1

    return {
        "ok": True,
        "engine": "macos_apple_vision",
        "detected_count": len(candidates),
        "candidates": candidates,
        "raw_lines": raw_lines,
    }
