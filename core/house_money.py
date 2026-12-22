"""Pure-Python House-Money Profit-Funded Risk Scaling Engine (zero external deps)."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(slots=True)
class HouseMoneyDecision:
    lots: float
    mode: str
    principal_floor_usd: float
    free_cushion_usd: float
    peak_cushion_usd: float
    realized_net_usd: float
    brake_active: bool
    reason: str


class HouseMoneyManager:
    """Locks principal + 50% of positive profits and scales lot size strictly from free realized profit."""

    def __init__(
        self,
        base_lot: float = 0.01,
        step_profit_usd: float = 40.0,
        max_lot: float = 0.05,
        vault_pct: float = 0.50,
        brake_drawdown_pct: float = 0.25,
        max_cushion_risk_pct: float = 0.25,
    ) -> None:
        self.base_lot = max(0.01, float(base_lot))
        self.step_profit_usd = max(5.0, float(step_profit_usd))
        self.max_lot = max(self.base_lot, float(max_lot))
        self.vault_pct = max(0.0, min(0.95, float(vault_pct)))
        self.brake_drawdown_pct = max(0.05, min(0.90, float(brake_drawdown_pct)))
        self.max_cushion_risk_pct = max(0.05, min(0.50, float(max_cushion_risk_pct)))

        self.principal_baseline_usd: float = 0.0
        self.locked_profit_usd: float = 0.0
        self.realized_net_usd: float = 0.0
        self.peak_net_profit_usd: float = 0.0
        self.peak_free_cushion_usd: float = 0.0
        self.brake_active: bool = False
        self.consecutive_wins: int = 0
        self.consecutive_losses: int = 0
        self.total_trades: int = 0

    def ensure_baseline(self, equity: float) -> None:
        if self.principal_baseline_usd <= 0 and equity > 0:
            self.principal_baseline_usd = round(float(equity), 2)

    @property
    def principal_floor_usd(self) -> float:
        return round(self.principal_baseline_usd + self.locked_profit_usd, 2)

    @property
    def free_cushion_usd(self) -> float:
        return round(max(0.0, self.realized_net_usd - self.locked_profit_usd), 2)

    def record_closed_trade(self, net_profit_usd: float) -> HouseMoneyDecision:
        net = float(net_profit_usd)
        self.total_trades += 1
        self.realized_net_usd = round(self.realized_net_usd + net, 4)

        if net > 0:
            self.consecutive_wins += 1
            self.consecutive_losses = 0
        elif net < 0:
            self.consecutive_losses += 1
            self.consecutive_wins = 0

        if self.realized_net_usd > self.peak_net_profit_usd:
            self.peak_net_profit_usd = self.realized_net_usd
            self.locked_profit_usd = round(self.peak_net_profit_usd * self.vault_pct, 4)

        cushion = self.free_cushion_usd
        if cushion > self.peak_free_cushion_usd:
            self.peak_free_cushion_usd = cushion
            if self.consecutive_losses == 0:
                self.brake_active = False
        elif self.peak_free_cushion_usd >= self.step_profit_usd:
            dd_thresh = self.peak_free_cushion_usd * (1.0 - self.brake_drawdown_pct)
            if cushion <= dd_thresh:
                self.brake_active = True

        if self.consecutive_losses >= 2:
            self.brake_active = True
        elif self.consecutive_wins >= 1 and cushion >= self.peak_free_cushion_usd * 0.90:
            self.brake_active = False

        return self.evaluate_lot(
            current_equity=max(0.0, self.principal_baseline_usd + self.realized_net_usd),
            sl_dist=5.0,
        )

    def evaluate_lot(
        self,
        current_equity: float,
        sl_dist: float,
        usd_per_point_per_lot: float = 100.0,
    ) -> HouseMoneyDecision:
        eq = float(current_equity)
        self.ensure_baseline(eq)
        floor = self.principal_floor_usd
        cushion = self.free_cushion_usd

        if self.brake_active:
            return HouseMoneyDecision(
                lots=self.base_lot,
                mode="BRAKE_ACTIVE",
                principal_floor_usd=floor,
                free_cushion_usd=cushion,
                peak_cushion_usd=round(self.peak_free_cushion_usd, 2),
                realized_net_usd=round(self.realized_net_usd, 2),
                brake_active=True,
                reason="Drawdown brake active -> base 0.01 lot",
            )

        if eq < floor or cushion < self.step_profit_usd:
            return HouseMoneyDecision(
                lots=self.base_lot,
                mode="PRINCIPAL_PROTECT",
                principal_floor_usd=floor,
                free_cushion_usd=cushion,
                peak_cushion_usd=round(self.peak_free_cushion_usd, 2),
                realized_net_usd=round(self.realized_net_usd, 2),
                brake_active=False,
                reason=f"Building cushion (${cushion:.2f}/${self.step_profit_usd:.0f})",
            )

        steps = int(math.floor(cushion / self.step_profit_usd))
        cand_lot = min(self.max_lot, round(self.base_lot + steps * 0.01, 2))

        # Extra lot risk must never exceed max_cushion_risk_pct of free profit cushion
        if sl_dist > 0 and usd_per_point_per_lot > 0:
            max_extra_risk_usd = cushion * self.max_cushion_risk_pct
            risk_per_step_usd = sl_dist * (0.01 * usd_per_point_per_lot)
            if risk_per_step_usd > 0:
                safe_extra_steps = int(math.floor(max_extra_risk_usd / risk_per_step_usd))
                cand_lot = min(cand_lot, round(self.base_lot + max(0, safe_extra_steps) * 0.01, 2))

        cand_lot = max(self.base_lot, cand_lot)
        mode = "HOUSE_MONEY_SCALING" if cand_lot > self.base_lot else "PRINCIPAL_PROTECT"
        return HouseMoneyDecision(
            lots=cand_lot,
            mode=mode,
            principal_floor_usd=floor,
            free_cushion_usd=cushion,
            peak_cushion_usd=round(self.peak_free_cushion_usd, 2),
            realized_net_usd=round(self.realized_net_usd, 2),
            brake_active=False,
            reason=f"Playing with free profit (${cushion:.2f}) -> {cand_lot:.2f} lot",
        )

    def export_state(self) -> dict[str, Any]:
        return {
            "principal_baseline_usd": round(self.principal_baseline_usd, 4),
            "locked_profit_usd": round(self.locked_profit_usd, 4),
            "realized_net_usd": round(self.realized_net_usd, 4),
            "peak_net_profit_usd": round(self.peak_net_profit_usd, 4),
            "peak_free_cushion_usd": round(self.peak_free_cushion_usd, 4),
            "brake_active": bool(self.brake_active),
            "consecutive_wins": int(self.consecutive_wins),
            "consecutive_losses": int(self.consecutive_losses),
            "total_trades": int(self.total_trades),
        }

    def load_state(self, data: dict[str, Any]) -> None:
        if not isinstance(data, dict):
            return
        self.principal_baseline_usd = float(data.get("principal_baseline_usd", self.principal_baseline_usd) or 0.0)
        self.locked_profit_usd = float(data.get("locked_profit_usd", 0.0) or 0.0)
        self.realized_net_usd = float(data.get("realized_net_usd", 0.0) or 0.0)
        self.peak_net_profit_usd = float(data.get("peak_net_profit_usd", max(0.0, self.realized_net_usd)) or 0.0)
        self.peak_free_cushion_usd = float(data.get("peak_free_cushion_usd", 0.0) or 0.0)
        self.brake_active = bool(data.get("brake_active", False))
        self.consecutive_wins = int(data.get("consecutive_wins", 0) or 0)
        self.consecutive_losses = int(data.get("consecutive_losses", 0) or 0)
        self.total_trades = int(data.get("total_trades", 0) or 0)

    def status_dict(self, current_equity: float, sl_dist: float = 5.0) -> dict[str, Any]:
        dec = self.evaluate_lot(current_equity, sl_dist)
        out = asdict(dec)
        out.update(
            {
                "base_lot": self.base_lot,
                "max_lot": self.max_lot,
                "step_profit_usd": self.step_profit_usd,
                "locked_profit_usd": round(self.locked_profit_usd, 2),
                "consecutive_wins": self.consecutive_wins,
                "consecutive_losses": self.consecutive_losses,
                "total_trades": self.total_trades,
            }
        )
        return out
