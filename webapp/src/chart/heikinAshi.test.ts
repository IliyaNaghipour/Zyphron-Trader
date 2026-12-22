import { describe, expect, it } from "vitest";
import { toHeikinAshi } from "./heikinAshi";

describe("toHeikinAshi", () => {
  it("converts OHLC bars using standard Heikin Ashi recurrence", () => {
    const res = toHeikinAshi([
      { time: 1000, open: 100, high: 110, low: 95, close: 105 },
      { time: 2000, open: 105, high: 115, low: 102, close: 112 },
    ]);
    expect(res).toHaveLength(2);
    expect(res[0].open).toBeCloseTo(102.5, 5);
    expect(res[0].close).toBeCloseTo(102.5, 5);
    expect(res[0].high).toBe(110);
    expect(res[0].low).toBe(95);

    expect(res[1].open).toBeCloseTo(102.5, 5);
    expect(res[1].close).toBeCloseTo(108.5, 5);
    expect(res[1].high).toBe(115);
    expect(res[1].low).toBe(102);
  });
});
