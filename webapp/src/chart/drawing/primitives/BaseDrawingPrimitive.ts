import type { IPrimitivePaneRenderer, IPrimitivePaneView, Logical, Time } from "lightweight-charts";
import { PluginBase } from "@tradingview/lwc-toolkit/plugin-base";
import type { OhlcBar } from "../../heikinAshi";
import type { DrawingObject, LineStyleName } from "../types";

export interface ScreenPt {
  x: number;
  y: number;
}

export function drawLabelPill(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  textColor: string,
  bgColor = "rgba(11, 14, 20, 0.86)",
  borderColor = "rgba(148, 163, 184, 0.25)",
): void {
  const metrics = ctx.measureText(text);
  const padX = 5;
  const h = 16;
  const w = metrics.width + padX * 2;
  const ry = y - h + 3;
  ctx.fillStyle = bgColor;
  ctx.beginPath();
  if (typeof ctx.roundRect === "function") {
    ctx.roundRect(x - 1, ry, w, h, 4);
  } else {
    ctx.rect(x - 1, ry, w, h);
  }
  ctx.fill();
  ctx.strokeStyle = borderColor;
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.fillStyle = textColor;
  ctx.fillText(text, x + padX - 1, y - 1);
}

export function setLineDash(ctx: CanvasRenderingContext2D, style: LineStyleName, ratio: number): void {
  if (style === "dashed") {
    ctx.setLineDash([6 * ratio, 4 * ratio]);
  } else if (style === "dotted") {
    ctx.setLineDash([2 * ratio, 3 * ratio]);
  } else {
    ctx.setLineDash([]);
  }
}

export function drawAnchorHandles(
  ctx: CanvasRenderingContext2D,
  pts: (ScreenPt | null)[],
  hRatio: number,
  vRatio: number,
  color: string,
): void {
  const r = 5.5 * Math.min(hRatio, vRatio);
  for (const pt of pts) {
    if (!pt) continue;
    ctx.beginPath();
    ctx.arc(pt.x * hRatio, pt.y * vRatio, r, 0, Math.PI * 2);
    ctx.fillStyle = "#0b0e11";
    ctx.fill();
    ctx.lineWidth = 2.2 * Math.min(hRatio, vRatio);
    ctx.strokeStyle = color;
    ctx.stroke();
  }
}

export function resolveTimeToX(
  chart: ReturnType<BaseDrawingPrimitive["chartOrNull"]>,
  timeSec: number,
  bars: readonly OhlcBar[],
): number | null {
  if (!chart) return null;
  const direct = chart.timeScale().timeToCoordinate(timeSec as Time);
  if (direct !== null) return direct;
  if (bars.length < 2) return null;

  const first = bars[0];
  const last = bars[bars.length - 1];
  const stepSec = Math.max(60, bars[bars.length - 1].time - bars[bars.length - 2].time);
  let logicalIdx: number;
  if (timeSec >= last.time) {
    logicalIdx = bars.length - 1 + (timeSec - last.time) / stepSec;
  } else if (timeSec <= first.time) {
    logicalIdx = (timeSec - first.time) / stepSec;
  } else {
    // Binary search nearest bracket so cross-TF anchors land accurately
    let lo = 0;
    let hi = bars.length - 1;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (bars[mid].time <= timeSec) lo = mid;
      else hi = mid;
    }
    const span = Math.max(1, bars[hi].time - bars[lo].time);
    logicalIdx = lo + (timeSec - bars[lo].time) / span;
  }
  const x = chart.timeScale().logicalToCoordinate(logicalIdx as Logical);
  return x === null ? null : Number(x);
}

export abstract class BaseDrawingPrimitive extends PluginBase {
  protected _drawings: DrawingObject[] = [];
  protected _selectedId: string | null = null;
  protected _bars: readonly OhlcBar[] = [];
  private readonly _paneViews: IPrimitivePaneView[];

  constructor() {
    super();
    this._paneViews = [
      {
        renderer: () => this.createRenderer(),
      },
    ];
  }

  protected abstract createRenderer(): IPrimitivePaneRenderer;

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  setBars(bars: readonly OhlcBar[]): void {
    this._bars = bars;
  }

  bars(): readonly OhlcBar[] {
    return this._bars;
  }

  setDrawings(items: DrawingObject[], selectedId: string | null): void {
    this._drawings = items;
    this._selectedId = selectedId;
    this.requestUpdate();
  }

  drawings(): readonly DrawingObject[] {
    return this._drawings;
  }

  selectedId(): string | null {
    return this._selectedId;
  }

  chartOrNull() {
    try {
      return this.chart;
    } catch {
      return null;
    }
  }

  seriesOrNull() {
    try {
      return this.series;
    } catch {
      return null;
    }
  }

  toScreen(timeSec: number, price: number): ScreenPt | null {
    const chart = this.chartOrNull();
    const series = this.seriesOrNull();
    if (!chart || !series) return null;
    const x = resolveTimeToX(chart, timeSec, this._bars);
    const y = series.priceToCoordinate(price);
    if (x === null || y === null) return null;
    return { x, y };
  }

  override detached(): void {
    this._drawings = [];
    this._selectedId = null;
    super.detached();
  }
}
