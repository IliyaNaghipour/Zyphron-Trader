import type { IPrimitivePaneRenderer } from "lightweight-charts";
import { formatPrice } from "../../../utils/symbolFormat";
import { BaseDrawingPrimitive, drawAnchorHandles, drawLabelPill, resolveTimeToX, setLineDash } from "./BaseDrawingPrimitive";

class HLineRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly source: HorizontalLinePrimitive) {}

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const series = this.source.seriesOrNull();
    const chart = this.source.chartOrNull();
    if (!series || !chart) return;
    const items = this.source.drawings().filter((d) => d.visible && d.tool_type === "hline" && d.points.length >= 1);
    if (items.length === 0) return;

    const coords: {
      isVline: boolean;
      x: number | null;
      y: number | null;
      label: string;
      showLabel: boolean;
      labelAlign: "left" | "center" | "right";
      color: string;
      width: number;
      style: "solid" | "dashed" | "dotted";
      selected: boolean;
      alert: boolean;
    }[] = [];

    for (const d of items) {
      const isVline = d.style.variant === "vline";
      if (isVline) {
        const x = resolveTimeToX(chart, d.points[0].time, this.source.bars());
        if (x === null) continue;
        const dt = new Date(d.points[0].time * 1000).toISOString().slice(5, 16).replace("T", " ");
        coords.push({
          isVline: true,
          x,
          y: null,
          label: d.label ? `${d.label} · ${dt}` : dt,
          showLabel: d.style.showLabel !== false,
          labelAlign: d.style.labelAlign ?? "left",
          color: d.style.color,
          width: d.style.width,
          style: d.style.lineStyle,
          selected: this.source.selectedId() === d.id,
          alert: false,
        });
      } else {
        const y = series.priceToCoordinate(d.points[0].price);
        if (y === null) continue;
        const pxStr = formatPrice(d.symbol, d.points[0].price);
        coords.push({
          isVline: false,
          x: null,
          y,
          label: d.label ? `${d.label} · ${pxStr}` : pxStr,
          showLabel: d.style.showLabel !== false,
          labelAlign: d.style.labelAlign ?? "left",
          color: d.style.color,
          width: d.style.width,
          style: d.style.lineStyle,
          selected: this.source.selectedId() === d.id,
          alert: d.alert_enabled && !d.alert_triggered,
        });
      }
    }
    if (coords.length === 0) return;

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      ctx.save();
      try {
        for (const it of coords) {
          ctx.beginPath();
          setLineDash(ctx, it.style, scope.horizontalPixelRatio);
          ctx.strokeStyle = it.color;
          ctx.lineWidth = it.width * scope.verticalPixelRatio;
          if (it.isVline && it.x !== null) {
            const px = it.x * scope.horizontalPixelRatio;
            ctx.moveTo(px, 0);
            ctx.lineTo(px, scope.bitmapSize.height);
            ctx.stroke();
            ctx.setLineDash([]);
            if (it.selected) {
              drawAnchorHandles(ctx, [{ x: it.x, y: scope.mediaSize.height * 0.5 }], scope.horizontalPixelRatio, scope.verticalPixelRatio, it.color);
            }
          } else if (it.y !== null) {
            const py = it.y * scope.verticalPixelRatio;
            ctx.moveTo(0, py);
            ctx.lineTo(scope.bitmapSize.width, py);
            ctx.stroke();
            ctx.setLineDash([]);
            if (it.selected) {
              drawAnchorHandles(ctx, [{ x: scope.mediaSize.width * 0.5, y: it.y }], scope.horizontalPixelRatio, scope.verticalPixelRatio, it.color);
            }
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
        ctx.font = "600 10.5px Vazirmatn, system-ui, sans-serif";
        for (const it of coords) {
          if (!it.showLabel) continue;
          if (it.isVline && it.x !== null) {
            drawLabelPill(ctx, it.label, Math.max(4, it.x + 5), 22, "#f0f4f8", "rgba(11,14,20,0.88)", it.color);
          } else if (it.y !== null) {
            const prefix = it.alert ? "🔔 " : "";
            const txt = `${prefix}${it.label}`;
            const tw = ctx.measureText(txt).width + 12;
            const lx =
              it.labelAlign === "right"
                ? Math.max(6, scope.mediaSize.width - tw - 6)
                : it.labelAlign === "center"
                  ? Math.max(6, (scope.mediaSize.width - tw) * 0.5)
                  : 8;
            drawLabelPill(ctx, txt, lx, it.y - 4, "#f0f4f8", "rgba(11,14,20,0.88)", it.color);
          }
        }
      } finally {
        ctx.restore();
      }
    });
  }
}

export class HorizontalLinePrimitive extends BaseDrawingPrimitive {
  protected createRenderer(): IPrimitivePaneRenderer {
    return new HLineRenderer(this);
  }
}
