from datetime import datetime, timezone

import pytest

from core.derisking_drift import DriftManager, ExecutionDriftMonitor, PageHinkleyDown, SteppedDerisker
from core.execution_fsm import ExecutionFSM, make_client_order_id
from core.microstructure import (
    check_rollover_blackout,
    check_spread_guard,
    check_triple_swap_guard,
    check_weekend_guard,
)
from core.models import Bar, FsmState, Signal
from core.portfolio_risk import (
    OpenExposure,
    PortfolioRiskManager,
    pearson_corr,
    resolve_simultaneous_conflicts,
)
from core.regime_engine import Regime, RegimeClassifier, strategy_multiplier
from core.strategies.s2_session_breakout import S2SessionBreakoutStrategy
from core.strategies.s3_mean_reversion import S3MeanReversionStrategy
from core.strategies.s4_trend_pullback import S4TrendPullbackStrategy, chandelier_stop

UTC = timezone.utc


def _ms(*a) -> int:
    return int(datetime(*a, tzinfo=UTC).timestamp() * 1000)


def test_regime_hysteresis_and_instant_blackout():
    rc = RegimeClassifier(hysteresis_bars=2)
    assert rc.current_regime == Regime.RANGING

    # 1 bar of TRENDING is not enough (2-bar hysteresis)
    s1 = rc.classify_metrics(chop_val=38.0, adx_val=30.0, ker_val=0.50, atr_pct_rank=55.0)
    assert s1.regime == Regime.RANGING
    # 2nd consecutive bar flips to TRENDING
    s2 = rc.classify_metrics(chop_val=38.0, adx_val=30.0, ker_val=0.50, atr_pct_rank=55.0)
    assert s2.regime == Regime.TRENDING
    assert strategy_multiplier(Regime.TRENDING, "S4_TREND") == 1.0
    assert strategy_multiplier(Regime.TRENDING, "S3_MR") == 0.0

    # BLACKOUT activates with 0-bar delay
    sb = rc.classify_metrics(chop_val=38.0, adx_val=30.0, ker_val=0.50, atr_pct_rank=55.0, blackout_active=True)
    assert sb.regime == Regime.BLACKOUT
    assert strategy_multiplier(Regime.BLACKOUT, "S1_SMC") == 0.0


def test_s2_asia_to_london_and_judas_filter():
    s2 = S2SessionBreakoutStrategy(symbol="XAUUSD", variants=("ASIA_TO_LONDON", "LONDON_TO_NY"), tick_size=0.01)
    # Build Asian range [2400..2410] on 2026-07-15 00:00..05:55 UTC
    assert s2.on_bar(Bar(_ms(2026, 7, 15, 1, 0), 2402, 2410, 2400, 2405, 10, "5m")) is None
    # London open (07:00 UTC in summer = 08:00 Europe/London): breakout close above 2410 + 0.21
    assert s2.on_bar(Bar(_ms(2026, 7, 15, 7, 5), 2409, 2413, 2408, 2412, 10, "5m")) is None
    # Retest to 2410.1
    assert s2.on_bar(Bar(_ms(2026, 7, 15, 7, 10), 2412, 2412, 2409.5, 2410.5, 10, "5m")) is None
    # Rejection close bullish
    sig = s2.on_bar(Bar(_ms(2026, 7, 15, 7, 15), 2410.5, 2414, 2410.2, 2413.5, 10, "5m"))
    assert sig is not None and sig.direction == 1 and sig.setup_source == "ASIAN_BO"

    # Now test Judas Swing exit on LONDON_TO_NY
    s2j = S2SessionBreakoutStrategy(symbol="XAUUSD", variants=("LONDON_TO_NY",), tick_size=0.01)
    # London range 08:00-12:00 Europe/London (07:00-11:00 UTC in summer)
    s2j.on_bar(Bar(_ms(2026, 7, 15, 8, 0), 2405, 2415, 2400, 2410, 10, "5m"))
    # NY entry window 08:00 ET = 12:00 UTC in summer: breakout above 2415
    s2j.on_bar(Bar(_ms(2026, 7, 15, 12, 5), 2414, 2418, 2413, 2417, 10, "5m"))
    # Close back inside [2400, 2415] while open_pos_dir=1 => Judas exit signal
    j_sig = s2j.on_bar(Bar(_ms(2026, 7, 15, 12, 10), 2416, 2416, 2411, 2412, 10, "5m"), open_pos_dir=1)
    assert j_sig is not None and j_sig.meta.get("judas_exit") is True


def test_s3_and_s4_constraints():
    s3 = S3MeanReversionStrategy()
    assert s3.should_time_stop(16, Regime.RANGING) is True
    assert s3.should_time_stop(3, Regime.TRENDING) is True
    assert s3.should_time_stop(5, Regime.RANGING) is False

    s4 = S4TrendPullbackStrategy()
    # Blocked in Asia in CORE_5_3
    assert s4.on_bar(Bar(_ms(2026, 7, 15, 20, 0), 2400, 2405, 2398, 2404, 10, "15m"), htf_trend=1, htf4_trend=1) is None
    assert chandelier_stop(1, [2410.0, 2420.0], [2400.0, 2405.0], atr_val=4.0, lookback=2, mult=2.5) == 2410.0


