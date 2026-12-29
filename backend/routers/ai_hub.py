"""AI-First Real-Time Intelligence Hub Router (`/api/ai-hub/*`)."""
from typing import Dict, List, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.core.ai_hub import (
    fetch_live_sector_rankings,
    get_concept_5d_evolution,
    get_market_pulse_bundle,
    get_sector_anatomy,
    run_0925_auction_checkup,
    run_batch_stock_checkup,
    run_d1_zt_auction_scan,
)
from backend.core.dragon_cycle import scan_cycle_transition_dragons
from backend.core.intraday_monitor import run_intraday_combat_monitor, scan_ssp_ssn_actionable
from backend.core.ladder_cluster import get_multidim_ladder_clusters
from backend.core.nightly_ecology import generate_nightly_ecology_report, get_latest_nightly_ecology
from backend.core.risk_guard_radar import evaluate_stock_risk_cards
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/ai-hub", tags=["ai-hub"])


@router.get("/sectors/live")
def api_ai_hub_live_sectors(
    limit: int = Query(15, ge=5, le=30),
    force: bool = Query(False),
):
    """Full-market live surging/inflow/declining concept & industry boards."""
    with db_session() as conn:
        return fetch_live_sector_rankings(conn, limit=limit, force=force)


@router.get("/sector/anatomy")
def api_ai_hub_sector_anatomy(
    name: str = Query(..., description="板块/概念/行业名称"),
    plate_code: Optional[str] = Query(None, description="可选财联社板块代码，如 cls80130"),
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None),
):
    """Deep dissection of stocks inside a sector and their ecological/lead-lag/bridge relationships."""
    with db_session() as conn:
        return get_sector_anatomy(conn, name=name, plate_code=plate_code, trade_date=trade_date, live=live)


@router.get("/concept/evolution")
def api_ai_hub_concept_evolution(
    name: str = Query(..., description="概念/行业名称"),
    days: int = Query(5, ge=3, le=10),
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None),
):
    """Multi-day (default 5d) ladder & lifecycle evolution for a concept/sector."""
    with db_session() as conn:
        return get_concept_5d_evolution(conn, name=name, days=days, trade_date=trade_date, live=live)


@router.get("/market-pulse")
def api_ai_hub_market_pulse(
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None),
    include_patterns: bool = Query(True),
):
    """One-call high-density market snapshot: regime, ladder, live sectors, sector ignition radar, holdings."""
    with db_session() as conn:
        return get_market_pulse_bundle(conn, trade_date=trade_date, live=live, include_patterns=include_patterns)


class StockCheckupPayload(BaseModel):
    stocks: List[str]
    trade_date: Optional[str] = None
    live: Optional[bool] = None


@router.post("/stock-checkup")
def api_ai_hub_stock_checkup(payload: StockCheckupPayload):
    """One-call 360-degree checkup for 1..20 stocks (codes or Chinese names)."""
    with db_session() as conn:
        return run_batch_stock_checkup(conn, codes_or_names=payload.stocks, trade_date=payload.trade_date, live=payload.live)


@router.get("/auction-checkup")
def api_ai_hub_auction_checkup(
    trade_date: Optional[str] = Query(None, description="可选交易日 YYYY-MM-DD"),
    live: Optional[bool] = Query(None),
    stocks: Optional[str] = Query(None, description="可选额外逗号分隔代码/中文名，如 中国软件,002152"),
    include_prev_zt: bool = Query(True, description="是否同时扫描昨日10cm≥30亿涨停次日竞价"),
):
    """09:25 Call-Auction Combat Checkup: active holdings hold/sell, SSP/SSN ignition alerts, and D+1 ZT radar."""
    extra = [s.strip() for s in (stocks or "").split(",") if s.strip()] if stocks else None
    with db_session() as conn:
        return run_0925_auction_checkup(
            conn,
            trade_date=trade_date,
            live=live,
            extra_stocks=extra,
            include_prev_zt=include_prev_zt,
        )


@router.get("/auction-scan")
def api_ai_hub_auction_scan(
    trade_date: Optional[str] = Query(None, description="可选交易日 YYYY-MM-DD"),
    live: Optional[bool] = Query(None),
    include_20cm: bool = Query(False, description="是否附带昨日20cm涨停作为主线参考"),
    include_small_cap: bool = Query(False, description="是否包含昨日<30亿小微盘涨停"),
    include_context: bool = Query(True, description="是否附带当前持仓与SSP/SSN早盘点火上下文"),
):
    """P1 Stratified D+1 Limit-Up 09:25 Call-Auction Monitor (Board Tier × 60d Height × Yizi vs Turnover)."""
    with db_session() as conn:
        return run_d1_zt_auction_scan(
            conn,
            trade_date=trade_date,
            live=live,
            include_20cm=include_20cm,
            include_small_cap=include_small_cap,
            include_context=include_context,
        )


