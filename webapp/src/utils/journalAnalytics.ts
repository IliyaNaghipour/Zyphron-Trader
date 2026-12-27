export interface JournalMetrics {
  count: number;
  wins: number;
  losses: number;
  winRatePct: number;
  profitFactor: number | null;
  expectancyUsd: number;
  avgWinUsd: number;
  avgLossUsd: number;
  maxDdUsd: number;
  netTotalUsd: number;
  bins: {
    largeLoss: number;
    smallLoss: number;
    flat: number;
    smallWin: number;
    largeWin: number;
  };
}

export function computeJournalMetrics(trades: Record<string, unknown>[]): JournalMetrics {
  const closed = trades.filter((tr) => {
    if (tr.is_closing === 1 || tr.is_closing === true) return true;
    const raw = tr.net_pl ?? tr.net_profit;
    return typeof raw === "number" && Number.isFinite(raw) && !("is_closing" in tr);
  });

  if (closed.length === 0) {
    return {
      count: 0,
      wins: 0,
      losses: 0,
      winRatePct: 0,
      profitFactor: null,
      expectancyUsd: 0,
      avgWinUsd: 0,
      avgLossUsd: 0,
      maxDdUsd: 0,
      netTotalUsd: 0,
      bins: { largeLoss: 0, smallLoss: 0, flat: 0, smallWin: 0, largeWin: 0 },
    };
  }

  // Chronological order for drawdown computation
  const ordered = [...closed].sort((a, b) => Number(a.exec_ts_ms ?? 0) - Number(b.exec_ts_ms ?? 0));
  const vals = ordered.map((tr) => {
    const raw = Number(tr.net_pl ?? tr.net_profit ?? 0);
    return Number.isFinite(raw) ? raw : 0;
  });

  const winsArr = vals.filter((v) => v > 0);
  const lossArr = vals.filter((v) => v < 0).map((v) => Math.abs(v));
  const grossWin = winsArr.reduce((a, b) => a + b, 0);
  const grossLoss = lossArr.reduce((a, b) => a + b, 0);
  const netTotal = vals.reduce((a, b) => a + b, 0);

  let eq = 0;
  let peak = 0;
  let maxDd = 0;
  for (const v of vals) {
    eq += v;
    if (eq > peak) peak = eq;
    const dd = peak - eq;
    if (dd > maxDd) maxDd = dd;
  }

  const avgLoss = lossArr.length > 0 ? grossLoss / lossArr.length : 0;
  const refUnit = avgLoss > 0 ? avgLoss : 1;
  const bins = { largeLoss: 0, smallLoss: 0, flat: 0, smallWin: 0, largeWin: 0 };
  for (const v of vals) {
    const r = v / refUnit;
    if (r <= -1.2) bins.largeLoss += 1;
    else if (v < -0.05) bins.smallLoss += 1;
    else if (v <= 0.05) bins.flat += 1;
    else if (r < 1.5) bins.smallWin += 1;
    else bins.largeWin += 1;
  }

  return {
    count: vals.length,
    wins: winsArr.length,
    losses: lossArr.length,
    winRatePct: Number(((winsArr.length / vals.length) * 100).toFixed(1)),
    profitFactor: grossLoss > 1e-9 ? Number((grossWin / grossLoss).toFixed(2)) : grossWin > 0 ? 99.9 : null,
    expectancyUsd: Number((netTotal / vals.length).toFixed(2)),
    avgWinUsd: winsArr.length > 0 ? Number((grossWin / winsArr.length).toFixed(2)) : 0,
    avgLossUsd: avgLoss > 0 ? Number(avgLoss.toFixed(2)) : 0,
    maxDdUsd: Number(maxDd.toFixed(2)),
    netTotalUsd: Number(netTotal.toFixed(2)),
    bins,
  };
}
