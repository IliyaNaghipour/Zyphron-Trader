"""End-to-end 2022->Now XAUUSD self-learning + autonomous strategy synthesizer & auto-promoter."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import core.strategies.catalog  # noqa: F401
from backtest.parity_check import load_ohlcv_csv
from core.feature_cache import FeatureCache
from core.models import Bar
from core.quant_brain.feature_engine import extract_quant_features
from core.quant_brain.synthesizer import synthesize_strategies
from core.self_learning import (
    ALLOWED_RR_RATIOS,
    CandidateSignal,
    run_100_learning_rounds,
    run_500_validation_backtests,
)
from core.strategies.base import MarketContext
from core.strategies.registry import StrategyRegistry
from storage import quant_repo, repositories as repo
from storage.db import Database


def _eval_bar_outcomes(
    bars: list[Bar],
    idx: int,
    direction: int,
    entry: float,
    sl_dist: float,
    max_hold: int = 96,
) -> dict[float, float]:
    """Evaluate conservative bar-by-bar SL/TP outcomes (SL checked first) for RR 2.0..3.0."""
    sl_px = entry - direction * sl_dist
    tp_levels = {rr: entry + direction * (sl_dist * rr) for rr in ALLOWED_RR_RATIOS}
    resolved: dict[float, float] = {}
    end = min(len(bars), idx + 1 + max_hold)

    for j in range(idx + 1, end):
        b = bars[j]
        sl_hit = (b.low <= sl_px) if direction == 1 else (b.high >= sl_px)
        if sl_hit:
            for rr in ALLOWED_RR_RATIOS:
                if rr not in resolved:
                    resolved[rr] = -1.0
            break
        for rr, tp_px in tp_levels.items():
            if rr in resolved:
                continue
            tp_hit = (b.high >= tp_px) if direction == 1 else (b.low <= tp_px)
            if tp_hit:
                resolved[rr] = rr
        if len(resolved) == len(ALLOWED_RR_RATIOS):
            break

    if len(resolved) < len(ALLOWED_RR_RATIOS):
        last_close = bars[end - 1].close
        rem_r = ((last_close - entry) * direction) / sl_dist
        for rr in ALLOWED_RR_RATIOS:
            if rr not in resolved:
                resolved[rr] = max(-1.0, min(rr, rem_r))
    return resolved


def extract_catalog_candidates(bars: list[Bar], max_bars: int = 35_000) -> dict[str, list[CandidateSignal]]:
    """Compute FeatureCache once per bar and extract zero-lookahead candidates across S1..S34."""
    if len(bars) > max_bars:
        bars = bars[-max_bars:]
    n = len(bars)
    if n < 250:
        return {}

    fc = FeatureCache()
    strategies = StrategyRegistry.create_all()
    candidates: dict[str, list[CandidateSignal]] = {sid: [] for sid in strategies}
    last_bar_by_sid: dict[str, int] = {}

    for i, b in enumerate(bars):
        snap = fc.update("XAUUSD", b)
        if i < 210 or i >= n - 5:
            continue
        atr = snap.atr14
        if atr is None or atr <= 0:
            continue
        adx = snap.adx14 if snap.adx14 is not None else 20.0
        ch = snap.chop14 if snap.chop14 is not None else 50.0
        dt = datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc)
        atr_pct = (atr / max(1.0, b.close)) * 100.0
        ctx = MarketContext(
            symbol="XAUUSD",
            h4_trend=snap.htf_trend,
            h1_trend=snap.htf_trend,
            spread=0.25,
            median_spread=0.25,
        )

        for sid, strat in strategies.items():
            if i - last_bar_by_sid.get(sid, -100) < 8:
                continue
            sig = strat.evaluate(snap, ctx)
            if sig is None:
                continue
            sl_dist = abs(sig.entry_price - sig.sl_price)
            if sl_dist <= 0.0:
                continue
            last_bar_by_sid[sid] = i
            outcomes = _eval_bar_outcomes(bars, i, sig.direction, sig.entry_price, sl_dist)
            candidates[sid].append(
                CandidateSignal(
                    bar_idx=i,
                    ts_ms=b.ts_ms,
                    strategy_id=sid,
                    direction=sig.direction,
                    entry_price=sig.entry_price,
                    sl_dist=sl_dist,
                    utc_hour=dt.hour,
                    regime=snap.regime,
                    adx=adx,
                    chop=ch,
                    atr_pct=atr_pct,
                    outcomes_by_rr=outcomes,
                )
            )

    return {sid: sigs for sid, sigs in candidates.items() if len(sigs) >= 20}


def run_full_learning_pipeline(
    db: Database,
    csv_path: str | Path = "data/xauusd_15m_real_2y.csv",
    fallback_csv: str | Path = "data/xauusd_15m_real.csv",
    legacy_csv: str | Path = "data/xauusd_15m_dukascopy.csv",
    max_live_allowed: int = 8,
    progress_cb: Optional[Callable[[str, int, str], None]] = None,
) -> dict[str, Any]:
    """Run real 2-year Spot XAU/USD 100 learning rounds + 500 validation backtests + Strategy Synthesis."""
    def _prog(stage: str, pct: int, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(stage, pct, msg)

    if Path(csv_path).exists():
        src = Path(csv_path)
    elif Path(fallback_csv).exists():
        src = Path(fallback_csv)
    else:
        src = Path(legacy_csv)
    _prog("LOADING_DATA", 5, f"Loading {src.name}...")
    bars = load_ohlcv_csv(src, tf="15m")
    _prog("EXTRACTING_CANDIDATES", 15, f"Loaded {len(bars):,} bars. Extracting strategy candidates...")
    cand_map = extract_catalog_candidates(bars)
    _prog("LEARNING_ROUNDS", 30, f"Running 100 learning rounds + 500 validations across {len(cand_map)} strategies...")

    summaries: list[dict[str, Any]] = []
    wf_metrics_update: dict[str, dict[str, Any]] = {}
    learned_params_update: dict[str, dict[str, Any]] = {}
    top_lessons: list[str] = []

    total_cands = max(1, len(cand_map))
    for idx, (sid, sigs) in enumerate(cand_map.items()):
        lr = run_100_learning_rounds(sid, sigs, rounds=100, seed=42 + idx)
        vs = run_500_validation_backtests(sid, sigs, lr.best_policy, runs=500, seed=1000 + idx)
        top_lessons.extend(lr.lessons_accepted[:1])
        pct = 30 + int(((idx + 1) / total_cands) * 40)
        _prog("LEARNING_ROUNDS", pct, f"Evaluated {sid} ({idx + 1}/{total_cands})")

        wf_metrics_update[sid] = {
            "wfe": vs.wfe,
            "oos_trades": vs.oos_trades,
            "mc95_dd_pct": vs.mc95_dd_pct,
            "oos_net_profit": round(vs.median_return_pct, 2),
        }
        learned_params_update[sid] = {
            "rr_ratio": vs.rr_ratio,
            "blocked_hours": sorted(lr.best_policy.blocked_hours),
            "blocked_regimes": sorted(lr.best_policy.blocked_regimes),
            "min_adx": lr.best_policy.min_adx,
            "max_chop": lr.best_policy.max_chop,
        }
        summaries.append({
            "strategy_id": sid,
            "wfe": vs.wfe,
            "profit_factor": vs.mean_profit_factor,
            "win_rate_pct": vs.win_rate_pct,
            "mc95_dd_pct": vs.mc95_dd_pct,
            "survival_rate_pct": vs.survival_rate_pct,
            "rr_ratio": vs.rr_ratio,
            "oos_trades": vs.oos_trades,
            "promoted": vs.promoted,
            "rules_learned": vs.rules_learned,
        })

    # Autonomous Custom Strategy Synthesis on full 2022->Now XAUUSD bars
    _prog("SYNTHESIZING", 75, "Extracting 2022->Now features & evolving custom XAUUSD strategies...")
    q_feats = extract_quant_features(bars)
    synthesized = synthesize_strategies(q_feats, bars, population_size=60, generations=10, top_k=5)
    for syn in synthesized:
        g = syn.genome
        quant_repo.upsert_synthesized_strategy(
            db,
            {
                "strategy_id": g.strategy_id,
                "name": g.name,
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "genome_json": g.to_dict(),
                "wfe": syn.wfe,
                "profit_factor": syn.profit_factor,
                "win_rate_pct": syn.win_rate_pct,
                "mc95_dd_pct": syn.mc95_dd_pct,
                "survival_rate_pct": syn.survival_rate_pct,
                "oos_trades": syn.oos_trades,
                "oos_return_pct": syn.oos_return_pct,
                "mode": "SHADOW",
                "promoted": syn.promoted,
            },
        )
        summaries.append({
            "strategy_id": g.strategy_id,
            "wfe": syn.wfe,
            "profit_factor": syn.profit_factor,
            "win_rate_pct": syn.win_rate_pct,
            "mc95_dd_pct": syn.mc95_dd_pct,
            "survival_rate_pct": syn.survival_rate_pct,
            "rr_ratio": g.rr_ratio,
            "oos_trades": syn.oos_trades,
            "promoted": syn.promoted,
            "rules_learned": syn.rules_learned,
            "synthesized": True,
        })

    ranked = sorted(summaries, key=lambda x: (x["promoted"], x["profit_factor"], x["survival_rate_pct"]), reverse=True)
    promoted_ids = [s["strategy_id"] for s in ranked if s["promoted"] and not s.get("synthesized")][:max_live_allowed]
    if not promoted_ids and ranked:
        promoted_ids = [s["strategy_id"] for s in ranked[:2] if not s.get("synthesized")]

    modes_update = repo.get_state(db, "strategy_modes", {})
    if not isinstance(modes_update, dict):
        modes_update = {}
    for s in ranked:
        if s.get("synthesized"):
            continue
        sid = s["strategy_id"]
        modes_update[sid] = "LIVE" if sid in promoted_ids else "SHADOW"

    report: dict[str, Any] = {
        "status": "COMPLETED",
        "dataset": str(src),
        "total_bars": len(bars),
        "learning_rounds": 100,
        "validation_runs": 500,
        "synthesized_count": len(synthesized),
        "capital_range": [10.0, 100.0],
        "rr_range": [2.0, 3.0],
        "promoted_strategies": promoted_ids,
        "top_lessons": top_lessons[:6],
        "strategies": ranked,
        "updated_utc": datetime.now(timezone.utc).isoformat(),
    }

    _prog("SAVING", 95, "Saving synthesized strategies & report to SQLite...")
    repo.set_state(db, "strategy_wf_metrics", wf_metrics_update)
    repo.set_state(db, "strategy_learned_params", learned_params_update)
    repo.set_state(db, "strategy_modes", modes_update)
    repo.set_state(db, "self_learning_report", report)
    _prog("COMPLETED", 100, f"Completed on {len(bars):,} bars ({len(synthesized)} synthesized)")
    return report


if __name__ == "__main__":
    from config.settings import Settings

    cfg = Settings()
    database = Database(cfg.DB_PATH)
    database.init_schema()
    try:
        rep = run_full_learning_pipeline(database)
        print(
            f"Completed: bars={rep['total_bars']} | strategies={len(rep['strategies'])} | "
            f"promoted={rep['promoted_strategies']}"
        )
    finally:
        database.close()
