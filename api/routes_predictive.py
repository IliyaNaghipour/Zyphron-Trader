"""FastAPI v1 Predictive Heatmap & 100-Episode Self-Learning routes."""

import asyncio
import time
from typing import Annotated, Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.market_data import normalize_tf
from fundamental.macro_scorer import evaluate_news_guard
from fundamental.models import EconomicEvent
from predictive_engine.inference_service import PredictiveInferenceService
from predictive_engine.trainer_walkforward import run_training_subprocess
from storage import quant_repo


def _load_recent_events(request: Request, now_sec: int) -> list[EconomicEvent]:
    db = request.app.state.db
    with db.read() as c:
        rows = c.execute(
            "SELECT * FROM economic_events WHERE available_at_utc <= ? AND release_at_utc BETWEEN ? AND ?",
            (now_sec, now_sec - 10_800, now_sec + 14_400),
        ).fetchall()
    return [
        EconomicEvent(
            event_uid=r["event_uid"],
            source=r["source"],
            name=r["name"],
            country=r["country"],
            currency=r["currency"],
            impact=r["impact"],
            tier=int(r["tier"]),
            release_at_utc=int(r["release_at_utc"]),
            available_at_utc=int(r["available_at_utc"]),
            surprise_z=r["surprise_z"],
        )
        for r in rows
    ]


