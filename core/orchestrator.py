"""Zyphron 3.5 Unified 6-Module Zero-Contradiction Orchestrator (pure Python, zero forbidden deps).

Authority Hierarchy (strict, unbreakable):
  KillSwitch / PropGuard
    > SyncSupervisor (Reconciliation & Market-Open Gate)
    > NewsMacroGuardian (Tier-1/2 Calendar & Surprise Shock Hard Veto)
    > CapitalRouter ($20..$100k+ Safe Sizing, PAXG/Cent/SniperLimit)
    > DecisionArbiter (Cross-TF Anti-Hedge, USD Bucket & Portfolio Heat Cap <= 2.5%, HTF>LTF Priority)
    > PredictiveMetaAnalyst (Heatmap / MetaVeto when model_ready=True)
    > QuantMathEngine (Regime-Exclusive Strategy Routing)
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Sequence

from core.capital_router import route_capital_for_trade
from core.portfolio_risk import usd_directional_sign
from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.range_sweep_strategy import RangeSweepStrategy
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.swing_strategy import StructuralSwingStrategy
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from fundamental.macro_scorer import evaluate_news_guard

TF_PRIORITY: dict[str, int] = {
    "1M": 90,
    "1W": 80,
    "1D": 70,
    "4H": 60,
    "1H": 50,
    "30m": 40,
    "15m": 30,
    "5m": 20,
    "1m": 10,
}


@dataclass(slots=True, frozen=True)
class MarketCycleSnapshot:
    cycle_id: str
    ts_ms: int
    symbol: str
    timeframe: str
    feat: QuantFeatureBar
    prev: QuantFeatureBar
    live_spread: float
    equity_usd: float
    open_positions: tuple[dict[str, Any], ...] = ()
    htf_bias_dir: int = 0
    news_events: tuple[Any, ...] = ()
    heatmap: dict[str, Any] | None = None
    reconciled: bool = True
    market_open: bool = True
    kill_switch_active: bool = False
    current_portfolio_heat_pct: float = 0.0
    leverage: float = 100.0
    free_margin: float | None = None


@dataclass(slots=True, frozen=True)
class StrategyCandidate:
    strategy_id: str
    timeframe: str
    direction: int
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: float
    tp3_price: float
    confidence: float
    regime: str
    tp_mode: str = "TP2"
    reasons: tuple[str, ...] = ()


@dataclass(slots=True, frozen=True)
class MacroGuardVerdict:
    entry_blocked: bool
    shock_blocked_dir: int
    risk_multiplier: float
    reason: str


@dataclass(slots=True, frozen=True)
class MetaPredictiveVerdict:
    vetoed: bool
    p_win: float
    lot_multiplier: float
    reason: str


@dataclass(slots=True, frozen=True)
class ApprovedTradeIntent:
    intent_id: str
    correlation_id: str
    cycle_id: str
    symbol: str
    routed_symbol: str
    timeframe: str
    strategy_id: str
    direction: int
    execution_mode: str
    lot_size: float
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: float
    tp3_price: float
    tp_mode: str
    risk_pct: float
    audit_trail: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["audit_trail"] = list(self.audit_trail)
        return d


@dataclass(slots=True, frozen=True)
class CycleDecisionReport:
    cycle_id: str
    ts_ms: int
    approved_intent: ApprovedTradeIntent | None
    candidates_count: int
    rejected_reasons: tuple[str, ...]
    module_statuses: dict[str, str]
    sync_ok: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle_id": self.cycle_id,
            "ts_ms": self.ts_ms,
            "approved_intent": self.approved_intent.to_dict() if self.approved_intent else None,
            "candidates_count": self.candidates_count,
            "rejected_reasons": list(self.rejected_reasons),
            "module_statuses": dict(self.module_statuses),
            "sync_ok": self.sync_ok,
        }


def _make_client_order_id(cycle_id: str, strategy_id: str, symbol: str, direction: int) -> str:
    raw = f"{cycle_id}:{strategy_id}:{symbol}:{direction}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    cid = f"Z35-{symbol[:6].upper()}-{digest}"
    return cid[:50]


class QuantMathEngine:
    """Module 1: Regime-exclusive multi-engine technical & mathematical evaluator."""

    def __init__(
        self,
        *,
        unified_15m: UnifiedConfluenceStrategy | None = None,
        unified_1h: UnifiedConfluenceStrategy | None = None,
        range_sweep: RangeSweepStrategy | None = None,
        swing: StructuralSwingStrategy | None = None,
        scalp: GoldScalpStrategy | None = None,
        enable_scalp_5m: bool = False,
        enable_range_sweep: bool = False,
    ) -> None:
        self.unified_15m = unified_15m or UnifiedConfluenceStrategy(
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
        )
        self.unified_1h = unified_1h or UnifiedConfluenceStrategy(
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
        )
        self.range_sweep = range_sweep or RangeSweepStrategy()
        self.swing = swing or StructuralSwingStrategy()
        self.scalp = scalp or GoldScalpStrategy()
        self.enable_scalp_5m = bool(enable_scalp_5m)
        self.enable_range_sweep = bool(enable_range_sweep)

    def evaluate(self, snap: MarketCycleSnapshot) -> list[StrategyCandidate]:
        out: list[StrategyCandidate] = []
        tf = snap.timeframe
        regime = str(snap.feat.regime or "RANGING").upper()

        if tf in ("4H", "1D"):
            ev_sw = self.swing.evaluate(snap.feat, snap.prev, timeframe=tf, symbol=snap.symbol)
            if ev_sw.direction != 0:
                out.append(
                    StrategyCandidate(
                        strategy_id=ev_sw.strategy_id,
                        timeframe=tf,
                        direction=ev_sw.direction,
                        entry_price=ev_sw.entry_price,
                        sl_price=ev_sw.sl_price,
                        tp1_price=ev_sw.tp1_price,
                        tp2_price=ev_sw.tp2_price,
                        tp3_price=ev_sw.tp3_price,
                        confidence=float(ev_sw.confidence),
                        regime=regime,
                        tp_mode="SPLIT_TP2_TP3",
                        reasons=tuple(ev_sw.reasons),
                    )
                )
            return out

        if tf == "5m":
            if self.enable_scalp_5m:
                ev_sc = self.scalp.evaluate(
                    snap.feat, snap.prev, spread_pts=snap.live_spread, timeframe=tf, symbol=snap.symbol
                )
                if ev_sc.direction != 0:
                    out.append(
                        StrategyCandidate(
                            strategy_id=ev_sc.strategy_id,
                            timeframe=tf,
                            direction=ev_sc.direction,
                            entry_price=ev_sc.entry_price,
                            sl_price=ev_sc.sl_price,
                            tp1_price=ev_sc.tp1_price,
                            tp2_price=ev_sc.tp2_price,
                            tp3_price=ev_sc.tp3_price,
                            confidence=float(ev_sc.confidence),
                            regime=regime,
                            tp_mode="TP2",
                            reasons=tuple(ev_sc.reasons),
                        )
                    )
            return out

        # 15m / 30m / 1H: Regime-exclusive routing prevents trend & range engines from contradicting each other
        strat_uni = self.unified_1h if tf == "1H" else self.unified_15m
        ev_u = strat_uni.evaluate(snap.feat, snap.prev, timeframe=tf, symbol=snap.symbol)
        if ev_u.direction != 0:
            out.append(
                StrategyCandidate(
                    strategy_id=ev_u.strategy_id,
                    timeframe=tf,
                    direction=ev_u.direction,
                    entry_price=ev_u.entry_price,
                    sl_price=ev_u.sl_price,
                    tp1_price=ev_u.tp1_price,
                    tp2_price=ev_u.tp2_price,
                    tp3_price=ev_u.tp3_price,
                    confidence=float(ev_u.confluence_score),
                    regime=regime,
                    tp_mode="TP3" if tf == "1H" else "SPLIT_TP2_TP3",
                    reasons=tuple(ev_u.reasons),
                )
            )
        elif self.enable_range_sweep and regime in ("RANGING", "QUIET"):
            ev_r = self.range_sweep.evaluate(snap.feat, snap.prev, timeframe=tf, symbol=snap.symbol)
            if ev_r.direction != 0:
                out.append(
                    StrategyCandidate(
                        strategy_id=ev_r.strategy_id,
                        timeframe=tf,
                        direction=ev_r.direction,
                        entry_price=ev_r.entry_price,
                        sl_price=ev_r.sl_price,
                        tp1_price=ev_r.tp1_price,
                        tp2_price=ev_r.tp2_price,
                        tp3_price=ev_r.tp3_price,
                        confidence=float(ev_r.confidence),
                        regime=regime,
                        tp_mode="TP2",
                        reasons=tuple(ev_r.reasons),
                    )
                )
        return out


class NewsMacroGuardian:
    """Module 2: Point-in-time Economic Calendar & Surprise Shock Hard Veto."""

    def evaluate(self, snap: MarketCycleSnapshot) -> MacroGuardVerdict:
        if not snap.news_events:
            return MacroGuardVerdict(entry_blocked=False, shock_blocked_dir=0, risk_multiplier=1.0, reason="CLEAR")
        cur_sec = int(snap.ts_ms // 1000)
        state = evaluate_news_guard(snap.symbol, cur_sec, list(snap.news_events))
        if state.entry_blocked:
            return MacroGuardVerdict(
                entry_blocked=True,
                shock_blocked_dir=int(state.shock_blocked_dir or 0),
                risk_multiplier=0.0,
                reason=state.reason or "NEWS_BLOCKED",
            )
        if state.post_news_shock:
            return MacroGuardVerdict(
                entry_blocked=False,
                shock_blocked_dir=int(state.shock_blocked_dir or 0),
                risk_multiplier=0.75,
                reason="POST_NEWS_SHOCK_GUARD",
            )
        return MacroGuardVerdict(entry_blocked=False, shock_blocked_dir=0, risk_multiplier=1.0, reason="CLEAR")


class PredictiveMetaAnalyst:
    """Module 3: Calibrated Predictive Heatmap & MetaVeto adapter (passive when not model_ready)."""

    def __init__(self, *, enable_active_veto: bool = False, min_p_win: float = 0.45) -> None:
        self.enable_active_veto = bool(enable_active_veto)
        self.min_p_win = float(min_p_win)

    def evaluate(self, snap: MarketCycleSnapshot, cand: StrategyCandidate) -> MetaPredictiveVerdict:
        hm = snap.heatmap
        if not hm or not bool(hm.get("model_ready", False)):
            return MetaPredictiveVerdict(vetoed=False, p_win=0.5, lot_multiplier=1.0, reason="SHADOW_PASSTHROUGH")
        probs = hm.get("probabilities") or {}
        p_win = float(probs.get("bull", 0.5)) if cand.direction == 1 else float(probs.get("bear", 0.5))
        if self.enable_active_veto and p_win < self.min_p_win:
            return MetaPredictiveVerdict(
                vetoed=True, p_win=round(p_win, 4), lot_multiplier=0.0, reason=f"META_VETO_LOW_PROB:{p_win:.2f}"
            )
        lot_mult = 1.0 if p_win >= 0.55 else 0.85
        return MetaPredictiveVerdict(vetoed=False, p_win=round(p_win, 4), lot_multiplier=lot_mult, reason="OK")


class DecisionArbiter:
    """Module 4: Single authoritative conflict resolver (Anti-Hedge, Heat Cap, HTF>LTF, CapitalRouter)."""

    def __init__(
        self,
        *,
        max_portfolio_heat_pct: float = 2.5,
        broker_supports_paxg: bool = False,
        broker_supports_cent: bool = True,
        allow_sniper_limit: bool = True,
    ) -> None:
        self.max_portfolio_heat_pct = float(max_portfolio_heat_pct)
        self.broker_supports_paxg = bool(broker_supports_paxg)
        self.broker_supports_cent = bool(broker_supports_cent)
        self.allow_sniper_limit = bool(allow_sniper_limit)

    def _has_hedge_conflict(self, sym: str, direction: int, open_positions: Sequence[dict[str, Any]]) -> str | None:
        sym_u = sym.upper()
        new_usd_sign = usd_directional_sign(sym_u, direction)
        for pos in open_positions:
            p_sym = str(pos.get("symbol") or "").upper()
            p_dir = int(pos.get("direction") or (1 if str(pos.get("side") or "").upper() in ("BUY", "LONG") else -1))
            if p_sym == sym_u and p_dir == -direction:
                return f"ANTI_HEDGE_SAME_SYMBOL:{p_sym}"
            if p_sym != sym_u and new_usd_sign != 0:
                p_usd = usd_directional_sign(p_sym, p_dir)
                if p_usd == -new_usd_sign:
                    return f"ANTI_HEDGE_USD_BUCKET:{p_sym}"
        return None

    def resolve(
        self,
        snap: MarketCycleSnapshot,
        candidates: list[StrategyCandidate],
        macro: MacroGuardVerdict,
        meta_fn,
    ) -> tuple[ApprovedTradeIntent | None, list[str]]:
        rejected: list[str] = []
        if macro.entry_blocked:
            return None, [f"MACRO_HARD_VETO:{macro.reason}"]
        if not candidates:
            return None, ["NO_CANDIDATES"]

        # Rank by HTF priority first, then confidence (+15% HTF Resonance Boost when aligned)
        def _rank_key(c: StrategyCandidate) -> tuple[int, float]:
            boost = 15.0 if (snap.htf_bias_dir != 0 and snap.htf_bias_dir == c.direction) else 0.0
            return (TF_PRIORITY.get(c.timeframe, 0), c.confidence + boost)

        for cand in sorted(candidates, key=_rank_key, reverse=True):
            audit: list[str] = [f"SRC={cand.strategy_id}@{cand.timeframe}", f"REGIME={cand.regime}"]
            if macro.shock_blocked_dir == cand.direction:
                rejected.append(f"{cand.strategy_id}:NEWS_SHOCK_BLOCKED_DIR")
                continue
            hedge_err = self._has_hedge_conflict(snap.symbol, cand.direction, snap.open_positions)
            if hedge_err:
                rejected.append(f"{cand.strategy_id}:{hedge_err}")
                continue
            meta_v: MetaPredictiveVerdict = meta_fn(snap, cand)
            if meta_v.vetoed:
                rejected.append(f"{cand.strategy_id}:{meta_v.reason}")
                continue
            audit.append(f"META={meta_v.reason}(p={meta_v.p_win:.2f})")

            sl_dist = abs(cand.entry_price - cand.sl_price)
            route = route_capital_for_trade(
                equity_usd=snap.equity_usd,
                symbol=snap.symbol,
                sl_dist=sl_dist,
                base_risk_pct=1.0 * macro.risk_multiplier * meta_v.lot_multiplier,
                entry_price=cand.entry_price,
                leverage=snap.leverage,
                free_margin=snap.free_margin,
                broker_supports_paxg=self.broker_supports_paxg,
                broker_supports_cent=self.broker_supports_cent,
                allow_sniper_limit=self.allow_sniper_limit,
            )
            if not route.allowed:
                alt_txt = ",".join(route.alternatives)
                rejected.append(f"{cand.strategy_id}:{route.reason}(alts={alt_txt})")
                continue
            if len(snap.open_positions) >= route.max_concurrent:
                rejected.append(f"{cand.strategy_id}:MAX_CONCURRENT_REACHED:{route.max_concurrent}")
                continue
            heat_cap = min(self.max_portfolio_heat_pct, route.portfolio_heat_cap_pct)
            if snap.current_portfolio_heat_pct + route.est_risk_pct > heat_cap + 1e-6:
                rejected.append(
                    f"{cand.strategy_id}:PORTFOLIO_HEAT_CAP:{snap.current_portfolio_heat_pct + route.est_risk_pct:.2f}%>{heat_cap:.2f}%"
                )
                continue

            entry_px = cand.entry_price
            sl_px = cand.sl_price
            tp1_px, tp2_px, tp3_px = cand.tp1_price, cand.tp2_price, cand.tp3_price
            if route.execution_mode == "SNIPER_LIMIT" and route.sniper_limit_offset_r > 0.0:
                shift = sl_dist * route.sniper_limit_offset_r * cand.direction
                entry_px = round(cand.entry_price - shift, 2)
                sl_px = round(entry_px - route.effective_sl_dist * cand.direction, 2)
                tp1_px = round(entry_px + route.effective_sl_dist * 1.6 * cand.direction, 2)
                tp2_px = round(entry_px + route.effective_sl_dist * 2.5 * cand.direction, 2)
                tp3_px = round(entry_px + route.effective_sl_dist * 3.4 * cand.direction, 2)
                audit.append(f"SNIPER_LIMIT_55%(sl={route.effective_sl_dist})")

            audit.append(f"ROUTE={route.tier}:{route.routed_symbol}:{route.execution_mode}:{route.lot_size}lot:{route.est_risk_pct:.2f}%")
            cid = _make_client_order_id(snap.cycle_id, cand.strategy_id, route.routed_symbol, cand.direction)
            intent = ApprovedTradeIntent(
                intent_id=cid,
                correlation_id=f"corr-{snap.cycle_id}",
                cycle_id=snap.cycle_id,
                symbol=snap.symbol.upper(),
                routed_symbol=route.routed_symbol,
                timeframe=cand.timeframe,
                strategy_id=cand.strategy_id,
                direction=cand.direction,
                execution_mode=route.execution_mode,
                lot_size=route.lot_size,
                entry_price=entry_px,
                sl_price=sl_px,
                tp1_price=tp1_px,
                tp2_price=tp2_px,
                tp3_price=tp3_px,
                tp_mode=route.tp_mode,
                risk_pct=route.est_risk_pct,
                audit_trail=tuple(audit),
            )
            return intent, rejected
        return None, rejected


class ExecutionBridge:
    """Module 5: Connects approved intents to ExecutionCoordinator with strict entry gating."""

    def __init__(self, coordinator: Any = None) -> None:
        self.coordinator = coordinator
        self.last_intent_id: str | None = None

    def can_submit_new_entry(self) -> tuple[bool, str]:
        if self.coordinator is not None and hasattr(self.coordinator, "can_submit_new_entry"):
            return self.coordinator.can_submit_new_entry()
        return (True, "OK")

    def mark_dispatched(self, intent: ApprovedTradeIntent) -> None:
        self.last_intent_id = intent.intent_id


class SyncSupervisor:
    """Module 6: Cycle clock, reconciliation gate, drift tracking & unified health monitor."""

    def __init__(self) -> None:
        self.cycles_run: int = 0
        self.last_cycle_id: str | None = None
        self.last_cycle_ts_ms: int = 0
        self.quarantined_strategies: set[str] = set()
        self.last_module_statuses: dict[str, str] = {
            "quant_math": "IDLE",
            "news_macro": "IDLE",
            "predictive_meta": "IDLE",
            "decision_arbiter": "IDLE",
            "execution": "IDLE",
            "sync_supervisor": "OK",
        }

    def check_entry_gates(self, snap: MarketCycleSnapshot, exec_bridge: ExecutionBridge) -> tuple[bool, str]:
        if snap.kill_switch_active:
            return (False, "KILL_SWITCH_ACTIVE")
        if not snap.reconciled:
            return (False, "NOT_RECONCILED")
        if not snap.market_open:
            return (False, "MARKET_CLOSED")
        return exec_bridge.can_submit_new_entry()

    def record_cycle(self, cycle_id: str, ts_ms: int, statuses: dict[str, str]) -> None:
        self.cycles_run += 1
        self.last_cycle_id = cycle_id
        self.last_cycle_ts_ms = int(ts_ms)
        self.last_module_statuses = dict(statuses)

    def get_sync_status(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "cycles_run": self.cycles_run,
            "last_cycle_id": self.last_cycle_id,
            "last_cycle_ts_ms": self.last_cycle_ts_ms,
            "quarantined_strategies": sorted(self.quarantined_strategies),
            "modules": dict(self.last_module_statuses),
            "updated_utc": int(time.time()),
        }


class UnifiedOrchestrator:
    """Single non-contradictory entry point coordinating all 6 Zyphron 3.5 modules."""

    def __init__(
        self,
        *,
        quant: QuantMathEngine | None = None,
        news: NewsMacroGuardian | None = None,
        meta: PredictiveMetaAnalyst | None = None,
        arbiter: DecisionArbiter | None = None,
        execution: ExecutionBridge | None = None,
        sync: SyncSupervisor | None = None,
    ) -> None:
        self.quant = quant or QuantMathEngine()
        self.news = news or NewsMacroGuardian()
        self.meta = meta or PredictiveMetaAnalyst()
        self.arbiter = arbiter or DecisionArbiter()
        self.execution = execution or ExecutionBridge()
        self.sync = sync or SyncSupervisor()

    def run_cycle(self, snap: MarketCycleSnapshot) -> CycleDecisionReport:
        statuses: dict[str, str] = {
            "quant_math": "OK",
            "news_macro": "OK",
            "predictive_meta": "SHADOW" if not self.meta.enable_active_veto else "ACTIVE",
            "decision_arbiter": "OK",
            "execution": "OK",
            "sync_supervisor": "OK",
        }
        gate_ok, gate_reason = self.sync.check_entry_gates(snap, self.execution)
        if not gate_ok:
            statuses["sync_supervisor"] = "HALTED"
            statuses["execution"] = "BLOCKED"
            self.sync.record_cycle(snap.cycle_id, snap.ts_ms, statuses)
            return CycleDecisionReport(
                cycle_id=snap.cycle_id,
                ts_ms=snap.ts_ms,
                approved_intent=None,
                candidates_count=0,
                rejected_reasons=(gate_reason,),
                module_statuses=statuses,
                sync_ok=False,
            )

        candidates = [
            c for c in self.quant.evaluate(snap) if c.strategy_id not in self.sync.quarantined_strategies
        ]
        macro = self.news.evaluate(snap)
        if macro.entry_blocked:
            statuses["news_macro"] = "VETO"
        elif macro.shock_blocked_dir != 0:
            statuses["news_macro"] = "DEGRADED"

        intent, rejected = self.arbiter.resolve(snap, candidates, macro, self.meta.evaluate)
        if intent is not None:
            self.execution.mark_dispatched(intent)
        self.sync.record_cycle(snap.cycle_id, snap.ts_ms, statuses)
        return CycleDecisionReport(
            cycle_id=snap.cycle_id,
            ts_ms=snap.ts_ms,
            approved_intent=intent,
            candidates_count=len(candidates),
            rejected_reasons=tuple(rejected),
            module_statuses=statuses,
            sync_ok=True,
        )

    def get_sync_status(self) -> dict[str, Any]:
        return self.sync.get_sync_status()
