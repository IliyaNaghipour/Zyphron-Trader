"""SQLite WAL repositories for Quant Brain: synthesized strategies, trade proposals, macro snapshots."""
from __future__ import annotations

import json
import time
from typing import Any, Optional

from storage.db import Database


def upsert_synthesized_strategy(db: Database, rec: dict[str, Any]) -> None:
    now = int(time.time())
    genome = rec.get("genome_json")
    if not isinstance(genome, str):
        genome = json.dumps(genome or {})
    with db.write() as c:
        c.execute(
            """
            INSERT INTO synthesized_strategies(
                strategy_id, name, symbol, timeframe, genome_json,
                wfe, profit_factor, win_rate_pct, mc95_dd_pct, survival_rate_pct,
                oos_trades, oos_return_pct, mode, promoted, created_at_utc, updated_at_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(strategy_id) DO UPDATE SET
                name=excluded.name,
                symbol=excluded.symbol,
                timeframe=excluded.timeframe,
                genome_json=excluded.genome_json,
                wfe=excluded.wfe,
                profit_factor=excluded.profit_factor,
                win_rate_pct=excluded.win_rate_pct,
                mc95_dd_pct=excluded.mc95_dd_pct,
                survival_rate_pct=excluded.survival_rate_pct,
                oos_trades=excluded.oos_trades,
                oos_return_pct=excluded.oos_return_pct,
                mode=excluded.mode,
                promoted=excluded.promoted,
                updated_at_utc=excluded.updated_at_utc
            """,
            (
                str(rec["strategy_id"]),
                str(rec["name"]),
                str(rec.get("symbol", "XAUUSD")),
                str(rec.get("timeframe", "15m")),
                genome,
                float(rec.get("wfe", 0.0)),
                float(rec.get("profit_factor", 0.0)),
                float(rec.get("win_rate_pct", 0.0)),
                float(rec.get("mc95_dd_pct", 0.0)),
                float(rec.get("survival_rate_pct", 0.0)),
                int(rec.get("oos_trades", 0)),
                float(rec.get("oos_return_pct", 0.0)),
                str(rec.get("mode", "SHADOW")),
                1 if rec.get("promoted") else 0,
                int(rec.get("created_at_utc", now)),
                now,
            ),
        )


