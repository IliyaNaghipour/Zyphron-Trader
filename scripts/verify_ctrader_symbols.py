"""WO-05: cTrader Demo symbol contract & volume scaling auditor (ProtoOASymbolByIdReq / ProtoOAAssetListReq)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brokers.ctrader_scaling import calc_protocol_volume_cents, split_two_legs

WATCHLIST_SYMBOLS = ("XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "USDJPY")


def audit_symbol_specs(
    specs: list[dict[str, Any]],
    account_mode: str = "HEDGING",
    equity: float = 10_000.0,
    risk_pct: float = 0.005,
) -> dict[str, Any]:
    """Verify symbol contract metadata and cTrader protocol volume-cent scaling."""
    results: list[dict[str, Any]] = []
    errors: list[str] = []

    for s in specs:
        name = str(s.get("symbolName") or s.get("name") or "")
        digits = int(s.get("digits", 2))
        pip_pos = int(s.get("pipPosition", 1))
        lot_size = int(s.get("lotSize", 10_000))
        min_vol = int(s.get("minVolume", 100))
        step_vol = int(s.get("stepVolume", 100))
        max_vol = int(s.get("maxVolume", 10_000_000))

        sl_dist = 10.0 if name.startswith("XAU") else (0.5 if name.startswith("XAG") else (0.5 if "JPY" in name else 0.003))
        vol_cents = calc_protocol_volume_cents(
            equity=equity,
            risk_pct=risk_pct,
            sl_dist=sl_dist,
            fx_quote_to_acct=1.0,
            step_volume=step_vol,
            min_volume=min_vol,
            max_volume=max_vol,
        )
        leg1, leg2 = split_two_legs(vol_cents, step_vol, min_vol)

        if step_vol <= 0 or min_vol <= 0 or max_vol < min_vol:
            errors.append(f"{name}: invalid volume bounds min={min_vol} step={step_vol} max={max_vol}")
        if vol_cents > 0 and vol_cents % step_vol != 0:
            errors.append(f"{name}: vol_cents {vol_cents} not aligned to stepVolume {step_vol}")

        results.append({
            "symbol": name,
            "digits": digits,
            "pipPosition": pip_pos,
            "lotSize": lot_size,
            "minVolume": min_vol,
            "stepVolume": step_vol,
            "maxVolume": max_vol,
            "commissionType": s.get("commissionType", 1),
            "swapLong": s.get("swapLong", 0.0),
            "swapShort": s.get("swapShort", 0.0),
            "swapRollover3Days": s.get("swapRollover3Days", 3),
            "test_vol_cents": vol_cents,
            "test_legs": [leg1, leg2],
        })

    return {
        "account_mode": account_mode,
        "symbols_audited": len(results),
        "results": results,
        "errors": errors,
        "ok": len(errors) == 0 and len(results) > 0,
    }


def _default_dry_run_specs() -> list[dict[str, Any]]:
    return [
        {"symbolName": "XAUUSD", "digits": 2, "pipPosition": 1, "lotSize": 10000, "minVolume": 100, "stepVolume": 100, "maxVolume": 10000000, "commissionType": 1, "swapLong": -12.5, "swapShort": 3.2, "swapRollover3Days": 3},
        {"symbolName": "XAGUSD", "digits": 3, "pipPosition": 2, "lotSize": 500000, "minVolume": 1000, "stepVolume": 1000, "maxVolume": 50000000, "commissionType": 1, "swapLong": -4.1, "swapShort": 0.8, "swapRollover3Days": 3},
        {"symbolName": "EURUSD", "digits": 5, "pipPosition": 4, "lotSize": 100000, "minVolume": 1000, "stepVolume": 1000, "maxVolume": 100000000, "commissionType": 1, "swapLong": -6.2, "swapShort": 2.1, "swapRollover3Days": 3},
        {"symbolName": "GBPUSD", "digits": 5, "pipPosition": 4, "lotSize": 100000, "minVolume": 1000, "stepVolume": 1000, "maxVolume": 100000000, "commissionType": 1, "swapLong": -5.4, "swapShort": 1.6, "swapRollover3Days": 3},
        {"symbolName": "USDJPY", "digits": 3, "pipPosition": 2, "lotSize": 100000, "minVolume": 1000, "stepVolume": 1000, "maxVolume": 100000000, "commissionType": 1, "swapLong": 4.8, "swapShort": -10.5, "swapRollover3Days": 3},
    ]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Verify cTrader Demo symbol contracts")
    p.add_argument("--dry-run", action="store_true", help="Audit reference specs without connecting to demo.ctraderapi.com")
    p.add_argument("--specs-json", default="", help="Optional path to exported ProtoOASymbol JSON array")
    p.add_argument("--account-mode", default="HEDGING")
    args = p.parse_args(argv)

    if args.specs_json:
        specs = json.loads(Path(args.specs_json).read_text(encoding="utf-8"))
    elif args.dry_run:
        specs = _default_dry_run_specs()
    else:
        raise RuntimeError("Live cTrader Demo connection requires approved CTRADER_CLIENT_ID/SECRET; pass --dry-run or --specs-json offline.")

    report = audit_symbol_specs(specs, account_mode=args.account_mode)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
