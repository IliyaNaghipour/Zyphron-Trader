import { describe, expect, it } from "vitest";
import { distancePointToSegment, hitTestScreenDrawing } from "./hitTestMath";
import { TOUCH_HIT_RADIUS_PX, type DrawingObject } from "./types";

const baseDrawing = (overrides: Partial<DrawingObject> = {}): DrawingObject => ({
  id: "drw_1",
  symbol: "XAUUSD",
  timeframe: "15m",
  tool_type: "trendline",
  label: "M15 Trendline",
  points: [
    { time: 1000, price: 2600 },
    { time: 2000, price: 2620 },
  ],
  style: { color: "#2962ff", width: 2, lineStyle: "solid", fillOpacity: 0.15 },
  visible: true,
  locked: false,
  alert_enabled: false,
  alert_condition: "cross",
  alert_triggered: false,
  created_at_utc: "2026-12-10T00:00:00Z",
  updated_at_utc: "2026-12-10T00:00:00Z",
  ...overrides,
});

describe("hitTestMath", () => {
  it("computes perpendicular distance to segment", () => {
    const d = distancePointToSegment({ x: 50, y: 120 }, { x: 0, y: 100 }, { x: 100, y: 100 });
    expect(d).toBeCloseTo(20, 5);
  });

  it("matches segment within 24px touch radius and rejects 25px", () => {
    const drw = baseDrawing();
    const anchors = [{ x: 100, y: 200 }, { x: 300, y: 200 }];
    const hit = hitTestScreenDrawing({ x: 200, y: 200 + TOUCH_HIT_RADIUS_PX }, drw, anchors, TOUCH_HIT_RADIUS_PX);
    expect(hit).not.toBeNull();
    expect(hit?.anchorIndex).toBeNull();

    const miss = hitTestScreenDrawing({ x: 200, y: 200 + TOUCH_HIT_RADIUS_PX + 1 }, drw, anchors, TOUCH_HIT_RADIUS_PX);
    expect(miss).toBeNull();
  });

  it("prioritizes anchor handle over body", () => {
    const drw = baseDrawing();
    const anchors = [{ x: 100, y: 200 }, { x: 300, y: 200 }];
    const hit = hitTestScreenDrawing({ x: 110, y: 205 }, drw, anchors, TOUCH_HIT_RADIUS_PX);
    expect(hit?.anchorIndex).toBe(0);
  });

  it("ignores hidden drawings", () => {
    const drw = baseDrawing({ visible: false });
    const hit = hitTestScreenDrawing({ x: 100, y: 200 }, drw, [{ x: 100, y: 200 }, { x: 300, y: 200 }]);
    expect(hit).toBeNull();
  });

  it("hits the SL risk box of rr_long drawings", () => {
    const drw = baseDrawing({
      tool_type: "rr_long",
      points: [
        { time: 1000, price: 2600 },
        { time: 2000, price: 2640 },
        { time: 2000, price: 2580 },
      ],
    });
    // Entry y=200, TP y=100, SL y=250 -> pointer at y=240 is inside the SL risk box!
    const anchors = [{ x: 100, y: 200 }, { x: 220, y: 100 }, { x: 220, y: 250 }];
    const hit = hitTestScreenDrawing({ x: 160, y: 240 }, drw, anchors, TOUCH_HIT_RADIUS_PX);
    expect(hit).not.toBeNull();
    expect(hit?.anchorIndex).toBeNull();
  });

  it("hits inside the bounding box of fib_retrace", () => {
    const drw = baseDrawing({ tool_type: "fib_retrace" });
    const anchors = [{ x: 100, y: 100 }, { x: 260, y: 300 }];
    const hit = hitTestScreenDrawing({ x: 180, y: 200 }, drw, anchors, TOUCH_HIT_RADIUS_PX);
    expect(hit).not.toBeNull();
  });

  it("hits across the label width of text drawings", () => {
    const drw = baseDrawing({ tool_type: "text", label: "Daily Support Zone", points: [{ time: 1000, price: 2600 }] });
    const hit = hitTestScreenDrawing({ x: 180, y: 196 }, drw, [{ x: 100, y: 200 }], 12);
    expect(hit).not.toBeNull();
  });

  it("hits vertical lines along full X coordinate", () => {
    const drw = baseDrawing({
      tool_type: "hline",
      points: [{ time: 1000, price: 2600 }],
      style: { color: "#3b82f6", width: 2, lineStyle: "dashed", fillOpacity: 0.15, variant: "vline" },
    });
    const hit = hitTestScreenDrawing({ x: 155, y: 420 }, drw, [{ x: 150, y: 200 }], 12);
    expect(hit).not.toBeNull();
  });

  it("hits ray trendlines extended to the right past point 2", () => {
    const drw = baseDrawing({
      tool_type: "trendline",
      style: { color: "#3b82f6", width: 2, lineStyle: "solid", fillOpacity: 0.15, variant: "ray", extendRight: true },
    });
    const hit = hitTestScreenDrawing({ x: 450, y: 200 }, drw, [{ x: 100, y: 200 }, { x: 200, y: 200 }], 12);
    expect(hit).not.toBeNull();
    const missLeft = hitTestScreenDrawing({ x: 50, y: 200 }, drw, [{ x: 100, y: 200 }, { x: 200, y: 200 }], 12);
    expect(missLeft).toBeNull();
  });

  it("hits inside the measure ruler box (not just diagonal)", () => {
    const drw = baseDrawing({
      tool_type: "trendline",
      style: { color: "#f59e0b", width: 2, lineStyle: "dashed", fillOpacity: 0.16, variant: "measure" },
    });
    const hit = hitTestScreenDrawing({ x: 240, y: 120 }, drw, [{ x: 100, y: 100 }, { x: 260, y: 260 }], 12);
    expect(hit).not.toBeNull();
  });
});
