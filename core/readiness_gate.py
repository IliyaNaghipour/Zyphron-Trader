"""Pure-Python Live Graduation Readiness Gate (single source of truth for LIVE execution locking)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ReadinessGateResult:
    env_name: str
    ready_for_micro_live: bool
    allowed: bool
    passed_count: int
    total_gates: int
    gates: list[dict[str, Any]]

    def failed_ids(self) -> list[str]:
        return [str(g["id"]) for g in self.gates if not g["passed"]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "env": self.env_name,
            "ready_for_micro_live": self.ready_for_micro_live,
            "allowed": self.allowed,
            "passed_count": self.passed_count,
            "total_gates": self.total_gates,
            "gates": self.gates,
            "failed_gate_ids": self.failed_ids(),
        }


def evaluate_live_readiness(
    *,
    env_name: str,
    orphan_cnt: int,
    dup_cids: int,
    closed_demo_trades: int,
    min_demo_trades: int,
    backup_cnt: int,
    upcoming_events: int,
    oauth_days_remaining: float | None,
    fred_active: bool,
    wfe_val: float,
    calibrated: bool,
    rss_mb: float,
    shadow_soak_weeks: float = 0.0,
    min_shadow_soak_weeks: int = 8,
    shadow_pf: float | None = None,
    shadow_expectancy_r: float | None = None,
) -> ReadinessGateResult:
    """Evaluate all graduation gates.

    In DEMO/SHADOW/BACKTEST, `allowed=True` so testing & shadow soak can run.
    In LIVE, `allowed` is True ONLY when EVERY graduation gate passes.
    """
    env_u = (env_name or "DEMO").upper()
    soak_ok = shadow_soak_weeks >= float(min_shadow_soak_weeks)
    if shadow_pf is not None:
        soak_ok = soak_ok and shadow_pf >= 1.20
    if shadow_expectancy_r is not None:
        soak_ok = soak_ok and shadow_expectancy_r > 0.0

    soak_detail = f"{shadow_soak_weeks:.1f}/{min_shadow_soak_weeks}w"
    if shadow_pf is not None:
        soak_detail += f", PF={shadow_pf:.2f}"
    if shadow_expectancy_r is not None:
        soak_detail += f", E={shadow_expectancy_r:+.2f}R"

    gates: list[dict[str, Any]] = [
        {
            "id": "reconciliation_clean",
            "label": "0 Orphans & 0 Dup CIDs",
            "passed": orphan_cnt == 0 and dup_cids == 0,
            "detail": f"orphans={orphan_cnt}, dups={dup_cids}",
        },
        {
            "id": "oauth_healthy",
            "label": "cTrader OAuth >= 5 days",
            "passed": oauth_days_remaining is not None and oauth_days_remaining >= 5.0,
            "detail": f"{oauth_days_remaining:.1f}d" if oauth_days_remaining is not None else "N/A",
        },
        {
            "id": "fred_and_news_active",
            "label": "FRED & Economic Calendar Active",
            "passed": fred_active and upcoming_events > 0,
            "detail": f"FRED={fred_active}, events={upcoming_events}",
        },
        {
            "id": "unified_calibrated",
            "label": "Strategy Validated (WFE >= 0.40)",
            "passed": calibrated and wfe_val >= 0.40,
            "detail": f"WFE={wfe_val:.2f}" if calibrated else "Not run",
        },
        {
            "id": "nightly_backup_verified",
            "label": "Nightly SQLite Backup Verified",
            "passed": backup_cnt >= 1,
            "detail": f"{backup_cnt} backups",
        },
        {
            "id": "memory_budget_ok",
            "label": "2GB VPS RAM < 650 MB",
            "passed": rss_mb < 650.0,
            "detail": f"{rss_mb} MB",
        },
        {
            "id": "demo_trades_gate",
            "label": f"Demo Trades >= {min_demo_trades}",
            "passed": closed_demo_trades >= min_demo_trades,
            "detail": f"{closed_demo_trades}/{min_demo_trades}",
        },
        {
            "id": "shadow_soak_gate",
            "label": f"Shadow/Demo Soak >= {min_shadow_soak_weeks} weeks",
            "passed": soak_ok,
            "detail": soak_detail,
        },
    ]

    passed_count = sum(1 for g in gates if g["passed"])
    ready = all(g["passed"] for g in gates)
    allowed = ready if env_u == "LIVE" else True
    return ReadinessGateResult(
        env_name=env_u,
        ready_for_micro_live=ready,
        allowed=allowed,
        passed_count=passed_count,
        total_gates=len(gates),
        gates=gates,
    )
