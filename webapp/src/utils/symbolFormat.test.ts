import { describe, expect, it } from "vitest";
import {
  estimateUsdPnl,
  estimateUsdRisk,
  formatLots,
  formatPrice,
  getContractMultiplier,
  getContractSize,
  getDefaultSlOffset,
  getSymbolDigits,
  isCryptoSymbol,
} from "./symbolFormat";

describe("symbolFormat", () => {
  it("classifies crypto, metals, JPY, and FX digits accurately", () => {
    expect(isCryptoSymbol("BTCUSDT")).toBe(true);
    expect(isCryptoSymbol("ETHUSDT")).toBe(true);
    expect(isCryptoSymbol("SOLUSDT")).toBe(true);
    expect(isCryptoSymbol("PAXGUSDT")).toBe(true);
    expect(isCryptoSymbol("XAUUSD")).toBe(false);
    expect(isCryptoSymbol("USDJPY")).toBe(false);

    expect(getSymbolDigits("BTCUSDT")).toBe(2);
    expect(getSymbolDigits("ETHUSDT")).toBe(2);
    expect(getSymbolDigits("SOLUSDT")).toBe(2);
    expect(getSymbolDigits("PAXGUSDT")).toBe(2);
    expect(getSymbolDigits("XAUUSD")).toBe(2);
    expect(getSymbolDigits("USDJPY")).toBe(3);
    expect(getSymbolDigits("XAGUSD")).toBe(3);
    expect(getSymbolDigits("EURUSD")).toBe(5);
    expect(formatPrice("BTCUSDT", 95123.456)).toBe("95123.46");
  });

  it("returns appropriate SL offsets for crypto, metals, JPY, and FX", () => {
    expect(getDefaultSlOffset("BTCUSDT")).toBe(500);
    expect(getDefaultSlOffset("ETHUSDT")).toBe(30);
    expect(getDefaultSlOffset("SOLUSDT")).toBe(3);
    expect(getDefaultSlOffset("PAXGUSDT")).toBe(20);
    expect(getDefaultSlOffset("XAUUSD")).toBe(10.0);
    expect(getDefaultSlOffset("XAGUSD")).toBe(0.4);
    expect(getDefaultSlOffset("USDJPY")).toBe(0.5);
    expect(getDefaultSlOffset("EURUSD")).toBe(0.002);
  });

  it("formats volume_cents to lots correctly across asset classes", () => {
    expect(formatLots("BTCUSDT", 10_000)).toBe("1.00 lot");
    expect(formatLots("BTCUSDT", 100)).toBe("0.01 lot");
    expect(formatLots("XAUUSD", 1_000)).toBe("0.10 lot");
    expect(formatLots("XAGUSD", 500_000)).toBe("1.00 lot");
    expect(formatLots("EURUSD", 100_000)).toBe("0.01 lot");
    expect(formatLots("USDJPY", 10_000_000)).toBe("1.00 lot");
  });

  it("computes contract multipliers, USD risk, and PnL for crypto and JPY pairs", () => {
    expect(getContractSize("BTCUSDT")).toBe(1.0);
    expect(getContractMultiplier("XAUUSD")).toBe(100.0);
    expect(getContractMultiplier("XAGUSD")).toBe(5000.0);
    expect(getContractMultiplier("EURUSD")).toBe(100_000.0);

    // 0.1 BTC with $500 SL -> $50 risk (not $5,000,000!)
    expect(estimateUsdRisk("BTCUSDT", 0.1, 95000, 94500)).toBeCloseTo(50, 6);
    // 0.10 XAUUSD with $10 SL -> $100 risk
    expect(estimateUsdRisk("XAUUSD", 0.1, 2650, 2640)).toBeCloseTo(100, 6);
    // 0.10 USDJPY at 150.00 with 0.50 SL -> (0.1 * 0.5 * 100_000) / 150 = $33.33
    expect(estimateUsdRisk("USDJPY", 0.1, 150.0, 149.5)).toBeCloseTo(33.3333, 3);
    // 0.10 EURUSD with 0.0020 SL -> $20 risk
    expect(estimateUsdRisk("EURUSD", 0.1, 1.085, 1.083)).toBeCloseTo(20, 6);

    // Crypto & JPY live PnL
    expect(estimateUsdPnl("ETHUSDT", 1, 1.0, 3000, 3050)).toBeCloseTo(50, 6);
    expect(estimateUsdPnl("USDJPY", 1, 0.1, 150.0, 151.5)).toBeCloseTo((1.5 * 0.1 * 100_000) / 151.5, 4);
  });
});
