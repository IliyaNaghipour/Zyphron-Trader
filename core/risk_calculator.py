"""Pure-Python Pre-Trade Risk Calculator, Symbol Metadata, FX Conversion & Portfolio Heat Preview."""
from __future__ import annotations

import math
from dataclasses import dataclass

from core.portfolio_risk import usd_directional_sign

_CRYPTO_PREFIXES: tuple[str, ...] = (
    "BTC",
    "ETH",
    "SOL",
    "PAXG",
    "BNB",
    "XRP",
    "ADA",
    "DOGE",
    "AVAX",
    "LINK",
    "LTC",
    "TON",
    "DOT",
    "SUI",
)

_CRYPTO_QUOTE_SUFFIXES: tuple[str, ...] = ("USDT", "USDC", "BUSD")

# Static fallback quote-to-USD rates when live_quotes lack a direct USD leg
_FALLBACK_QUOTE_TO_USD: dict[str, float] = {
    "USD": 1.0,
    "USDT": 1.0,
    "USDC": 1.0,
    "BUSD": 1.0,
    "EUR": 1.08,
    "GBP": 1.27,
    "AUD": 0.65,
    "NZD": 0.60,
    "JPY": 1.0 / 150.0,
    "CAD": 1.0 / 1.38,
    "CHF": 1.0 / 0.88,
    "SGD": 1.0 / 1.34,
    "HKD": 1.0 / 7.80,
    "CNH": 1.0 / 7.20,
    "CNY": 1.0 / 7.20,
    "SEK": 1.0 / 10.60,
    "NOK": 1.0 / 10.80,
    "ZAR": 1.0 / 18.00,
    "MXN": 1.0 / 20.00,
    "TRY": 1.0 / 34.00,
}


@dataclass(slots=True, frozen=True)
class SymbolMeta:
    symbol: str
    digits: int
    pip_size: float
    contract_size: float      # 100.0 XAU, 5000.0 XAG, 1.0 Crypto, 100_000.0 FX
    lot_size_cents: int       # 10_000 XAU/Crypto, 500_000 XAG, 10_000_000 FX
    is_crypto: bool


@dataclass(slots=True)
class TradePreview:
    valid: bool
    error: str | None
    symbol: str
    direction: int
    entry_price: float
    sl_price: float
    tp_price: float | None
    sl_pips: float
    tp_pips: float | None
    rr_ratio: float | None
    recommended_lots: float
    volume_cents: int
    exact_risk_usd: float
    risk_pct: float
    pip_value_per_lot: float
    fx_quote_to_acct: float
    spread_pts: float
    spread_pct_of_sl: float | None
    portfolio_heat_after_pct: float
    usd_exposure_after_pct: float
    warnings: list[str]


def is_crypto_symbol(symbol: str) -> bool:
    """Return True if symbol represents a cryptocurrency pair."""
    sym = (symbol or "").strip().upper()
    if not sym:
        return False
    if sym.endswith(_CRYPTO_QUOTE_SUFFIXES):
        return True
    return sym.startswith(_CRYPTO_PREFIXES)


_ENERGY_PREFIXES: tuple[str, ...] = ("USOIL", "UKOIL", "USCRUDE", "UKBRENT", "WTI", "BRENT", "XTI", "XBR", "NGAS", "XNG", "CL", "OIL")
_INDEX_PREFIXES: tuple[str, ...] = (
    "US30", "DJ30", "DJI", "WS30", "YM", "DJIA",
    "NAS100", "USTEC", "NDX", "NQ", "US100", "TECH100",
    "SPX500", "US500", "SP500", "SPX", "ES",
    "GER40", "GER30", "DE40", "DE30", "DAX", "FDAX",
    "UK100", "FTSE", "JP225", "JPN225", "NI225", "FRA40", "EU50", "HK50", "AUS200",
)


def classify_symbol_category(symbol: str, description: str = "") -> str:
    """Classify a broker symbol into Metals / Energy / Indices / Crypto / Forex / Other."""
    sym = (symbol or "").strip().upper()
    desc = (description or "").strip().upper()
    if is_crypto_symbol(sym):
        return "Crypto"
    if sym.startswith(("XAU", "XAG", "XPT", "XPD", "GOLD", "SILVER")):
        return "Metals"
    if any(sym.startswith(p) for p in _ENERGY_PREFIXES) or any(w in desc for w in ("CRUDE", "BRENT", "WTI", "NATURAL GAS")):
        return "Energy"
    if any(sym.startswith(p) for p in _INDEX_PREFIXES) or any(w in desc for w in ("INDEX", "NASDAQ", "DJIA", "DOW JONES", "S&P500", "DAX")):
        return "Indices"
    if len(sym) == 6 and sym.isalpha():
        return "Forex"
    return "Other"


