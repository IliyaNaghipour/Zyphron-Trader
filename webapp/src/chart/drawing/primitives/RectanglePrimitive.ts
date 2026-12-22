import type { IPrimitivePaneRenderer } from "lightweight-charts";
import { BaseDrawingPrimitive, drawAnchorHandles, drawLabelPill, setLineDash } from "./BaseDrawingPrimitive";

class RectangleRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly source: RectanglePrimitive) {}

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const items = this.source.drawings().filter((d) => d.visible && d.tool_type === "rectangle" && d.points.length >= 2);
    if (items.length === 0) return;

    const labels: { x: number; y: number; text: string; color: string }[] = [];

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      const hr = scope.horizontalPixelRatio;
      const vr = scope.verticalPixelRatio;
      ctx.save();
      try {
        for (const d of items) {
          const p1 = this.source.toScreen(d.points[0].time, d.points[0].price);
          const p2 = this.source.toScreen(d.points[1].time, d.points[1].price);
          if (!p1 || !p2) continue;

          const rawX1 = Math.min(p1.x, p2.x);
          const rawX2 = Math.max(p1.x, p2.x);
          const x1 = d.style.extendLeft ? 0 : rawX1;
          const x2 = d.style.extendRight ? scope.mediaSize.width : rawX2;
          const x = x1 * hr;
          const y = Math.min(p1.y, p2.y) * vr;
          const w = (x2 - x1) * hr;
          const h = Math.abs(p2.y - p1.y) * vr;

          ctx.globalAlpha = d.style.fillOpacity ?? 0.15;
          ctx.fillStyle = d.style.color;
          ctx.fillRect(x, y, w, h);

          ctx.globalAlpha = 1.0;
          setLineDash(ctx, d.style.lineStyle, hr);
          ctx.strokeStyle = d.style.color;
          ctx.lineWidth = d.style.width * vr;
          ctx.strokeRect(x, y, w, h);

          if (d.style.showMidline) {
            const midY = y + h * 0.5;
            ctx.beginPath();
            ctx.setLineDash([4 * hr, 4 * hr]);
            ctx.strokeStyle = d.style.color;
            ctx.lineWidth = Math.max(1, vr);
            ctx.moveTo(x, midY);
            ctx.lineTo(x + w, midY);
            ctx.stroke();
          }
          ctx.setLineDash([]);

          if (d.style.showLabel !== false && d.label && !/^[\dMHDW]+ rectangle$/i.test(d.label)) {
            labels.push({ x: x1 + 6, y: Math.min(p1.y, p2.y) + 18, text: d.label, color: d.style.color });
          }

          if (this.source.selectedId() === d.id) {
            drawAnchorHandles(ctx, [p1, p2], hr, vr, d.style.color);
          }
        }
      } finally {
        ctx.restore();
      }
    });

    if (labels.length > 0) {
      target.useMediaCoordinateSpace((scope) => {
        const ctx = scope.context;
        ctx.save();
        try {
          ctx.font = "600 10.5px Vazirmatn, system-ui, sans-serif";
          for (const lb of labels) {
            drawLabelPill(ctx, lb.text, lb.x, lb.y, "#f0f4f8", "rgba(11,14,20,0.82)", lb.color);
          }
        } finally {
          ctx.restore();
        }
      });
    }
  }
}

export class RectanglePrimitive extends BaseDrawingPrimitive {
  protected createRenderer(): IPrimitivePaneRenderer {
    return new RectangleRenderer(this);
  }
}
