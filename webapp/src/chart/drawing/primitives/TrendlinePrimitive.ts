import type { IPrimitivePaneRenderer } from "lightweight-charts";
import { formatPrice } from "../../../utils/symbolFormat";
import { BaseDrawingPrimitive, drawAnchorHandles, drawLabelPill, setLineDash } from "./BaseDrawingPrimitive";

function drawArrowHead(
  ctx: CanvasRenderingContext2D,
  fromX: number,
  fromY: number,
  toX: number,
  toY: number,
  size: number,
  color: string,
): void {
  const angle = Math.atan2(toY - fromY, toX - fromX);
  ctx.beginPath();
  ctx.fillStyle = color;
  ctx.moveTo(toX, toY);
  ctx.lineTo(toX - size * Math.cos(angle - Math.PI / 6), toY - size * Math.sin(angle - Math.PI / 6));
  ctx.lineTo(toX - size * Math.cos(angle + Math.PI / 6), toY - size * Math.sin(angle + Math.PI / 6));
  ctx.closePath();
  ctx.fill();
}

function extendSegmentToBounds(
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  width: number,
  extLeft: boolean,
  extRight: boolean,
): { ax: number; ay: number; bx: number; by: number } {
  const dx = x2 - x1;
  const dy = y2 - y1;
  if (Math.abs(dx) < 1e-6) {
    return { ax: x1, ay: y1, bx: x2, by: y2 };
  }
  const slope = dy / dx;
  let ax = x1;
  let ay = y1;
  let bx = x2;
  let by = y2;
  if (extRight) {
    const targetX = dx >= 0 ? width : 0;
    bx = targetX;
    by = y1 + (targetX - x1) * slope;
  }
  if (extLeft) {
    const targetX = dx >= 0 ? 0 : width;
    ax = targetX;
    ay = y1 + (targetX - x1) * slope;
  }
  return { ax, ay, bx, by };
}

class TrendlineRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly source: TrendlinePrimitive) {}

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const items = this.source.drawings().filter((d) => d.visible && d.tool_type === "trendline" && d.points.length >= 2);
    if (items.length === 0) return;

    const labels: { x: number; y: number; text: string; color: string; bg?: string }[] = [];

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

          const extLeft = Boolean(d.style.extendLeft || d.style.variant === "extended");
          const extRight = Boolean(d.style.extendRight || d.style.variant === "ray" || d.style.variant === "extended");
          const { ax, ay, bx, by } = extendSegmentToBounds(
            p1.x,
            p1.y,
            p2.x,
            p2.y,
            scope.mediaSize.width,
            extLeft,
            extRight,
          );

          if (d.style.variant === "measure") {
            const x = Math.min(p1.x, p2.x) * hr;
            const y = Math.min(p1.y, p2.y) * vr;
            const w = Math.abs(p2.x - p1.x) * hr;
            const h = Math.abs(p2.y - p1.y) * vr;
            const isUp = d.points[1].price >= d.points[0].price;
            ctx.fillStyle = isUp ? "rgba(16, 185, 129, 0.14)" : "rgba(244, 63, 94, 0.14)";
            ctx.fillRect(x, y, w, h);
            ctx.strokeStyle = isUp ? "rgba(16, 185, 129, 0.7)" : "rgba(244, 63, 94, 0.7)";
            ctx.lineWidth = Math.max(1, vr);
            ctx.setLineDash([4 * hr, 3 * hr]);
            ctx.strokeRect(x, y, w, h);
            ctx.setLineDash([]);
            const diff = d.points[1].price - d.points[0].price;
            const pct = d.points[0].price !== 0 ? (diff / d.points[0].price) * 100 : 0;
            const mins = Math.round(Math.abs(d.points[1].time - d.points[0].time) / 60);
            const dur = mins >= 1440 ? `${(mins / 1440).toFixed(1)}d` : mins >= 60 ? `${(mins / 60).toFixed(1)}h` : `${mins}m`;
            labels.push({
              x: Math.min(p1.x, p2.x) + 6,
              y: Math.min(p1.y, p2.y) - 6,
              text: `${diff >= 0 ? "+" : ""}${formatPrice(d.symbol, diff)} (${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%) · ${dur}`,
              color: "#f0f4f8",
              bg: isUp ? "rgba(5, 150, 105, 0.9)" : "rgba(190, 18, 60, 0.9)",
            });
          } else {
            ctx.beginPath();
            setLineDash(ctx, d.style.lineStyle, hr);
            ctx.strokeStyle = d.style.color;
            ctx.lineWidth = d.style.width * vr;
            ctx.moveTo(ax * hr, ay * vr);
            ctx.lineTo(bx * hr, by * vr);
            ctx.stroke();
            ctx.setLineDash([]);

            if (d.style.variant === "arrow") {
              drawArrowHead(ctx, p1.x * hr, p1.y * vr, p2.x * hr, p2.y * vr, (8 + d.style.width * 2) * vr, d.style.color);
            }

            if (d.style.showLabel !== false && d.label && !/^[\dMHDW]+ trendline$/i.test(d.label) && !/^[\dMHDW]+ (ray|extended|arrow)$/i.test(d.label)) {
              labels.push({
                x: (p1.x + p2.x) / 2 - 12,
                y: (p1.y + p2.y) / 2 - 6,
                text: d.label,
                color: "#f0f4f8",
              });
            }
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
          ctx.font = "600 10px Vazirmatn, system-ui, sans-serif";
          for (const lb of labels) {
            drawLabelPill(ctx, lb.text, lb.x, Math.max(18, lb.y), lb.color, lb.bg ?? "rgba(11,14,20,0.88)");
          }
        } finally {
          ctx.restore();
        }
      });
    }
  }
}

export class TrendlinePrimitive extends BaseDrawingPrimitive {
  protected createRenderer(): IPrimitivePaneRenderer {
    return new TrendlineRenderer(this);
  }
}
