import type { IPrimitivePaneRenderer, IPrimitivePaneView, Logical, Time } from "lightweight-charts";
import { PluginBase } from "@tradingview/lwc-toolkit/plugin-base";
import { positionsBox, positionsLine } from "@tradingview/lwc-toolkit/dimensions/positions";
import type { AutoAnalysisResponse } from "../api/client";

export interface AutoStructureLayerOptions {
  enabled: boolean;
  trendlines: boolean;
  zones: boolean;
  choch: boolean;
  density: "clean" | "full";
}

export const DEFAULT_AUTO_STRUCT_OPTIONS: AutoStructureLayerOptions = {
  enabled: false,
  trendlines: true,
  zones: true,
  choch: true,
  density: "clean",
};

interface RightLabel {
  y: number;
  text: string;
  color: string;
  bg: string;
  priority: number; // higher = kept first
}

function resolveCollisionFreeLabels(raw: RightLabel[], maxHeight: number, minGap = 16): RightLabel[] {
  if (raw.length === 0) return [];
  const sorted = [...raw].sort((a, b) => a.y - b.y);
  const kept: RightLabel[] = [];
  for (const lb of sorted) {
    if (lb.y < -8 || lb.y > maxHeight + 8) continue;
    if (kept.length === 0) {
      kept.push({ ...lb, y: Math.max(12, Math.min(maxHeight - 8, lb.y)) });
      continue;
    }
    const prev = kept[kept.length - 1];
    if (lb.y - prev.y >= minGap) {
      kept.push({ ...lb, y: Math.min(maxHeight - 8, lb.y) });
    } else if (prev.y + minGap <= maxHeight - 8) {
      kept.push({ ...lb, y: prev.y + minGap });
    } else if (lb.priority > prev.priority) {
      kept[kept.length - 1] = { ...lb, y: prev.y };
    }
  }
  return kept;
}

class AutoStructureRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly _source: AutoStructurePrimitive) {}

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const chart = this._source.chartOrNull();
    const series = this._source.seriesOrNull();
    const data = this._source.data();
    const opts = this._source.options();
    if (!chart || !series || !data || !data.available || !opts.enabled) return;

    const timeScale = chart.timeScale();
    const visRange = timeScale.getVisibleLogicalRange();
    if (!visRange) return;

    const lastIdx = this._source.lastBarIndex();
    const xLast = lastIdx >= 0 ? timeScale.logicalToCoordinate(lastIdx as Logical) : null;
    const xPrev = lastIdx > 0 ? timeScale.logicalToCoordinate((lastIdx - 1) as Logical) : null;
    const barSpacing = xLast !== null && xPrev !== null && xLast > xPrev ? xLast - xPrev : 6;
    const showSecondaryLabels = barSpacing >= 4 && opts.density === "full";
    const showPrimaryLabels = barSpacing >= 2.2;

    const toX = (tSec: number): number | null => {
      if (!tSec) return null;
      return timeScale.timeToCoordinate(tSec as Time);
    };
    const toY = (price: number): number | null => {
      if (!Number.isFinite(price) || price <= 0) return null;
      return series.priceToCoordinate(price);
    };

    const labels: RightLabel[] = [];
    const inlineBadges: { x: number; y: number; text: string; color: string }[] = [];

    target.useMediaCoordinateSpace((scope) => {
      const ctx = scope.context;
      const w = scope.mediaSize.width;
      const h = scope.mediaSize.height;
      const rightEdge = Math.min(w - 4, xLast !== null ? xLast + barSpacing * 10 : w - 4);
      const labelX = Math.max(8, Math.min(w - 76, rightEdge + 4));

      ctx.save();
      try {
        // 1. De-duplicated S/R Zones (soft fill, crisp 1px edge)
        if (opts.zones && data.sr_zones && data.sr_zones.length > 0) {
          for (const sr of data.sr_zones) {
            const yTop = toY(sr.high);
            const yBot = toY(sr.low);
            if (yTop === null || yBot === null) continue;
            const rawX1 = toX(sr.t_start);
            const x1 = rawX1 !== null ? Math.max(0, rawX1) : Math.max(0, w * 0.15);
            const x2 = rightEdge;
            if (x2 <= x1) continue;
            const isSup = (sr.kind || "").toUpperCase().includes("SUP");
            const isFlip = (sr.kind || "").toUpperCase().includes("FLIP");
            const fill = isFlip
              ? "rgba(167, 139, 250, 0.08)"
              : isSup
                ? "rgba(16, 185, 129, 0.09)"
                : "rgba(244, 63, 94, 0.09)";
            const stroke = isFlip
              ? "rgba(167, 139, 250, 0.55)"
              : isSup
                ? "rgba(16, 185, 129, 0.55)"
                : "rgba(244, 63, 94, 0.55)";

            const topPx = Math.min(yTop, yBot);
            const boxH = Math.max(2, Math.abs(yBot - yTop));
            ctx.fillStyle = fill;
            ctx.fillRect(x1, topPx, x2 - x1, boxH);
            ctx.strokeStyle = stroke;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(x1, topPx);
            ctx.lineTo(x2, topPx);
            ctx.moveTo(x1, topPx + boxH);
            ctx.lineTo(x2, topPx + boxH);
            ctx.stroke();

            if (showPrimaryLabels) {
              labels.push({
                y: topPx + boxH / 2,
                text: `${isFlip ? "FLIP" : isSup ? "SUP" : "RES"} ${sr.touches}t`,
                color: isFlip ? "#c4b5fd" : isSup ? "#34d399" : "#fb7185",
                bg: "rgba(11, 15, 25, 0.85)",
                priority: 2,
              });
            }
          }
        }

        // 2. Dealing Range Eq50 hairline (clean subtle reference)
        if (opts.zones && data.dealing_range && data.dealing_range.eq_50 > 0) {
          const yEq = toY(data.dealing_range.eq_50);
          if (yEq !== null) {
            ctx.strokeStyle = "rgba(250, 204, 21, 0.42)";
            ctx.lineWidth = 1;
            ctx.setLineDash([4, 4]);
            ctx.beginPath();
            ctx.moveTo(Math.max(0, w * 0.25), yEq);
            ctx.lineTo(rightEdge, yEq);
            ctx.stroke();
            ctx.setLineDash([]);
            if (showSecondaryLabels) {
              labels.push({
                y: yEq,
                text: `EQ50`,
                color: "#fde047",
                bg: "rgba(11, 15, 25, 0.82)",
                priority: 1,
              });
            }
          }
        }

        // 2b. Fib OTE (0.618 - 0.786) golden retracement pocket
        if (opts.zones && data.fib_ote && data.fib_ote.ote_618 > 0 && data.fib_ote.ote_786 > 0) {
          const y618 = toY(data.fib_ote.ote_618);
          const y786 = toY(data.fib_ote.ote_786);
          if (y618 !== null && y786 !== null) {
            const topPx = Math.min(y618, y786);
            const boxH = Math.max(2, Math.abs(y786 - y618));
            const xStart = Math.max(0, w * 0.35);
            if (opts.density === "full") {
              ctx.fillStyle = "rgba(251, 191, 36, 0.06)";
              ctx.fillRect(xStart, topPx, rightEdge - xStart, boxH);
            }
            ctx.strokeStyle = "rgba(251, 191, 36, 0.36)";
            ctx.lineWidth = 0.9;
            ctx.setLineDash([3, 4]);
            ctx.beginPath();
            ctx.moveTo(xStart, y618);
            ctx.lineTo(rightEdge, y618);
            ctx.moveTo(xStart, y786);
            ctx.lineTo(rightEdge, y786);
            ctx.stroke();
            ctx.setLineDash([]);
            if (showSecondaryLabels) {
              labels.push({
                y: topPx + boxH / 2,
                text: `OTE`,
                color: "#fbbf24",
                bg: "rgba(11, 15, 25, 0.80)",
                priority: 1,
              });
            }
          }
        }

        // 2c. Unmitigated Fair Value Gaps (FVG)
        if (opts.zones && data.fvg_zones && data.fvg_zones.length > 0) {
          for (const fg of data.fvg_zones) {
            const yHi = toY(fg.high);
            const yLo = toY(fg.low);
            const yMid = toY(fg.mid);
            if (yHi === null || yLo === null) continue;
            const rawX1 = toX(fg.t_start);
            const x1 = rawX1 !== null ? Math.max(0, rawX1) : Math.max(0, w * 0.2);
            const x2 = rightEdge;
            if (x2 <= x1) continue;
            const isBull = fg.kind.includes("BULL");
            const topPx = Math.min(yHi, yLo);
            const boxH = Math.max(2, Math.abs(yLo - yHi));
            ctx.fillStyle = isBull ? "rgba(56, 189, 248, 0.08)" : "rgba(251, 146, 60, 0.08)";
            ctx.fillRect(x1, topPx, x2 - x1, boxH);
            if (yMid !== null) {
              ctx.strokeStyle = isBull ? "rgba(56, 189, 248, 0.40)" : "rgba(251, 146, 60, 0.40)";
              ctx.lineWidth = 0.8;
              ctx.setLineDash([2, 3]);
              ctx.beginPath();
              ctx.moveTo(x1, yMid);
              ctx.lineTo(x2, yMid);
              ctx.stroke();
              ctx.setLineDash([]);
            }
            if (showPrimaryLabels) {
              labels.push({
                y: topPx + boxH / 2,
                text: isBull ? "FVG+" : "FVG-",
                color: isBull ? "#38bdf8" : "#fb923c",
                bg: "rgba(11, 15, 25, 0.82)",
                priority: 2,
              });
            }
          }
        }

        // 2d. Unmitigated Institutional Order Blocks (OB)
        if (opts.zones && data.order_blocks && data.order_blocks.length > 0) {
          for (const ob of data.order_blocks) {
            const yHi = toY(ob.high);
            const yLo = toY(ob.low);
            if (yHi === null || yLo === null) continue;
            const rawX1 = toX(ob.t_start);
            const x1 = rawX1 !== null ? Math.max(0, rawX1) : Math.max(0, w * 0.2);
            const x2 = rightEdge;
            if (x2 <= x1) continue;
            const isBull = ob.kind.includes("BULL");
            const topPx = Math.min(yHi, yLo);
            const boxH = Math.max(3, Math.abs(yLo - yHi));
            ctx.fillStyle = isBull ? "rgba(16, 185, 129, 0.12)" : "rgba(244, 63, 94, 0.12)";
            ctx.fillRect(x1, topPx, x2 - x1, boxH);
            ctx.strokeStyle = isBull ? "rgba(16, 185, 129, 0.65)" : "rgba(244, 63, 94, 0.65)";
            ctx.lineWidth = 0.9;
            ctx.strokeRect(x1, topPx, x2 - x1, boxH);
            if (showPrimaryLabels) {
              labels.push({
                y: topPx + boxH / 2,
                text: isBull ? "OB+" : "OB-",
                color: isBull ? "#34d399" : "#fb7185",
                bg: "rgba(11, 15, 25, 0.86)",
                priority: 3,
              });
            }
          }
        }

        // 3. True Sloped Flag Channels (up to 3 non-overlapping)
        if (opts.trendlines && data.flags && data.flags.length > 0) {
          for (const fl of data.flags.slice(-3)) {
            const x1 = toX(fl.t_start);
            const x2 = toX(fl.t_end);
            const yt1 = toY(fl.top_start);
            const yt2 = toY(fl.top_end);
            const yb1 = toY(fl.bot_start);
            const yb2 = toY(fl.bot_end);
            if (x1 !== null && x2 !== null && yt1 !== null && yt2 !== null && yb1 !== null && yb2 !== null) {
              const isBull = fl.direction >= 0;
              const polyFill = isBull ? "rgba(56, 189, 248, 0.08)" : "rgba(251, 146, 60, 0.08)";
              const edgeCol = isBull ? "rgba(56, 189, 248, 0.78)" : "rgba(251, 146, 60, 0.78)";
              ctx.fillStyle = polyFill;
              ctx.beginPath();
              ctx.moveTo(x1, yt1);
              ctx.lineTo(x2, yt2);
              ctx.lineTo(x2, yb2);
              ctx.lineTo(x1, yb1);
              ctx.closePath();
              ctx.fill();

              ctx.strokeStyle = edgeCol;
              ctx.lineWidth = 1.25;
              ctx.beginPath();
              ctx.moveTo(x1, yt1);
              ctx.lineTo(x2, yt2);
              ctx.moveTo(x1, yb1);
              ctx.lineTo(x2, yb2);
              ctx.stroke();

              if (showPrimaryLabels) {
                inlineBadges.push({
                  x: (x1 + x2) / 2,
                  y: Math.min(yt1, yt2) - 8,
                  text: isBull ? "FLAG ▲" : "FLAG ▼",
                  color: isBull ? "#38bdf8" : "#fb923c",
                });
              }
            }
          }
        }

        // 4. Causal Trendlines (projected right + anchor dots + break marker)
        if (opts.trendlines && data.trendlines && data.trendlines.length > 0) {
          for (const tl of data.trendlines) {
            const x1 = toX(tl.t1);
            const y1 = toY(tl.p1);
            const x2 = toX(tl.t2);
            const y2 = toY(tl.p2);
            if (x1 === null || y1 === null || x2 === null || y2 === null) continue;
            const dx = x2 - x1;
            if (Math.abs(dx) < 1) continue;
            const pxSlope = (y2 - y1) / dx;
            const projX = tl.broken && tl.break_time ? (toX(tl.break_time) ?? rightEdge) : rightEdge;
            const endX = Math.max(x2, Math.min(w, projX));
            const endY = y1 + (endX - x1) * pxSlope;

            const isDown = tl.kind === "DOWN_RES";
            const col = tl.broken
              ? isDown
                ? "rgba(52, 211, 153, 0.72)"
                : "rgba(251, 113, 133, 0.72)"
              : isDown
                ? "rgba(244, 63, 94, 0.88)"
                : "rgba(16, 185, 129, 0.88)";

            ctx.strokeStyle = col;
            ctx.lineWidth = tl.broken ? 1.2 : 1.5;
            if (tl.broken) {
              ctx.setLineDash([5, 4]);
            }
            ctx.beginPath();
            ctx.moveTo(x1, y1);
            ctx.lineTo(endX, endY);
            ctx.stroke();
            ctx.setLineDash([]);

            // Subtle pivot anchor dots
            ctx.fillStyle = col;
            ctx.beginPath();
            ctx.arc(x1, y1, 2.5, 0, Math.PI * 2);
            ctx.arc(x2, y2, 2.5, 0, Math.PI * 2);
            ctx.fill();

            if (tl.broken) {
              ctx.beginPath();
              ctx.arc(endX, endY, 3.5, 0, Math.PI * 2);
              ctx.fill();
              if (showPrimaryLabels) {
                inlineBadges.push({
                  x: endX,
                  y: endY + (isDown ? -10 : 12),
                  text: "TL BRK",
                  color: isDown ? "#34d399" : "#fb7185",
                });
              }
            } else if (showPrimaryLabels && endY >= 12 && endY <= h - 12) {
              labels.push({
                y: endY,
                text: `${isDown ? "TL▼" : "TL▲"} ${tl.touches}t`,
                color: isDown ? "#fb7185" : "#34d399",
                bg: "rgba(11, 15, 25, 0.88)",
                priority: 3,
              });
            }
          }
        }

        // 5. CHoCH / BOS horizontal break segments
        if (opts.choch && data.structure_breaks && data.structure_breaks.length > 0) {
          for (const br of data.structure_breaks) {
            const x1 = toX(br.t_start);
            const x2 = toX(br.t_end);
            const y = toY(br.price);
            if (y === null || x2 === null) continue;
            const startX = x1 !== null ? Math.max(0, x1) : Math.max(0, x2 - 60);
            if (x2 <= startX) continue;
            const isBull = br.kind.startsWith("BULL");
            const isChoch = br.kind.includes("CHOCH");
            const col = isBull ? "rgba(52, 211, 153, 0.78)" : "rgba(251, 113, 133, 0.78)";
            ctx.strokeStyle = col;
            ctx.lineWidth = isChoch ? 1.25 : 1;
            ctx.setLineDash(isChoch ? [3, 3] : [2, 3]);
            ctx.beginPath();
            ctx.moveTo(startX, y);
            ctx.lineTo(x2, y);
            ctx.stroke();
            ctx.setLineDash([]);
            if (showPrimaryLabels) {
              inlineBadges.push({
                x: (startX + x2) / 2,
                y: y + (isBull ? -6 : 10),
                text: isChoch ? "CHoCH" : "BOS",
                color: isBull ? "#34d399" : "#fb7185",
              });
            }
          }
        }

        // 5b. Unmitigated liquidity pool dotted levels + stop-hunt sweep markers
        if (opts.zones && data.liquidity_targets && data.liquidity_targets.length > 0 && showSecondaryLabels) {
          for (const lp of data.liquidity_targets) {
            const x1 = toX(lp.time);
            const y = toY(lp.price);
            if (x1 === null || y === null || y < 8 || y > h - 8) continue;
            const isHigh = lp.kind.includes("UPPER");
            ctx.strokeStyle = isHigh ? "rgba(251, 113, 133, 0.28)" : "rgba(52, 211, 153, 0.28)";
            ctx.lineWidth = 0.85;
            ctx.setLineDash([2, 4]);
            ctx.beginPath();
            ctx.moveTo(Math.max(0, x1), y);
            ctx.lineTo(rightEdge, y);
            ctx.stroke();
            ctx.setLineDash([]);
          }
        }
        if (opts.choch && data.sweeps && data.sweeps.length > 0) {
          for (const sw of data.sweeps) {
            const sx = toX(sw.time);
            const sy = toY(sw.price);
            if (sx === null || sy === null || sx < 8 || sx > w - 8 || sy < 8 || sy > h - 8) continue;
            const isBull = sw.direction === 1;
            ctx.fillStyle = isBull ? "rgba(52, 211, 153, 0.88)" : "rgba(251, 113, 133, 0.88)";
            ctx.beginPath();
            if (isBull) {
              ctx.moveTo(sx, sy + 2);
              ctx.lineTo(sx - 3.5, sy + 8);
              ctx.lineTo(sx + 3.5, sy + 8);
            } else {
              ctx.moveTo(sx, sy - 2);
              ctx.lineTo(sx - 3.5, sy - 8);
              ctx.lineTo(sx + 3.5, sy - 8);
            }
            ctx.closePath();
            ctx.fill();
          }
        }

        // 6. V5 Active Armed Setup overlay (Retest, Breakout, Inval, TP1)
        const st = data.armed_setup;
        if (st && st.status === "ARMED") {
          const xStart = Math.max(0, toX(st.created_time) ?? (w * 0.45));
          const drawGuide = (price: number, color: string, dash: number[], label: string, prio: number) => {
            const y = toY(price);
            if (y === null) return;
            ctx.strokeStyle = color;
            ctx.lineWidth = 1.2;
            ctx.setLineDash(dash);
            ctx.beginPath();
            ctx.moveTo(xStart, y);
            ctx.lineTo(rightEdge, y);
            ctx.stroke();
            ctx.setLineDash([]);
            labels.push({ y, text: label, color, bg: "rgba(15, 23, 42, 0.92)", priority: prio });
          };
          drawGuide(st.retest_zone, "#38bdf8", [4, 3], "RETEST", 5);
          drawGuide(st.breakout_level, "#f59e0b", [4, 3], "BRK LVL", 5);
          drawGuide(st.invalidation_price, "#fb7185", [2, 2], "INVAL", 4);
          if (st.tp1_structural > 0) {
            drawGuide(st.tp1_structural, "#34d399", [6, 3], "TP1*", 4);
          }
        }

        // 7. Render crisp centered inline badges (CHoCH / BOS / FLAG / TL BRK)
        ctx.font = "700 9px Inter, system-ui, sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        for (const b of inlineBadges) {
          if (b.x < 16 || b.x > w - 16 || b.y < 10 || b.y > h - 10) continue;
          const tw = ctx.measureText(b.text).width + 6;
          ctx.fillStyle = "rgba(8, 12, 20, 0.82)";
          ctx.fillRect(b.x - tw / 2, b.y - 6.5, tw, 13);
          ctx.fillStyle = b.color;
          ctx.fillText(b.text, b.x, b.y);
        }

        // 8. Collision-free right-edge label pills
        const resolved = resolveCollisionFreeLabels(labels, h, 16);
        ctx.font = "700 9px Inter, system-ui, sans-serif";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        for (const lb of resolved) {
          const tw = ctx.measureText(lb.text).width + 8;
          const lx = Math.max(4, Math.min(w - tw - 4, labelX));
          ctx.fillStyle = lb.bg;
          ctx.fillRect(lx, lb.y - 7, tw, 14);
          ctx.strokeStyle = lb.color;
          ctx.lineWidth = 0.75;
          ctx.strokeRect(lx, lb.y - 7, tw, 14);
          ctx.fillStyle = lb.color;
          ctx.fillText(lb.text, lx + 4, lb.y);
        }
      } finally {
        ctx.restore();
      }
    });

    // Keep unused imports clean (positions helpers reserved for future pixel snapping)
    void positionsBox;
    void positionsLine;
  }
}

class AutoStructurePaneView implements IPrimitivePaneView {
  private readonly _renderer: AutoStructureRenderer;

  constructor(source: AutoStructurePrimitive) {
    this._renderer = new AutoStructureRenderer(source);
  }

  renderer(): IPrimitivePaneRenderer {
    return this._renderer;
  }
}

export class AutoStructurePrimitive extends PluginBase {
  private _data: AutoAnalysisResponse | null = null;
  private _options: AutoStructureLayerOptions = { ...DEFAULT_AUTO_STRUCT_OPTIONS };
  private _lastBarIndex = -1;
  private readonly _paneViews: AutoStructurePaneView[];

  constructor() {
    super();
    this._paneViews = [new AutoStructurePaneView(this)];
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  setState(data: AutoAnalysisResponse | null, options: AutoStructureLayerOptions, lastBarIndex: number): void {
    this._data = data;
    this._options = options;
    this._lastBarIndex = lastBarIndex;
    this.requestUpdate();
  }

  data(): AutoAnalysisResponse | null {
    return this._data;
  }

  options(): AutoStructureLayerOptions {
    return this._options;
  }

  lastBarIndex(): number {
    return this._lastBarIndex;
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
    this._data = null;
    super.detached();
  }
}
