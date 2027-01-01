"""Zero-retuning Cross-Asset Validation Tournament on PAXGUSDT, EURUSD, GBPUSD ($50-$1,000 accounts)."""
from __future__ import annotations

import json
import pathlib
import sys
import time
from typing import Any

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from backtest.feature_store import get_or_extract_features
from backtest.integrity_and_stress import block_bootstrap_stats, evaluate_trades_with_cost_stress
from backtest.iterative_trainer_2020 import resample_ohlcv_bars
from backtest.parity_check import load_ohlcv_csv
from backtest.unified_tournament import (
    FOLDS,
    TRAIN_END_MS,
    VAL_END_MS,
    _sim_trade_bars,
    _simulate_unified_portfolio,
)
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy

HOLDOUT_TAG = "INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY"
FORWARD_TAG = "2027_FORWARD_SHADOW_ONLY"

# Frozen XAUUSD champions — ZERO parameter retuning across assets!
FROZEN_CONFIGS: dict[str, dict[str, Any]] = {
    "T35-010_15m_TP2": {
        "tf": "15m",
        "tp_mode": "TP2",
        "kw": dict(
            module_weights={"MACRO_BIAS": 0.0, "SMC_STRUCTURE": 0.0, "FLAG_CHANNEL": 0.0},
            min_confluence_score=72.0,
            min_confirmations=3,
            sl_atr_mult=1.80,
            max_sl_atr_cap=2.80,
            tp1_r=1.5,
            tp2_r=2.4,
            tp3_r=3.2,
            min_be_r=1.10,
            blocked_hours={7, 9, 10, 11, 15, 17, 19, 20},
            blocked_sessions={"ASIA"},
        ),
    },
    "T35-011_15m_SPLIT": {
        "tf": "15m",
        "tp_mode": "SPLIT_TP2_TP3",
        "kw": dict(
            module_weights={"MACRO_BIAS": 0.0, "SMC_STRUCTURE": 0.0, "FLAG_CHANNEL": 0.0},
            min_confluence_score=72.0,
            min_confirmations=3,
            sl_atr_mult=1.80,
            max_sl_atr_cap=2.80,
            tp1_r=1.5,
            tp2_r=2.4,
            tp3_r=3.2,
            min_be_r=1.10,
            blocked_hours={7, 9, 10, 11, 15, 17, 19, 20},
            blocked_sessions={"ASIA"},
        ),
    },
    "T35-047_1H_TP3": {
        "tf": "1H",
        "tp_mode": "TP3",
        "kw": dict(
            module_weights={"MACRO_BIAS": 0.0, "FLAG_CHANNEL": 0.0},
            min_confluence_score=70.0,
            min_confirmations=3,
            sl_atr_mult=1.25,
            max_sl_atr_cap=1.40,
            tp1_r=1.7,
            tp2_r=2.6,
            tp3_r=3.6,
            min_be_r=1.45,
            blocked_hours={12, 17},
            blocked_sessions=(),
            blocked_regimes={"TRENDING"},
        ),
    },
}

SYMBOLS: tuple[str, ...] = ("PAXGUSDT", "EURUSD", "GBPUSD")
SMALL_TIERS: tuple[float, ...] = (50.0, 100.0, 250.0, 500.0, 1000.0)


def _symbol_cost(symbol: str, entry_px: float) -> float:
    s = symbol.upper()
    if s == "PAXGUSDT":
        return entry_px * 0.0012  # 0.12% round-turn spot fee + spread (real retail cost)
    if s == "EURUSD":
        return 0.00010  # 1.0 pip total spread + commission
    if s == "GBPUSD":
        return 0.00013  # 1.3 pip total spread + commission
    return 0.35


def _symbol_cost_label(symbol: str) -> str:
    return {"PAXGUSDT": "0.12%", "EURUSD": "1.0pip", "GBPUSD": "1.3pip"}.get(symbol.upper(), "$0.35")


def _run_sym_config(
    symbol: str,
    cfg_id: str,
    cfg: dict[str, Any],
    bars: list,
    feats: list,
) -> list[dict[str, Any]]:
    strat = UnifiedConfluenceStrategy(**cfg["kw"])
    trades: list[dict[str, Any]] = []
    busy = 0
    cooldown = 2 if cfg["tf"] == "15m" else 1
    for i in range(1, len(feats) - 6):
        if i <= busy:
            continue
        fc, fp = feats[i], feats[i - 1]
        ev = strat.evaluate(fc, fp, timeframe=cfg["tf"], symbol=symbol)
        if ev.direction == 0:
            continue
        cost = _symbol_cost(symbol, ev.entry_price)
        res = _sim_trade_bars(
            bars, fc.idx, ev.direction, ev.entry_price, ev.sl_price,
            ev.tp1_price, ev.tp2_price, ev.tp3_price, strat.min_be_r,
            cost, cfg["tp_mode"], max_hold=96,
        )
        if res is None:
            continue
        r_net, exit_j, cost_r, sd = res
        busy = exit_j + cooldown
        trades.append({
            "ts_ms": fc.ts_ms, "exit_ts_ms": bars[exit_j].ts_ms,
            "direction": ev.direction, "engine": cfg_id, "tf": cfg["tf"],
            "symbol": symbol, "r": round(r_net, 4), "cost_r": round(cost_r, 5), "sl_dist": round(sd, 5),
        })
    return trades


