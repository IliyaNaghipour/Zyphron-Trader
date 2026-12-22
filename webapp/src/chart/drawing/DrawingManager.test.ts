import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DrawingObject } from "./types";

const mockUpsert = vi.fn(async () => ({ drawing: {} }));
const mockPatch = vi.fn(async () => ({ drawing: {} }));
const mockDelete = vi.fn(async () => ({ deleted: true }));

vi.mock("../../api/client", () => ({
  apiClient: {
    upsertDrawing: (...args: unknown[]) => mockUpsert(...(args as [])),
    patchDrawing: (...args: unknown[]) => mockPatch(...(args as [])),
    deleteDrawing: (...args: unknown[]) => mockDelete(...(args as [])),
  },
}));

// Stub PluginBase since unit tests run in Node without a live LWC canvas
vi.mock("@tradingview/lwc-toolkit/plugin-base", () => ({
  PluginBase: class {
    requestUpdate() {}
    attached() {}
    detached() {}
  },
}));

import { DrawingManager } from "./DrawingManager";

function makeDrawing(overrides: Partial<DrawingObject> = {}): DrawingObject {
  const now = new Date().toISOString();
  return {
    id: "drw_test_1",
    symbol: "XAUUSD",
    timeframe: "15m",
    tool_type: "trendline",
    label: "15M trendline",
    points: [
      { time: 1700000000, price: 2600 },
      { time: 1700003600, price: 2620 },
    ],
    style: { color: "#3b82f6", width: 2, lineStyle: "solid", fillOpacity: 0.15 },
    visible: true,
    locked: false,
    alert_enabled: false,
    alert_condition: "cross",
    alert_triggered: false,
    created_at_utc: now,
    updated_at_utc: now,
    ...overrides,
  };
}

