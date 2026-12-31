"""Online adaptive mistake learner, Active Mistake-Memory Gate & Page-Hinkley edge-decay monitor."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from core.derisking_drift import PageHinkleyDown

DEFAULT_MODULES: tuple[str, ...] = (
    "SMC_STRUCTURE",
    "LIQUIDITY_SWEEP",
    "TREND_MOMENTUM",
    "MEAN_REVERSION",
    "SESSION_BREAKOUT",
    "STRUCTURE_1234",
    "FLAG_CHANNEL",
    "SR_ZONE",
    "MACRO_BIAS",
)
IGNORED_SESSIONS: frozenset[str] = frozenset({"OFF", "NONE", "UNKNOWN", ""})


@dataclass(slots=True)
class TradeMistakeFingerprint:
    strategy_id: str
    session: str
    regime: str
    range_zone: str = "UNKNOWN"
    spread_bucket: str = "NORMAL"  # LOW | NORMAL | HIGH
    struct_leg_num: int = 0
    oil_align: int = 0  # +1 aligned, -1 opposing, 0 unavailable
    mae_r: float = 0.0
    mfe_r: float = 0.0
    r_multiple: float = 0.0
    exit_reason: str = "CLOSE"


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
    """Tracks live/shadow outcomes, prevents repeating losing mistake fingerprints & monitors edge decay."""

    def __init__(self, ph_delta: float = 0.05, ph_threshold: float = 3.5) -> None:
        self._ph: dict[str, PageHinkleyDown] = {}
        self._outcomes: dict[str, list[tuple[int, str, str, float, float]]] = {}
        self._module_r: dict[str, list[float]] = {m: [] for m in DEFAULT_MODULES}
        self._fingerprints: dict[str, list[float]] = {}
        self._excursions: list[dict[str, Any]] = []
        self._ph_delta = ph_delta
        self._ph_threshold = ph_threshold

    @staticmethod
    def fingerprint_key(
        strategy_id: str,
        session: str,
        regime: str,
        range_zone: str = "UNKNOWN",
        spread_bucket: str = "NORMAL",
    ) -> str:
        return (
            f"{(strategy_id or 'UNK').upper()}|"
            f"{(session or 'UNK').upper()}|"
            f"{(regime or 'UNK').upper()}|"
            f"{(range_zone or 'UNKNOWN').upper()}|"
            f"{(spread_bucket or 'NORMAL').upper()}"
        )

    def record_trade_fingerprint(self, fp: TradeMistakeFingerprint) -> dict[str, Any]:
        """Store full post-trade mistake fingerprint so repeating bad setups get throttled or blocked."""
        key = self.fingerprint_key(fp.strategy_id, fp.session, fp.regime, fp.range_zone, fp.spread_bucket)
        arr = self._fingerprints.setdefault(key, [])
        arr.append(round(float(fp.r_multiple), 4))
        if len(arr) > 40:
            del arr[:-40]

        self._excursions.append({
            "key": key,
            "strategy_id": fp.strategy_id,
            "mae_r": round(float(fp.mae_r), 3),
            "mfe_r": round(float(fp.mfe_r), 3),
            "r": round(float(fp.r_multiple), 3),
            "exit_reason": fp.exit_reason,
            "oil_align": int(fp.oil_align),
        })
        if len(self._excursions) > 300:
            del self._excursions[:-300]

        allowed, mult, reason = self.check_entry_veto(
            fp.strategy_id, fp.session, fp.regime, fp.range_zone, fp.spread_bucket
        )
        return {
            "key": key,
            "samples": len(arr),
            "mean_r": round(sum(arr) / len(arr), 3),
            "allowed": allowed,
            "risk_mult": mult,
            "reason": reason,
        }

    def check_entry_veto(
        self,
        strategy_id: str,
        session: str,
        regime: str,
        range_zone: str = "UNKNOWN",
        spread_bucket: str = "NORMAL",
        *,
        min_samples: int = 3,
        block_mean_r: float = -0.45,
        throttle_mean_r: float = -0.15,
    ) -> tuple[bool, float, str | None]:
        """Active Mistake-Memory Gate evaluated BEFORE placing any live auto-trade."""
        key = self.fingerprint_key(strategy_id, session, regime, range_zone, spread_bucket)
        arr = self._fingerprints.get(key)
        if not arr or len(arr) < min_samples:
            # Broad fallback across strategy|session|regime (ignores range_zone/spread)
            prefix = f"{(strategy_id or 'UNK').upper()}|{(session or 'UNK').upper()}|{(regime or 'UNK').upper()}|"
            broad_vals: list[float] = []
            for k, vals in self._fingerprints.items():
                if k.startswith(prefix):
                    broad_vals.extend(vals[-12:])
            if len(broad_vals) >= 6:
                broad_mean = sum(broad_vals) / len(broad_vals)
                if broad_mean < block_mean_r:
                    return (
                        False,
                        0.0,
                        f"MISTAKE_MEMORY_BROAD_BLOCK:{prefix[:-1]}(n={len(broad_vals)},meanR={broad_mean:+.2f})",
                    )
                if broad_mean < -0.20:
                    return (
                        True,
                        0.5,
                        f"MISTAKE_MEMORY_BROAD_HALF_RISK:{prefix[:-1]}(n={len(broad_vals)},meanR={broad_mean:+.2f})",
                    )
            return (True, 1.0, None)
        recent = arr[-12:]
        mean_r = sum(recent) / len(recent)
        if mean_r < block_mean_r:
            return (False, 0.0, f"MISTAKE_MEMORY_BLOCK:{key}(n={len(recent)},meanR={mean_r:+.2f})")
        if mean_r < throttle_mean_r:
            return (True, 0.5, f"MISTAKE_MEMORY_HALF_RISK:{key}(n={len(recent)},meanR={mean_r:+.2f})")
        return (True, 1.0, None)

    def reset_mistake_memory(self, key: str | None = None) -> int:
        """Reset either a single poisoned fingerprint or all mistake memory entries."""
        if key:
            existed = 1 if self._fingerprints.pop(key, None) is not None else 0
            return existed
        count = len(self._fingerprints)
        self._fingerprints.clear()
        self._excursions.clear()
        return count

    def get_mistake_insights(self) -> dict[str, Any]:
        """Return real, database-backed mistake patterns, blocked keys & MFE/MAE leak diagnostics."""
        blocked: list[dict[str, Any]] = []
        throttled: list[dict[str, Any]] = []
        lessons: list[str] = []

        for key, arr in sorted(self._fingerprints.items()):
            if len(arr) < 3:
                continue
            recent = arr[-12:]
            mean_r = sum(recent) / len(recent)
            entry = {"key": key, "trades": len(recent), "mean_r": round(mean_r, 3)}
            if mean_r < -0.45:
                blocked.append(entry)
                lessons.append(f"Blocked repeating mistake {key} (n={len(recent)}, avg={mean_r:+.2f}R)")
            elif mean_r < -0.15:
                throttled.append(entry)
                lessons.append(f"Half-risk throttle on {key} (n={len(recent)}, avg={mean_r:+.2f}R)")

        # Diagnose early-stop / gave-back-winner leak from real MFE on losing trades
        losers_with_mfe = [e for e in self._excursions if e["r"] < 0 and e["mfe_r"] >= 1.1]
        if len(losers_with_mfe) >= 3:
            avg_mfe = sum(e["mfe_r"] for e in losers_with_mfe) / len(losers_with_mfe)
            lessons.append(
                f"EARLY_EXIT_LEAK: {len(losers_with_mfe)} losing trades reached avg +{avg_mfe:.2f}R before reversing"
            )

        return {
            "total_fingerprints": len(self._fingerprints),
            "total_excursion_samples": len(self._excursions),
            "blocked_patterns": blocked,
            "throttled_patterns": throttled,
            "lessons": lessons[:12],
        }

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
            "fingerprints": {k: v[-40:] for k, v in self._fingerprints.items()},
            "excursions": self._excursions[-300:],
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
        fps = data.get("fingerprints")
        if isinstance(fps, dict):
            for k, arr in fps.items():
                if isinstance(arr, list):
                    self._fingerprints[str(k)] = [float(x) for x in arr[-40:]]
        excs = data.get("excursions")
        if isinstance(excs, list):
            self._excursions = [e for e in excs[-300:] if isinstance(e, dict)]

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