def _write_md(report: dict[str, Any], path: pathlib.Path) -> None:
    lines = [
        "# Multi-Symbol Zero-Retuning Validation Report (`PAXGUSDT`, `EURUSD`, `GBPUSD`)",
        "",
        f"- **Protocol:** `{report['forward_protocol']}` | **Holdout Tag:** `{report['holdout_status']}`",
        "- **Rule:** Exact frozen XAUUSD champions (`T35-010`, `T35-011`, `T35-047`) with **ZERO** parameter retuning.",
        "- **Cost Model:** `PAXGUSDT = 0.12%` round-turn | `EURUSD = 1.0 pip` | `GBPUSD = 1.3 pip`.",
        "",
        "## 1. Per-Symbol, Per-Champion Performance",
        "",
        "| Symbol | Config | TF | TR PF (`n`) | VAL 1x/1.5x (`n`) | TV PF / DD% / Sh / Fold% | 2025–26 Reporting (`1x/1.5x/2x`, `n`) | BB-PF (CI95) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["per_symbol"]:
        tr, va, v15, tv = row["train_1x"], row["val_1x"], row["val_1_5x"], row["tv_1x"]
        h1, h15, h2, bb = row["reporting_2025_26"]["1x"], row["reporting_2025_26"]["1_5x"], row["reporting_2025_26"]["2x"], row["reporting_2025_26"]["block_bootstrap"]
        lines.append(
            f"| `{row['symbol']}` | `{row['config']}` | `{row['tf']}` | "
            f"{tr['profit_factor']:.2f} (`{tr['trade_groups']}`) | {va['profit_factor']:.2f}/{v15['profit_factor']:.2f} (`{va['trade_groups']}`) | "
            f"{tv['profit_factor']:.2f} / {tv['max_drawdown_pct']:.1f}% / {tv['sharpe_daily']:.2f} / {row['fold_consistency_pct']:.0f}% | "
            f"{h1['profit_factor']:.2f}/{h15['profit_factor']:.2f}/{h2['profit_factor']:.2f} (`{h1['trade_groups']}`) | "
            f"{bb['pf']:.2f} `{bb['pf_ci95']}` |"
        )
    lines += [
        "",
        "## 2. Combined Portfolio (`T35-010 15m + T35-047 1H`) Across `$50–$1,000` Accounts",
        "",
        "| Symbol | Equity | TV `n` / WR% / PF / DD% / Ret% | 2025–26 `n` / WR% / PF / DD% / Ret% |",
        "| --- | ---: | --- | --- |",
    ]
    for sym, tiers in report["portfolios_by_symbol_and_equity"].items():
        for eq_lbl in [f"${int(x)}" for x in SMALL_TIERS]:
            tv = tiers["train_val"][eq_lbl]
            ho = tiers["reporting_2025_26"][eq_lbl]
            lines.append(
                f"| `{sym}` | {eq_lbl} | {tv['trades']} / {tv['win_rate_pct']}% / {tv['profit_factor']} / {tv['max_drawdown_pct']}% / {tv['net_return_pct']:+.1f}% | "
                f"{ho['trades']} / {ho['win_rate_pct']}% / {ho['profit_factor']} / {ho['max_drawdown_pct']}% / {ho['net_return_pct']:+.1f}% |"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    t0 = time.time()
    cache_dir = REPO / "logs" / "feature_cache"
    per_symbol: list[dict[str, Any]] = []
    portfolios: dict[str, Any] = {}

    for sym in SYMBOLS:
        p15 = REPO / "data" / f"{sym.lower()}_15m_2020_now.csv"
        p1h = REPO / "data" / f"{sym.lower()}_1h_2020_now.csv"
        if not p15.exists() or not p1h.exists():
            print(f"[SKIP] Missing CSVs for {sym}", flush=True)
            continue
        print(f"=== Evaluating {sym} (zero retuning) ===", flush=True)
        b15 = load_ohlcv_csv(p15, tf="15m")
        b1h = load_ohlcv_csv(p1h, tf="1H")
        b4h = resample_ohlcv_bars(b1h, "4H")
        b1d = resample_ohlcv_bars(b1h, "1D")
        f15 = get_or_extract_features(f"{sym}_15m", b15, source_csv=p15, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, cache_dir=cache_dir)
        f1h = get_or_extract_features(f"{sym}_1H", b1h, source_csv=p1h, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, cache_dir=cache_dir)
        bmap = {"15m": b15, "1H": b1h}
        fmap = {"15m": f15, "1H": f1h}

        sym_streams_tv: list[list[dict[str, Any]]] = []
        sym_streams_ho: list[list[dict[str, Any]]] = []
        for cfg_id, cfg in FROZEN_CONFIGS.items():
            ts = _run_sym_config(sym, cfg_id, cfg, bmap[cfg["tf"]], fmap[cfg["tf"]])
            tr = [t for t in ts if t["ts_ms"] < TRAIN_END_MS]
            va = [t for t in ts if TRAIN_END_MS <= t["ts_ms"] < VAL_END_MS]
            tv = [t for t in ts if t["ts_ms"] < VAL_END_MS]
            ho = [t for t in ts if t["ts_ms"] >= VAL_END_MS]
            if cfg_id in ("T35-010_15m_TP2", "T35-047_1H_TP3"):
                sym_streams_tv.append(tv)
                sym_streams_ho.append(ho)

            m_tr = evaluate_trades_with_cost_stress(tr, start_equity=1000.0, cost_multiplier=1.0, symbol=sym).to_dict()
            m_va = evaluate_trades_with_cost_stress(va, start_equity=1000.0, cost_multiplier=1.0, symbol=sym).to_dict()
            m_v15 = evaluate_trades_with_cost_stress(va, start_equity=1000.0, cost_multiplier=1.5, symbol=sym).to_dict()
            m_tv = evaluate_trades_with_cost_stress(tv, start_equity=1000.0, cost_multiplier=1.0, symbol=sym).to_dict()
            r1 = evaluate_trades_with_cost_stress(ho, start_equity=1000.0, cost_multiplier=1.0, symbol=sym).to_dict()
            r15 = evaluate_trades_with_cost_stress(ho, start_equity=1000.0, cost_multiplier=1.5, symbol=sym).to_dict()
            r2 = evaluate_trades_with_cost_stress(ho, start_equity=1000.0, cost_multiplier=2.0, symbol=sym).to_dict()
            bb = block_bootstrap_stats([float(t["r"]) for t in ho], block_size=5, n_boot=1000, seed=42)

            prof = sum(
                1 for _, f0, f1 in FOLDS
                if any(f0 <= t["ts_ms"] < f1 for t in tv)
                and evaluate_trades_with_cost_stress([t for t in tv if f0 <= t["ts_ms"] < f1], start_equity=1000.0, cost_multiplier=1.0, symbol=sym).profit_factor >= 1.0
            )
            evf = sum(1 for _, f0, f1 in FOLDS if any(f0 <= t["ts_ms"] < f1 for t in tv))
            fc = round((prof / max(1, evf)) * 100.0, 1)
            per_symbol.append({
                "symbol": sym, "config": cfg_id, "tf": cfg["tf"],
                "train_1x": m_tr, "val_1x": m_va, "val_1_5x": m_v15, "tv_1x": m_tv,
                "fold_consistency_pct": fc,
                "reporting_2025_26": {"1x": r1, "1_5x": r15, "2x": r2, "block_bootstrap": bb},
            })
            print(
                f"  {sym:<8} {cfg_id:<18} | TV n={m_tv['trade_groups']:>3} PF={m_tv['profit_factor']:.2f} DD={m_tv['max_drawdown_pct']:.1f}% Fold={fc:.0f}% | "
                f"HO 1x={r1['profit_factor']:.2f}/1.5x={r15['profit_factor']:.2f}/2x={r2['profit_factor']:.2f} (n={r1['trade_groups']}) BB={bb['pf']:.2f} {bb['pf_ci95']}",
                flush=True,
            )

        portfolios[sym] = {
            "train_val": {
                f"${int(eq)}": _simulate_unified_portfolio(
                    sym_streams_tv, start_equity=eq, symbol=sym,
                    broker_supports_paxg=(sym == "PAXGUSDT"),
                    max_concurrent=1 if eq < 300 else 2,
                )
                for eq in SMALL_TIERS
            },
            "reporting_2025_26": {
                f"${int(eq)}": _simulate_unified_portfolio(
                    sym_streams_ho, start_equity=eq, symbol=sym,
                    broker_supports_paxg=(sym == "PAXGUSDT"),
                    max_concurrent=1 if eq < 300 else 2,
                )
                for eq in SMALL_TIERS
            },
        }

    report = {
        "schema": "zyphron_3_5_multisymbol_validation",
        "holdout_status": HOLDOUT_TAG,
        "forward_protocol": FORWARD_TAG,
        "per_symbol": per_symbol,
        "portfolios_by_symbol_and_equity": portfolios,
    }
    jp = REPO / "docs" / "zyphron-3.0" / "multisymbol_tournament_report.json"
    mp = REPO / "docs" / "zyphron-3.0" / "MULTISYMBOL_TOURNAMENT_REPORT.md"
    jp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    _write_md(report, mp)
    print(f"DONE in {time.time()-t0:.1f}s -> {mp}", flush=True)


if __name__ == "__main__":
    main()