def get_symbol_meta(symbol: str) -> SymbolMeta:
    """Return canonical digits, pip size, contract size, and lot_size_cents for a symbol."""
    sym = (symbol or "").strip().upper()
    if is_crypto_symbol(sym):
        pip_size = 1.0 if sym.startswith(("BTC", "ETH", "PAXG")) else 0.01
        return SymbolMeta(
            symbol=sym,
            digits=2,
            pip_size=pip_size,
            contract_size=1.0,
            lot_size_cents=10_000,
            is_crypto=True,
        )
    if sym.startswith(("XAU", "GOLD")):
        return SymbolMeta(
            symbol=sym,
            digits=2,
            pip_size=0.1,
            contract_size=100.0,
            lot_size_cents=10_000,
            is_crypto=False,
        )
    if sym.startswith(("XAG", "SILVER")):
        return SymbolMeta(
            symbol=sym,
            digits=3,
            pip_size=0.01,
            contract_size=5000.0,
            lot_size_cents=500_000,
            is_crypto=False,
        )
    if any(sym.startswith(p) for p in _ENERGY_PREFIXES):
        digits = 3 if sym.startswith(("NGAS", "XNG")) else 2
        pip_size = 0.001 if digits == 3 else 0.01
        return SymbolMeta(
            symbol=sym,
            digits=digits,
            pip_size=pip_size,
            contract_size=100.0,
            lot_size_cents=10_000,
            is_crypto=False,
        )
    if any(sym.startswith(p) for p in _INDEX_PREFIXES):
        return SymbolMeta(
            symbol=sym,
            digits=1,
            pip_size=1.0,
            contract_size=1.0,
            lot_size_cents=100,
            is_crypto=False,
        )
    if sym.endswith("JPY"):
        return SymbolMeta(
            symbol=sym,
            digits=3,
            pip_size=0.01,
            contract_size=100_000.0,
            lot_size_cents=10_000_000,
            is_crypto=False,
        )
    return SymbolMeta(
        symbol=sym,
        digits=5,
        pip_size=0.0001,
        contract_size=100_000.0,
        lot_size_cents=10_000_000,
        is_crypto=False,
    )


def _mid_from_quotes(
    sym: str,
    live_quotes: dict[str, tuple[float, float, int]] | None,
) -> float | None:
    if not live_quotes:
        return None
    q = live_quotes.get(sym)
    if not q or len(q) < 2:
        return None
    bid, ask = float(q[0]), float(q[1])
    if bid > 0 and ask > 0:
        return (bid + ask) * 0.5
    if bid > 0:
        return bid
    if ask > 0:
        return ask
    return None


def _split_base_quote(symbol: str) -> tuple[str, str]:
    sym = (symbol or "").strip().upper()
    for suffix in _CRYPTO_QUOTE_SUFFIXES:
        if sym.endswith(suffix) and len(sym) > len(suffix):
            return (sym[: -len(suffix)], suffix)
    if len(sym) >= 6:
        return (sym[:3], sym[3:6])
    return (sym, "USD")


def compute_fx_quote_to_acct(
    symbol: str,
    ref_price: float,
    live_quotes: dict[str, tuple[float, float, int]] | None = None,
) -> float:
    """Convert 1 unit of quote currency into account currency (USD)."""
    sym = (symbol or "").strip().upper()
    base, quote = _split_base_quote(sym)

    if quote in ("USD", "USDT", "USDC", "BUSD"):
        return 1.0

    px = float(ref_price) if (ref_price is not None and math.isfinite(ref_price) and ref_price > 0) else None
    if px is None:
        px = _mid_from_quotes(sym, live_quotes)

    if base == "USD":
        if px is not None and px > 0:
            return 1.0 / px
        return _FALLBACK_QUOTE_TO_USD.get(quote, 1.0)

    # Cross pair (neither base nor quote is USD):
    direct_q_usd = _mid_from_quotes(f"{quote}USD", live_quotes)
    if direct_q_usd is not None and direct_q_usd > 0:
        return direct_q_usd

    inv_usd_q = _mid_from_quotes(f"USD{quote}", live_quotes)
    if inv_usd_q is not None and inv_usd_q > 0:
        return 1.0 / inv_usd_q

    if px is not None and px > 0:
        base_usd = _mid_from_quotes(f"{base}USD", live_quotes)
        if base_usd is not None and base_usd > 0:
            return base_usd / px
        usd_base = _mid_from_quotes(f"USD{base}", live_quotes)
        if usd_base is not None and usd_base > 0:
            return 1.0 / (usd_base * px)

    return _FALLBACK_QUOTE_TO_USD.get(quote, 1.0)