def list_synthesized_strategies(db: Database) -> list[dict[str, Any]]:
    with db.read() as c:
        rows = c.execute(
            "SELECT * FROM synthesized_strategies ORDER BY promoted DESC, profit_factor DESC, wfe DESC"
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["genome"] = json.loads(d.get("genome_json") or "{}")
        except json.JSONDecodeError:
            d["genome"] = {}
        out.append(d)
    return out


def update_synthesized_mode(db: Database, strategy_id: str, mode: str) -> bool:
    with db.write() as c:
        cur = c.execute(
            "UPDATE synthesized_strategies SET mode = ?, updated_at_utc = ? WHERE strategy_id = ?",
            (mode, int(time.time()), strategy_id),
        )
        return cur.rowcount > 0


def insert_trade_proposal(db: Database, rec: dict[str, Any]) -> None:
    reasons = rec.get("reasons_json")
    if not isinstance(reasons, str):
        reasons = json.dumps(rec.get("reasons") or [])
    with db.write() as c:
        c.execute(
            """
            INSERT OR REPLACE INTO trade_proposals(
                proposal_id, correlation_id, symbol, timeframe, strategy_id, direction,
                entry_price, sl_price, tp1_price, tp2_price, tp3_price, rr_ratio,
                confidence, macro_bias, news_guard_ok, reasons_json,
                status, created_at_utc, expires_at_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                str(rec["proposal_id"]),
                str(rec["correlation_id"]) if rec.get("correlation_id") else None,
                str(rec["symbol"]),
                str(rec.get("timeframe", "15m")),
                str(rec["strategy_id"]),
                int(rec["direction"]),
                float(rec["entry_price"]),
                float(rec["sl_price"]),
                float(rec["tp1_price"]),
                float(rec["tp2_price"]) if rec.get("tp2_price") is not None else None,
                float(rec["tp3_price"]) if rec.get("tp3_price") is not None else None,
                float(rec["rr_ratio"]),
                float(rec["confidence"]),
                float(rec.get("macro_bias", 0.0)),
                1 if rec.get("news_guard_ok", True) else 0,
                reasons,
                str(rec.get("status", "PENDING")),
                int(rec["created_at_utc"]),
                int(rec["expires_at_utc"]),
            ),
        )


def list_trade_proposals(db: Database, status: Optional[str] = None, limit: int = 30) -> list[dict[str, Any]]:
    with db.read() as c:
        if status:
            rows = c.execute(
                "SELECT * FROM trade_proposals WHERE status = ? ORDER BY created_at_utc DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM trade_proposals ORDER BY created_at_utc DESC LIMIT ?",
                (limit,),
            ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["reasons"] = json.loads(d.get("reasons_json") or "[]")
        except json.JSONDecodeError:
            d["reasons"] = []
        out.append(d)
    return out


def update_proposal_status(db: Database, proposal_id: str, status: str) -> bool:
    with db.write() as c:
        cur = c.execute(
            "UPDATE trade_proposals SET status = ? WHERE proposal_id = ?",
            (status, proposal_id),
        )
        return cur.rowcount > 0


def insert_macro_snapshot(db: Database, rec: dict[str, Any]) -> None:
    headlines = rec.get("fed_headlines_json")
    if not isinstance(headlines, str):
        headlines = json.dumps(rec.get("fed_headlines") or [])
    with db.write() as c:
        c.execute(
            """
            INSERT INTO macro_snapshots(
                ts_utc, symbol, macro_score, shock_tone, dxy_proxy,
                mins_to_tier1, news_blocked, reason, fed_headlines_json
            ) VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                int(rec["ts_utc"]),
                str(rec.get("symbol", "XAUUSD")),
                float(rec.get("macro_score", 0.0)),
                float(rec["shock_tone"]) if rec.get("shock_tone") is not None else None,
                float(rec["dxy_proxy"]) if rec.get("dxy_proxy") is not None else None,
                int(rec["mins_to_tier1"]) if rec.get("mins_to_tier1") is not None else None,
                1 if rec.get("news_blocked") else 0,
                rec.get("reason"),
                headlines,
            ),
        )


def get_latest_macro_snapshot(db: Database, symbol: str = "XAUUSD") -> Optional[dict[str, Any]]:
    with db.read() as c:
        row = c.execute(
            "SELECT * FROM macro_snapshots WHERE symbol = ? ORDER BY ts_utc DESC, id DESC LIMIT 1",
            (symbol,),
        ).fetchone()
    if row is None:
        return None
    d = dict(row)
    try:
        d["fed_headlines"] = json.loads(d.get("fed_headlines_json") or "[]")
    except json.JSONDecodeError:
        d["fed_headlines"] = []
    return d


def insert_equity_snapshot(
    db: Database,
    env: str,
    balance: float,
    equity: float,
    open_pnl: float = 0.0,
    open_positions: int = 0,
    ts_utc: Optional[int] = None,
) -> None:
    ts = int(time.time()) if ts_utc is None else int(ts_utc)
    with db.write() as c:
        c.execute(
            "INSERT INTO account_equity_snapshots(ts_utc, env, balance, equity, open_pnl, open_positions) VALUES (?,?,?,?,?,?)",
            (ts, env, float(balance), float(equity), float(open_pnl), int(open_positions)),
        )


def list_equity_snapshots(db: Database, env: Optional[str] = None, limit: int = 200) -> list[dict[str, Any]]:
    with db.read() as c:
        if env:
            rows = c.execute(
                "SELECT * FROM account_equity_snapshots WHERE env = ? ORDER BY ts_utc DESC, id DESC LIMIT ?",
                (env, limit),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM account_equity_snapshots ORDER BY ts_utc DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in reversed(rows)]


