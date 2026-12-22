"""Continuous 72-hour Shadow Soak runner with periodic JSONL resource/latency metrics."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.parity_check import load_ohlcv_csv
from brokers.base import OrderRequest
from brokers.replay_adapter import ReplayAdapter
from core.models import Bar, Tick
from core.quant_brain.feature_engine import extract_quant_features
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from core.strategies.s1_pip_smc import S1Config, S1PipSmcStrategy
from storage import repositories as repo
from storage.db import Database


def _synthesize_bars(count: int = 300) -> list[Bar]:
    t0 = int(datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    px = 2400.0
    out: list[Bar] = []
    for i in range(count):
        step = 1.4 if (i % 12) < 7 else -1.8
        o = px
        c = px + step
        h = max(o, c) + 0.9
        lo = min(o, c) - 0.9
        out.append(Bar(t0 + i * 900_000, o, h, lo, c, 25.0, "15m"))
        px = c
    return out


def _open_fds_count(proc: psutil.Process) -> int:
    if hasattr(proc, "num_fds"):
        return int(proc.num_fds())
    if hasattr(proc, "num_handles"):
        return int(proc.num_handles())
    return 0


def _wal_size_mb(db_path: Path) -> float:
    wal = Path(f"{db_path}-wal")
    if wal.exists():
        return round(wal.stat().st_size / (1024.0 * 1024.0), 4)
    return 0.0


def run_soak(
    csv_path: Path,
    db_path: Path,
    log_path: Path,
    interval_sec: float = 900.0,
    duration_sec: float = 259200.0,
    strategy_mode: str = "s1",
) -> dict[str, int | float]:
    os.environ["PIP_ENV"] = "SHADOW"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    db = Database(db_path)
    db.init_schema()

    bars = load_ohlcv_csv(csv_path, tf="15m") if csv_path.exists() else _synthesize_bars(400)
    if not bars:
        bars = _synthesize_bars(400)

    adapter = ReplayAdapter(initial_balance=10_000.0)
    adapter.connect()
    strat = S1PipSmcStrategy(S1Config(mode="CORE_5_3", symbol="XAUUSD"))
    uni_strat = UnifiedConfluenceStrategy()
    uni_hist: list[Bar] = []
    proc = psutil.Process()

    start_mono = time.monotonic()
    last_log_mono = start_mono
    bar_idx = 0
    order_seq = 0
    bar_times_ms: list[float] = []
    errors_count = 0
    logs_written = 0

    def _emit_metric() -> None:
        nonlocal logs_written
        avg_ms = round(sum(bar_times_ms) / len(bar_times_ms), 4) if bar_times_ms else 0.0
        entry = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "rss_mb": round(proc.memory_info().rss / (1024.0 * 1024.0), 2),
            "open_fds": _open_fds_count(proc),
            "ws_clients": 0,
            "avg_bar_ms": avg_ms,
            "db_wal_size_mb": _wal_size_mb(db_path),
            "errors_count": errors_count,
        }
        with open(log_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry) + "\n")
        logs_written += 1
        bar_times_ms.clear()

    try:
        while (time.monotonic() - start_mono) < duration_sec:
            b = bars[bar_idx % len(bars)]
            bar_idx += 1
            t0 = time.perf_counter()
            try:
                adapter.on_tick(Tick(ts_ms=b.ts_ms, bid=b.close - 0.1, ask=b.close + 0.1))
                if strategy_mode == "unified":
                    uni_hist.append(b)
                    if len(uni_hist) > 260:
                        del uni_hist[:-260]
                    sig = None
                    if len(uni_hist) >= 215:
                        feats = extract_quant_features(uni_hist)
                        if len(feats) >= 2:
                            ev = uni_strat.evaluate(feats[-1], feats[-2], timeframe="15m", symbol="XAUUSD")
                            if ev.direction != 0:
                                from core.models import Signal as _Sig

                                sig = _Sig("PIP_UNIFIED", "XAUUSD", ev.direction, "UNIFIED", ev.entry_price, ev.sl_price, ev.tp1_price, ev.tp2_price, b.ts_ms)
                else:
                    sig = strat.on_bar(b, htf_trend=1, htf_ready=True)
                if sig is not None and not adapter.get_open_positions():
                    order_seq += 1
                    cid = f"SHD-S1-{order_seq:06d}-L1"
                    adapter.submit_order(
                        OrderRequest(
                            client_order_id=cid,
                            position_group_id=f"SHD-S1-{order_seq:06d}",
                            strategy_id="S1_SMC",
                            symbol="XAUUSD",
                            direction=sig.direction,
                            volume_cents=100,
                            stop_loss=sig.stop_loss,
                            take_profit=sig.tp1_price,
                            leg_tag="L1_TP1",
                        )
                    )
                repo.set_state(
                    db,
                    "shadow_soak_heartbeat",
                    {"bar_idx": bar_idx, "equity": round(adapter.get_equity(), 2)},
                )
            except Exception:
                errors_count += 1
            bar_times_ms.append((time.perf_counter() - t0) * 1000.0)

            now = time.monotonic()
            if (now - last_log_mono) >= interval_sec:
                _emit_metric()
                last_log_mono = now
            time.sleep(0.01)

        if logs_written == 0:
            _emit_metric()
    finally:
        db.checkpoint_truncate()
        db.close()

    return {"bars_processed": bar_idx, "logs_written": logs_written, "errors_count": errors_count}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="PIP Core 5.3 Shadow Soak Runner")
    p.add_argument("--csv", default="data/xauusd_15m_dukascopy.csv")
    p.add_argument("--db", default="data/shadow_soak.db")
    p.add_argument("--log", default="logs/soak_metrics.jsonl")
    p.add_argument("--interval-sec", type=float, default=900.0)
    p.add_argument("--duration-sec", type=float, default=259200.0)
    p.add_argument("--strategy", choices=["s1", "unified"], default="s1")
    args = p.parse_args(argv)
    summary = run_soak(
        csv_path=Path(args.csv),
        db_path=Path(args.db),
        log_path=Path(args.log),
        interval_sec=args.interval_sec,
        duration_sec=args.duration_sec,
        strategy_mode=args.strategy,
    )
    print(json.dumps(summary))
    return 0 if summary["errors_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
