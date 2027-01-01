"""CLI runner for the Zyphron 3.5 Unified 1,290-Evaluation Multi-Engine, Multi-Timeframe Tournament."""
from __future__ import annotations

import json
import pathlib
import sys
import time

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from backtest.unified_tournament import run_unified_tournament


def _write_markdown(report: dict, dst: pathlib.Path) -> None:
    lines: list[str] = [
        "# Zyphron 3.5 Unified Multi-Engine, Multi-Timeframe Tournament Report",
        "",
        f"- **Total Candidates:** `{report['total_candidates']}`",
        f"- **Purged Walk-Forward Folds:** `{report['folds_per_candidate']}` (`2020–2024`)",
        f"- **Cost Stress Levels:** `{report['cost_stress_levels']}`",
        f"- **Total Causal Evaluations:** **`{report['total_causal_evaluations']}`**",
        f"- **Holdout Status:** `{report['holdout_status']}` | **Forward Protocol:** `{report['forward_protocol']}`",
        "",
        "## 1. Unified Non-Contradictory Portfolio by Capital Tier (`2020–2024` Train+Val)",
        "",
        "| Capital | Routed Gold Path | Trades | WR% | PF | Max DD% | Net Return% | E[R] | Anti-Hedge Blocked |",
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cap, m in report["unified_portfolio_tv_by_capital"].items():
        path_lbl = "PAXGUSDT / Cent (1% exact)" if int(cap.replace("$", "")) < 300 else ("XAUUSD Std 0.01" if int(cap.replace("$", "")) < 1000 else "XAUUSD Multi-Leg")
        lines.append(
            f"| {cap} | {path_lbl} | {m['trades']} | {m['win_rate_pct']}% | {m['profit_factor']} | {m['max_drawdown_pct']}% | {m['net_return_pct']:+.1f}% | {m['expectancy_r']:+.3f} | {m['skipped_anti_hedge']} |"
        )
    lines += [
        "",
        "## 2. Unified Portfolio — Reporting-Only (`2025–2026`)",
        "",
        "| Capital | Trades | WR% | PF | Max DD% | Net Return% | E[R] |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cap, m in report["unified_portfolio_reporting_2025_26_by_capital"].items():
        lines.append(
            f"| {cap} | {m['trades']} | {m['win_rate_pct']}% | {m['profit_factor']} | {m['max_drawdown_pct']}% | {m['net_return_pct']:+.1f}% | {m['expectancy_r']:+.3f} |"
        )
    lines += [
        "",
        "## 3. Timeframe Champions (Selected Strictly on Train+Val)",
        "",
        "| ID | Engine | TF | Exec | TR PF | VAL 1x/1.5x | TV n / PF / DD% / Sh | Fold% | DSR | 2025–26 BB-PF (CI95) |",
        "| --- | --- | --- | --- | ---: | --- | --- | ---: | ---: | --- |",
    ]
    for r in report["leaderboard"]:
        if not r["is_tf_champion"]:
            continue
        bb = r["reporting_only_2025_26"]["block_bootstrap"]
        lines.append(
            f"| `{r['cid']}` | `{r['engine']}` | `{r['timeframe']}` | `{r['exec_mode']}` | "
            f"{r['train_1x']['profit_factor']:.2f} | {r['val_1x']['profit_factor']:.2f} / {r['val_1_5x']['profit_factor']:.2f} | "
            f"{r['tv_1x']['trade_groups']} / {r['tv_1x']['profit_factor']:.2f} / {r['tv_1x']['max_drawdown_pct']:.1f}% / {r['tv_1x']['sharpe_daily']:.2f} | "
            f"{r['fold_consistency_pct']:.0f}% | {r['dsr']:.2f} | {bb['pf']:.2f} `{bb['pf_ci95']}` |"
        )
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    t0 = time.time()
    report = run_unified_tournament(REPO)
    json_path = REPO / "docs" / "zyphron-3.0" / "unified_tournament_report.json"
    md_path = REPO / "docs" / "zyphron-3.0" / "UNIFIED_TOURNAMENT_REPORT.md"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    _write_markdown(report, md_path)

    print(f"\n=== DONE in {time.time()-t0:.1f}s ({report['total_causal_evaluations']} causal evaluations) ===")
    print("TF Champions (TV-only):", report["tf_champions_tv_only"])
    print("\n--- CHAMPIONS ---")
    for r in report["leaderboard"]:
        if r["is_tf_champion"]:
            bb = r["reporting_only_2025_26"]["block_bootstrap"]
            print(
                f"  {r['cid']} {r['engine']:<20} {r['timeframe']:<3} {r['exec_mode']:<13} | "
                f"TV n={r['tv_1x']['trade_groups']:>3} PF={r['tv_1x']['profit_factor']:.2f} DD={r['tv_1x']['max_drawdown_pct']:.1f}% Sh={r['tv_1x']['sharpe_daily']:.2f} Fold={r['fold_consistency_pct']:.0f}% DSR={r['dsr']:.2f} | "
                f"HO BB-PF={bb['pf']:.2f} CI={bb['pf_ci95']}"
            )
    print("\n--- UNIFIED PORTFOLIO (TRAIN+VAL 2020-2024) ---")
    for cap, m in report["unified_portfolio_tv_by_capital"].items():
        print(f"  {cap:<7} | n={m['trades']:>3} WR={m['win_rate_pct']:>5.1f}% PF={m['profit_factor']:>5.2f} DD={m['max_drawdown_pct']:>5.1f}% Ret={m['net_return_pct']:>+7.1f}% E[R]={m['expectancy_r']:>+6.3f} hedge_blk={m['skipped_anti_hedge']}")
    print("\n--- UNIFIED PORTFOLIO (REPORTING-ONLY 2025-2026) ---")
    for cap, m in report["unified_portfolio_reporting_2025_26_by_capital"].items():
        print(f"  {cap:<7} | n={m['trades']:>3} WR={m['win_rate_pct']:>5.1f}% PF={m['profit_factor']:>5.2f} DD={m['max_drawdown_pct']:>5.1f}% Ret={m['net_return_pct']:>+7.1f}% E[R]={m['expectancy_r']:>+6.3f}")
    print(f"Saved: {json_path}\nSaved: {md_path}")


if __name__ == "__main__":
    main()