def test_portfolio_heat_usd_cap_correlation_and_conflicts():
    prm = PortfolioRiskManager(max_portfolio_heat_pct=3.0, max_symbol_heat_pct=1.5, max_usd_exposure_pct=2.0)

    # Simultaneous opposing signals -> cancel both
    s_long = Signal("S1_SMC", "XAUUSD", 1, "OB+", 2400, 2390, 2420)
    s_short = Signal("S4_TREND", "XAUUSD", -1, "TREND", 2400, 2410, 2380)
    assert resolve_simultaneous_conflicts([s_long, s_short]) == []

    # Open XAUUSD LONG 1.0% (-USD) and EURUSD LONG 1.0% (-USD) => net USD = -2.0%
    open_pos = [
        OpenExposure("XAUUSD", "S1_SMC", 1, 1.0, open_r=0.9),
        OpenExposure("EURUSD", "S4_TREND", 1, 1.0, open_r=0.2),
    ]
    # Another -USD trade (GBPUSD LONG 0.5%) breaches 2.0% USD cap
    gbp_long = Signal("S2_SESSION", "GBPUSD", 1, "LDN_BO", 1.27, 1.265, 1.28)
    dec_usd = prm.evaluate(gbp_long, 0.5, open_pos)
    assert dec_usd.approved is False and dec_usd.reason == "MAX_USD_EXPOSURE_EXCEEDED"

    # Opposite signal on XAUUSD with open_r=0.9 -> blocked + move_existing_to_be=True
    dec_opp = prm.evaluate(s_short, 0.5, open_pos)
    assert dec_opp.approved is False and dec_opp.move_existing_to_be is True

    # High correlation scaling |rho| > 0.70
    rho = pearson_corr([float(i) for i in range(60)], [float(i) * 2.0 for i in range(60)])
    assert rho > 0.99
    dec_corr = prm.evaluate(Signal("S2_SESSION", "USDJPY", 1, "LDN_BO", 150, 149, 152), 1.0, [OpenExposure("EURUSD", "S1_SMC", 1, 1.0)], corr_with_open=rho)
    assert dec_corr.approved and dec_corr.adjusted_risk_pct == 0.5


def test_microstructure_4_guards():
    assert check_spread_guard("XAUUSD", 0.60, 0.20, 10.0).allowed is False
    assert check_spread_guard("EURUSD", 0.0002, 0.00015, 0.005).allowed is True
    assert check_rollover_blackout(datetime(2026, 1, 15, 22, 0, tzinfo=UTC)).allowed is False  # 17:00 EST

    # Wednesday 16:00 ET (20:00 UTC summer) triple swap defer
    wed = datetime(2026, 7, 15, 20, 0, tzinfo=UTC)
    assert check_triple_swap_guard(wed, 1, swap_long=-10.0, swap_short=1.0, rollover_3days_weekday=2, risk_money=100.0).allowed is False
    assert check_weekend_guard(datetime(2026, 7, 17, 20, 35, tzinfo=UTC), "S2_SESSION", is_new_entry=False).action == "CLOSE_FULL"


def test_derisking_page_hinkley_and_fsm():
    dr = SteppedDerisker(max_dd_pct=8.0, max_daily_loss_pct=2.5)
    assert dr.update(3.5).risk_mult == 0.70
    assert dr.update(5.5).risk_mult == 0.40
    halt = dr.update(8.1)
    assert halt.safe_halt is True and halt.risk_mult == 0.0
    # Recovery without manual unlock stays halted
    assert dr.update(1.0, trade_clean=True).safe_halt is True
    dr.unlock_manual()
    assert dr.update(1.5, trade_clean=True).safe_halt is False

    ph = PageHinkleyDown(min_instances=30, delta=0.05, threshold=8.0)
    # 30 winning +1R trades -> no drift
    for _ in range(30):
        assert ph.update(1.0) is False
    # Structural degradation (-1R streak) triggers drift
    triggered = any(ph.update(-1.0) for _ in range(25))
    assert triggered is True

    dm = DriftManager(threshold=8.0)
    for _ in range(30):
        dm.record_trade("S2_SESSION", 1.0)
    for _ in range(25):
        dm.record_trade("S2_SESSION", -1.0)
    assert "S2_SESSION" in dm.shadow_only

    edm = ExecutionDriftMonitor(baseline_slippage=0.05, baseline_spread=0.20, window=20, mult=1.8)
    alerts = [edm.record(0.12, 0.20) for _ in range(20)]
    assert alerts[-1] is not None and "SLIPPAGE_DRIFT" in alerts[-1]

    fsm = ExecutionFSM()
    with pytest.raises(RuntimeError):
        fsm.submit_entry("P53-S1-1")
    fsm.mark_reconciled()
    cid = make_client_order_id("P53-S1-000001", "L1_TP1")
    assert len(cid) <= 50
    fsm.submit_entry("P53-S1-000001")
    assert fsm.state == FsmState.ENTRY_PENDING
    fsm.on_entry_filled()
    fsm.on_tp1_filled()
    fsm.on_position_closed()
    assert fsm.state == FsmState.POSITION_CLOSED
