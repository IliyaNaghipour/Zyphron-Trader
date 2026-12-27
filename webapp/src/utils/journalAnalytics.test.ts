import { describe, expect, it } from "vitest";
import { computeJournalMetrics } from "./journalAnalytics";

describe("computeJournalMetrics", () => {
  it("returns zeros on empty trade list", () => {
    const m = computeJournalMetrics([]);
    expect(m.count).toBe(0);
    expect(m.profitFactor).toBeNull();
    expect(m.maxDdUsd).toBe(0);
  });

  it("computes win rate, profit factor, expectancy, drawdown, and bins", () => {
    const m = computeJournalMetrics([
      { exec_ts_ms: 1, is_closing: 1, net_profit: 30 },
      { exec_ts_ms: 2, is_closing: 1, net_profit: -10 },
      { exec_ts_ms: 3, is_closing: 1, net_profit: -15 },
      { exec_ts_ms: 4, is_closing: 1, net_profit: 20 },
      { exec_ts_ms: 5, is_closing: 0, net_profit: -999 }, // opening leg ignored
    ]);
    expect(m.count).toBe(4);
    expect(m.wins).toBe(2);
    expect(m.losses).toBe(2);
    expect(m.winRatePct).toBe(50);
    expect(m.profitFactor).toBe(2);
    expect(m.expectancyUsd).toBe(6.25);
    expect(m.avgWinUsd).toBe(25);
    expect(m.avgLossUsd).toBe(12.5);
    expect(m.maxDdUsd).toBe(25);
    expect(m.netTotalUsd).toBe(25);
    expect(m.bins.largeWin + m.bins.smallWin).toBe(2);
  });
});