def upsert_daily_risk_state(db: Database, rec: dict[str, Any]) -> None:
    with db.write() as c:
        c.execute(
            """
            INSERT INTO daily_risk_state(day_utc, start_equity, peak_equity, locked, lock_reason)
            VALUES (?,?,?,?,?)
            ON CONFLICT(day_utc) DO UPDATE SET
                start_equity=excluded.start_equity,
                peak_equity=excluded.peak_equity,
                locked=excluded.locked,
                lock_reason=excluded.lock_reason
            """,
            (
                str(rec["day_utc"]),
                float(rec["start_equity"]),
                float(rec["peak_equity"]),
                1 if rec.get("locked") else 0,
                rec.get("lock_reason"),
            ),
        )


def get_daily_risk_state(db: Database, day_utc: str) -> Optional[dict[str, Any]]:
    with db.read() as c:
        row = c.execute("SELECT * FROM daily_risk_state WHERE day_utc = ?", (day_utc,)).fetchone()
    return dict(row) if row is not None else None


def insert_execution_telemetry(db: Database, rec: dict[str, Any]) -> None:
    with db.write() as c:
        c.execute(
            """
            INSERT INTO execution_telemetry(
                broker_deal_id, symbol, strategy_id, planned_price, fill_price,
                slippage_pts, spread_at_entry, mae_r, mfe_r, session, day_of_week, ts_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                int(rec["broker_deal_id"]) if rec.get("broker_deal_id") is not None else None,
                str(rec.get("symbol", "XAUUSD")),
                rec.get("strategy_id"),
                float(rec["planned_price"]) if rec.get("planned_price") is not None else None,
                float(rec["fill_price"]) if rec.get("fill_price") is not None else None,
                float(rec["slippage_pts"]) if rec.get("slippage_pts") is not None else None,
                float(rec["spread_at_entry"]) if rec.get("spread_at_entry") is not None else None,
                float(rec["mae_r"]) if rec.get("mae_r") is not None else None,
                float(rec["mfe_r"]) if rec.get("mfe_r") is not None else None,
                rec.get("session"),
                int(rec["day_of_week"]) if rec.get("day_of_week") is not None else None,
                int(rec.get("ts_utc", int(time.time()))),
            ),
        )


def list_execution_telemetry(db: Database, limit: int = 200) -> list[dict[str, Any]]:
    with db.read() as c:
        rows = c.execute("SELECT * FROM execution_telemetry ORDER BY ts_utc DESC, id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def upsert_nightly_report(db: Database, rec: dict[str, Any]) -> None:
    with db.write() as c:
        c.execute(
            """
            INSERT INTO nightly_reports(day_utc, trades, net_pl, max_dd_pct, backup_path, sent_at_utc)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(day_utc) DO UPDATE SET
                trades=excluded.trades,
                net_pl=excluded.net_pl,
                max_dd_pct=excluded.max_dd_pct,
                backup_path=excluded.backup_path,
                sent_at_utc=excluded.sent_at_utc
            """,
            (
                str(rec["day_utc"]),
                int(rec.get("trades", 0)),
                float(rec.get("net_pl", 0.0)),
                float(rec.get("max_dd_pct", 0.0)),
                rec.get("backup_path"),
                int(rec.get("sent_at_utc", int(time.time()))),
            ),
        )


def list_nightly_reports(db: Database, limit: int = 14) -> list[dict[str, Any]]:
    with db.read() as c:
        rows = c.execute("SELECT * FROM nightly_reports ORDER BY day_utc DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def insert_predictive_training_run(db: Database, rec: dict[str, Any]) -> None:
    curve = rec.get("episode_curve_json")
    if not isinstance(curve, str):
        curve = json.dumps(rec.get("episode_curve") or [])
    with db.write() as c:
        c.execute(
            """
            INSERT INTO predictive_training_runs(
                symbol, timeframe, dataset, total_bars, usable_samples, episodes,
                oos_brier, baseline_brier, oos_ece, oos_accuracy, oos_expectancy_r,
                accepted, reject_reason, model_path, peak_rss_mb, episode_curve_json, created_at_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                str(rec.get("symbol", "XAUUSD")).upper(),
                str(rec.get("timeframe", "15m")),
                str(rec.get("dataset", "")),
                int(rec.get("total_bars", 0)),
                int(rec.get("usable_samples", 0)),
                int(rec.get("episodes", 0)),
                float(rec.get("oos_brier", 0.25)),
                float(rec.get("baseline_brier", 0.25)),
                float(rec.get("oos_ece", 0.0)),
                float(rec.get("oos_accuracy", 0.0)),
                float(rec.get("oos_expectancy_r", 0.0)),
                1 if rec.get("accepted") else 0,
                rec.get("reject_reason"),
                rec.get("model_path"),
                float(rec.get("peak_rss_mb", 0.0)),
                curve,
                int(rec.get("created_at_utc", int(time.time()))),
            ),
        )


