import type { AutoscaleInfo, IPrimitivePaneRenderer, IPrimitivePaneView, Logical } from "lightweight-charts";
import { PluginBase } from "@tradingview/lwc-toolkit/plugin-base";
import { positionsBox, positionsLine } from "@tradingview/lwc-toolkit/dimensions/positions";
import type { PredictiveHeatmapCell, PredictiveHeatmapResponse } from "../api/client";

export interface HeatmapCellColor {
  fill: string;
  alpha: number;
}

export function computeHeatmapCellColor(
  probDensity: number,
  maxDensity: number,
  directionBias: number,
  newsDamped: boolean,
): HeatmapCellColor {
  const norm = maxDensity > 1e-6 ? Math.min(1, Math.max(0, probDensity / maxDensity)) : 0;
  const maxAlpha = newsDamped ? 0.28 : 0.50;
  // Balanced sub-linear gamma ensures both Bull (green) and Bear (red) bands stay clearly visible
  const alpha = Math.max(0.04, Math.min(maxAlpha, Math.pow(norm, 0.85) * maxAlpha));
  if (directionBias > 0) {
    return { fill: `rgba(16, 185, 129, ${alpha.toFixed(3)})`, alpha };
  }
  if (directionBias < 0) {
    return { fill: `rgba(244, 63, 94, ${alpha.toFixed(3)})`, alpha };
  }
  return { fill: `rgba(56, 189, 248, ${(alpha * 0.72).toFixed(3)})`, alpha: alpha * 0.72 };
}

export interface ProjectedCell {
  x1: number;
  x2: number;
  y1: number;
  y2: number;
  fill: string;
}

export function projectHeatmapCells(
  cells: readonly PredictiveHeatmapCell[],
  lastBarIndex: number,
  newsDamped: boolean,
  logicalToX: (idx: number) => number | null,
  priceToY: (price: number) => number | null,
): ProjectedCell[] {
  if (cells.length === 0 || lastBarIndex < 0) return [];

  let maxD = 0;
  let maxBull = 0;
  let maxBear = 0;
  for (const c of cells) {
    if (c.prob_density > maxD) maxD = c.prob_density;
    if (c.direction_bias > 0 && c.prob_density > maxBull) maxBull = c.prob_density;
    if (c.direction_bias < 0 && c.prob_density > maxBear) maxBear = c.prob_density;
  }
  if (maxD <= 0) return [];

  const x0 = logicalToX(lastBarIndex);
  const xPrev = lastBarIndex > 0 ? logicalToX(lastBarIndex - 1) : null;
  const fallbackStep = x0 !== null && xPrev !== null && x0 > xPrev ? x0 - xPrev : 8;

  const resolveX = (offset: number): number | null => {
    const direct = logicalToX(lastBarIndex + offset);
    if (direct !== null) return direct;
    if (x0 !== null) return x0 + offset * fallbackStep;
    return null;
  };

  const out: ProjectedCell[] = [];
  for (const c of cells) {
    if (c.prob_density < 0.004) continue;
    const x1 = resolveX(c.time_offset_bars - 0.5);
    const x2 = resolveX(c.time_offset_bars + 0.5);
    const y1 = priceToY(c.price_high);
    const y2 = priceToY(c.price_low);
    if (x1 === null || x2 === null || y1 === null || y2 === null) continue;
    // Blend global and per-side maxima so the weaker side remains visibly legible
    const sideMax = c.direction_bias > 0 ? maxBull : c.direction_bias < 0 ? maxBear : maxD;
    const refMax = sideMax > 0 ? 0.55 * maxD + 0.45 * sideMax : maxD;
    const color = computeHeatmapCellColor(c.prob_density, refMax, c.direction_bias, newsDamped);
    out.push({ x1, x2, y1, y2, fill: color.fill });
  }
  return out;
}

function inferPriceDecimals(price: number): number {
  if (!Number.isFinite(price) || price === 0) return 2;
  if (price >= 100) return 2;
  if (price >= 5) return 3;
  return 5;
}

