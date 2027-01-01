"""Zyphron 3.0 Phase 8: Execute 10 controlled, hypothesis-driven quantitative research cycles.

Uses real 2020-2026 XAUUSD data (Train 2020-2023, Val 2024, Quarantined Holdout 2025-2026),
records every experiment in storage.experiment_repo (migration 010), and writes JSON evidence.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import time
from typing import Any

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from backtest.integrity_and_stress import evaluate_trades_with_cost_stress
from backtest.parity_check import load_ohlcv_csv
from backtest.research_protocol import (
    FORWARD_PROTOCOL_TAG,
    HOLDOUT_STATUS_TAG,
    CandidateSelectionEngine,
    run_locked_reporting_evaluation,
)
from backtest.scalability_benchmark import analyze_50_to_300_monthly_scenario, evaluate_11_tiers
from backtest.unified_calibrator import estimate_trade_cost_pts
from core.models import Bar
from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from storage import experiment_repo
from storage.db import Database

TRAIN_END_MS = int(datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
VAL_END_MS = int(datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)


def _sim(bars: list[Bar], feats: list[QuantFeatureBar], strat: UnifiedConfluenceStrategy, tf: str, tp_mode: str = "TP2", max_hold: int = 96, cooldown: int = 3) -> list[dict[str, Any]]:
    trades: list[dict[str, Any]] = []
    busy = 0
    for i in range(1, len(feats) - 2):
        if i <= busy:
            continue
        fc, fp = feats[i], feats[i - 1]
        ev = strat.evaluate(fc, fp, timeframe=tf, symbol="XAUUSD")
        if ev.direction == 0:
            continue
        sd = abs(ev.entry_price - ev.sl_price)
        if sd <= 0:
            continue
        cost = estimate_trade_cost_pts(0.35, session=fc.session, atr14=fc.atr14)
        cost_r = cost / sd
        be_buf = max(0.25, cost * 1.15)
        cur_sl = ev.sl_price
        be_done = False
        exit_j = min(len(bars) - 1, fc.idx + max_hold)
        if tp_mode == "SPLIT_TP2_TP3":
            leg1_done = False
            leg1_r = 0.0
            leg2_px = bars[exit_j].close
            for j in range(fc.idx + 1, min(len(bars), fc.idx + 1 + max_hold)):
                b = bars[j]
                if ev.direction == 1:
                    if b.low <= cur_sl:
                        leg2_px, exit_j = cur_sl, j
                        if not leg1_done:
                            leg1_r = ((cur_sl - ev.entry_price) * ev.direction) / sd
                            leg1_done = True
                        break
                    if not leg1_done and b.high >= ev.tp2_price:
                        leg1_r = ((ev.tp2_price - ev.entry_price) * ev.direction) / sd
                        leg1_done = True
                        cur_sl = max(cur_sl, ev.tp1_price)
                        be_done = True
                    if leg1_done and b.high >= ev.tp3_price:
                        leg2_px, exit_j = ev.tp3_price, j
                        break
                    if not be_done and (((b.close - ev.entry_price) / sd) >= strat.min_be_r or b.high >= ev.tp1_price):
                        cur_sl = max(cur_sl, ev.entry_price + be_buf)
                        be_done = True
                else:
                    if b.high >= cur_sl:
                        leg2_px, exit_j = cur_sl, j
                        if not leg1_done:
                            leg1_r = ((cur_sl - ev.entry_price) * ev.direction) / sd
                            leg1_done = True
                        break
                    if not leg1_done and b.low <= ev.tp2_price:
                        leg1_r = ((ev.tp2_price - ev.entry_price) * ev.direction) / sd
                        leg1_done = True
                        cur_sl = min(cur_sl, ev.tp1_price)
                        be_done = True
                    if leg1_done and b.low <= ev.tp3_price:
                        leg2_px, exit_j = ev.tp3_price, j
                        break
                    if not be_done and (((ev.entry_price - b.close) / sd) >= strat.min_be_r or b.low <= ev.tp1_price):
                        cur_sl = min(cur_sl, ev.entry_price - be_buf)
                        be_done = True
            leg2_r = ((leg2_px - ev.entry_price) * ev.direction) / sd
            if not leg1_done:
                leg1_r = leg2_r
            r_net = (0.5 * leg1_r + 0.5 * leg2_r) - cost_r
        else:
            tgt = ev.tp2_price if tp_mode == "TP2" else ev.tp3_price
            exit_px = bars[exit_j].close
            for j in range(fc.idx + 1, min(len(bars), fc.idx + 1 + max_hold)):
                b = bars[j]
                if ev.direction == 1:
                    if b.low <= cur_sl:
                        exit_px, exit_j = cur_sl, j
                        break
                    if b.high >= tgt:
                        exit_px, exit_j = tgt, j
                        break
                    if not be_done and (((b.close - ev.entry_price) / sd) >= strat.min_be_r or b.high >= ev.tp1_price):
                        cur_sl = max(cur_sl, ev.entry_price + be_buf)
                        be_done = True
                else:
                    if b.high >= cur_sl:
                        exit_px, exit_j = cur_sl, j
                        break
                    if b.low <= tgt:
                        exit_px, exit_j = tgt, j
                        break
                    if not be_done and (((ev.entry_price - b.close) / sd) >= strat.min_be_r or b.low <= ev.tp1_price):
                        cur_sl = min(cur_sl, ev.entry_price - be_buf)
                        be_done = True
            r_net = (((exit_px - ev.entry_price) * ev.direction) / sd) - cost_r
        busy = exit_j + cooldown
        trades.append({
            "ts_ms": fc.ts_ms,
            "exit_ts_ms": bars[exit_j].ts_ms,
            "r": round(r_net, 4),
            "cost_r": round(cost_r, 5),
            "sl_dist": round(sd, 2),
        })
    return trades


def _ds_hash(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()[:16]


def main() -> None:
    git_commit = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=REPO).decode().strip()
    p15 = REPO / "data" / "xauusd_15m_2020_now.csv"
    p1h = REPO / "data" / "xauusd_1h_2020_now.csv"
    ds_hash = _ds_hash(p15)
    b15 = load_ohlcv_csv(p15, tf="15m")
    b1h = load_ohlcv_csv(p1h, tf="1H")
    b4h = load_ohlcv_csv(REPO / "data" / "xauusd_4h_2020_now.csv", tf="4H")
    b1d = load_ohlcv_csv(REPO / "data" / "xauusd_1d_2005_now.csv", tf="1D")
    oil = load_ohlcv_csv(REPO / "data" / "usoil_1h_2020_now.csv", tf="1H")

    print("Extracting 15m and 1H causal features...", flush=True)
    f15 = extract_quant_features(b15, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, oil_bars=oil)
    f1h = extract_quant_features(b1h, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, oil_bars=oil)

    experiments: list[dict[str, Any]] = [
        {"id": "Z3-EXP-001", "tf": "15m", "tp_mode": "TP2", "hyp": "Baseline pre-optimization 15m tight SL 1.35x ATR", "kw": dict(min_confluence_score=74.0, min_confirmations=3, sl_atr_mult=1.35, max_sl_atr_cap=1.4, tp1_r=1.9, tp2_r=2.8, tp3_r=3.9, min_be_r=1.45, blocked_hours={11, 15})},
        {"id": "Z3-EXP-002", "tf": "15m", "tp_mode": "TP2", "hyp": "Widen SL to 1.8x ATR and realistic TP 1.5/2.4/3.2 + block rollover hour 17 UTC", "kw": dict(min_confluence_score=72.0, min_confirmations=3, sl_atr_mult=1.8, max_sl_atr_cap=2.8, tp1_r=1.5, tp2_r=2.4, tp3_r=3.2, min_be_r=1.1, blocked_hours={11, 15, 17})},
        {"id": "Z3-EXP-003", "tf": "15m", "tp_mode": "TP2", "hyp": "Raise confluence threshold to 76.0 to filter marginal setups", "kw": dict(min_confluence_score=76.0, min_confirmations=3, sl_atr_mult=1.8, max_sl_atr_cap=2.8, tp1_r=1.5, tp2_r=2.4, tp3_r=3.2, min_be_r=1.1, blocked_hours={11, 15, 17})},
        {"id": "Z3-EXP-004", "tf": "15m", "tp_mode": "TP2", "hyp": "Lower BE trigger to 0.90R to lock risk-free earlier", "kw": dict(min_confluence_score=72.0, min_confirmations=3, sl_atr_mult=1.8, max_sl_atr_cap=2.8, tp1_r=1.5, tp2_r=2.4, tp3_r=3.2, min_be_r=0.90, blocked_hours={11, 15, 17})},
        {"id": "Z3-EXP-005", "tf": "15m", "tp_mode": "TP3", "hyp": "Run single-leg target to TP3 (3.2R) instead of TP2 (2.4R)", "kw": dict(min_confluence_score=72.0, min_confirmations=3, sl_atr_mult=1.8, max_sl_atr_cap=2.8, tp1_r=1.5, tp2_r=2.4, tp3_r=3.2, min_be_r=1.1, blocked_hours={11, 15, 17})},
        {"id": "Z3-EXP-006", "tf": "15m", "tp_mode": "TP2", "hyp": "Aggressive 2 confirmations + confluence 64.0 hypothesis (expected higher DD)", "kw": dict(min_confluence_score=64.0, min_confirmations=2, sl_atr_mult=1.6, max_sl_atr_cap=2.8, tp1_r=1.4, tp2_r=2.4, tp3_r=3.5, min_be_r=0.95, blocked_hours={17})},
        {"id": "Z3-EXP-007", "tf": "15m", "tp_mode": "TP2", "hyp": "Restrict 15m strictly to NEWYORK session", "kw": dict(min_confluence_score=72.0, min_confirmations=3, sl_atr_mult=1.8, max_sl_atr_cap=2.8, tp1_r=1.5, tp2_r=2.4, tp3_r=3.2, min_be_r=1.1, blocked_hours={11, 15, 17}, blocked_sessions={"ASIA", "LONDON"})},
        {"id": "Z3-EXP-008", "tf": "1H", "tp_mode": "TP3", "hyp": "1H Champion baseline (LONDON/blocked NY, SL 1.25x ATR)", "kw": dict(min_confluence_score=70.0, min_confirmations=3, sl_atr_mult=1.25, max_sl_atr_cap=1.4, tp1_r=1.7, tp2_r=2.6, tp3_r=3.6, min_be_r=1.45, blocked_hours={12}, blocked_sessions={"NEWYORK"})},
        {"id": "Z3-EXP-009", "tf": "1H", "tp_mode": "TP3", "hyp": "1H challenger: widen SL to 1.6x ATR and cap 2.4x", "kw": dict(min_confluence_score=70.0, min_confirmations=3, sl_atr_mult=1.6, max_sl_atr_cap=2.4, tp1_r=1.6, tp2_r=2.5, tp3_r=3.4, min_be_r=1.20, blocked_hours={12}, blocked_sessions={"NEWYORK"})},
        {"id": "Z3-EXP-010", "tf": "1H", "tp_mode": "TP2", "hyp": "1H challenger: exit conservatively at TP2 instead of TP3", "kw": dict(min_confluence_score=70.0, min_confirmations=3, sl_atr_mult=1.25, max_sl_atr_cap=1.4, tp1_r=1.7, tp2_r=2.6, tp3_r=3.6, min_be_r=1.45, blocked_hours={12}, blocked_sessions={"NEWYORK"})},
        {"id": "Z3-EXP-011", "tf": "1H", "tp_mode": "TP3", "hyp": "1H upgraded: unlock NY + block rollover 12/17 UTC + disable MACRO_BIAS & FLAG_CHANNEL", "kw": dict(min_confluence_score=70.0, min_confirmations=3, sl_atr_mult=1.25, max_sl_atr_cap=1.4, tp1_r=1.7, tp2_r=2.6, tp3_r=3.6, min_be_r=1.45, blocked_hours={12, 17}, blocked_sessions=(), module_weights={"MACRO_BIAS": 0.0, "FLAG_CHANNEL": 0.0})},
        {"id": "Z3-EXP-012", "tf": "15m", "tp_mode": "TP2", "hyp": "15m upgraded: NY + London open (08 UTC), disable noisy MACRO_BIAS/SMC/FLAG", "kw": dict(min_confluence_score=72.0, min_confirmations=3, sl_atr_mult=1.8, max_sl_atr_cap=2.8, tp1_r=1.5, tp2_r=2.4, tp3_r=3.2, min_be_r=1.1, blocked_hours={7, 9, 10, 11, 15, 17, 19, 20}, blocked_sessions={"ASIA"}, module_weights={"MACRO_BIAS": 0.0, "SMC_STRUCTURE": 0.0, "FLAG_CHANNEL": 0.0})},
        {"id": "Z3-EXP-013", "tf": "15m", "tp_mode": "SPLIT_TP2_TP3", "hyp": "15m upgraded split exit: 50% TP2 / 50% TP3 on NY + London open (08 UTC), clean modules", "kw": dict(min_confluence_score=72.0, min_confirmations=3, sl_atr_mult=1.8, max_sl_atr_cap=2.8, tp1_r=1.5, tp2_r=2.4, tp3_r=3.2, min_be_r=1.1, blocked_hours={7, 9, 10, 11, 15, 17, 19, 20}, blocked_sessions={"ASIA"}, module_weights={"MACRO_BIAS": 0.0, "SMC_STRUCTURE": 0.0, "FLAG_CHANNEL": 0.0})},
    ]

    tmp_db = pathlib.Path(tempfile.gettempdir()) / "zyphron3_experiments.db"
    if tmp_db.exists():
        tmp_db.unlink()
    db = Database(tmp_db)
    db.init_schema()

    # Stage 1-3: Train + Validation + Candidate Selection (physically isolated from Holdout).
    selector = CandidateSelectionEngine()
    staged_records: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    base_15m_val_pf = 0.0
    base_1h_val_pf = 0.0
    for ex in experiments:
        bars = b15 if ex["tf"] == "15m" else b1h
        feats = f15 if ex["tf"] == "15m" else f1h
        strat = UnifiedConfluenceStrategy(**ex["kw"])
        ts = _sim(bars, feats, strat, ex["tf"], tp_mode=ex["tp_mode"])
        train = [t for t in ts if t["ts_ms"] < TRAIN_END_MS]
        val = [t for t in ts if TRAIN_END_MS <= t["ts_ms"] < VAL_END_MS]
        tv = [t for t in ts if t["ts_ms"] < VAL_END_MS]
        ho = [t for t in ts if t["ts_ms"] >= VAL_END_MS]
        m_train = evaluate_trades_with_cost_stress(train, start_equity=1000.0, cost_multiplier=1.0, symbol="XAUUSD").to_dict()
        m_val = evaluate_trades_with_cost_stress(val, start_equity=1000.0, cost_multiplier=1.0, symbol="XAUUSD").to_dict()
        m_val_15 = evaluate_trades_with_cost_stress(val, start_equity=1000.0, cost_multiplier=1.5, symbol="XAUUSD").to_dict()
        m_tv = evaluate_trades_with_cost_stress(tv, start_equity=1000.0, cost_multiplier=1.0, symbol="XAUUSD").to_dict()

        ref_pf = base_15m_val_pf if ex["tf"] == "15m" else base_1h_val_pf
        sel = selector.select(
            experiment_id=ex["id"],
            timeframe=ex["tf"],
            train_metrics=m_train,
            val_metrics=m_val,
            val_stress_1_5x=m_val_15,
            baseline_val_pf=ref_pf,
        )
        if ex["id"] == "Z3-EXP-001":
            base_15m_val_pf = sel.baseline_val_pf
        elif ex["id"] == "Z3-EXP-008":
            base_1h_val_pf = sel.baseline_val_pf

        rec = {
            "experiment_id": ex["id"],
            "git_commit": git_commit,
            "dataset_hash": ds_hash,
            "strategy_id": "PIP_UNIFIED",
            "timeframe": ex["tf"],
            "hypothesis": ex["hyp"],
            "params": {k: (sorted(list(v)) if isinstance(v, set) else v) for k, v in ex["kw"].items()},
            "metrics": {
                "train_1x": m_train,
                "val_1x": m_val,
                "val_1_5x": m_val_15,
                "train_val_1x": m_tv,
            },
            "decision": sel.decision,
            "rejection_reason": None if sel.decision == "ACCEPTED" else sel.reason,
        }
        staged_records.append((rec, ho))

    # Stage 4: Locked reporting evaluation ONLY AFTER every candidate decision is finalized.
    results: list[dict[str, Any]] = []
    for rec, ho in staged_records:
        locked_rep = run_locked_reporting_evaluation(ho, symbol="XAUUSD", start_equity=1000.0)
        rec["metrics"].update(locked_rep)
        experiment_repo.record_experiment(db, rec)
        results.append(rec)
        mt = rec["metrics"]["train_1x"]
        mv = rec["metrics"]["val_1x"]
        mv15 = rec["metrics"]["val_1_5x"]
        mtv = rec["metrics"]["train_val_1x"]
        bb = locked_rep["block_bootstrap"]
        print(
            f"{rec['experiment_id']} [{rec['timeframe']}] {rec['decision']:<8} | "
            f"TR PF={mt['profit_factor']:.2f} | VAL PF={mv['profit_factor']:.2f} (1.5x={mv15['profit_factor']:.2f}, n={mv['trade_groups']}) | "
            f"TV PF={mtv['profit_factor']:.2f} DD={mtv['max_drawdown_pct']:.1f}% | "
            f"[REPORTING-ONLY 2025-26] BB-PF={bb['pf']:.2f} CI95={bb['pf_ci95']} n={bb['n']}",
            flush=True,
        )

    tiers = [r.to_dict() for r in evaluate_11_tiers()]
    sc_50_300 = analyze_50_to_300_monthly_scenario()
    out_path = REPO / "docs" / "zyphron-3.0" / "research_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {
                "git_commit": git_commit,
                "dataset_hash": ds_hash,
                "holdout_status": HOLDOUT_STATUS_TAG,
                "new_chronological_protocol": FORWARD_PROTOCOL_TAG,
                "experiments": results,
                "scalability_11_tiers": tiers,
                "scenario_50_to_300": sc_50_300,
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    db.close()
    print(f"DONE -> {out_path}", flush=True)


if __name__ == "__main__":
    main()