def get_latest_predictive_training_run(db: Database, symbol: str = "XAUUSD") -> Optional[dict[str, Any]]:
    with db.read() as c:
        row = c.execute(
            "SELECT * FROM predictive_training_runs WHERE symbol = ? ORDER BY created_at_utc DESC, id DESC LIMIT 1",
            (symbol.upper(),),
        ).fetchone()
    if row is None:
        return None
    d = dict(row)
    try:
        d["episode_curve"] = json.loads(d.get("episode_curve_json") or "[]")
    except json.JSONDecodeError:
        d["episode_curve"] = []
    return d


def insert_predictive_shadow_log(db: Database, rec: dict[str, Any]) -> None:
    with db.write() as c:
        c.execute(
            """
            INSERT INTO predictive_shadow_logs(
                proposal_id, bar_ts_ms, symbol, timeframe, unified_direction, unified_score,
                pred_p_bull, pred_p_bear, path_a_dir, path_a_prob, oos_brier,
                news_damped, autotrade_active, vetoed, boosted, outcome_r, created_at_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                rec.get("proposal_id"),
                int(rec.get("bar_ts_ms", 0)),
                str(rec.get("symbol", "XAUUSD")).upper(),
                str(rec.get("timeframe", "15m")),
                int(rec.get("unified_direction", 0)),
                float(rec.get("unified_score", 0.0)),
                float(rec.get("pred_p_bull", 0.5)),
                float(rec.get("pred_p_bear", 0.5)),
                int(rec.get("path_a_dir", 0)),
                float(rec.get("path_a_prob", 0.5)),
                float(rec.get("oos_brier", 0.25)),
                1 if rec.get("news_damped") else 0,
                1 if rec.get("autotrade_active") else 0,
                1 if rec.get("vetoed") else 0,
                1 if rec.get("boosted") else 0,
                float(rec["outcome_r"]) if rec.get("outcome_r") is not None else None,
                int(rec.get("created_at_utc", int(time.time()))),
            ),
        )


def update_latest_predictive_shadow_outcome(db: Database, symbol: str, outcome_r: float) -> bool:
    with db.write() as c:
        row = c.execute(
            "SELECT id FROM predictive_shadow_logs WHERE symbol = ? AND outcome_r IS NULL ORDER BY created_at_utc DESC, id DESC LIMIT 1",
            (symbol.upper(),),
        ).fetchone()
        if row is None:
            return False
        c.execute("UPDATE predictive_shadow_logs SET outcome_r = ? WHERE id = ?", (float(outcome_r), int(row[0])))
        return True


def list_predictive_shadow_logs(db: Database, symbol: Optional[str] = None, limit: int = 50) -> list[dict[str, Any]]:
    with db.read() as c:
        if symbol:
            rows = c.execute(
                "SELECT * FROM predictive_shadow_logs WHERE symbol = ? ORDER BY created_at_utc DESC, id DESC LIMIT ?",
                (symbol.upper(), limit),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM predictive_shadow_logs ORDER BY created_at_utc DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in rows]


def get_predictive_shadow_summary(db: Database, symbol: Optional[str] = None) -> dict[str, Any]:
    with db.read() as c:
        if symbol:
            rows = c.execute(
                "SELECT unified_direction, path_a_dir, vetoed, boosted, outcome_r FROM predictive_shadow_logs WHERE symbol = ?",
                (symbol.upper(),),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT unified_direction, path_a_dir, vetoed, boosted, outcome_r FROM predictive_shadow_logs"
            ).fetchall()
    total = len(rows)
    resolved = [r for r in rows if r["outcome_r"] is not None]
    aligned = [r for r in resolved if int(r["unified_direction"]) != 0 and int(r["unified_direction"]) == int(r["path_a_dir"])]
    opposing = [r for r in resolved if int(r["unified_direction"]) != 0 and int(r["path_a_dir"]) != 0 and int(r["unified_direction"]) != int(r["path_a_dir"])]

    def _wr_pf(sub: list[Any]) -> tuple[float, float]:
        if not sub:
            return 0.0, 0.0
        wins = [float(r["outcome_r"]) for r in sub if float(r["outcome_r"]) > 0]
        losses = [abs(float(r["outcome_r"])) for r in sub if float(r["outcome_r"]) < 0]
        wr = round(len(wins) / len(sub) * 100.0, 1)
        pf = round(sum(wins) / sum(losses), 2) if sum(losses) > 1e-9 else (3.0 if wins else 0.0)
        return wr, pf

    wr_all, pf_all = _wr_pf(resolved)
    wr_aln, pf_aln = _wr_pf(aligned)
    wr_opp, pf_opp = _wr_pf(opposing)
    return {
        "total_logged": total,
        "resolved_trades": len(resolved),
        "vetoed_count": sum(1 for r in rows if int(r["vetoed"]) == 1),
        "boosted_count": sum(1 for r in rows if int(r["boosted"]) == 1),
        "overall_win_rate_pct": wr_all,
        "overall_pf": pf_all,
        "aligned_win_rate_pct": wr_aln,
        "aligned_pf": pf_aln,
        "opposing_win_rate_pct": wr_opp,
        "opposing_pf": pf_opp,
    }


def prune_old_telemetry(
    db: Database,
    macro_retain_days: int = 30,
    shadow_retain_days: int = 90,
    eq_retain_days: int = 90,
    now: Optional[int] = None,
) -> dict[str, int]:
    """Prune high-growth telemetry tables under the single-writer lock to protect the 2 GB VPS."""
    now_sec = int(time.time()) if now is None else int(now)
    macro_cutoff = now_sec - max(1, int(macro_retain_days)) * 86_400
    shadow_cutoff = now_sec - max(1, int(shadow_retain_days)) * 86_400
    eq_cutoff = now_sec - max(1, int(eq_retain_days)) * 86_400
    with db.write() as c:
        macro_del = c.execute("DELETE FROM macro_snapshots WHERE ts_utc < ?", (macro_cutoff,)).rowcount
        shadow_del = c.execute("DELETE FROM predictive_shadow_logs WHERE created_at_utc < ?", (shadow_cutoff,)).rowcount
        eq_del = c.execute("DELETE FROM account_equity_snapshots WHERE ts_utc < ?", (eq_cutoff,)).rowcount
        c.execute("PRAGMA optimize;")
    return {
        "macro_snapshots": max(0, int(macro_del or 0)),
        "predictive_shadow_logs": max(0, int(shadow_del or 0)),
        "account_equity_snapshots": max(0, int(eq_del or 0)),
    }