def validate_sl_tp(
    direction: int,
    entry_price: float,
    sl_price: float | None,
    tp_price: float | None = None,
    min_dist: float = 0.0,
) -> tuple[bool, str | None]:
    """Strictly validate SL/TP sides and minimum distance against entry_price."""
    if direction not in (1, -1):
        return (False, "direction must be 1 (BUY) or -1 (SELL)")
    if entry_price is None or not math.isfinite(entry_price) or entry_price <= 0:
        return (False, "entry_price must be > 0")
    if sl_price is None or not math.isfinite(sl_price) or sl_price <= 0:
        return (False, "Stop Loss must be > 0")

    min_d = max(0.0, float(min_dist)) if math.isfinite(min_dist) else 0.0

    if direction == 1:
        if sl_price >= entry_price:
            return (False, "BUY Stop Loss must be below entry price")
        if min_d > 0.0 and (entry_price - sl_price) < min_d - 1e-12:
            return (False, f"Stop Loss distance must be >= {min_d}")
        if tp_price is not None:
            if not math.isfinite(tp_price) or tp_price <= 0:
                return (False, "Take Profit must be > 0")
            if tp_price <= entry_price:
                return (False, "BUY Take Profit must be above entry price")
            if min_d > 0.0 and (tp_price - entry_price) < min_d - 1e-12:
                return (False, f"Take Profit distance must be >= {min_d}")
    else:
        if sl_price <= entry_price:
            return (False, "SELL Stop Loss must be above entry price")
        if min_d > 0.0 and (sl_price - entry_price) < min_d - 1e-12:
            return (False, f"Stop Loss distance must be >= {min_d}")
        if tp_price is not None:
            if not math.isfinite(tp_price) or tp_price <= 0:
                return (False, "Take Profit must be > 0")
            if tp_price >= entry_price:
                return (False, "SELL Take Profit must be below entry price")
            if min_d > 0.0 and (entry_price - tp_price) < min_d - 1e-12:
                return (False, f"Take Profit distance must be >= {min_d}")

    return (True, None)


def _default_volume_bounds(meta: SymbolMeta) -> tuple[int, int, int]:
    if meta.is_crypto:
        return (1, 100, 10_000_000)
    if meta.symbol.startswith("XAU"):
        return (100, 100, 10_000_000)
    if meta.symbol.startswith("XAG"):
        return (5_000, 5_000, 50_000_000)
    return (100_000, 100_000, 100_000_000)


