import { describe, expect, it } from "vitest";
import { computeHeatmapCellColor, HeatmapPrimitive, projectHeatmapCells } from "./heatmapPrimitive";

describe("heatmapPrimitive", () => {
  it("scales alpha smoothly and reduces peak alpha under news damping", () => {
    const normal = computeHeatmapCellColor(0.3, 0.3, 1, false);
    const damped = computeHeatmapCellColor(0.3, 0.3, 1, true);
    expect(normal.alpha).toBeGreaterThan(damped.alpha);
    expect(normal.fill).toContain("16, 185, 129");
    expect(computeHeatmapCellColor(0.2, 0.4, -1, false).fill).toContain("244, 63, 94");
  });

  it("handles null coordinate projections gracefully without throwing", () => {
    const cells = [
      { time_offset_bars: 1, price_low: 2648, price_high: 2652, prob_density: 0.25, direction_bias: 1 },
      { time_offset_bars: 2, price_low: 2652, price_high: 2656, prob_density: 0.002, direction_bias: 1 },
    ];
    // Returning null for priceToY must filter safely
    const outNull = projectHeatmapCells(cells, 100, false, () => 400, () => null);
    expect(outNull).toHaveLength(0);

    // Fallback horizontal spacing when future logical coordinate is null
    const outProjected = projectHeatmapCells(
      cells,
      100,
      false,
      (idx) => (idx <= 100 ? 500 + (idx - 100) * 10 : null),
      (px) => 300 - (px - 2650),
    );
    expect(outProjected).toHaveLength(1);
    expect(outProjected[0].x1).toBeGreaterThan(490);
    expect(outProjected[0].x2).toBeGreaterThan(outProjected[0].x1);
  });

  it("computes autoscale bounds covering target and invalidation prices", () => {
    const prim = new HeatmapPrimitive();
    expect(prim.autoscaleInfo()).toBeNull();
    prim.setHeatmap(
      {
        symbol: "XAUUSD",
        timeframe: "15m",
        bar_ts_ms: 1700000000000,
        last_close: 2650,
        atr14: 4,
        horizons: [1, 16],
        num_bins: 15,
        model_ready: true,
        news_damped: false,
        mins_to_tier1: null,
        probabilities: { bull: 0.65, bear: 0.25, neutral: 0.1 },
        metrics: { oos_brier: 0.22, oos_ece: 0.02, inference_ms: 4 },
        peak_density_target: 2656,
        path_a: { direction: 1, label: "BULL", prob: 0.65, t1: 2658, t2: 2662, waypoints: [] },
        path_b: { direction: -1, label: "PULLBACK_RETEST", prob: 0.25, t1: 2646, waypoints: [] },
        invalidation_price: 2645,
        cells: [],
      },
      100,
    );
    const auto = prim.autoscaleInfo();
    expect(auto?.priceRange?.minValue).toBe(2645);
    expect(auto?.priceRange?.maxValue).toBe(2658);
  });
});