def create_predictive_router(require_jwt: Callable[..., dict]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/predictive")

    @router.get("/heatmap")
    async def get_predictive_heatmap(
        request: Request,
        _user: Annotated[dict, Depends(require_jwt)],
        symbol: str = Query(default="XAUUSD"),
        tf: str = Query(default="15m"),
    ) -> dict[str, Any]:
        mds = request.app.state.market_data
        svc: PredictiveInferenceService = request.app.state.predictive_service
        sym_u = symbol.upper()
        req_tf = normalize_tf(tf)
        sym_map = mds.bars_by_symbol_tf.get(sym_u, {})
        req_bars = sym_map.get(req_tf) or []
        bars = req_bars if len(req_bars) >= 220 else (sym_map.get("15m") or sym_map.get("1H") or req_bars)
        htf_bars = {k: sym_map[k] for k in ("1H", "4H", "1D") if sym_map.get(k)}

        # Scale ATR funnel proportionally when shorter-history HTF (e.g. 4H EURUSD) falls back to 15m bars
        _tf_sec = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1H": 3600, "4H": 14400, "1D": 86400, "1W": 604800, "1M": 2592000}
        atr_scale = 1.0
        if len(req_bars) < 220 and bars:
            base_tf = normalize_tf(bars[-1].tf or "15m")
            r_sec = _tf_sec.get(req_tf, 900)
            b_sec = _tf_sec.get(base_tf, 900)
            if r_sec > b_sec:
                atr_scale = min(4.0, (r_sec / b_sec) ** 0.5)

        fbar = mds.forming_bars.get(sym_u, {}).get(req_tf)
        q_live = mds.live_quotes.get(sym_u)
        anchor_close: float | None = None
        if q_live is not None and len(q_live) >= 2:
            anchor_close = round(0.5 * (float(q_live[0]) + float(q_live[1])), 5)
        elif fbar is not None:
            anchor_close = float(fbar.close)
        anchor_ts_ms = int(fbar.ts_ms) if fbar is not None else None

        now_sec = int(time.time())
        events = _load_recent_events(request, now_sec)
        macro = getattr(request.app.state, "macro_snapshot", None) or {}
        ng = evaluate_news_guard(sym_u, now_sec, events) if events else None
        nb = ng.entry_blocked if ng is not None else bool(macro.get("news_blocked", False))
        m2t1 = ng.mins_to_tier1 if (ng is not None and ng.mins_to_tier1 is not None) else macro.get("mins_to_tier1")

        return svc.predict_heatmap(
            bars=bars,
            symbol=sym_u,
            timeframe=req_tf,
            events=events,
            macro_snapshot=macro,
            news_blocked_override=nb,
            mins_to_tier1_override=m2t1,
            htf_bars=htf_bars,
            anchor_close=anchor_close,
            anchor_ts_ms=anchor_ts_ms,
            atr_scale=atr_scale,
        )

    @router.get("/status")
    async def get_predictive_status(
        request: Request,
        _user: Annotated[dict, Depends(require_jwt)],
        symbol: str = Query(default="XAUUSD"),
    ) -> dict[str, Any]:
        cfg = request.app.state.settings
        db = request.app.state.db
        svc: PredictiveInferenceService = request.app.state.predictive_service
        sym_u = symbol.upper()
        latest_run = quant_repo.get_latest_predictive_training_run(db, sym_u)
        meta = svc.get_model_metadata(sym_u, "15m")
        shadow_summary = quant_repo.get_predictive_shadow_summary(db, sym_u)
        return {
            "symbol": sym_u,
            "enable_heatmap_autotrade": bool(getattr(cfg, "ENABLE_HEATMAP_AUTOTRADE", False)),
            "enable_dynamic_tp1": bool(getattr(cfg, "ENABLE_HEATMAP_DYNAMIC_TP1", False)),
            "mode": "ACTIVE" if getattr(cfg, "ENABLE_HEATMAP_AUTOTRADE", False) else "SHADOW",
            "model_ready": meta is not None and bool(meta.get("accepted", False)),
            "metadata": meta,
            "latest_run": latest_run,
            "shadow_summary": shadow_summary,
            "data_range": (
                {"date_from": meta.get("date_from"), "date_to": meta.get("date_to"), "total_samples": meta.get("usable_samples")}
                if meta
                else None
            ),
        }

    @router.get("/train/status")
    async def get_predictive_train_status(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        st = dict(
            getattr(request.app.state, "predictive_train_status", None)
            or {"running": False, "stage": "IDLE", "progress_pct": 0, "episode": 0, "episodes": 100, "elapsed_sec": 0, "message": "", "last_error": None}
        )
        if st.get("running") and st.get("started_at"):
            st["elapsed_sec"] = int(time.monotonic() - float(st["started_at"]))
        st.pop("started_at", None)
        return st

    @router.post("/train")
    async def trigger_predictive_train(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
        symbol: str = Query(default="XAUUSD"),
        tf: str = Query(default="15m"),
        episodes: int = Query(default=100, ge=5, le=200),
    ) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        if getattr(request.app.state, "predictive_train_running", False):
            return {"status": "ALREADY_RUNNING"}
        request.app.state.predictive_train_running = True
        cfg = request.app.state.settings
        svc: PredictiveInferenceService = request.app.state.predictive_service
        started = time.monotonic()
        sym_u = symbol.upper()

        request.app.state.predictive_train_status = {
            "running": True,
            "stage": "STARTING",
            "progress_pct": 2,
            "episode": 0,
            "episodes": episodes,
            "elapsed_sec": 0,
            "message": f"Starting {episodes}-episode isolated Walk-Forward training...",
            "last_error": None,
            "started_at": started,
        }

        def _prog(ep: int, tot: int, msg: str) -> None:
            pct = max(2, min(98, int((ep / max(1, tot)) * 100)))
            request.app.state.predictive_train_status = {
                "running": True,
                "stage": "TRAINING",
                "progress_pct": pct,
                "episode": ep,
                "episodes": tot,
                "elapsed_sec": int(time.monotonic() - started),
                "message": msg,
                "last_error": None,
                "started_at": started,
            }

        async def _bg() -> None:
            tmp_csv_path = None
            try:
                req_tf = normalize_tf(tf)
                csv_override: str | None = None
                if not sym_u.startswith("XAU"):
                    live_bars = request.app.state.market_data.bars_by_symbol_tf.get(sym_u, {}).get(req_tf, [])
                    if len(live_bars) >= 400:
                        import csv as _csv
                        import tempfile
                        fd, tmp_p = tempfile.mkstemp(prefix=f"pred_{sym_u}_{req_tf}_", suffix=".csv")
                        import os
                        os.close(fd)
                        tmp_csv_path = tmp_p
                        with open(tmp_p, "w", encoding="utf-8", newline="") as cf:
                            w = _csv.writer(cf)
                            w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
                            for b in live_bars:
                                w.writerow([b.ts_ms, b.open, b.high, b.low, b.close, b.volume])
                        csv_override = tmp_p

                rep = await run_training_subprocess(
                    symbol=sym_u,
                    timeframe=req_tf,
                    db_path=cfg.DB_PATH,
                    out_dir=cfg.PREDICTIVE_MODEL_DIR,
                    episodes=episodes,
                    csv_path=csv_override,
                    progress_cb=_prog,
                )
                svc.reload()
                acc = bool(rep.get("accepted"))
                brier = rep.get("oos_brier", 0.25)
                request.app.state.predictive_train_status = {
                    "running": False,
                    "stage": "COMPLETED" if acc else "REJECTED",
                    "progress_pct": 100,
                    "episode": int(rep.get("episodes", episodes)),
                    "episodes": episodes,
                    "elapsed_sec": int(time.monotonic() - started),
                    "message": (
                        f"Accepted model · OOS Brier={brier} · Peak RAM={rep.get('peak_rss_mb', 0)} MB"
                        if acc
                        else f"Rejected ({rep.get('reject_reason', 'Gate')}) · Brier={brier}"
                    ),
                    "last_error": None if acc else rep.get("reject_reason"),
                    "started_at": None,
                }
            except Exception as exc:
                request.app.state.predictive_train_status = {
                    "running": False,
                    "stage": "FAILED",
                    "progress_pct": 0,
                    "episode": 0,
                    "episodes": episodes,
                    "elapsed_sec": int(time.monotonic() - started),
                    "message": f"Failed: {exc}",
                    "last_error": str(exc),
                    "started_at": None,
                }
            finally:
                if tmp_csv_path:
                    import contextlib
                    import os
                    with contextlib.suppress(OSError):
                        os.remove(tmp_csv_path)
                request.app.state.predictive_train_running = False

        t = asyncio.create_task(_bg())
        bg = getattr(request.app.state, "bg_tasks", None)
        if isinstance(bg, set):
            bg.add(t)
            t.add_done_callback(bg.discard)
        return {"status": "STARTED"}

    @router.get("/shadow-logs")
    async def list_predictive_shadow_logs(
        request: Request,
        _user: Annotated[dict, Depends(require_jwt)],
        symbol: str = Query(default="XAUUSD"),
        limit: int = Query(default=30, ge=1, le=200),
    ) -> dict[str, Any]:
        db = request.app.state.db
        sym_u = symbol.upper()
        return {
            "summary": quant_repo.get_predictive_shadow_summary(db, sym_u),
            "logs": quant_repo.list_predictive_shadow_logs(db, sym_u, limit=limit),
        }

    return router