def compute_trade_preview(
    *,
    symbol: str,
    direction: int,
    entry_price: float,
    sl_price: float,
    tp_price: float | None = None,
    equity: float = 10_000.0,
    sizing_mode: str = "RISK_PCT",   # "RISK_PCT" | "LOTS"
    risk_pct: float = 0.5,
    lots: float | None = None,
    bid: float | None = None,
    ask: float | None = None,
    live_quotes: dict[str, tuple[float, float, int]] | None = None,
    step_volume: int | None = None,
    min_volume: int | None = None,
    max_volume: int | None = None,
    lot_size_cents: int | None = None,
    open_exposures: list[tuple[str, int, float]] | None = None,
    max_portfolio_heat_pct: float = 3.0,
    max_usd_exposure_pct: float = 2.0,
    enforce_max_single_risk_pct: float | None = None,
    max_spread_pct_of_sl: float | None = None,
    min_rr_ratio: float | None = None,
) -> TradePreview:
    """Compute exact pre-trade sizing, pip value, R:R, spread impact, heat, and warnings."""
    sym = (symbol or "").strip().upper()
    meta = get_symbol_meta(sym)
    mode = (sizing_mode or "RISK_PCT").strip().upper()

    def_step, def_min, def_max = _default_volume_bounds(meta)
    eff_step = step_volume if (step_volume is not None and step_volume > 0) else def_step
    eff_min = min_volume if (min_volume is not None and min_volume > 0) else def_min
    eff_max = max_volume if (max_volume is not None and max_volume > 0) else def_max
    if eff_max < eff_min:
        eff_max = eff_min
    eff_lot_cents = lot_size_cents if (lot_size_cents is not None and lot_size_cents > 0) else meta.lot_size_cents

    has_quote = False
    spread_pts = 0.0
    if bid is not None and ask is not None and bid > 0 and ask >= bid:
        has_quote = True
        spread_pts = float(ask) - float(bid)
    elif live_quotes and sym in live_quotes:
        q = live_quotes[sym]
        if len(q) >= 2 and q[0] > 0 and q[1] >= q[0]:
            has_quote = True
            spread_pts = float(q[1]) - float(q[0])

    exposures = open_exposures or []
    cur_heat = sum(max(0.0, float(r)) for _, _, r in exposures)
    cur_usd_net = sum(usd_directional_sign(s, d) * float(r) for s, d, r in exposures)

    fx = compute_fx_quote_to_acct(sym, entry_price, live_quotes=live_quotes)
    pip_value_per_lot = meta.pip_size * meta.contract_size * fx

    def _invalid(err: str) -> TradePreview:
        return TradePreview(
            valid=False,
            error=err,
            symbol=sym,
            direction=direction,
            entry_price=float(entry_price) if entry_price is not None else 0.0,
            sl_price=float(sl_price) if sl_price is not None else 0.0,
            tp_price=tp_price,
            sl_pips=0.0,
            tp_pips=None,
            rr_ratio=None,
            recommended_lots=0.0,
            volume_cents=0,
            exact_risk_usd=0.0,
            risk_pct=0.0,
            pip_value_per_lot=round(pip_value_per_lot, 4),
            fx_quote_to_acct=fx,
            spread_pts=round(spread_pts, meta.digits + 1),
            spread_pct_of_sl=None,
            portfolio_heat_after_pct=round(cur_heat, 4),
            usd_exposure_after_pct=round(abs(cur_usd_net), 4),
            warnings=[],
        )

    ok_sl_tp, err_sl_tp = validate_sl_tp(direction, entry_price, sl_price, tp_price)
    if not ok_sl_tp:
        return _invalid(err_sl_tp or "Invalid SL/TP")

    if equity is None or not math.isfinite(equity) or equity <= 0:
        return _invalid("equity must be > 0")
    if mode not in ("RISK_PCT", "LOTS"):
        return _invalid("sizing_mode must be 'RISK_PCT' or 'LOTS'")
    if mode == "RISK_PCT" and (risk_pct is None or not math.isfinite(risk_pct) or risk_pct <= 0):
        return _invalid("risk_pct must be > 0 in RISK_PCT mode")
    if mode == "LOTS" and (lots is None or not math.isfinite(lots) or lots <= 0):
        return _invalid("lots must be > 0 in LOTS mode")

    sl_dist = round(abs(entry_price - sl_price), max(meta.digits + 4, 8))
    if sl_dist <= 0 or not math.isfinite(fx) or fx <= 0:
        return _invalid("Stop Loss distance is too small after rounding")
    sl_pips = sl_dist / meta.pip_size
    tp_dist = round(abs(tp_price - entry_price), max(meta.digits + 4, 8)) if tp_price is not None else None
    tp_pips = (tp_dist / meta.pip_size) if tp_dist is not None else None
    rr_ratio = (tp_dist / sl_dist) if (tp_dist is not None and sl_dist > 0) else None
    spread_pct_of_sl = (spread_pts / sl_dist * 100.0) if (has_quote and sl_dist > 0) else None

    warnings: list[str] = []
    cents_per_unit = float(eff_lot_cents) / meta.contract_size

    if mode == "RISK_PCT":
        v_raw_cents = (equity * (risk_pct / 100.0)) / (sl_dist * fx) * cents_per_unit
        if v_raw_cents > float(eff_max):
            volume_cents = (eff_max // eff_step) * eff_step
            if volume_cents < eff_min:
                volume_cents = eff_min
            clamped_max = True
            clamped_min = False
        else:
            volume_cents = math.floor((v_raw_cents / eff_step) + 1e-9) * eff_step
            clamped_max = False
            if volume_cents < eff_min:
                volume_cents = eff_min
                clamped_min = True
            else:
                clamped_min = False
    else:
        assert lots is not None
        raw_cents = lots * float(eff_lot_cents)
        clamped_max = raw_cents > float(eff_max)
        clamped_min = raw_cents < float(eff_min)
        stepped = int(round(raw_cents / eff_step)) * eff_step
        volume_cents = max(eff_min, min((eff_max // eff_step) * eff_step or eff_max, stepped))

    recommended_lots = volume_cents / float(eff_lot_cents)
    exact_risk_usd = recommended_lots * meta.contract_size * sl_dist * fx
    actual_risk_pct = (exact_risk_usd / equity) * 100.0

    if clamped_min:
        warnings.append(
            f"Size below minimum; clamped to {recommended_lots:.4g} lot (risk {actual_risk_pct:.2f}%)"
        )
    if clamped_max:
        warnings.append(f"Size capped at broker max volume ({recommended_lots:.4g} lot)")

    if spread_pct_of_sl is not None and max_spread_pct_of_sl is not None and max_spread_pct_of_sl > 0:
        if spread_pct_of_sl > max_spread_pct_of_sl:
            return _invalid(
                f"SPREAD_TOO_HIGH_FOR_SL:{spread_pct_of_sl:.1f}%>{max_spread_pct_of_sl:.1f}%"
            )

    if rr_ratio is not None and min_rr_ratio is not None and min_rr_ratio > 0:
        if rr_ratio < min_rr_ratio - 1e-9:
            return _invalid(f"RR_BELOW_MINIMUM:{rr_ratio:.2f}<{min_rr_ratio:.2f}")

    if enforce_max_single_risk_pct is not None and enforce_max_single_risk_pct > 0:
        if actual_risk_pct > enforce_max_single_risk_pct + 1e-9:
            return _invalid(
                f"SINGLE_TRADE_RISK_EXCEEDS_CAP:{actual_risk_pct:.2f}%>{enforce_max_single_risk_pct:.2f}%"
                f" (min_lot={recommended_lots:.4g}, risk_usd=${exact_risk_usd:.2f})"
            )

    if spread_pct_of_sl is not None and spread_pct_of_sl > 15.0:
        warnings.append(f"High spread ({spread_pct_of_sl:.1f}% of SL distance)")

    if rr_ratio is not None and rr_ratio < 1.0:
        warnings.append(f"Low R:R ({rr_ratio:.2f} < 1.0)")

    heat_after = cur_heat + actual_risk_pct
    if heat_after > max_portfolio_heat_pct + 1e-9:
        warnings.append(
            f"Portfolio heat {heat_after:.2f}% exceeds {max_portfolio_heat_pct:.2f}% cap"
        )

    usd_after = abs(cur_usd_net + usd_directional_sign(sym, direction) * actual_risk_pct)
    if usd_after > max_usd_exposure_pct + 1e-9:
        warnings.append(
            f"Net USD exposure {usd_after:.2f}% exceeds {max_usd_exposure_pct:.2f}% cap"
        )

    return TradePreview(
        valid=True,
        error=None,
        symbol=sym,
        direction=direction,
        entry_price=float(entry_price),
        sl_price=float(sl_price),
        tp_price=float(tp_price) if tp_price is not None else None,
        sl_pips=round(sl_pips, 2),
        tp_pips=round(tp_pips, 2) if tp_pips is not None else None,
        rr_ratio=round(rr_ratio, 2) if rr_ratio is not None else None,
        recommended_lots=round(recommended_lots, 4),
        volume_cents=int(volume_cents),
        exact_risk_usd=round(exact_risk_usd, 2),
        risk_pct=round(actual_risk_pct, 4),
        pip_value_per_lot=round(pip_value_per_lot, 4),
        fx_quote_to_acct=fx,
        spread_pts=round(spread_pts, meta.digits + 1),
        spread_pct_of_sl=round(spread_pct_of_sl, 2) if spread_pct_of_sl is not None else None,
        portfolio_heat_after_pct=round(heat_after, 4),
        usd_exposure_after_pct=round(usd_after, 4),
        warnings=warnings,
    )
