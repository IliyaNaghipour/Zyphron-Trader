"""S1: PIP Core 5.2 / 5.3 SMC + 1-2-3 Strategy (Pure Python, Single Brain)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from core.analytics import (
    ClosedTradeSummary,
    DrawdownState,
    TradeStats,
    calc_position_size,
    update_drawdown,
    update_stats_on_close,
)
from core.indicators import tv_ema
from core.market_structure import MarketStructureEngine
from core.models import Bar, Signal
from core.ob_fvg_engine import OBFVGEngine
from core.patterns import FlagDetector, Pattern123Detector
from core.sessions import classify as classify_session
from core.sessions import is_trading_allowed
from core.strategies.base import BaseStrategy


@dataclass(slots=True)
class S1Config:
    mode: str = "CORE_5_3"  # CORE_5_3 | PARITY_5_2
    symbol: str = "XAUUSD"
    ema_fast_len: int = 50
    ema_slow_len: int = 200
    atr_len: int = 14
    fractal_len: int = 2
    ob_lookback: int = 20
    ob_disp_atr: float = 1.0
    ob_max_total: int = 6
    ob_max_age: int = 200
    min_ob_score: float = 55.0
    ob_only_htf: bool = True
    ob_first_touch_only: bool = False
    fvg_max_total: int = 6
    fvg_max_age: int = 200
    show_123: bool = True
    max_123_age: int = 30
    atr_buffer: float = 0.2
    tp1_rr: float = 2.0
    tp2_rr: float = 3.0
    risk_pct: float = 1.0
    htf_fallback: bool = True
    ob_include_same_bar_fvg: bool = False
    flag_trade_enabled: bool = False
    tick_size: float = 0.01


def _eval_trend(c: Optional[float], ef: Optional[float], es: Optional[float]) -> int:
    if c is None or ef is None or es is None:
        return 0
    if c > ef and ef > es:
        return 1
    if c < ef and ef < es:
        return -1
    return 0


class S1PipSmcStrategy(BaseStrategy):
    strategy_id = "S1_SMC"

    def __init__(self, cfg: Optional[S1Config] = None) -> None:
        self.cfg = cfg or S1Config()
        is_parity = self.cfg.mode == "PARITY_5_2"

        self.ms = MarketStructureEngine(
            fractal_len=self.cfg.fractal_len,
            unified_lifecycle=not is_parity,
            tick_size=self.cfg.tick_size,
        )
        self.zones = OBFVGEngine(
            ob_lookback=self.cfg.ob_lookback,
            ob_disp_atr=self.cfg.ob_disp_atr,
            ob_max_total=self.cfg.ob_max_total,
            ob_max_age=self.cfg.ob_max_age,
            min_ob_score=self.cfg.min_ob_score,
            ob_only_htf=self.cfg.ob_only_htf,
            ob_first_touch_only=self.cfg.ob_first_touch_only,
            fvg_max_total=self.cfg.fvg_max_total,
            fvg_max_age=self.cfg.fvg_max_age,
            legacy_allow_birth_bar_touch=is_parity,
            fvg_monotonic_fill=not is_parity,
            ob_include_same_bar_fvg=self.cfg.ob_include_same_bar_fvg,
        )
        self.pat123 = Pattern123Detector(
            fractal_len=self.cfg.fractal_len,
            max_age=self.cfg.max_123_age,
            mode=self.cfg.mode,
        )
        self.flag = FlagDetector(flag_trade_enabled=self.cfg.flag_trade_enabled)

        self.opens: list[float] = []
        self.highs: list[float] = []
        self.lows: list[float] = []
        self.closes: list[float] = []
        self.volumes: list[float] = []

        self.pend_active: bool = False
        self.pend_id: Optional[str] = None
        self.pend_dir: int = 0
        self.pend_sl: float = 0.0

        # O(1) incremental EMA / Wilder ATR state (exact parity with tv_ema / tv_atr)
        self._ef_sum: float = 0.0
        self._es_sum: float = 0.0
        self._tr_sum: float = 0.0
        self._ef: Optional[float] = None
        self._es: Optional[float] = None
        self._atr: Optional[float] = None
        self._prev_close: Optional[float] = None

    def on_bar(self, bar: Bar, htf_trend: int = 0, htf_ready: bool = True) -> Optional[Signal]:
        self.opens.append(bar.open)
        self.highs.append(bar.high)
        self.lows.append(bar.low)
        self.closes.append(bar.close)
        self.volumes.append(bar.volume)

        i = len(self.closes) - 1
        fl = self.cfg.ema_fast_len
        sl_len = self.cfg.ema_slow_len
        al = self.cfg.atr_len

        if i < fl:
            self._ef_sum += bar.close
            if i == fl - 1:
                self._ef = self._ef_sum / fl
        else:
            assert self._ef is not None
            alpha_f = 2.0 / (fl + 1.0)
            self._ef = alpha_f * bar.close + (1.0 - alpha_f) * self._ef

        if i < sl_len:
            self._es_sum += bar.close
            if i == sl_len - 1:
                self._es = self._es_sum / sl_len
        else:
            assert self._es is not None
            alpha_s = 2.0 / (sl_len + 1.0)
            self._es = alpha_s * bar.close + (1.0 - alpha_s) * self._es

        if self._prev_close is None:
            tr = bar.high - bar.low
        else:
            tr = max(
                bar.high - bar.low,
                abs(bar.high - self._prev_close),
                abs(bar.low - self._prev_close),
            )
        self._prev_close = bar.close

        if i < al:
            self._tr_sum += tr
            if i == al - 1:
                self._atr = self._tr_sum / al
        else:
            assert self._atr is not None
            alpha_a = 1.0 / al
            self._atr = alpha_a * tr + (1.0 - alpha_a) * self._atr

        ef = self._ef
        es = self._es
        atr_val = self._atr
        ltf_trend = _eval_trend(bar.close, ef, es)
        htf_safe = htf_trend if htf_ready else (ltf_trend if self.cfg.htf_fallback else 0)

        ts_dt = datetime.fromtimestamp(bar.ts_ms / 1000.0, tz=timezone.utc)
        sess = classify_session(ts_dt)

        st = self.ms.update(i, self.highs, self.lows, self.closes)
        zu = self.zones.update(
            i, self.opens, self.highs, self.lows, self.closes, atr_val, htf_safe, st, sess.score_bonus
        )
        p123 = self.pat123.update(i, st.ph, st.pl, bar.close) if self.cfg.show_123 else None
        _ = self.flag.update(i, self.highs, self.lows, self.closes, self.volumes, atr_val)

        if self.pend_active and ((self.pend_dir == 1 and bar.close < self.pend_sl) or (self.pend_dir == -1 and bar.close > self.pend_sl)):
            self.pend_active = False
            self.pend_id = None

        if atr_val is None or atr_val <= 0:
            return None

        if not is_trading_allowed(self.strategy_id, ts_dt, self.cfg.mode):
            return None

        sig_dir = 0
        sig_entry = bar.close
        sig_sl = 0.0
        sig_id = ""
        sig_src = ""
        sig_score: Optional[float] = None

        if (
            zu.ob_bull_touch is not None
            and zu.ob_bull_touch.score >= self.cfg.min_ob_score
            and htf_safe == 1
            and (not self.pend_active or self.pend_id != zu.ob_bull_touch.zone_id)
        ):
            sig_dir = 1
            sig_sl = zu.ob_bull_touch.bottom - atr_val * self.cfg.atr_buffer
            sig_id = zu.ob_bull_touch.zone_id
            sig_src = "OB+"
            sig_score = zu.ob_bull_touch.score
        elif (
            zu.ob_bear_touch is not None
            and zu.ob_bear_touch.score >= self.cfg.min_ob_score
            and htf_safe == -1
            and (not self.pend_active or self.pend_id != zu.ob_bear_touch.zone_id)
        ):
            sig_dir = -1
            sig_sl = zu.ob_bear_touch.top + atr_val * self.cfg.atr_buffer
            sig_id = zu.ob_bear_touch.zone_id
            sig_src = "OB-"
            sig_score = zu.ob_bear_touch.score
        elif p123 is not None and p123.bull_123 and htf_safe == 1 and p123.bp3 is not None:
            sig_dir = 1
            sig_sl = p123.bp3 - atr_val * self.cfg.atr_buffer
            sig_id = f"123B-{i}"
            sig_src = "123"
        elif p123 is not None and p123.bear_123 and htf_safe == -1 and p123.sp3 is not None:
            sig_dir = -1
            sig_sl = p123.sp3 + atr_val * self.cfg.atr_buffer
            sig_id = f"123S-{i}"
            sig_src = "123"

        if sig_dir == 0:
            return None

        risk_dist = abs(sig_entry - sig_sl)
        if risk_dist <= 0 or (sig_dir == 1 and sig_sl >= sig_entry) or (sig_dir == -1 and sig_sl <= sig_entry):
            return None

        tp1 = sig_entry + risk_dist * self.cfg.tp1_rr if sig_dir == 1 else sig_entry - risk_dist * self.cfg.tp1_rr
        tp2 = sig_entry + risk_dist * self.cfg.tp2_rr if sig_dir == 1 else sig_entry - risk_dist * self.cfg.tp2_rr

        self.pend_active = True
        self.pend_id = sig_id
        self.pend_dir = sig_dir
        self.pend_sl = sig_sl

        return Signal(
            strategy_id=self.strategy_id,
            symbol=self.cfg.symbol,
            direction=sig_dir,
            setup_source=sig_src,
            planned_entry=sig_entry,
            stop_loss=sig_sl,
            tp1_price=tp1,
            tp2_price=tp2,
            ts_ms=bar.ts_ms,
            meta={"ob_score": sig_score, "session": sess.name, "atr": atr_val},
        )


@dataclass(slots=True)
class _ActiveSimPos:
    direction: int
    setup_source: str
    entry_price: float
    stop_loss: float
    tp1_price: float
    tp2_price: float
    total_qty: float
    leg1_qty: float
    leg2_qty: float
    remaining_qty: float
    initial_risk_money: float
    gross_pl: float = 0.0
    commission: float = 0.0
    net_pl: float = 0.0
    tp1_done: bool = False
    tp2_done: bool = False
    sl_done: bool = False


@dataclass(slots=True)
class S1BacktestResult:
    mode: str
    bars_count: int
    initial_capital: float
    final_equity: float
    stats: TradeStats
    drawdown: DrawdownState
    delta_net: float
    orphan_count: int = 0
    risk_blocked_count: int = 0
    trades: list[ClosedTradeSummary] = field(default_factory=list)
    equity_curve: list[tuple[int, float]] = field(default_factory=list)
    markers: list[dict] = field(default_factory=list)
    active_ob_zones: list[dict] = field(default_factory=list)
    active_fvg_zones: list[dict] = field(default_factory=list)


def _compute_htf_series(bars_15m: list[Bar], bars_1h: Optional[list[Bar]], fast_len: int, slow_len: int) -> list[tuple[int, bool]]:
    """Precompute closed-bar-only 1H trend mapped to each 15m bar index (no lookahead)."""
    if not bars_1h:
        # Build 1H bars from 15m buckets
        buckets: dict[int, Bar] = {}
        for b in bars_15m:
            bkt = (b.ts_ms // 3_600_000) * 3_600_000
            cur = buckets.get(bkt)
            if cur is None:
                buckets[bkt] = Bar(bkt, b.open, b.high, b.low, b.close, b.volume, "1H")
            else:
                cur.high = max(cur.high, b.high)
                cur.low = min(cur.low, b.low)
                cur.close = b.close
                cur.volume += b.volume
        bars_1h = [buckets[k] for k in sorted(buckets.keys())]

    closes_1h = [b.close for b in bars_1h]
    ef_1h = tv_ema(closes_1h, fast_len)
    es_1h = tv_ema(closes_1h, slow_len)

    # 1H bar at ts_ms closes at ts_ms + 3_600_000
    closed_events: list[tuple[int, int, bool]] = []
    for idx, hb in enumerate(bars_1h):
        ready = ef_1h[idx] is not None and es_1h[idx] is not None
        tr = _eval_trend(hb.close, ef_1h[idx], es_1h[idx]) if ready else 0
        closed_events.append((hb.ts_ms + 3_600_000, tr, ready))

    out: list[tuple[int, bool]] = []
    ptr = -1
    for b in bars_15m:
        bar_close_ms = b.ts_ms + 900_000
        while ptr + 1 < len(closed_events) and closed_events[ptr + 1][0] <= bar_close_ms:
            ptr += 1
        if ptr >= 0:
            out.append((closed_events[ptr][1], closed_events[ptr][2]))
        else:
            out.append((0, False))
    return out


def _close_sim_leg(
    pos: _ActiveSimPos,
    qty_close: float,
    exit_px: float,
    point_value: float,
    commission_pct: float,
) -> float:
    gross = (
        (exit_px - pos.entry_price) * qty_close * point_value
        if pos.direction == 1
        else (pos.entry_price - exit_px) * qty_close * point_value
    )
    exit_comm = exit_px * qty_close * point_value * (commission_pct / 100.0)
    pos.gross_pl += gross
    pos.commission += exit_comm
    pos.remaining_qty = round(pos.remaining_qty - qty_close, 8)
    return gross - exit_comm


def run_s1_backtest(
    bars_15m: list[Bar],
    bars_1h: Optional[list[Bar]] = None,
    cfg: Optional[S1Config] = None,
    initial_capital: float = 10000.0,
    point_value: float = 1.0,
    tick_size: float = 0.01,
    commission_pct: float = 0.02,
    slippage_ticks: int = 2,
) -> S1BacktestResult:
    """Closed-bar simulator mirroring Pine's 2-leg TP1/TP2/SL execution and ledger reconciliation."""
    cfg = cfg or S1Config()
    strat = S1PipSmcStrategy(cfg)
    htf_map = _compute_htf_series(bars_15m, bars_1h, cfg.ema_fast_len, cfg.ema_slow_len)

    equity = initial_capital
    stats = TradeStats()
    dd = DrawdownState()
    trades: list[ClosedTradeSummary] = []
    equity_curve: list[tuple[int, float]] = []
    markers: list[dict] = []

    pending_signal: Optional[Signal] = None
    active: Optional[_ActiveSimPos] = None
    risk_blocked = 0
    slip_px = slippage_ticks * tick_size

    for idx, bar in enumerate(bars_15m):
        # 1. Fill pending market order at current bar open
        if pending_signal is not None and active is None:
            fill_px = bar.open + slip_px if pending_signal.direction == 1 else bar.open - slip_px
            sz = calc_position_size(
                direction=pending_signal.direction,
                entry_price=fill_px,
                sl_price=pending_signal.stop_loss,
                equity=equity,
                risk_pct=cfg.risk_pct,
                point_value=point_value,
                tick_size=tick_size,
            )
            if sz.ok:
                leg1 = round(sz.qty * 0.5, 8)
                leg2 = round(sz.qty - leg1, 8)
                entry_comm = fill_px * sz.qty * point_value * (commission_pct / 100.0)
                equity -= entry_comm
                active = _ActiveSimPos(
                    direction=pending_signal.direction,
                    setup_source=pending_signal.setup_source,
                    entry_price=fill_px,
                    stop_loss=pending_signal.stop_loss,
                    tp1_price=pending_signal.tp1_price,
                    tp2_price=pending_signal.tp2_price or pending_signal.tp1_price,
                    total_qty=sz.qty,
                    leg1_qty=leg1,
                    leg2_qty=leg2,
                    remaining_qty=sz.qty,
                    initial_risk_money=abs(fill_px - pending_signal.stop_loss) * sz.qty * point_value,
                    commission=entry_comm,
                )
                markers.append({
                    "time": int(bar.ts_ms // 1000),
                    "position": "belowBar" if pending_signal.direction == 1 else "aboveBar",
                    "color": "#26a69a" if pending_signal.direction == 1 else "#ef5350",
                    "shape": "arrowUp" if pending_signal.direction == 1 else "arrowDown",
                    "text": pending_signal.setup_source,
                })
            else:
                risk_blocked += 1
            pending_signal = None

        # 2. Evaluate exits on active position (conservative: SL checked before TP on same bar)
        if active is not None:
            sl_hit = (bar.low <= active.stop_loss) if active.direction == 1 else (bar.high >= active.stop_loss)
            tp1_hit = (not active.tp1_done) and (
                (bar.high >= active.tp1_price) if active.direction == 1 else (bar.low <= active.tp1_price)
            )
            tp2_hit = (bar.high >= active.tp2_price) if active.direction == 1 else (bar.low <= active.tp2_price)

            if sl_hit:
                equity += _close_sim_leg(active, active.remaining_qty, active.stop_loss, point_value, commission_pct)
                active.sl_done = True
            else:
                if tp1_hit and active.leg1_qty > 0:
                    equity += _close_sim_leg(active, active.leg1_qty, active.tp1_price, point_value, commission_pct)
                    active.tp1_done = True
                if tp2_hit and active.remaining_qty > 0:
                    equity += _close_sim_leg(active, active.remaining_qty, active.tp2_price, point_value, commission_pct)
                    active.tp2_done = True

            if active.remaining_qty <= 1e-9:
                active.net_pl = active.gross_pl - active.commission
                final_r = (active.net_pl / active.initial_risk_money) if active.initial_risk_money > 0 else None
                summary = ClosedTradeSummary(
                    direction=active.direction,
                    setup_source=active.setup_source,
                    gross_pl=active.gross_pl,
                    commission=active.commission,
                    net_pl=active.net_pl,
                    final_r=final_r,
                    tp1_executed=active.tp1_done,
                    tp2_executed=active.tp2_done,
                    sl_executed=active.sl_done,
                )
                update_stats_on_close(stats, summary)
                trades.append(summary)
                exit_tag = "SL" if active.sl_done else ("TP2" if active.tp2_done else "TP1")
                markers.append({
                    "time": int(bar.ts_ms // 1000),
                    "position": "aboveBar" if active.direction == 1 else "belowBar",
                    "color": "#ef5350" if active.sl_done else "#38bdf8",
                    "shape": "circle",
                    "text": exit_tag,
                })
                active = None

        # 3. Signal generation on closed bar
        htf_tr, htf_rdy = htf_map[idx]
        sig = strat.on_bar(bar, htf_trend=htf_tr, htf_ready=htf_rdy)
        if sig is not None and active is None and pending_signal is None:
            pending_signal = sig

        update_drawdown(dd, equity, idx)
        equity_curve.append((int(bar.ts_ms // 1000), round(equity, 2)))

    open_net = (active.gross_pl - active.commission) if active is not None else 0.0
    delta_net = abs((stats.net_profit + open_net) - (equity - initial_capital))
    last_ts = int(bars_15m[-1].ts_ms // 1000) if bars_15m else 0
    ob_out = [
        {
            "id": ob.zone.zone_id,
            "label": f"OB{'+' if ob.zone.direction == 1 else '-'} {round(ob.zone.score)}",
            "startTime": int(bars_15m[ob.zone.created_bar].ts_ms // 1000),
            "endTime": last_ts,
            "top": ob.zone.top,
            "bottom": ob.zone.bottom,
            "direction": ob.zone.direction,
            "score": round(ob.zone.score, 1),
        }
        for ob in strat.zones.ob_zones
        if ob.zone.created_bar < len(bars_15m)
    ]
    fvg_out = [
        {
            "id": fz.zone_id,
            "label": f"FVG{'+' if fz.direction == 1 else '-'}",
            "startTime": int(bars_15m[fz.created_bar].ts_ms // 1000),
            "endTime": last_ts,
            "top": fz.top,
            "bottom": fz.bottom,
            "direction": fz.direction,
        }
        for fz in strat.zones.fvg_zones
        if fz.created_bar < len(bars_15m)
    ]
    return S1BacktestResult(
        mode=cfg.mode,
        bars_count=len(bars_15m),
        initial_capital=initial_capital,
        final_equity=equity,
        stats=stats,
        drawdown=dd,
        delta_net=delta_net,
        orphan_count=0,
        risk_blocked_count=risk_blocked,
        trades=trades,
        equity_curve=equity_curve,
        markers=markers,
        active_ob_zones=ob_out,
        active_fvg_zones=fvg_out,
    )