@router.get("/ladder/clusters")
def api_ai_hub_ladder_clusters(
    trade_date: Optional[str] = Query(None, description="可选交易日 YYYY-MM-DD"),
    live: Optional[bool] = Query(None),
    include_st: bool = Query(False),
    lookback_lhb_days: int = Query(3, ge=1, le=5, description="游资同席关联回溯交易日数(默认3日)"),
):
    """V3.4.4 Multi-Dimensional Limit-Up Ladder Clustering (Theme × Hot-Money × Name-Meme × Event × Bridges)."""
    with db_session() as conn:
        return get_multidim_ladder_clusters(
            conn,
            trade_date=trade_date,
            live=live,
            include_st=include_st,
            lookback_lhb_days=lookback_lhb_days,
        )


class RiskAuditPayload(BaseModel):
    stocks: List[str] = []
    mode: str = "auto"  # 'candidate' | 'holding' | 'auto'
    trade_date: Optional[str] = None
    live: Optional[bool] = None
    include_holdings: bool = False
    include_l2: bool = False
    l2_mode: str = "auto"
    strategy_hints: Optional[Dict[str, str]] = None


@router.post("/risk-audit")
def api_ai_hub_risk_audit(payload: RiskAuditPayload):
    """V3.6 Mandatory 8+1 Dimension Proactive Risk Red-Card Engine (VETO / CAUTION / PASS + Optional Super L2 Microstructure)."""
    with db_session() as conn:
        return evaluate_stock_risk_cards(
            conn,
            codes_or_names=payload.stocks,
            mode=payload.mode,
            trade_date=payload.trade_date,
            live=payload.live,
            include_holdings=payload.include_holdings,
            include_l2=payload.include_l2,
            l2_mode=payload.l2_mode,
            strategy_hints=payload.strategy_hints,
        )


class L2RadarPayload(BaseModel):
    stocks: List[str] = []
    mode: str = "auto"  # 'auto' | 'tail' | 'morning' | 'both'
    trade_date: Optional[str] = None
    live: Optional[bool] = None
    include_holdings: bool = True
    strategy_hints: Optional[Dict[str, str]] = None


def _run_l2_radar(
    conn,
    raw_stocks: List[str],
    mode: str,
    trade_date: Optional[str],
    live: Optional[bool],
    include_holdings: bool,
    strategy_hints: Optional[Dict[str, str]] = None,
):
    from backend.core.ai_hub import _resolve_stock_inputs
    from backend.core.feed.super_l2 import evaluate_l2_microstructure

    inputs = list(raw_stocks or [])
    if include_holdings or not inputs:
        for r in conn.execute("SELECT ts_code FROM active_positions WHERE status='holding'").fetchall():
            if r["ts_code"] not in inputs:
                inputs.append(r["ts_code"])
    codes = _resolve_stock_inputs(conn, inputs)
    return evaluate_l2_microstructure(
        conn,
        codes,
        mode=mode,
        trade_date=trade_date,
        live=live,
        strategy_hints=strategy_hints,
    )


@router.post("/l2-radar")
def api_ai_hub_l2_radar_post(payload: L2RadarPayload):
    """V3.6 Super Level2 Microstructure Radar (Tail Triple-Trap Rule C + 4-Tier Active Flow + 09:35 Flash-Cancel & Anti-Panic Shield)."""
    with db_session() as conn:
        return _run_l2_radar(
            conn,
            payload.stocks,
            payload.mode,
            payload.trade_date,
            payload.live,
            payload.include_holdings,
            payload.strategy_hints,
        )


@router.get("/l2-radar")
def api_ai_hub_l2_radar_get(
    stocks: Optional[str] = Query(None, description="可选逗号分隔股票代码或中文名，默认自动包含当前实盘持仓"),
    mode: str = Query("auto", description="auto | tail | morning | both"),
    trade_date: Optional[str] = Query(None, description="可选交易日 YYYY-MM-DD"),
    live: Optional[bool] = Query(None),
    include_holdings: bool = Query(True),
):
    """GET alias for Super Level2 Microstructure Radar."""
    raw = [s.strip() for s in (stocks or "").split(",") if s.strip()] if stocks else []
    with db_session() as conn:
        return _run_l2_radar(conn, raw, mode, trade_date, live, include_holdings)


# ------------------------------------------------------------------
# V3.7 — 50-Slot Persistent Super Level2 Real-Time Stream APIs
# ------------------------------------------------------------------
class L2StreamSyncPayload(BaseModel):
    phase: str = "auto"  # 'auto' | 'morning' | 'midday' | 'tail'
    custom_codes: Optional[List[str]] = None
    seed_top_n: int = 8


@router.get("/l2-stream/status")
def api_ai_hub_l2_stream_status():
    """Live status of the 50-slot persistent Super Level2 WSS stream engine (slot usage, phase, recent alerts)."""
    from backend.core.feed.super_l2_stream import super_l2_stream

    return super_l2_stream.get_status()


