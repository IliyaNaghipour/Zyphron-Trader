import { describe, expect, it } from "vitest";
import { alignBucketSec, applyLiveTickToBar, mergeAndDedupeBars, mergeLiveBarUpdate, normalizeChartTf, upsertClosedBar } from "./liveCandleSync";

describe("liveCandleSync", () => {
  it("normalizes timeframes and aligns all 9 timeframes consistently", () => {
    expect(normalizeChartTf("1h")).toBe("1H");
    expect(normalizeChartTf("4h")).toBe("4H");
    expect(normalizeChartTf("1d")).toBe("1D");
    expect(normalizeChartTf("1w")).toBe("1W");
    expect(normalizeChartTf("1M")).toBe("1M");

    const t = Date.UTC(2026, 11, 17, 10, 37, 45) / 1000;
    expect(alignBucketSec(t, "1m")).toBe(Date.UTC(2026, 11, 17, 10, 37, 0) / 1000);
    expect(alignBucketSec(t, "5m")).toBe(Date.UTC(2026, 11, 17, 10, 35, 0) / 1000);
    expect(alignBucketSec(t, "15m")).toBe(Date.UTC(2026, 11, 17, 10, 30, 0) / 1000);
    expect(alignBucketSec(t, "30m")).toBe(Date.UTC(2026, 11, 17, 10, 30, 0) / 1000);
    expect(alignBucketSec(t, "1H")).toBe(Date.UTC(2026, 11, 17, 10, 0, 0) / 1000);
    expect(alignBucketSec(t, "4H")).toBe(Date.UTC(2026, 11, 17, 8, 0, 0) / 1000);
    expect(alignBucketSec(t, "1D")).toBe(Date.UTC(2026, 11, 17, 0, 0, 0) / 1000);
    expect(alignBucketSec(t, "1W")).toBe(Date.UTC(2026, 11, 14, 0, 0, 0) / 1000);
    expect(alignBucketSec(t, "1M")).toBe(Date.UTC(2026, 11, 1, 0, 0, 0) / 1000);
  });

  it("prevents non-closed BID trendbar updates from reverting MID close (no green/red loop)", () => {
    const t0 = Date.UTC(2026, 11, 17, 10, 30, 0) / 1000;
    const midBar = { time: t0, open: 2650.2, high: 2650.4, low: 2650.0, close: 2650.35 };
    const bidBar = { time: t0, open: 2650.2, high: 2650.45, low: 2649.9, close: 2650.1 };

    const mergedOpen = mergeLiveBarUpdate(midBar, bidBar, false);
    expect(mergedOpen).not.toBeNull();
    // Close must remain MID (green), not flip back to BID (red)!
    expect(mergedOpen!.close).toBe(2650.35);
    expect(mergedOpen!.high).toBe(2650.45);
    expect(mergedOpen!.low).toBe(2649.9);

    // Authoritative closed bar DOES replace cleanly
    const mergedClosed = mergeLiveBarUpdate(midBar, bidBar, true);
    expect(mergedClosed!.close).toBe(2650.1);
  });

  it("distinguishes 1m from 1M and rolls over 1m buckets on 60s boundaries", () => {
    expect(normalizeChartTf("1m")).toBe("1m");
    expect(normalizeChartTf("1M")).toBe("1M");
    expect(normalizeChartTf("1m")).not.toBe(normalizeChartTf("1M"));

    const m1Start = Date.UTC(2026, 11, 17, 10, 37, 0) / 1000;
    const prev1m = { time: m1Start, open: 2650.0, high: 2650.5, low: 2649.8, close: 2650.2 };
    // Inside same minute updates existing bar
    const sameMin = applyLiveTickToBar(prev1m, 2650.9, m1Start + 42, "1m");
    expect(sameMin).not.toBeNull();
    expect(sameMin!.time).toBe(m1Start);
    expect(sameMin!.high).toBe(2650.9);
    expect(sameMin!.close).toBe(2650.9);
    // Next minute opens a fresh 1m bucket
    const nextMin = applyLiveTickToBar(sameMin!, 2651.1, m1Start + 61, "1m");
    expect(nextMin).not.toBeNull();
    expect(nextMin!.time).toBe(m1Start + 60);
    expect(nextMin!.close).toBe(2651.1);
  });

  it("updates all higher timeframes via liveTick and handles small clock skew", () => {
    const h4Start = Date.UTC(2026, 11, 17, 8, 0, 0) / 1000;
    const prev4h = { time: h4Start, open: 2640, high: 2652, low: 2638, close: 2648 };
    const tTick = Date.UTC(2026, 11, 17, 10, 12, 5) / 1000;
    const upd4h = applyLiveTickToBar(prev4h, 2655.5, tTick, "4H");
    expect(upd4h).not.toBeNull();
    expect(upd4h!.close).toBe(2655.5);
    expect(upd4h!.high).toBe(2655.5);

    // 2s skew before 15m bucket start still updates current bucket
    const m15Start = Date.UTC(2026, 11, 17, 10, 15, 0) / 1000;
    const prev15 = { time: m15Start, open: 2650, high: 2651, low: 2649, close: 2650.5 };
    const skewUpd = applyLiveTickToBar(prev15, 2651.2, m15Start - 2, "15m");
    expect(skewUpd).not.toBeNull();
    expect(skewUpd!.time).toBe(m15Start);
    expect(skewUpd!.close).toBe(2651.2);
  });

  it("normalizes, aligns, and rolls over sub-minute 10s and 30s buckets", () => {
    expect(normalizeChartTf("10S")).toBe("10s");
    expect(normalizeChartTf("30s")).toBe("30s");

    const t = Date.UTC(2026, 11, 17, 10, 37, 45) / 1000;
    expect(alignBucketSec(t, "10s")).toBe(Date.UTC(2026, 11, 17, 10, 37, 40) / 1000);
    expect(alignBucketSec(t, "30s")).toBe(Date.UTC(2026, 11, 17, 10, 37, 30) / 1000);

    const b10 = Date.UTC(2026, 11, 17, 10, 37, 40) / 1000;
    const prev10 = { time: b10, open: 3500.0, high: 3500.2, low: 3499.9, close: 3500.1 };
    const same10 = applyLiveTickToBar(prev10, 3500.4, b10 + 8, "10s");
    expect(same10!.time).toBe(b10);
    expect(same10!.high).toBe(3500.4);
    const next10 = applyLiveTickToBar(same10!, 3500.6, b10 + 11, "10s");
    expect(next10!.time).toBe(b10 + 10);
    expect(next10!.close).toBe(3500.6);

    const b30 = Date.UTC(2026, 11, 17, 10, 37, 30) / 1000;
    const prev30 = { time: b30, open: 3500.0, high: 3500.5, low: 3499.8, close: 3500.2 };
    const next30 = applyLiveTickToBar(prev30, 3500.9, b30 + 32, "30s");
    expect(next30!.time).toBe(b30 + 30);
    expect(next30!.close).toBe(3500.9);

    // Seeds the very first live 10s/30s bar from null prev
    const seed10 = applyLiveTickToBar(null, 3501.2, b10 + 3, "10s");
    expect(seed10).toEqual({ time: b10, open: 3501.2, high: 3501.2, low: 3501.2, close: 3501.2 });
    const seed30 = applyLiveTickToBar(null, 3501.5, b30 + 7, "30s");
    expect(seed30).toEqual({ time: b30, open: 3501.5, high: 3501.5, low: 3501.5, close: 3501.5 });
    // Standard TFs still require an existing bar anchor
    expect(applyLiveTickToBar(null, 3501.5, b30 + 7, "15m")).toBeNull();
  });

  it("merges and deduplicates bars canonically while preserving newer streaming bars", () => {
    const t0 = Date.UTC(2026, 11, 30, 10, 0, 0) / 1000;
    const existing = [
      { time: t0 + 900, open: 2651, high: 2653, low: 2650, close: 2652 },
      { time: t0 + 1800, open: 2652, high: 2655, low: 2652, close: 2654 }, // newer WS bar
    ];
    const incoming = [
      { time: t0 + 900, open: 2651, high: 2652, low: 2650, close: 2651.5 },
      { time: t0, open: 2650, high: 2651, low: 2649, close: 2651 },
      { time: t0 + 900, open: 2651, high: 2652.5, low: 2650, close: 2652 }, // duplicate
    ];
    const merged = mergeAndDedupeBars(existing, incoming);
    expect(merged.map((b) => b.time)).toEqual([t0, t0 + 900, t0 + 1800]);
    expect(merged[1].close).toBe(2652);
    expect(merged[2].close).toBe(2654);
  });

  it("upserts closed bars idempotently and rejects out-of-order older overwrites", () => {
    const t0 = Date.UTC(2026, 11, 30, 10, 0, 0) / 1000;
    const bars = [
      { time: t0, open: 2650, high: 2651, low: 2649, close: 2650.5 },
      { time: t0 + 900, open: 2650.5, high: 2652, low: 2650, close: 2651.5 },
    ];
    // Out-of-order older bar ignored
    expect(upsertClosedBar(bars, { time: t0, open: 1, high: 1, low: 1, close: 1 })).toBe(bars);
    // Same bucket replaced
    const repl = upsertClosedBar(bars, { time: t0 + 900, open: 2650.5, high: 2653, low: 2650, close: 2652.5 });
    expect(repl).toHaveLength(2);
    expect(repl[1].close).toBe(2652.5);
    // Newer bucket appended
    const app = upsertClosedBar(repl, { time: t0 + 1800, open: 2652.5, high: 2654, low: 2652, close: 2653.5 });
    expect(app).toHaveLength(3);
    expect(app[2].time).toBe(t0 + 1800);
  });
});
