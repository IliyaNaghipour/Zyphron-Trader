import type { IPrimitivePaneRenderer } from "lightweight-charts";
import { BaseDrawingPrimitive, drawAnchorHandles, drawLabelPill } from "./BaseDrawingPrimitive";

class TextRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly source: TextPrimitive) {}

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const items = this.source.drawings().filter((d) => d.visible && d.tool_type === "text" && d.points.length >= 1);
    if (items.length === 0) return;

    const screenItems: { pt: { x: number; y: number }; text: string; color: string; fontSize: number; textBg: boolean; selected: boolean }[] = [];
    for (const d of items) {
      const pt = this.source.toScreen(d.points[0].time, d.points[0].price);
      if (!pt) continue;
      screenItems.push({
        pt,
        text: d.label || "یادداشت",
        color: d.style.color,
        fontSize: d.style.fontSize ?? 12,
        textBg: d.style.textBg !== false,
        selected: this.source.selectedId() === d.id,
      });
    }
    if (screenItems.length === 0) return;

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      ctx.save();
      try {
        for (const it of screenItems) {
          if (it.selected) {
            drawAnchorHandles(ctx, [it.pt], scope.horizontalPixelRatio, scope.verticalPixelRatio, it.color);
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
        for (const it of screenItems) {
          ctx.font = `700 ${it.fontSize}px Vazirmatn, system-ui, sans-serif`;
          if (it.textBg) {
            drawLabelPill(ctx, it.text, it.pt.x + 6, it.pt.y + 4, it.color, "rgba(11,14,20,0.88)", it.selected ? it.color : "rgba(148,163,184,0.35)");
          } else {
            ctx.fillStyle = it.color;
            ctx.fillText(it.text, it.pt.x + 6, it.pt.y + 4);
          }
        }
      } finally {
        ctx.restore();
      }
    });
  }
}

export class TextPrimitive extends BaseDrawingPrimitive {
  protected createRenderer(): IPrimitivePaneRenderer {
    return new TextRenderer(this);
  }
}
