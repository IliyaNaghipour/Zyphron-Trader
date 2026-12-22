import type { IPrimitivePaneRenderer } from "lightweight-charts";
import { BaseDrawingPrimitive, drawAnchorHandles, drawLabelPill } from "./BaseDrawingPrimitive";
import { formatPrice } from "../../../utils/symbolFormat";

const DEFAULT_FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.705, 0.786, 1];
const DEFAULT_EXT_LEVELS = [0, 0.618, 1, 1.272, 1.618, 2.0];

class FibonacciRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly source: FibonacciPrimitive) {}

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const series = this.source.seriesOrNull();
    if (!series) return;
    const items = this.source
      .drawings()
      .filter((d) => d.visible && (d.tool_type === "fib_retrace" || d.tool_type === "fib_ext") && d.points.length >= 2);
    if (items.length === 0) return;

    const labelsToDraw: { x: number; y: number; text: string; color: string }[] = [];

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      ctx.save();
      try {
        for (const d of items) {
          const p1 = this.source.toScreen(d.points[0].time, d.points[0].price);
          const p2 = this.source.toScreen(d.points[1].time, d.points[1].price);
          if (!p1 || !p2) continue;

          const x1 = d.style.extendLeft ? 0 : Math.min(p1.x, p2.x);
          const x2 = d.style.extendRight ? scope.mediaSize.width : Math.max(p1.x, p2.x);
          const levels = [...(d.style.fibLevels ?? (d.tool_type === "fib_ext" ? DEFAULT_EXT_LEVELS : DEFAULT_FIB_LEVELS))].sort((a, b) => a - b);
          const basePrice = d.tool_type === "fib_ext" && d.points[2] ? d.points[2].price : d.points[0].price;
          const span = d.points[1].price - d.points[0].price;

          if (d.style.fibFill !== false && levels.length >= 2) {
            let prevPy: number | null = null;
            for (let i = 0; i < levels.length; i++) {
              const lvl = levels[i];
              const lvlPrice = d.tool_type === "fib_ext" ? basePrice + span * lvl : d.points[1].price - span * lvl;
              const py = series.priceToCoordinate(lvlPrice);
              if (py !== null && prevPy !== null && i % 2 === 1) {
                ctx.save();
                ctx.globalAlpha = Math.min(0.28, (d.style.fillOpacity ?? 0.15) * 0.7);
                ctx.fillStyle = d.style.color;
                ctx.fillRect(
                  x1 * scope.horizontalPixelRatio,
                  Math.min(prevPy, py) * scope.verticalPixelRatio,
                  (x2 - x1) * scope.horizontalPixelRatio,
                  Math.abs(py - prevPy) * scope.verticalPixelRatio,
                );
                ctx.restore();
              }
              prevPy = py;
            }
          }

          for (const lvl of levels) {
            const lvlPrice = d.tool_type === "fib_ext" ? basePrice + span * lvl : d.points[1].price - span * lvl;
            const py = series.priceToCoordinate(lvlPrice);
            if (py === null) continue;
            ctx.beginPath();
            ctx.strokeStyle = d.style.color;
            ctx.lineWidth = Math.max(1, (lvl === 0 || lvl === 1 || lvl === 0.618 ? d.style.width * 0.75 : 1) * scope.verticalPixelRatio);
            ctx.setLineDash([4 * scope.horizontalPixelRatio, 3 * scope.horizontalPixelRatio]);
            ctx.moveTo(x1 * scope.horizontalPixelRatio, py * scope.verticalPixelRatio);
            ctx.lineTo(x2 * scope.horizontalPixelRatio, py * scope.verticalPixelRatio);
            ctx.stroke();
            if (d.style.showLabel !== false) {
              labelsToDraw.push({ x: x1 + 4, y: py - 3, text: `${lvl} (${formatPrice(d.symbol, lvlPrice)})`, color: d.style.color });
            }
          }
          ctx.setLineDash([]);
          if (this.source.selectedId() === d.id) {
            const p3 = d.points[2] ? this.source.toScreen(d.points[2].time, d.points[2].price) : null;
            drawAnchorHandles(ctx, [p1, p2, p3], scope.horizontalPixelRatio, scope.verticalPixelRatio, d.style.color);
          }
        }
      } finally {
        ctx.restore();
      }
    });

    if (labelsToDraw.length > 0) {
      target.useMediaCoordinateSpace((scope) => {
        const ctx = scope.context;
        ctx.save();
        try {
          ctx.font = "600 10px Vazirmatn, system-ui, sans-serif";
          for (const lb of labelsToDraw) {
            drawLabelPill(ctx, lb.text, lb.x, lb.y, "#f0f4f8", "rgba(11,14,20,0.82)", lb.color);
          }
        } finally {
          ctx.restore();
        }
      });
    }
  }
}

export class FibonacciPrimitive extends BaseDrawingPrimitive {
  protected createRenderer(): IPrimitivePaneRenderer {
    return new FibonacciRenderer(this);
  }
}
