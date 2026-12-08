import type { IPrimitivePaneRenderer, IPrimitivePaneView, Time } from "lightweight-charts";
import { PluginBase } from "@tradingview/lwc-toolkit/plugin-base";
import { positionsBox, positionsLine } from "@tradingview/lwc-toolkit/dimensions/positions";

export interface ZoneItem {
  id: string;
  label: string;
  startTime: Time;
  endTime: Time;
  top: number;
  bottom: number;
  fillColor: string;
  borderColor: string;
  isLineOnly?: boolean;
}

class ZonePaneRenderer implements IPrimitivePaneRenderer {
  private readonly _source: ZonePrimitive;

  constructor(source: ZonePrimitive) {
    this._source = source;
  }

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const chart = this._source.chartOrNull();
    const series = this._source.seriesOrNull();
    if (!chart || !series) return;

    const timeScale = chart.timeScale();
    const visibleRange = timeScale.getVisibleLogicalRange();
    if (!visibleRange) return;

    const zones = this._source.zones();
    if (zones.length === 0) return;

    interface BoxScreen {
      x1: number;
      x2: number;
      yTop: number;
      yBot: number;
      z: ZoneItem;
    }
    const items: BoxScreen[] = [];

    for (const z of zones) {
      const y1 = series.priceToCoordinate(z.top);
      const y2 = series.priceToCoordinate(z.bottom);
      const x1 = timeScale.timeToCoordinate(z.startTime);
      const x2 = timeScale.timeToCoordinate(z.endTime);
      if (y1 === null || y2 === null || x1 === null || x2 === null) continue;
      items.push({ x1, x2, yTop: y1, yBot: y2, z });
    }

    if (items.length === 0) return;

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      ctx.save();
      try {
        for (const it of items) {
          if (it.z.isLineOnly) {
            const hPos = positionsLine(it.yTop, scope.verticalPixelRatio, 1);
            const xPos = positionsBox(it.x1, it.x2, scope.horizontalPixelRatio);
            ctx.fillStyle = it.z.borderColor;
            ctx.fillRect(xPos.position, hPos.position, xPos.length, hPos.length);
          } else {
            const xPos = positionsBox(it.x1, it.x2, scope.horizontalPixelRatio);
            const yPos = positionsBox(it.yTop, it.yBot, scope.verticalPixelRatio);
            ctx.fillStyle = it.z.fillColor;
            ctx.fillRect(xPos.position, yPos.position, xPos.length, yPos.length);
            ctx.strokeStyle = it.z.borderColor;
            ctx.lineWidth = Math.max(1, Math.round(scope.verticalPixelRatio));
            ctx.strokeRect(xPos.position, yPos.position, xPos.length, yPos.length);
          }
        }
      } finally {
        ctx.restore();
      }
    });

    target.useMediaCoordinateSpace((scope) => {
      const ctx = scope.context;
      ctx.save();
      try {
        ctx.font = "10px system-ui, sans-serif";
        ctx.fillStyle = "#e6edf3";
        for (const it of items) {
          const lx = Math.min(it.x1, it.x2) + 4;
          const ly = Math.min(it.yTop, it.yBot) + 12;
          ctx.fillText(it.z.label, lx, ly);
        }
      } finally {
        ctx.restore();
      }
    });
  }
}

class ZonePaneView implements IPrimitivePaneView {
  private readonly _renderer: ZonePaneRenderer;

  constructor(source: ZonePrimitive) {
    this._renderer = new ZonePaneRenderer(source);
  }

  renderer(): IPrimitivePaneRenderer {
    return this._renderer;
  }
}

export class ZonePrimitive extends PluginBase {
  private _zones: ZoneItem[] = [];
  private readonly _paneViews: ZonePaneView[];

  constructor() {
    super();
    this._paneViews = [new ZonePaneView(this)];
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  setZones(zones: ZoneItem[]): void {
    this._zones = zones;
    this.requestUpdate();
  }

  zones(): readonly ZoneItem[] {
    return this._zones;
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

  override detached(): void {
    this._zones = [];
    super.detached();
  }
}