@router.get("/l2-stream/board")
def api_ai_hub_l2_stream_board(
    group: Optional[str] = Query(None, description="可选筛选槽位组: holding | anchor | tail_candidate | ssp_ssn | prev_zt_dragon | intraday_mover"),
    only_clean: bool = Query(False, description="是否仅看未触发 L2_VETO 红牌的洁净标的"),
):
    """Zero-latency in-memory 50-slot L2 real-time combat ranking board (Rule C + 09:35 Flash-Cancel + 4-Tier Flow)."""
    from backend.core.feed.super_l2_stream import super_l2_stream

    return super_l2_stream.get_live_board(group=group, only_clean=only_clean)


@router.get("/l2-stream/preview-slots")
def api_ai_hub_l2_stream_preview_slots(
    phase: str = Query("auto", description="auto | morning | midday | tail"),
    live: bool = Query(False),
):
    """Preview the exact 50/50 slot roster that will be subscribed for the specified combat phase."""
    from backend.core.feed.super_l2_stream import build_50_slot_plan

    with db_session() as conn:
        return build_50_slot_plan(conn, phase=phase, use_live=live)


@router.post("/l2-stream/start")
async def api_ai_hub_l2_stream_start(payload: L2StreamSyncPayload):
    """Manually engage the 50-slot persistent Super Level2 WSS stream and subscribe immediately."""
    from backend.core.feed.super_l2_stream import super_l2_stream

    return await super_l2_stream.force_start(phase=payload.phase, custom_codes=payload.custom_codes)


@router.post("/l2-stream/stop")
async def api_ai_hub_l2_stream_stop():
    """Cleanly release all 50 subscribed slots and return the stream engine to standby."""
    from backend.core.feed.super_l2_stream import super_l2_stream

    return await super_l2_stream.force_stop()


@router.post("/l2-stream/sync-slots")
async def api_ai_hub_l2_stream_sync_slots(payload: L2StreamSyncPayload):
    """Zero-cooldown diff-wise hot-swap of all 50 Super Level2 live monitoring slots."""
    from backend.core.feed.super_l2_stream import super_l2_stream

    return await super_l2_stream.sync_slots_now(
        phase=payload.phase,
        custom_codes=payload.custom_codes,
        seed_top_n=max(0, min(20, payload.seed_top_n)),
    )


@router.get("/intraday-monitor")
def api_ai_hub_intraday_monitor(
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None),
    stocks: Optional[str] = Query(None, description="可选额外逗号分隔关注股代码或中文名"),
    include_patterns: bool = Query(True),
):
    """V3.5 Dedicated Intraday Monitor: Holdings + Microstructure/MA5/09:25 Auction + SSP/SSN Radar + Explicit Precursors + Risk Cards."""
    extra = [s.strip() for s in (stocks or "").split(",") if s.strip()] if stocks else None
    with db_session() as conn:
        return run_intraday_combat_monitor(
            conn,
            trade_date=trade_date,
            live=live,
            extra_watch=extra,
            include_patterns=include_patterns,
        )


@router.get("/ssp-ssn-radar")
def api_ai_hub_ssp_ssn_radar(
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None),
    limit: int = Query(12, ge=3, le=30),
):
    """V3.5 Active SSP & SSN 10cm (>=30亿) Morning Ignition & Afternoon Secondary Buy-Point Radar."""
    from backend.core.ai_hub import _resolve_target_date

    with db_session() as conn:
        td, auto_live = _resolve_target_date(conn, trade_date)
        use_live = auto_live if live is None else bool(live)
        return scan_ssp_ssn_actionable(conn, td, use_live=use_live, limit=limit)


@router.get("/dragon-cycle")
def api_ai_hub_dragon_cycle(
    trade_date: Optional[str] = Query(None),
    limit: int = Query(12, ge=3, le=30),
):
    """V3.5 Emotion Cycle Transition & Low-Position Dragon Discovery Radar (1B Seeds, 2B 卡位龙, 3B+ Deep-Shrink Setups)."""
    with db_session() as conn:
        return scan_cycle_transition_dragons(conn, trade_date=trade_date, limit=limit)


@router.get("/nightly-ecology")
def api_ai_hub_nightly_ecology(
    trade_date: Optional[str] = Query(None),
    refresh: bool = Query(False),
):
    """V3.5 Nightly Theme Ecology & Cycle Transition Report (cached or on-demand)."""
    with db_session() as conn:
        if not refresh:
            cached = get_latest_nightly_ecology(conn, trade_date=trade_date)
            if cached:
                return cached
        return generate_nightly_ecology_report(conn, trade_date=trade_date, persist=True)


@router.post("/nightly-ecology/generate")
def api_ai_hub_nightly_ecology_generate(trade_date: Optional[str] = Query(None)):
    """Force-generate and persist tonight's Theme Ecology Auto-Review Report."""
    with db_session() as conn:
        return generate_nightly_ecology_report(conn, trade_date=trade_date, persist=True)