function drawPillTag(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  text: string,
  borderColor: string,
  textColor: string,
  dprH: number,
  dprV: number,
): void {
  const fontPx = Math.max(11, Math.round(11 * dprV));
  ctx.font = `700 ${fontPx}px Inter, -apple-system, sans-serif`;
  const metrics = ctx.measureText(text);
  const padX = 5 * dprH;
  const boxW = metrics.width + padX * 2;
  const boxH = fontPx + 6 * dprV;
  const bx = x + 4 * dprH;
  const by = y - boxH / 2;

  ctx.fillStyle = "rgba(11, 14, 17, 0.88)";
  ctx.strokeStyle = borderColor;
  ctx.lineWidth = Math.max(1, dprV);
  ctx.setLineDash([]);
  ctx.beginPath();
  if (typeof ctx.roundRect === "function") {
    ctx.roundRect(bx, by, boxW, boxH, 4 * dprV);
  } else {
    ctx.rect(bx, by, boxW, boxH);
  }
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = textColor;
  ctx.textBaseline = "middle";
  ctx.fillText(text, bx + padX, y + 0.5 * dprV);
}

class HeatmapPaneRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly _source: HeatmapPrimitive) {}

  draw(target: Parameters<IPrimitivePaneRenderer["draw"]>[0]): void {
    const chart = this._source.chartOrNull();
    const series = this._source.seriesOrNull();
    const data = this._source.data();
    const lastIdx = this._source.lastBarIndex();
    if (!chart || !series || !data || !data.model_ready || !data.path_a || !data.path_b || lastIdx < 0) return;
    const pathA = data.path_a;
    const pathB = data.path_b;

    const timeScale = chart.timeScale();
    if (!timeScale.getVisibleLogicalRange()) return;

    const logicalToX = (idx: number): number | null => timeScale.logicalToCoordinate(idx as Logical);
    const priceToY = (px: number): number | null => series.priceToCoordinate(px);

    const projected = projectHeatmapCells(data.cells, lastIdx, data.news_damped, logicalToX, priceToY);

    const xAnchor = logicalToX(lastIdx);
    const xPrev = lastIdx > 0 ? logicalToX(lastIdx - 1) : null;
    const step = xAnchor !== null && xPrev !== null && xAnchor > xPrev ? xAnchor - xPrev : 8;
    const resolveX = (off: number): number | null => {
      const d = logicalToX(lastIdx + off);
      if (d !== null) return d;
      return xAnchor !== null ? xAnchor + off * step : null;
    };

    const projectPath = (pts: { time_offset_bars: number; price: number }[]) => {
      const coords: { x: number; y: number; price: number }[] = [];
      const yStart = priceToY(data.last_close);
      if (xAnchor !== null && yStart !== null) {
        coords.push({ x: xAnchor, y: yStart, price: data.last_close });
      }
      for (const p of pts) {
        const px = resolveX(p.time_offset_bars);
        const py = priceToY(p.price);
        if (px !== null && py !== null) coords.push({ x: px, y: py, price: p.price });
      }
      return coords;
    };

    const pathACoords = projectPath(pathA.waypoints);
    const pathBCoords = projectPath(pathB.waypoints);
    const yInv = data.invalidation_price !== null && data.invalidation_price !== undefined ? priceToY(data.invalidation_price) : null;
    const xEnd = resolveX(16);
    const yStart = priceToY(data.last_close);

    // P25-P75 Probability Cone coordinates
    const coneUpper: { x: number; y: number }[] = [];
    const coneLower: { x: number; y: number }[] = [];
    if (data.cone && data.cone.length > 0 && xAnchor !== null && yStart !== null) {
      coneUpper.push({ x: xAnchor, y: yStart });
      coneLower.push({ x: xAnchor, y: yStart });
      for (const c of data.cone) {
        const cx = resolveX(c.time_offset_bars);
        const cyHi = priceToY(c.high);
        const cyLo = priceToY(c.low);
        if (cx !== null && cyHi !== null && cyLo !== null) {
          coneUpper.push({ x: cx, y: cyHi });
          coneLower.push({ x: cx, y: cyLo });
        }
      }
    }

    const tzLowY = data.target_zone ? priceToY(data.target_zone.low) : null;
    const tzHighY = data.target_zone ? priceToY(data.target_zone.high) : null;
    const xTz1 = resolveX(10);
    const xTz2 = resolveX(16);

    if (projected.length === 0 && pathACoords.length < 2) return;

    const digits = inferPriceDecimals(data.last_close);
    const isNeutral = data.verdict === "NEUTRAL";
    const isBull = pathA.direction >= 0;

    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      const dprH = scope.horizontalPixelRatio;
      const dprV = scope.verticalPixelRatio;
      ctx.save();
      try {
        // 1. P25-P75 Probability Corridor Cone (gives instant visual volatility range)
        if (coneUpper.length >= 2 && coneLower.length >= 2) {
          ctx.fillStyle = isNeutral
            ? "rgba(148, 163, 184, 0.08)"
            : isBull
              ? "rgba(16, 185, 129, 0.09)"
              : "rgba(244, 63, 94, 0.09)";
          ctx.beginPath();
          ctx.moveTo(coneUpper[0].x * dprH, coneUpper[0].y * dprV);
          for (let i = 1; i < coneUpper.length; i++) {
            ctx.lineTo(coneUpper[i].x * dprH, coneUpper[i].y * dprV);
          }
          for (let i = coneLower.length - 1; i >= 0; i--) {
            ctx.lineTo(coneLower[i].x * dprH, coneLower[i].y * dprV);
          }
          ctx.closePath();
          ctx.fill();
        }

        // 2. Render 2D probability density cells
        for (const cell of projected) {
          const xPos = positionsBox(cell.x1, cell.x2, dprH);
          const yPos = positionsBox(cell.y1, cell.y2, dprV);
          ctx.fillStyle = cell.fill;
          ctx.fillRect(xPos.position, yPos.position, xPos.length, yPos.length);
        }

        // 3. Highlight Target Zone Hotspot (+10..+16 bars)
        if (!isNeutral && tzLowY !== null && tzHighY !== null && xTz1 !== null && xTz2 !== null) {
          const xPos = positionsBox(xTz1, xTz2, dprH);
          const yPos = positionsBox(tzHighY, tzLowY, dprV);
          ctx.strokeStyle = isBull ? "rgba(52, 211, 153, 0.55)" : "rgba(251, 113, 133, 0.55)";
          ctx.lineWidth = Math.max(1, dprV);
          ctx.setLineDash([3 * dprH, 3 * dprH]);
          ctx.strokeRect(xPos.position, yPos.position, xPos.length, yPos.length);
        }

        // Collect right-edge pill tags and resolve vertical collisions cleanly
        const pendingTags: Array<{
          priority: number;
          x: number;
          y: number;
          text: string;
          borderColor: string;
          textColor: string;
        }> = [];

        // 4. Render Invalidation Level with clear right tag
        if (yInv !== null && xAnchor !== null && xEnd !== null && data.invalidation_price !== null) {
          const lineY = positionsLine(yInv, dprV, 1);
          const xPos = positionsBox(xAnchor, xEnd, dprH);
          ctx.strokeStyle = "rgba(245, 158, 11, 0.78)";
          ctx.lineWidth = Math.max(1, dprV);
          ctx.setLineDash([4 * dprH, 4 * dprH]);
          ctx.beginPath();
          ctx.moveTo(xPos.position, lineY.position);
          ctx.lineTo(xPos.position + xPos.length, lineY.position);
          ctx.stroke();

          pendingTags.push({
            priority: 2,
            x: xEnd * dprH,
            y: yInv * dprV,
            text: `Inval ${Number(data.invalidation_price).toFixed(digits)}`,
            borderColor: "rgba(245, 158, 11, 0.65)",
            textColor: "#fbbf24",
          });
        }

        // 5. Render Path B (secondary / pullback trajectory)
        if (pathBCoords.length >= 2) {
          ctx.strokeStyle = "rgba(148, 163, 184, 0.72)";
          ctx.lineWidth = Math.max(1, 1.3 * dprV);
          ctx.setLineDash([3 * dprH, 4 * dprH]);
          ctx.beginPath();
          ctx.moveTo(pathBCoords[0].x * dprH, pathBCoords[0].y * dprV);
          for (let i = 1; i < pathBCoords.length; i++) {
            ctx.lineTo(pathBCoords[i].x * dprH, pathBCoords[i].y * dprV);
          }
          ctx.stroke();

          const lastB = pathBCoords[pathBCoords.length - 1];
          pendingTags.push({
            priority: 1,
            x: lastB.x * dprH,
            y: lastB.y * dprV,
            text: `Alt ${pathB.t1.toFixed(digits)} (${(pathB.prob * 100).toFixed(0)}%)`,
            borderColor: "rgba(148, 163, 184, 0.5)",
            textColor: "#cbd5e1",
          });
        }

        // 6. Render Path A (dominant scenario trajectory) + arrowhead + Target tag
        if (pathACoords.length >= 2) {
          const lineColor = isNeutral
            ? "rgba(148, 163, 184, 0.85)"
            : isBull
              ? "rgba(52, 211, 153, 0.96)"
              : "rgba(251, 113, 133, 0.96)";
          ctx.strokeStyle = lineColor;
          ctx.lineWidth = Math.max(1.5, (isNeutral ? 1.5 : 2.2) * dprV);
          ctx.setLineDash(isNeutral ? [5 * dprH, 4 * dprH] : []);
          ctx.beginPath();
          ctx.moveTo(pathACoords[0].x * dprH, pathACoords[0].y * dprV);
          for (let i = 1; i < pathACoords.length; i++) {
            ctx.lineTo(pathACoords[i].x * dprH, pathACoords[i].y * dprV);
          }
          ctx.stroke();

          const pEnd = pathACoords[pathACoords.length - 1];
          const pPrev = pathACoords[pathACoords.length - 2];
          const angle = Math.atan2((pEnd.y - pPrev.y) * dprV, (pEnd.x - pPrev.x) * dprH);
          const headLen = 6 * dprV;
          ctx.setLineDash([]);
          ctx.fillStyle = lineColor;
          ctx.beginPath();
          ctx.moveTo(pEnd.x * dprH, pEnd.y * dprV);
          ctx.lineTo(pEnd.x * dprH - headLen * Math.cos(angle - Math.PI / 6), pEnd.y * dprV - headLen * Math.sin(angle - Math.PI / 6));
          ctx.lineTo(pEnd.x * dprH - headLen * Math.cos(angle + Math.PI / 6), pEnd.y * dprV - headLen * Math.sin(angle + Math.PI / 6));
          ctx.closePath();
          ctx.fill();

          const tagLabel = isNeutral
            ? `Range ${data.last_close.toFixed(digits)}`
            : `Target ${pathA.t1.toFixed(digits)} (${(pathA.prob * 100).toFixed(0)}%)`;
          pendingTags.push({
            priority: 3,
            x: pEnd.x * dprH,
            y: pEnd.y * dprV,
            text: tagLabel,
            borderColor: lineColor,
            textColor: isNeutral ? "#cbd5e1" : isBull ? "#6ee7b7" : "#fda4af",
          });
        }

        // Resolve vertical overlaps (priority: Target > Inval > Alt, minGap = 18 * dprV)
        const minGap = 18 * dprV;
        const maxH = scope.bitmapSize.height - 12 * dprV;
        const minH = 12 * dprV;
        pendingTags.sort((a, b) => b.priority - a.priority);
        const placedYs: number[] = [];
        for (const tag of pendingTags) {
          let ty = Math.max(minH, Math.min(maxH, tag.y));
          for (let attempt = 0; attempt < 6; attempt++) {
            const clash = placedYs.find((py) => Math.abs(py - ty) < minGap);
            if (clash === undefined) break;
            const shift = ty >= clash ? minGap : -minGap;
            ty = Math.max(minH, Math.min(maxH, clash + shift));
          }
          placedYs.push(ty);
          drawPillTag(ctx, tag.x, ty, tag.text, tag.borderColor, tag.textColor, dprH, dprV);
        }
      } finally {
        ctx.restore();
      }
    });
  }
}

