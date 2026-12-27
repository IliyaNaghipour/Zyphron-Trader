"""Online adaptive mistake learner & Page-Hinkley edge-decay monitor (zero external AI)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.derisking_drift import PageHinkleyDown

DEFAULT_MODULES: tuple[str, ...] = (
    "SMC_STRUCTURE",
    "LIQUIDITY_SWEEP",
    "TREND_MOMENTUM",
    "MEAN_REVERSION",
    "SESSION_BREAKOUT",
    "MACRO_BIAS",
)
IGNORED_SESSIONS: frozenset[str] = frozenset({"OFF", "NONE", "UNKNOWN", ""})


@dataclass(slots=True)
class StrategyHealthReport:
    strategy_id: str
    trades: int
    mean_r: float
    drift_status: str  # OK | WARNING | DEMOTE_TO_SHADOW
    worst_session: str | None
    worst_regime: str | None
    lessons: list[str] = field(default_factory=list)


class OnlineAdaptiveLearner:
    """Tracks live/shadow outcomes per strategy, detects edge decay, and extracts mistake rules."""

    def __init__(self, ph_delta: float = 0.05, ph_threshold: float = 3.5) -> None:
        self._ph: dict[str, PageHinkleyDown] = {}
        self._outcomes: dict[str, list[tuple[int, str, str, float, float]]] = {}
        self._module_r: dict[str, list[float]] = {m: [] for m in DEFAULT_MODULES}
        self._ph_delta = ph_delta
        self._ph_threshold = ph_threshold

    def record_module_outcomes(self, modules: list[str], r_multiple: float) -> dict[str, float]:
        for mod in modules:
            if mod in self._module_r:
                arr = self._module_r[mod]
                arr.append(float(r_multiple))
                if len(arr) > 200:
                    del arr[:-200]
        return self.get_module_multipliers()

    def get_module_multipliers(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for mod, arr in self._module_r.items():
            if len(arr) < 5:
                out[mod] = 1.0
                continue
            mean_r = sum(arr[-30:]) / min(30, len(arr))
            mult = 1.0 + max(-0.5, min(0.3, mean_r * 0.25))
            out[mod] = round(max(0.5, min(1.3, mult)), 3)
        return out

    def get_module_stats(self) -> list[dict[str, Any]]:
        mults = self.get_module_multipliers()
        out: list[dict[str, Any]] = []
        for mod in DEFAULT_MODULES:
            arr = self._module_r.get(mod, [])
            wins = sum(1 for r in arr if r > 0)
            out.append({
                "module": mod,
                "trades": len(arr),
                "win_rate_pct": round((wins / len(arr)) * 100.0, 1) if arr else 0.0,
                "mean_r": round(sum(arr) / len(arr), 3) if arr else 0.0,
                "multiplier": mults.get(mod, 1.0),
            })
        return out

    def export_state(self) -> dict[str, Any]:
        return {
            "outcomes": {k: v[-200:] for k, v in self._outcomes.items()},
            "module_r": {k: v[-200:] for k, v in self._module_r.items()},
        }

    def load_state(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        outcomes = data.get("outcomes")
        if isinstance(outcomes, dict):
            for k, v in outcomes.items():
                if isinstance(v, list):
                    self._outcomes[str(k)] = [
                        tuple(x)
                        for x in v
                        if isinstance(x, (list, tuple))
                        and len(x) == 5
                        and str(x[1]).strip().upper() not in IGNORED_SESSIONS
                    ]  # type: ignore[misc]
        mod_r = data.get("module_r")
        if isinstance(mod_r, dict):
            for m, arr in mod_r.items():
                if m in self._module_r and isinstance(arr, list):
                    self._module_r[m] = [float(x) for x in arr[-200:]]

    def _build_health_report(
        self,
        strategy_id: str,
        hist: list[tuple[int, str, str, float, float]],
        drifted: bool = False,
    ) -> StrategyHealthReport:
        if not hist:
            return StrategyHealthReport(
                strategy_id=strategy_id,
                trades=0,
                mean_r=0.0,
                drift_status="OK",
                worst_session=None,
                worst_regime=None,
                lessons=[],
            )
        mean_r = sum(x[4] for x in hist) / len(hist)
        sess_pnl: dict[str, float] = {}
        reg_pnl: dict[str, float] = {}
        for _h, s, r, _mb, rm in hist:
            sess_pnl[s] = sess_pnl.get(s, 0.0) + rm
            reg_pnl[r] = reg_pnl.get(r, 0.0) + rm

        worst_sess = min(sess_pnl, key=lambda k: sess_pnl[k]) if sess_pnl else None
        worst_reg = min(reg_pnl, key=lambda k: reg_pnl[k]) if reg_pnl else None

        lessons: list[str] = []
        if worst_sess and sess_pnl[worst_sess] < -2.0:
            lessons.append(f"Avoid {worst_sess} session (sumR={sess_pnl[worst_sess]:.1f})")
        if worst_reg and reg_pnl[worst_reg] < -2.0:
            lessons.append(f"Avoid {worst_reg} regime (sumR={reg_pnl[worst_reg]:.1f})")

        status = "OK"
        if drifted or (len(hist) >= 15 and mean_r < -0.25):
            status = "DEMOTE_TO_SHADOW"
        elif len(hist) >= 8 and mean_r < 0.0:
            status = "WARNING"

        return StrategyHealthReport(
            strategy_id=strategy_id,
            trades=len(hist),
            mean_r=round(mean_r, 3),
            drift_status=status,
            worst_session=worst_sess,
            worst_regime=worst_reg,
            lessons=lessons,
        )

    def record_outcome(
        self,
        strategy_id: str,
        utc_hour: int,
        session: str,
        regime: str,
        macro_bias: float,
        r_multiple: float,
    ) -> StrategyHealthReport:
        sess_u = (session or "").strip().upper()
        if sess_u in IGNORED_SESSIONS:
            return self._build_health_report(strategy_id, self._outcomes.get(strategy_id, []), drifted=False)
        ph = self._ph.setdefault(strategy_id, PageHinkleyDown(delta=self._ph_delta, threshold=self._ph_threshold))
        drifted = ph.update(r_multiple)
        hist = self._outcomes.setdefault(strategy_id, [])
        hist.append((utc_hour, sess_u, regime, macro_bias, r_multiple))
        return self._build_health_report(strategy_id, hist, drifted=drifted)
