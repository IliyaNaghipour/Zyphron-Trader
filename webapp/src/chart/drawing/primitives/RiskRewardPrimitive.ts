import type { IPrimitivePaneRenderer } from "lightweight-charts";
import { formatPrice } from "../../../utils/symbolFormat";
import { BaseDrawingPrimitive, drawAnchorHandles, drawLabelPill } from "./BaseDrawingPrimitive";

class RiskRewardRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly source: RiskRewardPrimitive) {}

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const items = this.source
      .drawings()
      .filter((d) => d.visible && (d.tool_type === "rr_long" || d.tool_type === "rr_short") && d.points.length >= 3);
    if (items.length === 0) return;

    const labels: { x: number; y: number; text: string; isLong: boolean }[] = [];

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      ctx.save();
      try {
        for (const d of items) {
          // points: [0]=Entry+StartTime, [1]=EndTime+TP, [2]=EndTime+SL
          const pEntry = this.source.toScreen(d.points[0].time, d.points[0].price);
          const pTp = this.source.toScreen(d.points[1].time, d.points[1].price);
          const pSl = this.source.toScreen(d.points[2].time, d.points[2].price);
          if (!pEntry || !pTp || !pSl) continue;

          const xMedia = Math.min(pEntry.x, pTp.x);
          const wMedia = d.style.extendRight
            ? Math.max(40, scope.mediaSize.width - xMedia)
            : Math.max(40, Math.abs(pTp.x - pEntry.x));
          const x = xMedia * scope.horizontalPixelRatio;
          const w = wMedia * scope.horizontalPixelRatio;
          const alpha = Math.max(0.05, Math.min(0.6, d.style.fillOpacity ?? 0.2));

          // Reward box (green)
          const ry = Math.min(pEntry.y, pTp.y) * scope.verticalPixelRatio;
          const rh = Math.abs(pTp.y - pEntry.y) * scope.verticalPixelRatio;
          ctx.fillStyle = `rgba(16, 185, 129, ${alpha})`;
          ctx.fillRect(x, ry, w, rh);
          ctx.strokeStyle = "rgba(16, 185, 129, 0.7)";
          ctx.lineWidth = Math.max(1, scope.verticalPixelRatio);
          ctx.strokeRect(x, ry, w, rh);

          // Risk box (red)
          const sy = Math.min(pEntry.y, pSl.y) * scope.verticalPixelRatio;
          const sh = Math.abs(pSl.y - pEntry.y) * scope.verticalPixelRatio;
          ctx.fillStyle = `rgba(244, 63, 94, ${alpha})`;
          ctx.fillRect(x, sy, w, sh);
          ctx.strokeStyle = "rgba(244, 63, 94, 0.7)";
          ctx.strokeRect(x, sy, w, sh);

          // Entry midline
          const ey = pEntry.y * scope.verticalPixelRatio;
          ctx.beginPath();
          ctx.strokeStyle = "#e6edf3";
          ctx.lineWidth = 1.5 * scope.verticalPixelRatio;
          ctx.moveTo(x, ey);
          ctx.lineTo(x + w, ey);
          ctx.stroke();

          if (d.style.showLabel !== false) {
            const risk = Math.abs(d.points[0].price - d.points[2].price);
            const reward = Math.abs(d.points[1].price - d.points[0].price);
            const rr = risk > 1e-9 ? (reward / risk).toFixed(2) : "0.00";
            labels.push({
              x: xMedia + 4,
              y: Math.min(pEntry.y, pTp.y, pSl.y) - 5,
              isLong: d.tool_type === "rr_long",
              text: `${d.tool_type === "rr_long" ? "LONG" : "SHORT"} 1:${rr} · SL ${formatPrice(d.symbol, d.points[2].price)} · TP ${formatPrice(d.symbol, d.points[1].price)}`,
            });
          }

          if (this.source.selectedId() === d.id) {
            drawAnchorHandles(ctx, [pEntry, pTp, pSl], scope.horizontalPixelRatio, scope.verticalPixelRatio, "#f59e0b");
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
          ctx.font = "700 10.5px Vazirmatn, system-ui, sans-serif";
          for (const lb of labels) {
            drawLabelPill(
              ctx,
              lb.text,
              lb.x,
              Math.max(18, lb.y),
              "#f0f4f8",
              "rgba(11, 14, 20, 0.9)",
              lb.isLong ? "rgba(16,185,129,0.65)" : "rgba(244,63,94,0.65)",
            );
          }
        } finally {
          ctx.restore();
        }
      });
    }
  }
}

export class RiskRewardPrimitive extends BaseDrawingPrimitive {
  protected createRenderer(): IPrimitivePaneRenderer {
    return new RiskRewardRenderer(this);
  }
}