describe("DrawingManager — permanence, echo guard, and integer sync", () => {
  let dm: DrawingManager;

  beforeEach(() => {
    vi.clearAllMocks();
    dm = new DrawingManager();
  });

  it("ignores stale WebSocket drawing_upsert echoes right after local mutation", async () => {
    const initial = makeDrawing({ id: "drw_echo", label: "Original" });
    dm.loadDrawings("XAUUSD", [initial]);

    await dm.updateLabel("drw_echo", "حمایت قوی");
    expect(dm.drawings[0].label).toBe("حمایت قوی");

    // Simulate stale WS echo arriving back with old label
    dm.applyRemoteUpsert({ ...initial, label: "Original" });
    expect(dm.drawings[0].label).toBe("حمایت قوی");
  });

  it("keeps locally mutated drawings when loadDrawings races behind mutation", async () => {
    const initial = makeDrawing({ id: "drw_race", style: { color: "#3b82f6", width: 2, lineStyle: "solid", fillOpacity: 0.15 } });
    dm.loadDrawings("XAUUSD", [initial]);

    await dm.updateWidth("drw_race", 3);
    // Simulate stale GET /api/v2/drawings returning old width=2
    dm.loadDrawings("XAUUSD", [initial]);
    expect(dm.drawings[0].style.width).toBe(3);
  });

  it("does not resurrect a locally deleted drawing on stale loadDrawings or WS upsert", async () => {
    const d = makeDrawing({ id: "drw_del" });
    dm.loadDrawings("XAUUSD", [d]);
    await dm.deleteDrawing("drw_del");
    expect(dm.drawings).toHaveLength(0);

    dm.loadDrawings("XAUUSD", [d]);
    dm.applyRemoteUpsert(d);
    expect(dm.drawings).toHaveLength(0);
  });

  it("supports undo and redo for delete and style updates with clean API calls", async () => {
    const d = makeDrawing({ id: "drw_undo" });
    dm.loadDrawings("XAUUSD", [d]);

    await dm.updateLineStyle("drw_undo", "dashed");
    expect(dm.drawings[0].style.lineStyle).toBe("dashed");
    expect(dm.canUndo).toBe(true);

    await dm.undo();
    expect(dm.drawings[0].style.lineStyle).toBe("solid");
    expect(dm.canRedo).toBe(true);

    await dm.redo();
    expect(dm.drawings[0].style.lineStyle).toBe("dashed");
  });

  it("rounds float timestamps to strict integers on loadDrawings and applyRemoteUpsert", () => {
    const floatDrw = makeDrawing({
      id: "drw_float",
      points: [
        { time: 1700000000.7, price: 2600 },
        { time: 1700003600.2, price: 2625 },
      ],
    });
    dm.loadDrawings("XAUUSD", [floatDrw]);
    for (const p of dm.drawings[0].points) {
      expect(Number.isInteger(p.time)).toBe(true);
    }
  });

  it("ignores remote upsert for a different symbol", () => {
    dm.loadDrawings("XAUUSD", []);
    dm.applyRemoteUpsert(makeDrawing({ id: "drw_eur", symbol: "EURUSD" }));
    expect(dm.drawings).toHaveLength(0);
  });

  it("surfaces sync errors via callback instead of swallowing silently", async () => {
    const errors: string[] = [];
    dm.setSyncErrorHandler((msg) => errors.push(msg));
    mockPatch.mockRejectedValueOnce(new Error("HTTP 422"));

    dm.loadDrawings("XAUUSD", [makeDrawing({ id: "drw_err" })]);
    await dm.updateColor("drw_err", "#f43f5e");
    expect(errors.length).toBe(1);
    expect(errors[0]).toContain("HTTP 422");
  });

  it("supports preset variants, full style updates, exact points, and duplicate", async () => {
    dm.setActivePreset("ray");
    expect(dm.activeTool).toBe("trendline");
    expect(dm.activePreset).toBe("ray");

    dm.setActivePreset("vline");
    expect(dm.activeTool).toBe("hline");
    expect(dm.activePreset).toBe("vline");

    dm.loadDrawings("XAUUSD", [makeDrawing({ id: "drw_pro", tool_type: "rectangle" })]);
    await dm.updateStyle("drw_pro", { fillOpacity: 0.35, extendRight: true, showMidline: true });
    expect(dm.drawings[0].style.fillOpacity).toBe(0.35);
    expect(dm.drawings[0].style.extendRight).toBe(true);
    expect(dm.drawings[0].style.showMidline).toBe(true);

    await dm.updatePoints("drw_pro", [
      { time: 1700000100.8, price: 2650.5 },
      { time: 1700003700.2, price: 2665.2 },
    ]);
    expect(Number.isInteger(dm.drawings[0].points[0].time)).toBe(true);
    expect(dm.drawings[0].points[0].price).toBe(2650.5);

    const dup = await dm.duplicateDrawing("drw_pro");
    expect(dup).not.toBeNull();
    expect(dm.drawings).toHaveLength(2);
    expect(dup!.id).not.toBe("drw_pro");
    expect(dup!.points[0].price).toBeGreaterThan(2650.5);
  });

  it("clearAllForSymbol removes even freshly mutated drawings and ignores 404 on delete", async () => {
    const errors: string[] = [];
    dm.setSyncErrorHandler((msg) => errors.push(msg));
    const d1 = makeDrawing({ id: "drw_c1", symbol: "XAUUSD" });
    const d2 = makeDrawing({ id: "drw_c2", symbol: "EURUSD" });
    dm.loadDrawings("XAUUSD", [d1, d2]);

    await dm.updateColor("drw_c1", "#10b981");
    const removed = dm.clearAllForSymbol("XAUUSD");
    expect(removed).toBe(1);
    expect(dm.drawings.map((x) => x.id)).toEqual(["drw_c2"]);

    // Subsequent stale loadDrawings must NOT resurrect cleared drawing
    dm.loadDrawings("XAUUSD", [d1, d2]);
    expect(dm.drawings.map((x) => x.id)).toEqual(["drw_c2"]);

    // HTTP 404 during delete should not scare the user with an error toast
    mockDelete.mockRejectedValueOnce(new Error("HTTP 404"));
    await dm.deleteDrawing("drw_c2");
    expect(errors).toHaveLength(0);
  });

  it("toggles eraserMode cleanly and clears activeTool/selection", () => {
    dm.setActivePreset("ray");
    expect(dm.activeTool).toBe("trendline");
    dm.setEraserMode(true);
    expect(dm.eraserMode).toBe(true);
    expect(dm.activeTool).toBeNull();
    expect(dm.selectedId).toBeNull();
    dm.setEraserMode(false);
    expect(dm.eraserMode).toBe(false);
  });

  it("positions the floating delete chip beside shapes, clamps edges, and hides when off-screen", () => {
    const timeToX = new Map<number, number>([
      [1700000000, 120],
      [1700003600, 260],
      [1700009000, 420],
      [1700010000, -40],
    ]);
    const priceToY = new Map<number, number>([
      [2600, 180],
      [2620, 100],
      [2699, 10],
      [2400, 420],
    ]);
    const mockChart = {
      timeScale: () => ({ timeToCoordinate: (t: number) => timeToX.get(t) ?? null }),
    };
    const mockSeries = {
      priceToCoordinate: (p: number) => priceToY.get(p) ?? null,
    };
    const mockContainer = { clientWidth: 360, clientHeight: 320 };
    const dmAny = dm as unknown as Record<string, unknown>;
    dmAny._chart = mockChart;
    dmAny._series = mockSeries;
    dmAny._container = mockContainer;

    // 1. Rectangle sits cleanly outside top-right corner
    dm.loadDrawings("XAUUSD", [
      makeDrawing({ id: "r1", tool_type: "rectangle" }),
      makeDrawing({ id: "h_top", tool_type: "hline", points: [{ time: 1700000000, price: 2699 }] }),
      makeDrawing({ id: "v_edge", tool_type: "hline", style: { color: "#3b82f6", width: 2, lineStyle: "solid", fillOpacity: 0.1, variant: "vline" }, points: [{ time: 1700000000, price: 2600 }] }),
      makeDrawing({ id: "off", tool_type: "rectangle", points: [{ time: 1700010000, price: 2400 }, { time: 1700010000, price: 2400 }] }),
    ]);

    dm.selectDrawing("r1");
    const rPos = dm.getSelectedAnchorScreenPos();
    expect(rPos).not.toBeNull();
    expect(rPos!.x).toBeGreaterThan(260);
    expect(rPos!.y).toBeLessThan(100);

    // 2. H-line near top flips cleanly below line and sits near right plot edge (360 - 54 = 306)
    dm.selectDrawing("h_top");
    const hPos = dm.getSelectedAnchorScreenPos();
    expect(hPos).not.toBeNull();
    expect(hPos!.x).toBe(282);
    expect(hPos!.y).toBeGreaterThan(10);

    // 3. V-line sits cleanly to the right of the vertical line
    dm.selectDrawing("v_edge");
    const vPos = dm.getSelectedAnchorScreenPos();
    expect(vPos).not.toBeNull();
    expect(vPos!.x).toBeGreaterThan(120);

    // 4. Scrolled-off-screen shape returns null so button hides cleanly
    dm.selectDrawing("off");
    expect(dm.getSelectedAnchorScreenPos()).toBeNull();
  });
});
