import type { OhlcBar } from "./heikinAshi";

const TF_SECONDS: Record<string, number> = {
  "10s": 10,
  "30s": 30,
  "1m": 60,
  "5m": 300,
  "15m": 900,
  "30m": 1800,
  "1h": 3600,
  "1H": 3600,
  "4h": 14400,
  "4H": 14400,
  "1d": 86400,
  "1D": 86400,
};

export function normalizeChartTf(tf: string): string {
  const clean = tf.trim();
  const low = clean.toLowerCase();
  if (low === "10s") return "10s";
  if (low === "30s") return "30s";
  if (low === "1m" && clean !== "1M") return "1m";
  if (low === "5m") return "5m";
  if (low === "15m") return "15m";
  if (low === "30m") return "30m";
  if (low === "1h") return "1H";
  if (low === "4h") return "4H";
  if (low === "1d") return "1D";
  if (low === "1w") return "1W";
  if (clean === "1M" || low === "1mo") return "1M";
  return clean;
}

export function alignBucketSec(tSec: number, tf: string): number {
  const clean = normalizeChartTf(tf);
  if (clean === "1W") {
    const d = new Date(tSec * 1000);
    const utcDay = d.getUTCDay();
    const diffToMon = utcDay === 0 ? -6 : 1 - utcDay;
    return Math.floor(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() + diffToMon, 0, 0, 0) / 1000);
  }
  if (clean === "1M") {
    const d = new Date(tSec * 1000);
    return Math.floor(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1, 0, 0, 0) / 1000);
  }
  const period = TF_SECONDS[clean] ?? 900;
  return Math.floor(tSec / period) * period;
}

/**
 * Apply a single MID live tick monotonically to the active candle across all 9 timeframes.
 * Tolerates up to 5s clock skew across candle boundaries without dropping live ticks.
 */
export function applyLiveTickToBar(
  prev: OhlcBar | null,
  px: number,
  tSec: number,
  timeframe: string,
): OhlcBar | null {
  if (!Number.isFinite(px) || px <= 0) return null;
  const cleanTf = normalizeChartTf(timeframe);
  let bucket = alignBucketSec(tSec, cleanTf);
  if (!prev) {
    if (cleanTf === "10s" || cleanTf === "30s") {
      return { time: bucket, open: px, high: px, low: px, close: px };
    }
    return null;
  }
  if (bucket < prev.time) {
    // Allow tiny broker-vs-server clock skew (<= 5s) around bucket open
    if (prev.time - tSec <= 5) {
      bucket = prev.time;
    } else {
      return null;
    }
  }
  if (bucket > prev.time) {
    return {
      time: bucket,
      open: prev.close,
      high: Math.max(prev.close, px),
      low: Math.min(prev.close, px),
      close: px,
    };
  }
  return {
    time: prev.time,
    open: prev.open,
    high: Math.max(prev.high, px),
    low: Math.min(prev.low, px),
    close: px,
  };
}

/**
 * Merge a WebSocket `bar` event without letting non-closed BID trendbars revert a live MID close
 * (fixes the 15m green/red ping-pong loop).
 */
export function mergeLiveBarUpdate(
  prev: OhlcBar | null,
  incoming: OhlcBar,
  closed: boolean,
): OhlcBar | null {
  if (!prev) return incoming;
  if (incoming.time < prev.time) return null;
  if (incoming.time > prev.time) return incoming;
  if (closed) return incoming;
  return {
    time: prev.time,
    open: prev.open,
    high: Math.max(prev.high, incoming.high),
    low: Math.min(prev.low, incoming.low),
    close: prev.close,
  };
}

/**
 * Canonically merge and deduplicate OHLC bars by UTC timestamp (ascending).
 * Preserves strictly newer streaming bars already present when a slower REST response arrives.
 */
export function mergeAndDedupeBars(existing: OhlcBar[], incoming: OhlcBar[]): OhlcBar[] {
  const byTime = new Map<number, OhlcBar>();
  for (const b of incoming) {
    if (!Number.isFinite(b.time) || !Number.isFinite(b.close)) continue;
    byTime.set(b.time, b);
  }
  const incomingMax = incoming.length > 0 ? incoming[incoming.length - 1].time : -Infinity;
  for (const b of existing) {
    if (!Number.isFinite(b.time) || !Number.isFinite(b.close)) continue;
    if (!byTime.has(b.time) && b.time > incomingMax) {
      byTime.set(b.time, b);
    }
  }
  return Array.from(byTime.values()).sort((a, b) => a.time - b.time);
}

/**
 * Idempotently upsert a closed bar without allowing out-of-order older bars to overwrite newer history.
 */
export function upsertClosedBar(bars: OhlcBar[], bar: OhlcBar): OhlcBar[] {
  if (bars.length === 0) return [bar];
  const last = bars[bars.length - 1];
  if (bar.time < last.time) return bars;
  if (bar.time === last.time) return [...bars.slice(0, -1), bar];
  return [...bars, bar];
}