class HeatmapPaneView implements IPrimitivePaneView {
  private readonly _renderer: HeatmapPaneRenderer;

  constructor(source: HeatmapPrimitive) {
    this._renderer = new HeatmapPaneRenderer(source);
  }

  renderer(): IPrimitivePaneRenderer {
    return this._renderer;
  }
}

export class HeatmapPrimitive extends PluginBase {
  private _data: PredictiveHeatmapResponse | null = null;
  private _lastBarIndex = -1;
  private readonly _paneViews: HeatmapPaneView[];

  constructor() {
    super();
    this._paneViews = [new HeatmapPaneView(this)];
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  autoscaleInfo(): AutoscaleInfo | null {
    if (!this._data || !this._data.model_ready || !this._data.path_a) return null;
    const vals = [this._data.last_close, this._data.path_a.t1];
    if (typeof this._data.invalidation_price === "number") vals.push(this._data.invalidation_price);
    if (this._data.path_b?.t1) vals.push(this._data.path_b.t1);
    const minValue = Math.min(...vals);
    const maxValue = Math.max(...vals);
    if (!Number.isFinite(minValue) || !Number.isFinite(maxValue)) return null;
    return { priceRange: { minValue, maxValue } };
  }

  setHeatmap(data: PredictiveHeatmapResponse | null, lastBarIndex: number): void {
    this._data = data;
    this._lastBarIndex = lastBarIndex;
    this.requestUpdate();
  }

  data(): PredictiveHeatmapResponse | null {
    return this._data;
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
    this._lastBarIndex = -1;
    super.detached();
  }
}
