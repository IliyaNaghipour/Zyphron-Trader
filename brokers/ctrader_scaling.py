"""Pure Protobuf scaling, volume, SL/TP, and trendbar chunking math (Runbook §6.2)."""
from __future__ import annotations

import math

from core.models import Bar

PRICE_SCALE = 100_000.0
MAX_TRENDBAR_WINDOW_MS = 604_800_000  # 7 days in milliseconds


def scale_spot_price(raw_int: int, digits: int) -> float:
    """Scale raw cTrader integer price (1e5) and round to symbol digits."""
    return round(raw_int / PRICE_SCALE, digits)


def decode_trendbar(
    low_raw: int,
    delta_open: int,
    delta_high: int,
    delta_low: int,
    delta_close: int,
    utc_timestamp_in_minutes: int,
    volume: int,
    digits: int,
    tf: str,
) -> Bar:
    """Decode ProtoOATrendbar relative deltas into a Bar."""
    base_low = low_raw + delta_low
    low = scale_spot_price(base_low, digits)
    open_p = scale_spot_price(base_low + delta_open, digits)
    high = scale_spot_price(base_low + delta_high, digits)
    close = scale_spot_price(base_low + delta_close, digits)
    ts_ms = int(utc_timestamp_in_minutes) * 60_000
    return Bar(
        ts_ms=ts_ms,
        open=open_p,
        high=high,
        low=low,
        close=close,
        volume=float(volume),
        tf=tf,
    )


def scale_money(raw_int: int, money_digits: int) -> float:
    """Scale monetary integers by 10**money_digits."""
    if money_digits < 0:
        raise ValueError(f"money_digits must be >= 0, got {money_digits}")
    return float(raw_int) / float(10**money_digits)


def scale_commission(raw_rate: int, commission_type: int) -> float:
    """Scale ProtoOASymbol.preciseTradingCommissionRate by commissionType.

    1=UsdPerMillionUsd, 2=UsdPerLot, 4=QuoteCcyPerLot -> / 1e8
    3=PercentageOfValue -> / 1e5
    """
    if commission_type in (1, 2, 4):
        return float(raw_rate) / 1e8
    if commission_type == 3:
        return float(raw_rate) / 1e5
    raise ValueError(f"Unknown cTrader commissionType: {commission_type}")


def scale_min_commission(precise_min_commission: int) -> float:
    """Scale ProtoOASymbol.preciseMinCommission (/ 1e8)."""
    return float(precise_min_commission) / 1e8


def calc_protocol_volume_cents(
    equity: float,
    risk_pct: float,
    sl_dist: float,
    fx_quote_to_acct: float,
    step_volume: int,
    min_volume: int,
    max_volume: int,
    margin_max_cents: int | None = None,
    cents_per_unit: float = 100.0,
) -> int:
    """Compute protocol volume in cents (0.01 unit by default, or 10_000 for crypto) floored to step_volume."""
    if (
        equity <= 0
        or risk_pct <= 0
        or sl_dist <= 0
        or fx_quote_to_acct <= 0
        or step_volume <= 0
        or cents_per_unit <= 0
    ):
        raise ValueError(
            "equity, risk_pct, sl_dist, fx_quote_to_acct, step_volume, and cents_per_unit must be > 0"
        )
    v_raw_cents = (equity * risk_pct) / (sl_dist * fx_quote_to_acct) * cents_per_unit
    caps: list[float] = [v_raw_cents, float(max_volume)]
    if margin_max_cents is not None:
        caps.append(float(margin_max_cents))
    v_protocol = math.floor((min(caps) / step_volume) + 1e-9) * step_volume
    if v_protocol < min_volume:
        return 0
    return v_protocol


def split_two_legs(total_vol_cents: int, step_volume: int, min_volume: int) -> tuple[int, int]:
    """Split protocol volume 50/50 aligned to step_volume; fallback to single leg if below min_volume."""
    if step_volume <= 0 or total_vol_cents <= 0:
        return (0, 0)
    leg1 = (total_vol_cents // (2 * step_volume)) * step_volume
    leg2 = total_vol_cents - leg1
    if leg1 < min_volume or leg2 < min_volume:
        return (total_vol_cents, 0) if total_vol_cents >= min_volume else (0, 0)
    return (leg1, leg2)


def calc_relative_sl_tp(sl_dist: float, tp_dist: float | None = None) -> tuple[int, int | None]:
    """Convert price distances to relativeStopLoss / relativeTakeProfit (1e5 integer scale)."""
    rel_sl = round(abs(sl_dist) * PRICE_SCALE)
    rel_tp = round(abs(tp_dist) * PRICE_SCALE) if tp_dist is not None else None
    return (rel_sl, rel_tp)


def chunk_trendbar_range(
    from_ms: int,
    to_ms: int,
    max_window_ms: int = MAX_TRENDBAR_WINDOW_MS,
) -> list[tuple[int, int]]:
    """Split [from_ms, to_ms] into non-overlapping chunks each <= max_window_ms (7 days)."""
    if max_window_ms <= 0:
        raise ValueError("max_window_ms must be > 0")
    if to_ms <= from_ms:
        return []
    chunks: list[tuple[int, int]] = []
    cur = from_ms
    while cur < to_ms:
        nxt = min(cur + max_window_ms, to_ms)
        chunks.append((cur, nxt))
        cur = nxt
    return chunks
