import type { IChartApi, ISeriesApi, SeriesType, Time } from "lightweight-charts";
import { apiClient } from "../../api/client";
import { formatPrice } from "../../utils/symbolFormat";
import type { OhlcBar } from "../heikinAshi";
import { hitTestScreenDrawing, type ScreenPoint } from "./hitTestMath";
import { drawLabelPill, resolveTimeToX, setLineDash } from "./primitives/BaseDrawingPrimitive";
import { FibonacciPrimitive } from "./primitives/FibonacciPrimitive";
import { HorizontalLinePrimitive } from "./primitives/HorizontalLinePrimitive";
import { RectanglePrimitive } from "./primitives/RectanglePrimitive";
import { RiskRewardPrimitive } from "./primitives/RiskRewardPrimitive";
import { TextPrimitive } from "./primitives/TextPrimitive";
import { TrendlinePrimitive } from "./primitives/TrendlinePrimitive";
import {
  MAX_UNDO_STACK,
  TOUCH_HIT_RADIUS_PX,
  type AlertCondition,
  type AnchorPoint,
  type DrawingCommand,
  type DrawingObject,
  type DrawingStyle,
  type DrawingToolPreset,
  type DrawingToolType,
  type DrawingVariant,
  type IDrawingManager,
  type LineStyleName,
} from "./types";

const TRASH_CHIP_SVG =
  '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M6 6l1 14h10l1-14"/><path d="M10 11v6"/><path d="M14 11v6"/></svg>';
const LOCK_CHIP_SVG =
  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>';

const LOCAL_ECHO_GUARD_MS = 4000;
const TAP_SELECT_MAX_MOVE_PX = 22;
const DRAG_MIN_MOVE_PX = 6;
const ERASER_HIT_RADIUS_PX = 34;

function sanitizePoints(pts: AnchorPoint[]): AnchorPoint[] {
  return pts
    .filter((p) => Number.isFinite(p.time) && Number.isFinite(p.price))
    .map((p) => ({ time: Math.round(p.time), price: Number(p.price) }));
}

function cloneDrawing(d: DrawingObject): DrawingObject {
  return {
    ...d,
    points: sanitizePoints(d.points),
    style: { ...d.style, fibLevels: d.style.fibLevels ? [...d.style.fibLevels] : undefined },
  };
}

function pointsChanged(a: AnchorPoint[], b: AnchorPoint[]): boolean {
  if (a.length !== b.length) return true;
  for (let i = 0; i < a.length; i++) {
    if (Math.round(a[i].time) !== Math.round(b[i].time) || Math.abs(a[i].price - b[i].price) > 1e-10) {
      return true;
    }
  }
  return false;
}

function requiredPoints(tool: DrawingToolType): number {
  if (tool === "hline" || tool === "text" || tool === "rr_long" || tool === "rr_short") return 1;
  if (tool === "fib_ext") return 3;
  return 2;
}

const FULL_SCROLL_OPTS = {
  mouseWheel: true,
  pressedMouseMove: true,
  horzTouchDrag: true,
  vertTouchDrag: true,
};

const FULL_SCALE_OPTS = {
  axisPressedMouseMove: { time: true, price: true },
  mouseWheel: true,
  pinch: true,
};

interface DragState {
  id: string;
  anchorIndex: number | null;
  before: DrawingObject;
  draft: DrawingObject;
  startPt: ScreenPoint;
  origPts: AnchorPoint[];
  pointerId: number;
  moved: boolean;
}

interface PendingTouchTap {
  id: string;
  startPt: ScreenPoint;
  pointerId: number;
}

export class DrawingManager implements IDrawingManager {
  private _activeTool: DrawingToolType | null = null;
  private _activeVariant: DrawingVariant | undefined = undefined;
  private _activePreset: DrawingToolPreset | null = null;
  private _eraserMode = false;
  private _selectedId: string | null = null;
  private _magnetEnabled = true;
  private _drawings: DrawingObject[] = [];
  private _undoStack: DrawingCommand[] = [];
  private _redoStack: DrawingCommand[] = [];
  private _symbol = "XAUUSD";
  private _timeframe = "15m";
  private _bars: OhlcBar[] = [];

  private _chart: IChartApi | null = null;
  private _series: ISeriesApi<SeriesType> | null = null;
  private _container: HTMLElement | null = null;
  private _overlayCanvas: HTMLCanvasElement | null = null;
  private _overlayCtx: CanvasRenderingContext2D | null = null;
  private _deleteChipEl: HTMLButtonElement | null = null;
  private _posRafId: number | null = null;
  private _onRangeChangeBound = () => this._scheduleDeleteChipPosition();
  private _onSizeChangeBound = () => {
    this.syncOverlayGeometry();
    this._scheduleDeleteChipPosition();
  };
  private _resizeObs: ResizeObserver | null = null;
  private _overlaySize = { w: 0, h: 0, dpr: 1 };

  private _trendlinePrim = new TrendlinePrimitive();
  private _hlinePrim = new HorizontalLinePrimitive();
  private _rectPrim = new RectanglePrimitive();
  private _fibPrim = new FibonacciPrimitive();
  private _textPrim = new TextPrimitive();
  private _rrPrim = new RiskRewardPrimitive();

  private _pendingPoints: AnchorPoint[] = [];
  private _pendingStartPx: ScreenPoint | null = null;
  private _hoverPoint: AnchorPoint | null = null;
  private _activeCreatePointerId: number | null = null;
  private _defaultFibLevels: number[] = [0, 0.236, 0.382, 0.5, 0.618, 0.705, 0.786, 1];
  private _dragState: DragState | null = null;
  private _pendingTouchTap: PendingTouchTap | null = null;
  private _rafId: number | null = null;
  private _pendingMoveEvent: PointerEvent | null = null;
  private _listeners = new Set<() => void>();
  private _localMutatedAt = new Map<string, number>();
  private _unconfirmedIds = new Set<string>();
  private _deletedLocallyAt = new Map<string, number>();
  private _textPromptHandler: ((defaultText: string, cb: (val: string | null) => void) => void) | null = null;
  private _syncErrorHandler: ((msg: string) => void) | null = null;
  private _deleteSuccessHandler: (() => void) | null = null;

  private _onOverlayDownBound = (e: PointerEvent) => this.handleOverlayPointerDown(e);
  private _onOverlayMoveBound = (e: PointerEvent) => this.handlePointerMove(e);
  private _onOverlayUpBound = (e: PointerEvent) => this.handlePointerUp(e);
  private _onContainerDownBound = (e: PointerEvent) => this.handleContainerPointerDown(e);
  private _onContainerWheelBound = () => {
    if (this._selectedId !== null && this._dragState === null) {
      this._scheduleDeleteChipPosition();
    }
  };
  private _onContainerMovePosBound = (e: PointerEvent) => {
    if (this._selectedId !== null && this._dragState === null && (e.buttons !== 0 || e.pointerType === "touch")) {
      this._scheduleDeleteChipPosition();
    }
  };
  private _onWindowMoveBound = (e: PointerEvent) => this.handlePointerMove(e);
  private _onWindowUpBound = (e: PointerEvent) => this.handlePointerUp(e);
  private _onTouchMoveGuardBound = (e: TouchEvent) => {
    if (this._activeTool !== null || this._dragState !== null) {
      e.preventDefault();
    }
  };

  get activeTool(): DrawingToolType | null {
    return this._activeTool;
  }
  get activePreset(): DrawingToolPreset | null {
    return this._activePreset;
  }
  get eraserMode(): boolean {
    return this._eraserMode;
  }
  get selectedId(): string | null {
    return this._selectedId;
  }
  get magnetEnabled(): boolean {
    return this._magnetEnabled;
  }
  get canUndo(): boolean {
    return this._undoStack.length > 0;
  }
  get canRedo(): boolean {
    return this._redoStack.length > 0;
  }
  get drawings(): readonly DrawingObject[] {
    return this._drawings;
  }
  get pendingCount(): number {
    return this._pendingPoints.length;
  }
  get requiredCount(): number {
    return this._activeTool ? requiredPoints(this._activeTool) : 0;
  }
  get defaultFibLevels(): readonly number[] {
    return this._defaultFibLevels;
  }
  get selectedDrawing(): DrawingObject | null {
    return this._drawings.find((d) => d.id === this._selectedId) ?? null;
  }

  subscribe(fn: () => void): () => void {
    this._listeners.add(fn);
    return () => this._listeners.delete(fn);
  }

  setTextPromptHandler(fn: ((defaultText: string, cb: (val: string | null) => void) => void) | null): void {
    this._textPromptHandler = fn;
  }

  setSyncErrorHandler(fn: ((msg: string) => void) | null): void {
    this._syncErrorHandler = fn;
  }

  setDeleteSuccessHandler(fn: (() => void) | null): void {
    this._deleteSuccessHandler = fn;
  }

  private markLocalMutation(id: string): void {
    this._localMutatedAt.set(id, Date.now());
  }

  private isLocalEchoProtected(id: string): boolean {
    if (this._dragState?.id === id) return true;
    const at = this._localMutatedAt.get(id);
    if (at !== undefined && Date.now() - at < LOCAL_ECHO_GUARD_MS) return true;
    if (this._unconfirmedIds.has(id)) return true;
    return false;
  }

  private reportSyncError(action: string, err: unknown): void {
    const detail = err instanceof Error ? err.message : String(err);
    this._syncErrorHandler?.(`خطا در ذخیره ترسیم (${action}): ${detail}`);
  }

  private syncCommittedPrimitives(): void {
    const hiddenId = this._dragState?.id ?? null;
    const list = hiddenId ? this._drawings.filter((d) => d.id !== hiddenId) : this._drawings;
    this._trendlinePrim.setBars(this._bars);
    this._hlinePrim.setBars(this._bars);
    this._rectPrim.setBars(this._bars);
    this._fibPrim.setBars(this._bars);
    this._textPrim.setBars(this._bars);
    this._rrPrim.setBars(this._bars);
    this._trendlinePrim.setDrawings(list, this._selectedId);
    this._hlinePrim.setDrawings(list, this._selectedId);
    this._rectPrim.setDrawings(list, this._selectedId);
    this._fibPrim.setDrawings(list, this._selectedId);
    this._textPrim.setDrawings(list, this._selectedId);
    this._rrPrim.setDrawings(list, this._selectedId);
  }

  private emit(): void {
    this.syncCommittedPrimitives();
    this.drawPreviewOverlay();
    this._updateDeleteChip();
    for (const fn of this._listeners) fn();
  }

  private _scheduleDeleteChipPosition(): void {
    if (this._posRafId !== null) return;
    this._posRafId = requestAnimationFrame(() => {
      this._posRafId = null;
      this._updateDeleteChip();
    });
  }

  private _updateDeleteChip(): void {
    const btn = this._deleteChipEl;
    if (!btn) return;
    const shouldHide = this._activeTool !== null || this._eraserMode || this._dragState !== null || !this._selectedId;
    if (shouldHide) {
      btn.style.display = "none";
      return;
    }
    const d = this._drawings.find((x) => x.id === this._selectedId);
    const pos = this.getSelectedAnchorScreenPos();
    if (!d || !pos) {
      btn.style.display = "none";
      return;
    }
    const lockedFlag = d.locked ? "1" : "0";
    if (btn.dataset.locked !== lockedFlag) {
      btn.dataset.locked = lockedFlag;
      btn.innerHTML = d.locked ? LOCK_CHIP_SVG : TRASH_CHIP_SVG;
    }
    btn.style.display = "flex";
    btn.title = d.locked ? "قفل است" : "حذف ترسیم";
    btn.setAttribute("aria-label", d.locked ? "ترسیم قفل است" : "حذف ترسیم");
    btn.style.opacity = d.locked ? "0.8" : "1";
    btn.style.transform = `translate3d(${Math.round(pos.x)}px, ${Math.round(pos.y)}px, 0) translate(-50%, -50%)`;
  }

  private syncOverlayGeometry(): void {
    const canvas = this._overlayCanvas;
    const container = this._container;
    if (!canvas || !container) return;
    let rightInset = 54;
    let bottomInset = 24;
    if (this._chart) {
      try {
        rightInset = Math.max(0, Math.round(this._chart.priceScale("right").width() || 54));
        bottomInset = Math.max(0, Math.round(this._chart.timeScale().height() || 24));
      } catch {
        // fallback defaults
      }
    }
    const w = Math.max(0, container.clientWidth);
    const h = Math.max(0, container.clientHeight);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
    // Keep interactive clip bounds strictly inside plot area via clip-path or pointer checks
    canvas.dataset.rightInset = String(rightInset);
    canvas.dataset.bottomInset = String(bottomInset);
    const targetW = Math.round(w * dpr);
    const targetH = Math.round(h * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH || this._overlaySize.dpr !== dpr) {
      canvas.width = targetW;
      canvas.height = targetH;
      this._overlaySize = { w, h, dpr };
    }
    this._updateOverlayInteractive();
  }

  private _updateOverlayInteractive(): void {
    const canvas = this._overlayCanvas;
    if (!canvas) return;
    const capture = this._activeTool !== null || this._eraserMode || this._dragState !== null;
    canvas.style.pointerEvents = capture ? "auto" : "none";
    canvas.style.cursor = this._eraserMode
      ? "crosshair"
      : this._activeTool !== null
        ? "crosshair"
        : this._dragState
          ? "grabbing"
          : "default";
    canvas.style.touchAction = capture ? "none" : "auto";
  }

  private clearPreviewOverlay(): void {
    const ctx = this._overlayCtx;
    if (!ctx) return;
    const { w, h, dpr } = this._overlaySize;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
  }

  private _toScreen(pt: AnchorPoint): ScreenPoint | null {
    if (!this._chart || !this._series) return null;
    const x = resolveTimeToX(this._chart, pt.time, this._bars);
    const y = this._series.priceToCoordinate(pt.price);
    if (x === null || y === null) return null;
    return { x, y };
  }

  private _drawPreviewObject(ctx: CanvasRenderingContext2D, d: DrawingObject, isDraft: boolean): void {
    const color = d.style.color || "#3b82f6";
    const width = d.style.width || 2;
    const pts = d.points.map((p) => this._toScreen(p));

    ctx.save();
    if (d.tool_type === "hline" && pts[0]) {
      if (d.style.variant === "vline") {
        const x = pts[0].x;
        ctx.beginPath();
        setLineDash(ctx, isDraft ? "dashed" : d.style.lineStyle, 1);
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.moveTo(x, 0);
        ctx.lineTo(x, this._overlaySize.h);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.font = "600 10.5px Vazirmatn, system-ui, sans-serif";
        const dt = new Date(d.points[0].time * 1000).toISOString().slice(5, 16).replace("T", " ");
        drawLabelPill(ctx, d.label ? `${d.label} · ${dt}` : dt, Math.max(4, x + 5), 22, "#f0f4f8", "rgba(11,14,20,0.9)", color);
        this._drawHandle(ctx, { x, y: this._overlaySize.h * 0.5 }, color);
      } else {
        const y = pts[0].y;
        ctx.beginPath();
        setLineDash(ctx, isDraft ? "dashed" : d.style.lineStyle, 1);
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.moveTo(0, y);
        ctx.lineTo(this._overlaySize.w, y);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.font = "600 10.5px Vazirmatn, system-ui, sans-serif";
        const pxStr = formatPrice(d.symbol, d.points[0].price);
        drawLabelPill(ctx, d.label ? `${d.label} · ${pxStr}` : pxStr, 8, y - 4, "#f0f4f8", "rgba(11,14,20,0.9)", color);
        this._drawHandle(ctx, { x: this._overlaySize.w * 0.5, y }, color);
      }
    } else if (d.tool_type === "trendline" && pts[0] && pts[1]) {
      if (d.style.variant === "measure") {
        const x = Math.min(pts[0].x, pts[1].x);
        const y = Math.min(pts[0].y, pts[1].y);
        const w = Math.abs(pts[1].x - pts[0].x);
        const h = Math.abs(pts[1].y - pts[0].y);
        const isUp = d.points[1].price >= d.points[0].price;
        ctx.fillStyle = isUp ? "rgba(16, 185, 129, 0.16)" : "rgba(244, 63, 94, 0.16)";
        ctx.fillRect(x, y, w, h);
        ctx.strokeStyle = isUp ? "rgba(16, 185, 129, 0.8)" : "rgba(244, 63, 94, 0.8)";
        ctx.setLineDash([4, 3]);
        ctx.strokeRect(x, y, w, h);
        ctx.setLineDash([]);
        const diff = d.points[1].price - d.points[0].price;
        const pct = d.points[0].price !== 0 ? (diff / d.points[0].price) * 100 : 0;
        const mins = Math.round(Math.abs(d.points[1].time - d.points[0].time) / 60);
        const dur = mins >= 1440 ? `${(mins / 1440).toFixed(1)}d` : mins >= 60 ? `${(mins / 60).toFixed(1)}h` : `${mins}m`;
        ctx.font = "600 10px Vazirmatn, system-ui, sans-serif";
        drawLabelPill(
          ctx,
          `${diff >= 0 ? "+" : ""}${formatPrice(d.symbol, diff)} (${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%) · ${dur}`,
          x + 6,
          Math.max(18, y - 6),
          "#f0f4f8",
          isUp ? "rgba(5, 150, 105, 0.92)" : "rgba(190, 18, 60, 0.92)",
        );
      } else {
        const dx = pts[1].x - pts[0].x;
        const dy = pts[1].y - pts[0].y;
        const slope = Math.abs(dx) > 1e-6 ? dy / dx : 0;
        const extL = Boolean(d.style.extendLeft || d.style.variant === "extended");
        const extR = Boolean(d.style.extendRight || d.style.variant === "ray" || d.style.variant === "extended");
        let ax = pts[0].x;
        let ay = pts[0].y;
        let bx = pts[1].x;
        let by = pts[1].y;
        if (Math.abs(dx) > 1e-6 && extR) {
          bx = dx >= 0 ? this._overlaySize.w : 0;
          by = pts[0].y + (bx - pts[0].x) * slope;
        }
        if (Math.abs(dx) > 1e-6 && extL) {
          ax = dx >= 0 ? 0 : this._overlaySize.w;
          ay = pts[0].y + (ax - pts[0].x) * slope;
        }
        ctx.beginPath();
        setLineDash(ctx, isDraft ? "dashed" : d.style.lineStyle, 1);
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.moveTo(ax, ay);
        ctx.lineTo(bx, by);
        ctx.stroke();
        ctx.setLineDash([]);
        if (d.style.variant === "arrow") {
          const ang = Math.atan2(pts[1].y - pts[0].y, pts[1].x - pts[0].x);
          const sz = 8 + width * 2;
          ctx.beginPath();
          ctx.fillStyle = color;
          ctx.moveTo(pts[1].x, pts[1].y);
          ctx.lineTo(pts[1].x - sz * Math.cos(ang - Math.PI / 6), pts[1].y - sz * Math.sin(ang - Math.PI / 6));
          ctx.lineTo(pts[1].x - sz * Math.cos(ang + Math.PI / 6), pts[1].y - sz * Math.sin(ang + Math.PI / 6));
          ctx.closePath();
          ctx.fill();
        }
      }
      this._drawHandle(ctx, pts[0], color);
      this._drawHandle(ctx, pts[1], color);
    } else if (d.tool_type === "rectangle" && pts[0] && pts[1]) {
      const rawX1 = Math.min(pts[0].x, pts[1].x);
      const rawX2 = Math.max(pts[0].x, pts[1].x);
      const x = d.style.extendLeft ? 0 : rawX1;
      const x2 = d.style.extendRight ? this._overlaySize.w : rawX2;
      const y = Math.min(pts[0].y, pts[1].y);
      const w = x2 - x;
      const h = Math.abs(pts[1].y - pts[0].y);
      ctx.globalAlpha = d.style.fillOpacity ?? 0.15;
      ctx.fillStyle = color;
      ctx.fillRect(x, y, w, h);
      ctx.globalAlpha = 1;
      setLineDash(ctx, isDraft ? "dashed" : d.style.lineStyle, 1);
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.strokeRect(x, y, w, h);
      if (d.style.showMidline) {
        ctx.beginPath();
        ctx.setLineDash([4, 4]);
        ctx.moveTo(x, y + h * 0.5);
        ctx.lineTo(x + w, y + h * 0.5);
        ctx.stroke();
      }
      ctx.setLineDash([]);
      this._drawHandle(ctx, pts[0], color);
      this._drawHandle(ctx, pts[1], color);
    } else if ((d.tool_type === "fib_retrace" || d.tool_type === "fib_ext") && pts[0] && pts[1]) {
      const x1 = Math.min(pts[0].x, pts[1].x);
      const x2 = Math.max(pts[0].x, pts[1].x);
      const levels = d.style.fibLevels ?? this._defaultFibLevels;
      const basePrice = d.tool_type === "fib_ext" && d.points[2] ? d.points[2].price : d.points[0].price;
      const span = d.points[1].price - d.points[0].price;
      ctx.font = "600 10px Vazirmatn, system-ui, sans-serif";
      for (const lvl of levels) {
        const lvlPrice = d.tool_type === "fib_ext" ? basePrice + span * lvl : d.points[1].price - span * lvl;
        const py = this._series?.priceToCoordinate(lvlPrice) ?? null;
        if (py === null) continue;
        ctx.beginPath();
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.setLineDash([4, 3]);
        ctx.moveTo(x1, py);
        ctx.lineTo(x2, py);
        ctx.stroke();
        ctx.setLineDash([]);
        drawLabelPill(ctx, `${lvl} (${formatPrice(d.symbol, lvlPrice)})`, x1 + 4, py - 3, "#f0f4f8", "rgba(11,14,20,0.82)", color);
      }
      this._drawHandle(ctx, pts[0], color);
      this._drawHandle(ctx, pts[1], color);
      if (pts[2]) this._drawHandle(ctx, pts[2], color);
    } else if ((d.tool_type === "rr_long" || d.tool_type === "rr_short") && pts[0] && pts[1] && pts[2]) {
      const x = Math.min(pts[0].x, pts[1].x);
      const w = Math.max(40, Math.abs(pts[1].x - pts[0].x));
      const ry = Math.min(pts[0].y, pts[1].y);
      const rh = Math.abs(pts[1].y - pts[0].y);
      ctx.fillStyle = "rgba(16, 185, 129, 0.22)";
      ctx.fillRect(x, ry, w, rh);
      ctx.strokeStyle = "rgba(16, 185, 129, 0.75)";
      ctx.strokeRect(x, ry, w, rh);
      const sy = Math.min(pts[0].y, pts[2].y);
      const sh = Math.abs(pts[2].y - pts[0].y);
      ctx.fillStyle = "rgba(244, 63, 94, 0.22)";
      ctx.fillRect(x, sy, w, sh);
      ctx.strokeStyle = "rgba(244, 63, 94, 0.75)";
      ctx.strokeRect(x, sy, w, sh);
      ctx.beginPath();
      ctx.strokeStyle = "#f0f4f8";
      ctx.lineWidth = 1.5;
      ctx.moveTo(x, pts[0].y);
      ctx.lineTo(x + w, pts[0].y);
      ctx.stroke();
      const risk = Math.abs(d.points[0].price - d.points[2].price);
      const reward = Math.abs(d.points[1].price - d.points[0].price);
      const rr = risk > 1e-9 ? (reward / risk).toFixed(2) : "0.00";
      ctx.font = "700 10.5px Vazirmatn, system-ui, sans-serif";
      drawLabelPill(
        ctx,
        `${d.tool_type === "rr_long" ? "LONG" : "SHORT"} 1:${rr} · SL ${formatPrice(d.symbol, d.points[2].price)} · TP ${formatPrice(d.symbol, d.points[1].price)}`,
        x + 4,
        Math.max(18, Math.min(pts[0].y, pts[1].y, pts[2].y) - 5),
        "#f0f4f8",
        "rgba(11,14,20,0.92)",
        d.tool_type === "rr_long" ? "rgba(16,185,129,0.75)" : "rgba(244,63,94,0.75)",
      );
      this._drawHandle(ctx, pts[0], "#f59e0b");
      this._drawHandle(ctx, pts[1], "#10b981");
      this._drawHandle(ctx, pts[2], "#f43f5e");
    } else if (d.tool_type === "text" && pts[0]) {
      ctx.font = `700 ${d.style.fontSize ?? 12}px Vazirmatn, system-ui, sans-serif`;
      drawLabelPill(ctx, d.label || "یادداشت", pts[0].x + 6, pts[0].y + 4, color, "rgba(11,14,20,0.9)", color);
      this._drawHandle(ctx, pts[0], color);
    }
    ctx.restore();
  }

  private _drawHandle(ctx: CanvasRenderingContext2D, pt: ScreenPoint, color: string): void {
    ctx.beginPath();
    ctx.arc(pt.x, pt.y, 6, 0, Math.PI * 2);
    ctx.fillStyle = "#0b0e11";
    ctx.fill();
    ctx.lineWidth = 2.2;
    ctx.strokeStyle = color;
    ctx.stroke();
  }

  private drawPreviewOverlay(): void {
    const ctx = this._overlayCtx;
    if (!ctx) return;
    const { w, h, dpr } = this._overlaySize;
    if (w <= 0 || h <= 0) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    // 1. Live drag ghost (smooth 60fps — zero LWC full repaint!)
    if (this._dragState) {
      this._drawPreviewObject(ctx, this._dragState.draft, false);
      return;
    }

    // 2. Active creation rubber-band preview
    if (this._activeTool && this._pendingPoints.length > 0 && this._hoverPoint) {
      const now = new Date().toISOString();
      const draft: DrawingObject = {
        id: "__preview__",
        symbol: this._symbol,
        timeframe: this._timeframe,
        tool_type: this._activeTool,
        label: "",
        points: [...this._pendingPoints, this._hoverPoint],
        style: {
          color: this._activeTool === "rr_long" ? "#10b981" : this._activeTool === "rr_short" ? "#f43f5e" : "#60a5fa",
          width: 2,
          lineStyle: "dashed",
          fillOpacity: 0.16,
          fibLevels: [...this._defaultFibLevels],
          variant: this._activeVariant,
          extendRight: this._activeVariant === "ray" || this._activeVariant === "extended",
          extendLeft: this._activeVariant === "extended",
        },
        visible: true,
        locked: false,
        alert_enabled: false,
        alert_condition: "cross",
        alert_triggered: false,
        created_at_utc: now,
        updated_at_utc: now,
      };
      this._drawPreviewObject(ctx, draft, true);
    } else if (this._activeTool && this._hoverPoint) {
      // Crosshair dot showing magnet snap target BEFORE first tap!
      const pt = this._toScreen(this._hoverPoint);
      if (pt) {
        ctx.save();
        ctx.strokeStyle = "rgba(96, 165, 250, 0.55)";
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(0, pt.y);
        ctx.lineTo(w, pt.y);
        ctx.moveTo(pt.x, 0);
        ctx.lineTo(pt.x, h);
        ctx.stroke();
        ctx.setLineDash([]);
        this._drawHandle(ctx, pt, "#60a5fa");
        ctx.restore();
      }
    }
  }

  attach(chart: IChartApi, series: ISeriesApi<SeriesType>, container: HTMLElement): void {
    this.detach();
    this._chart = chart;
    this._series = series;
    this._container = container;

    series.attachPrimitive(this._trendlinePrim);
    series.attachPrimitive(this._hlinePrim);
    series.attachPrimitive(this._rectPrim);
    series.attachPrimitive(this._fibPrim);
    series.attachPrimitive(this._textPrim);
    series.attachPrimitive(this._rrPrim);

    container.style.position = "relative";
    // Dedicated high-speed preview + touch-capture canvas layer over chart canvas
    const canvas = document.createElement("canvas");
    canvas.setAttribute("data-pip-draw-overlay", "1");
    canvas.style.position = "absolute";
    canvas.style.top = "0";
    canvas.style.left = "0";
    canvas.style.zIndex = "9";
    canvas.style.pointerEvents = "none";
    canvas.style.touchAction = "auto";
    canvas.style.userSelect = "none";
    (canvas.style as CSSStyleDeclaration & { webkitUserSelect?: string }).webkitUserSelect = "none";
    container.appendChild(canvas);
    this._overlayCanvas = canvas;
    this._overlayCtx = canvas.getContext("2d");

    // Live-tracking floating Delete icon attached directly next to the selected shape (60fps, zero React re-renders!)
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "shape-delete-chip";
    delBtn.style.display = "none";
    delBtn.dataset.locked = "0";
    delBtn.innerHTML = TRASH_CHIP_SVG;
    const stopAll = (ev: Event) => {
      ev.stopPropagation();
    };
    delBtn.addEventListener("pointerdown", stopAll);
    delBtn.addEventListener("mousedown", stopAll);
    delBtn.addEventListener("touchstart", stopAll, { passive: true });
    delBtn.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const targetId = this._selectedId;
      if (!targetId) return;
      const target = this._drawings.find((x) => x.id === targetId);
      if (!target) return;
      const haptic = (window as unknown as { Telegram?: { WebApp?: { HapticFeedback?: { impactOccurred?: (s: string) => void } } } })
        .Telegram?.WebApp?.HapticFeedback?.impactOccurred;
      if (target.locked) {
        haptic?.("light");
        this._syncErrorHandler?.("این ترسیم قفل است — ابتدا قفل آن را باز کنید");
        return;
      }
      haptic?.("medium");
      void this.deleteDrawing(targetId);
      this._deleteSuccessHandler?.();
    });
    container.appendChild(delBtn);
    this._deleteChipEl = delBtn;

    this.syncOverlayGeometry();

    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(() => {
        this.syncOverlayGeometry();
        this._scheduleDeleteChipPosition();
      });
      ro.observe(container);
      this._resizeObs = ro;
    }

    try {
      chart.timeScale().subscribeVisibleLogicalRangeChange(this._onRangeChangeBound);
      chart.timeScale().subscribeSizeChange(this._onSizeChangeBound);
    } catch {
      // ignore if unsupported
    }

    canvas.addEventListener("pointerdown", this._onOverlayDownBound);
    canvas.addEventListener("pointermove", this._onOverlayMoveBound);
    canvas.addEventListener("pointerup", this._onOverlayUpBound);
    canvas.addEventListener("pointercancel", this._onOverlayUpBound);
    container.addEventListener("pointerdown", this._onContainerDownBound, { capture: true });
    container.addEventListener("pointermove", this._onContainerMovePosBound, { passive: true });
    container.addEventListener("wheel", this._onContainerWheelBound, { passive: true });
    container.addEventListener("touchmove", this._onTouchMoveGuardBound, { passive: false });
    window.addEventListener("pointermove", this._onWindowMoveBound);
    window.addEventListener("pointerup", this._onWindowUpBound);
    window.addEventListener("pointercancel", this._onWindowUpBound);

    if (this._activeTool !== null) {
      chart.applyOptions({ handleScroll: false, handleScale: false });
    }
    this.emit();
  }

  detach(): void {
    if (this._rafId !== null) {
      cancelAnimationFrame(this._rafId);
      this._rafId = null;
    }
    if (this._posRafId !== null) {
      cancelAnimationFrame(this._posRafId);
      this._posRafId = null;
    }
    if (this._chart) {
      try {
        this._chart.timeScale().unsubscribeVisibleLogicalRangeChange(this._onRangeChangeBound);
        this._chart.timeScale().unsubscribeSizeChange(this._onSizeChangeBound);
      } catch {
        // ignore if destroyed
      }
    }
    this._pendingMoveEvent = null;
    this._dragState = null;
    this._pendingTouchTap = null;
    this._activeCreatePointerId = null;
    this._resizeObs?.disconnect();
    this._resizeObs = null;

    if (this._deleteChipEl) {
      this._deleteChipEl.remove();
      this._deleteChipEl = null;
    }

    if (this._overlayCanvas) {
      this._overlayCanvas.removeEventListener("pointerdown", this._onOverlayDownBound);
      this._overlayCanvas.removeEventListener("pointermove", this._onOverlayMoveBound);
      this._overlayCanvas.removeEventListener("pointerup", this._onOverlayUpBound);
      this._overlayCanvas.removeEventListener("pointercancel", this._onOverlayUpBound);
      this._overlayCanvas.remove();
      this._overlayCanvas = null;
      this._overlayCtx = null;
    }
    if (this._container) {
      this._container.style.touchAction = "auto";
      this._container.removeEventListener("pointerdown", this._onContainerDownBound, { capture: true });
      this._container.removeEventListener("pointermove", this._onContainerMovePosBound);
      this._container.removeEventListener("wheel", this._onContainerWheelBound);
      this._container.removeEventListener("touchmove", this._onTouchMoveGuardBound);
    }
    window.removeEventListener("pointermove", this._onWindowMoveBound);
    window.removeEventListener("pointerup", this._onWindowUpBound);
    window.removeEventListener("pointercancel", this._onWindowUpBound);
    if (this._series) {
      try {
        this._series.detachPrimitive(this._trendlinePrim);
        this._series.detachPrimitive(this._hlinePrim);
        this._series.detachPrimitive(this._rectPrim);
        this._series.detachPrimitive(this._fibPrim);
        this._series.detachPrimitive(this._textPrim);
        this._series.detachPrimitive(this._rrPrim);
      } catch {
        // chart already destroyed
      }
    }
    this._chart = null;
    this._series = null;
    this._container = null;
  }

  setContext(symbol: string, timeframe: string, bars: OhlcBar[]): void {
    const barsChanged = this._bars !== bars;
    this._symbol = symbol;
    this._timeframe = timeframe;
    this._bars = bars;
    this._trendlinePrim.setBars(bars);
    this._hlinePrim.setBars(bars);
    this._rectPrim.setBars(bars);
    this._fibPrim.setBars(bars);
    this._textPrim.setBars(bars);
    this._rrPrim.setBars(bars);
    if (barsChanged && this._selectedId !== null) {
      this._scheduleDeleteChipPosition();
    }
  }

  deselect(): void {
    if (this._selectedId !== null) {
      this._selectedId = null;
      this.emit();
    }
  }

  setActiveTool(tool: DrawingToolType | null): void {
    this._activeTool = tool;
    this._activeVariant = undefined;
    this._activePreset = tool;
    if (tool !== null) this._eraserMode = false;
    this._pendingPoints = [];
    this._pendingStartPx = null;
    this._hoverPoint = null;
    this._activeCreatePointerId = null;
    this._dragState = null;
    if (tool !== null) {
      this._selectedId = null;
    }
    if (this._chart) {
      this._chart.applyOptions(
        tool === null && !this._eraserMode
          ? { handleScroll: FULL_SCROLL_OPTS, handleScale: FULL_SCALE_OPTS }
          : { handleScroll: false, handleScale: false },
      );
    }
    this._updateOverlayInteractive();
    this.clearPreviewOverlay();
    this.emit();
  }

  setEraserMode(enabled: boolean): void {
    this._eraserMode = enabled;
    if (enabled) {
      this._activeTool = null;
      this._activeVariant = undefined;
      this._activePreset = null;
      this._selectedId = null;
      this._pendingPoints = [];
      this._pendingStartPx = null;
      this._hoverPoint = null;
    }
    if (this._chart) {
      this._chart.applyOptions(
        enabled || this._activeTool !== null
          ? { handleScroll: false, handleScale: false }
          : { handleScroll: FULL_SCROLL_OPTS, handleScale: FULL_SCALE_OPTS },
      );
    }
    this._updateOverlayInteractive();
    this.clearPreviewOverlay();
    this.emit();
  }

  getSelectedAnchorScreenPos(): ScreenPoint | null {
    if (!this._selectedId || !this._chart || !this._series || !this._container) return null;
    const d = this._drawings.find((x) => x.id === this._selectedId);
    if (!d || d.points.length === 0 || !d.visible) return null;
    const pts = d.points
      .map((p) => {
        const x = resolveTimeToX(this._chart, p.time, this._bars);
        const y = this._series!.priceToCoordinate(p.price);
        return x === null || y === null ? null : { x: Number(x), y: Number(y) };
      })
      .filter((p): p is ScreenPoint => p !== null);
    if (pts.length === 0) return null;

    const w = this._container.clientWidth || 320;
    const h = this._container.clientHeight || 300;
    const rightInset = Number(this._overlayCanvas?.dataset.rightInset ?? 54) || 54;
    const bottomInset = Number(this._overlayCanvas?.dataset.bottomInset ?? 24) || 24;
    const plotW = Math.max(80, w - rightInset);
    const plotH = Math.max(80, h - bottomInset);

    const minX = Math.min(...pts.map((p) => p.x));
    const maxX = Math.max(...pts.map((p) => p.x));
    const minY = Math.min(...pts.map((p) => p.y));
    const maxY = Math.max(...pts.map((p) => p.y));

    let rawX = maxX + 20;
    let rawY = minY - 14;

    if (d.tool_type === "hline" && d.style.variant !== "vline") {
      if (pts[0].y < -12 || pts[0].y > plotH + 12) return null;
      // Place cleanly on the right side just above the line, avoiding price axis
      rawX = plotW - 24;
      rawY = pts[0].y - 22;
      if (rawY < 22) rawY = pts[0].y + 22;
    } else if (d.style.variant === "vline") {
      if (pts[0].x < -12 || pts[0].x > plotW + 12) return null;
      rawX = pts[0].x + 22;
      rawY = 48;
      if (rawX > plotW - 22) rawX = pts[0].x - 22;
    } else if (d.tool_type === "text") {
      if (pts[0].x < -12 || pts[0].x > plotW + 12 || pts[0].y < -12 || pts[0].y > plotH + 12) return null;
      rawX = pts[0].x - 20;
      rawY = pts[0].y - 24;
    } else {
      if (maxX < -12 || minX > plotW + 12 || maxY < -12 || minY > plotH + 12) return null;
      // Boxes, Fibs, RR, Trendlines: float just beside the top-right corner outside the shape
      if (rawX > plotW - 20) rawX = Math.max(22, minX - 20);
      if (rawY < 22) rawY = Math.min(plotH - 22, maxY + 20);
    }

    return {
      x: Math.max(20, Math.min(plotW - 18, rawX)),
      y: Math.max(20, Math.min(plotH - 18, rawY)),
    };
  }

  setActivePreset(preset: DrawingToolPreset | null): void {
    if (preset === null) {
      this.setActiveTool(null);
      return;
    }
    if (preset === "ray" || preset === "extended" || preset === "arrow" || preset === "measure") {
      this.setActiveTool("trendline");
      this._activeVariant = preset;
      this._activePreset = preset;
      this.emit();
      return;
    }
    if (preset === "vline") {
      this.setActiveTool("hline");
      this._activeVariant = "vline";
      this._activePreset = "vline";
      this.emit();
      return;
    }
    this.setActiveTool(preset);
  }

  setDefaultFibLevels(levels: number[]): void {
    const clean = Array.from(new Set(levels.filter((n) => Number.isFinite(n)))).sort((a, b) => a - b);
    if (clean.length > 0) {
      this._defaultFibLevels = clean;
      this.emit();
    }
  }

  async updateFibLevels(id: string, levels: number[]): Promise<void> {
    const clean = Array.from(new Set(levels.filter((n) => Number.isFinite(n)))).sort((a, b) => a - b);
    if (clean.length === 0) return;
    const target = this._drawings.find((d) => d.id === id);
    if (!target) return;
    const before = cloneDrawing(target);
    target.style = { ...target.style, fibLevels: clean };
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(target) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { style: target.style });
    } catch (err) {
      this.reportSyncError("fib", err);
    }
  }

  setMagnet(enabled: boolean): void {
    this._magnetEnabled = enabled;
    this.emit();
  }

  loadDrawings(symbol: string, items: DrawingObject[]): void {
    const symU = symbol.toUpperCase();
    const prevSameSym = this._symbol.toUpperCase() === symU;
    this._symbol = symbol;
    const now = Date.now();
    const incoming = items
      .filter((it) => {
        const delAt = this._deletedLocallyAt.get(it.id);
        return delAt === undefined || now - delAt > LOCAL_ECHO_GUARD_MS;
      })
      .map(cloneDrawing);

    if (prevSameSym) {
      // Preserve locally created / actively edited items if GET raced ahead of POST/PATCH!
      const mergedMap = new Map<string, DrawingObject>(incoming.map((d) => [d.id, d]));
      for (const local of this._drawings) {
        if (local.symbol.toUpperCase() === symU && this.isLocalEchoProtected(local.id)) {
          mergedMap.set(local.id, local);
        }
      }
      this._drawings = Array.from(mergedMap.values());
    } else {
      this._drawings = incoming;
      this._selectedId = null;
    }
    this.emit();
  }

  applyRemoteUpsert(item: DrawingObject): void {
    if (item.symbol.toUpperCase() !== this._symbol.toUpperCase()) return;
    // CRITICAL FIX: Never let WebSocket echoes overwrite an active drag or recent local edit!
    if (this.isLocalEchoProtected(item.id)) return;
    const delAt = this._deletedLocallyAt.get(item.id);
    if (delAt !== undefined && Date.now() - delAt < LOCAL_ECHO_GUARD_MS) return;

    const clean = cloneDrawing(item);
    const idx = this._drawings.findIndex((d) => d.id === clean.id);
    if (idx >= 0) {
      this._drawings[idx] = clean;
    } else {
      this._drawings.push(clean);
    }
    this.emit();
  }

  applyRemoteDelete(id: string): void {
    if (this.isLocalEchoProtected(id)) return;
    this._drawings = this._drawings.filter((d) => d.id !== id);
    if (this._selectedId === id) this._selectedId = null;
    this.emit();
  }

  private pushUndo(cmd: DrawingCommand): void {
    this._undoStack.push(cmd);
    if (this._undoStack.length > MAX_UNDO_STACK) {
      this._undoStack.shift();
    }
    this._redoStack = [];
  }

  private screenToAnchor(pt: ScreenPoint, allowMagnet = true, allowNoTime = false): AnchorPoint | null {
    if (!this._chart || !this._series) return null;
    const rawTime = this._chart.timeScale().coordinateToTime(pt.x);
    const rawPrice = this._series.coordinateToPrice(pt.y);
    if (rawPrice === null || !Number.isFinite(Number(rawPrice))) return null;

    let timeNum: number | null = null;
    if (rawTime !== null) {
      timeNum = typeof rawTime === "number" ? rawTime : Number(rawTime);
    } else if (this._bars.length >= 2) {
      const logical = this._chart.timeScale().coordinateToLogical(pt.x);
      const b0 = this._bars[0];
      const bLast = this._bars[this._bars.length - 1];
      const stepSec = Math.max(60, this._bars[this._bars.length - 1].time - this._bars[this._bars.length - 2].time);
      if (logical !== null && Number.isFinite(Number(logical))) {
        const li = Number(logical);
        if (li >= 0 && li < this._bars.length) {
          timeNum = this._bars[Math.round(li)].time;
        } else if (li >= this._bars.length) {
          timeNum = Math.round(bLast.time + (li - (this._bars.length - 1)) * stepSec);
        } else {
          timeNum = Math.round(b0.time + li * stepSec);
        }
      } else {
        const x1 = this._chart.timeScale().timeToCoordinate(this._bars[this._bars.length - 2].time as Time);
        const x2 = this._chart.timeScale().timeToCoordinate(bLast.time as Time);
        if (x1 !== null && x2 !== null && Math.abs(x2 - x1) > 0.01) {
          const dtPerPx = stepSec / (x2 - x1);
          timeNum = Math.round(bLast.time + (pt.x - x2) * dtPerPx);
        } else {
          timeNum = bLast.time;
        }
      }
    } else if (allowNoTime) {
      timeNum = this._bars.length > 0 ? this._bars[this._bars.length - 1].time : Math.floor(Date.now() / 1000);
    }
    if (timeNum === null || !Number.isFinite(timeNum)) return null;
    timeNum = Math.round(timeNum);

    let price = Number(rawPrice);

    if (allowMagnet && this._magnetEnabled && this._bars.length > 0) {
      let lo = 0;
      let hi = this._bars.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (this._bars[mid].time < timeNum) lo = mid + 1;
        else hi = mid;
      }
      const prevIdx = Math.max(0, lo - 1);
      const nearest =
        Math.abs(this._bars[prevIdx].time - timeNum) < Math.abs(this._bars[lo].time - timeNum)
          ? this._bars[prevIdx]
          : this._bars[lo];
      const candidates = [nearest.open, nearest.high, nearest.low, nearest.close];
      let snapped = candidates[0];
      let bestDp = Math.abs(snapped - price);
      for (const c of candidates) {
        const dp = Math.abs(c - price);
        if (dp < bestDp) {
          bestDp = dp;
          snapped = c;
        }
      }
      // Only snap when candle OHLC is reasonably close vertically (< 28px) so far taps stay accurate!
      const snapY = this._series.priceToCoordinate(snapped);
      if (snapY !== null && Math.abs(snapY - pt.y) <= 28) {
        price = snapped;
      }
    }
    return { time: timeNum, price };
  }

  private getPointer(e: PointerEvent): ScreenPoint | null {
    if (!this._container) return null;
    const rect = this._container.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }

  private _isOnAxis(pt: ScreenPoint): boolean {
    if (!this._container) return false;
    const rightW = Number(this._overlayCanvas?.dataset.rightInset ?? 54) || 54;
    const bottomH = Number(this._overlayCanvas?.dataset.bottomInset ?? 24) || 24;
    return pt.x >= this._container.clientWidth - rightW || pt.y >= this._container.clientHeight - bottomH;
  }

  private _hitTest(pt: ScreenPoint, radius: number, onlySelected = false): { d: DrawingObject; anchorIndex: number | null; dist: number } | null {
    if (!this._chart || !this._series) return null;
    let bestHit: { d: DrawingObject; anchorIndex: number | null; dist: number } | null = null;
    const list = onlySelected && this._selectedId ? this._drawings.filter((d) => d.id === this._selectedId) : this._drawings;
    for (const d of list) {
      const anchors = d.points.map((p) => {
        const x = resolveTimeToX(this._chart, p.time, this._bars);
        const y = this._series!.priceToCoordinate(p.price);
        return x === null || y === null ? null : { x, y };
      });
      const res = hitTestScreenDrawing(pt, d, anchors, radius);
      if (res && (!bestHit || res.distancePx < bestHit.dist)) {
        bestHit = { d, anchorIndex: res.anchorIndex, dist: res.distancePx };
      }
    }
    return bestHit;
  }

  private _finalizeCreatedDrawing(tool: DrawingToolType, customLabel?: string): void {
    const now = new Date().toISOString();
    const isFib = tool === "fib_retrace" || tool === "fib_ext";
    let pts = sanitizePoints(this._pendingPoints);
    if ((tool === "rr_long" || tool === "rr_short") && pts.length === 1) {
      const entry = pts[0];
      const stepSec =
        this._bars.length >= 2
          ? Math.max(60, this._bars[this._bars.length - 1].time - this._bars[this._bars.length - 2].time)
          : 900;
      let riskDist = Math.abs(entry.price) * 0.003;
      if (this._bars.length >= 10) {
        const tail = this._bars.slice(-30);
        const hi = Math.max(...tail.map((b) => b.high));
        const lo = Math.min(...tail.map((b) => b.low));
        if (hi > lo) riskDist = Math.max(riskDist * 0.25, (hi - lo) * 0.16);
      }
      const sign = tool === "rr_long" ? 1 : -1;
      const endTime = Math.round(entry.time + stepSec * 12);
      pts = [
        entry,
        { time: endTime, price: entry.price + sign * riskDist * 2 },
        { time: endTime, price: entry.price - sign * riskDist },
      ];
    }
    if (pts.length === 0) return;

    const defaultLabel =
      tool === "hline"
        ? ""
        : tool === "text"
          ? customLabel || "یادداشت"
          : `${this._timeframe.toUpperCase()} ${tool}`;
    const created: DrawingObject = {
      id: `drw_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
      symbol: this._symbol,
      timeframe: this._timeframe,
      tool_type: tool,
      label: customLabel !== undefined ? customLabel : defaultLabel,
      points: pts,
      style: {
        color:
          tool === "rr_long"
            ? "#10b981"
            : tool === "rr_short"
              ? "#f43f5e"
              : this._activeVariant === "measure"
                ? "#f59e0b"
                : "#3b82f6",
        width: 2,
        lineStyle: this._activeVariant === "vline" ? "dashed" : "solid",
        fillOpacity: 0.16,
        ...(isFib ? { fibLevels: [...this._defaultFibLevels], fibFill: true } : {}),
        ...(this._activeVariant ? { variant: this._activeVariant } : {}),
        ...(this._activeVariant === "ray" ? { extendRight: true } : {}),
        ...(this._activeVariant === "extended" ? { extendLeft: true, extendRight: true } : {}),
        ...(tool === "rectangle" ? { showMidline: false } : {}),
      },
      visible: true,
      locked: false,
      alert_enabled: false,
      alert_condition: "cross",
      alert_triggered: false,
      created_at_utc: now,
      updated_at_utc: now,
    };
    this._drawings.push(created);
    this._selectedId = created.id;
    this.markLocalMutation(created.id);
    this._unconfirmedIds.add(created.id);
    this.pushUndo({ type: "CREATE", before: null, after: cloneDrawing(created) });
    this._pendingPoints = [];
    this._pendingStartPx = null;
    this._hoverPoint = null;
    this._activeCreatePointerId = null;
    this.setActiveTool(null);
    void apiClient
      .upsertDrawing(created)
      .then(() => {
        this._unconfirmedIds.delete(created.id);
        // If user deleted this drawing before POST finished, remove it on the server too!
        if (this._deletedLocallyAt.has(created.id)) {
          void apiClient.deleteDrawing(created.id).catch(() => {});
          return;
        }
        this.markLocalMutation(created.id);
      })
      .catch((err) => {
        this._unconfirmedIds.delete(created.id);
        if (!this._deletedLocallyAt.has(created.id)) {
          this.reportSyncError("create", err);
        }
      });
  }

  private handleOverlayPointerDown(e: PointerEvent): void {
    if (!this._chart || !this._series) return;
    if (e.pointerType === "mouse" && e.button !== 0) return;
    const pt = this.getPointer(e);
    if (!pt || this._isOnAxis(pt)) return;

    // ERASER MODE: single forgiving tap on any drawing directly on the chart deletes it immediately!
    if (this._eraserMode) {
      e.preventDefault();
      e.stopPropagation();
      const hit = this._hitTest(pt, ERASER_HIT_RADIUS_PX, false);
      if (!hit) return;
      if (hit.d.locked) {
        this._syncErrorHandler?.("این ترسیم قفل است — ابتدا قفل آن را باز کنید");
        return;
      }
      void this.deleteDrawing(hit.d.id);
      this._deleteSuccessHandler?.();
      return;
    }

    // Active drag handles itself
    if (this._dragState) return;
    if (!this._activeTool) return;

    e.preventDefault();
    e.stopPropagation();
    const allowNoTime = this._activeTool === "hline";
    const useMag = this._activeTool !== "text" && this._activeTool !== "rr_long" && this._activeTool !== "rr_short";
    const anchor = this.screenToAnchor(pt, useMag, allowNoTime);
    if (!anchor) return;

    if (this._activeTool === "text") {
      this._pendingPoints = [anchor];
      if (this._textPromptHandler) {
        this._textPromptHandler("", (txt) => {
          if (txt && txt.trim()) {
            this._finalizeCreatedDrawing("text", txt.trim());
          } else {
            this._pendingPoints = [];
            this.setActiveTool(null);
          }
        });
      } else {
        this._finalizeCreatedDrawing("text", "یادداشت");
      }
      return;
    }

    try {
      this._overlayCanvas?.setPointerCapture(e.pointerId);
    } catch {
      // ignore unsupported
    }
    this._activeCreatePointerId = e.pointerId;
    if (this._pendingPoints.length === 0) {
      this._pendingStartPx = pt;
    }
    this._pendingPoints.push(anchor);
    this._hoverPoint = anchor;
    if (this._pendingPoints.length >= requiredPoints(this._activeTool)) {
      this._finalizeCreatedDrawing(this._activeTool);
    } else {
      this.emit();
    }
  }

  private handleContainerPointerDown(e: PointerEvent): void {
    // Capture-phase guard: let the floating delete icon beside the shape handle its own tap/click cleanly
    if (this._deleteChipEl && typeof Node !== "undefined" && e.target instanceof Node && this._deleteChipEl.contains(e.target)) {
      return;
    }
    // Draw mode is owned 100% by overlayCanvas
    if (this._activeTool !== null || !this._chart || !this._series) return;
    if (e.pointerType === "mouse" && e.button !== 0) return;
    const pt = this.getPointer(e);
    if (!pt || this._isOnAxis(pt)) return;

    const isTouch = e.pointerType === "touch";
    const radius = isTouch ? TOUCH_HIT_RADIUS_PX : 14;

    // Priority 1: Drag an ALREADY-selected drawing (touch & mouse — smooth, never fights panning!)
    const selHit = this._hitTest(pt, isTouch ? 28 : 14, true);
    if (selHit && !selHit.d.locked) {
      e.preventDefault();
      e.stopPropagation();
      this._startDrag(selHit.d, selHit.anchorIndex, pt, e.pointerId);
      return;
    }

    // Priority 2: Check hit on any drawing
    const anyHit = this._hitTest(pt, radius, false);
    if (!anyHit) {
      if (this._selectedId !== null) {
        this._selectedId = null;
        this.emit();
      }
      return;
    }

    if (isTouch) {
      // On mobile touch, let chart pan normally unless the user finishes a crisp tap on the drawing!
      this._pendingTouchTap = { id: anyHit.d.id, startPt: pt, pointerId: e.pointerId };
      return;
    }

    // On mouse, select immediately and start dragging if unlocked
    e.preventDefault();
    e.stopPropagation();
    this._selectedId = anyHit.d.id;
    this.emit();
    if (!anyHit.d.locked) {
      this._startDrag(anyHit.d, anyHit.anchorIndex, pt, e.pointerId);
    }
  }

  private _startDrag(target: DrawingObject, anchorIndex: number | null, startPt: ScreenPoint, pointerId: number): void {
    if (!this._chart) return;
    const before = cloneDrawing(target);
    this._dragState = {
      id: target.id,
      anchorIndex,
      before,
      draft: cloneDrawing(target),
      startPt,
      origPts: before.points.map((p) => ({ ...p })),
      pointerId,
      moved: false,
    };
    this._chart.applyOptions({ handleScroll: false, handleScale: false });
    this._updateOverlayInteractive();
    try {
      this._overlayCanvas?.setPointerCapture(pointerId);
    } catch {
      // ignore unsupported
    }
    this.syncCommittedPrimitives();
    this.drawPreviewOverlay();
    this._updateDeleteChip();
  }

  private handlePointerMove(e: PointerEvent): void {
    if (this._pendingTouchTap && e.pointerId === this._pendingTouchTap.pointerId) {
      const pt = this.getPointer(e);
      if (pt && Math.hypot(pt.x - this._pendingTouchTap.startPt.x, pt.y - this._pendingTouchTap.startPt.y) > TAP_SELECT_MAX_MOVE_PX) {
        this._pendingTouchTap = null;
      }
    }

    const trackingHover = this._activeTool !== null && this._dragState === null;
    if (!this._dragState && !trackingHover) return;
    if (this._dragState) {
      if (e.pointerId !== this._dragState.pointerId) return;
      e.preventDefault();
    }

    this._pendingMoveEvent = e;
    if (this._rafId !== null) return;
    this._rafId = requestAnimationFrame(() => {
      this._rafId = null;
      const ev = this._pendingMoveEvent;
      this._pendingMoveEvent = null;
      if (!ev || !this._chart || !this._series) return;
      const pt = this.getPointer(ev);
      if (!pt) return;

      if (this._dragState) {
        const st = this._dragState;
        const isHline = st.draft.tool_type === "hline";
        const isRR = st.draft.tool_type === "rr_long" || st.draft.tool_type === "rr_short";
        if (Math.hypot(pt.x - st.startPt.x, pt.y - st.startPt.y) >= DRAG_MIN_MOVE_PX) {
          st.moved = true;
        }
        if (st.anchorIndex !== null) {
          const allowMag = !isHline && st.draft.tool_type !== "text" && !isRR;
          const anchor = this.screenToAnchor(pt, allowMag, isHline);
          if (anchor) {
            st.draft.points[st.anchorIndex] = anchor;
            // Keep RR right edge aligned vertically when dragging TP or SL handle
            if (isRR && (st.anchorIndex === 1 || st.anchorIndex === 2) && st.draft.points.length >= 3) {
              st.draft.points[1] = { ...st.draft.points[1], time: anchor.time };
              st.draft.points[2] = { ...st.draft.points[2], time: anchor.time };
            }
          }
        } else {
          // Disable magnet on whole-body move so lines never jump wildly across candles!
          const startAnchor = this.screenToAnchor(st.startPt, false, isHline);
          const curAnchor = this.screenToAnchor(pt, false, isHline);
          if (startAnchor && curAnchor) {
            const dt = isHline ? 0 : Math.round(curAnchor.time - startAnchor.time);
            const dp = curAnchor.price - startAnchor.price;
            st.draft.points = sanitizePoints(
              st.origPts.map((op) => ({ time: Math.round(op.time + dt), price: op.price + dp })),
            );
          }
        }
        this.drawPreviewOverlay();
        return;
      }

      if (this._activeTool) {
        const allowNoTime = this._activeTool === "hline";
        const useMag = this._activeTool !== "text" && this._activeTool !== "rr_long" && this._activeTool !== "rr_short";
        const hover = this.screenToAnchor(pt, useMag, allowNoTime);
        if (hover) {
          this._hoverPoint = hover;
          this.drawPreviewOverlay();
        }
      }
    });
  }

  private handlePointerUp(e?: PointerEvent): void {
    // 1. Handle crisp mobile tap-to-select on an unselected drawing
    if (this._pendingTouchTap && e && e.pointerId === this._pendingTouchTap.pointerId) {
      const tap = this._pendingTouchTap;
      this._pendingTouchTap = null;
      const pt = this.getPointer(e);
      if (pt && Math.hypot(pt.x - tap.startPt.x, pt.y - tap.startPt.y) <= TAP_SELECT_MAX_MOVE_PX) {
        this._selectedId = tap.id;
        this.emit();
      }
      return;
    }

    // 2. Support press-drag-release for 2-point drawing tools
    if (
      this._activeTool &&
      requiredPoints(this._activeTool) === 2 &&
      this._pendingPoints.length === 1 &&
      this._pendingStartPx &&
      e &&
      (this._activeCreatePointerId === null || e.pointerId === this._activeCreatePointerId)
    ) {
      try {
        this._overlayCanvas?.releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
      const pt = this.getPointer(e);
      if (pt) {
        const dist = Math.hypot(pt.x - this._pendingStartPx.x, pt.y - this._pendingStartPx.y);
        if (dist >= 12) {
          const anchor = this.screenToAnchor(pt, true, false);
          if (anchor) {
            this._pendingPoints.push(anchor);
            this._finalizeCreatedDrawing(this._activeTool);
            return;
          }
        }
      }
      this._activeCreatePointerId = null;
      return;
    }

    // 3. Commit drag ONLY ONCE on pointerup (zero mid-drag PATCH storms!)
    if (!this._dragState) return;
    if (e && e.pointerId !== this._dragState.pointerId) return;
    if (e) {
      try {
        this._overlayCanvas?.releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
    const finished = this._dragState;
    this._dragState = null;

    const target = this._drawings.find((d) => d.id === finished.id);
    const cleanPts = sanitizePoints(finished.draft.points);
    if (target && finished.moved && pointsChanged(finished.before.points, cleanPts)) {
      target.points = cleanPts;
      target.updated_at_utc = new Date().toISOString();
      this.markLocalMutation(target.id);
      this.pushUndo({ type: "UPDATE", before: finished.before, after: cloneDrawing(target) });
      void apiClient
        .patchDrawing(target.id, { points: cleanPts })
        .then(() => this.markLocalMutation(target.id))
        .catch((err) => this.reportSyncError("move", err));
    }

    if (this._chart && this._activeTool === null && !this._eraserMode) {
      this._chart.applyOptions({ handleScroll: FULL_SCROLL_OPTS, handleScale: FULL_SCALE_OPTS });
    }
    this._updateOverlayInteractive();
    this.emit();
  }

  async toggleVisibility(id: string): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const before = cloneDrawing(d);
    d.visible = !d.visible;
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { visible: d.visible });
    } catch (err) {
      this.reportSyncError("visibility", err);
    }
  }

  async toggleLock(id: string): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const before = cloneDrawing(d);
    d.locked = !d.locked;
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { locked: d.locked });
    } catch (err) {
      this.reportSyncError("lock", err);
    }
  }

  async toggleAlert(id: string, condition: AlertCondition = "cross"): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const before = cloneDrawing(d);
    d.alert_enabled = !d.alert_enabled;
    d.alert_condition = condition;
    d.alert_triggered = false;
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { alert_enabled: d.alert_enabled, alert_condition: condition });
    } catch (err) {
      this.reportSyncError("alert", err);
    }
  }

  async updateColor(id: string, color: string): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const before = cloneDrawing(d);
    d.style = { ...d.style, color };
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { style: d.style });
    } catch (err) {
      this.reportSyncError("color", err);
    }
  }

  async updateWidth(id: string, width: number): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const before = cloneDrawing(d);
    d.style = { ...d.style, width: Math.max(1, Math.min(8, Math.round(width))) };
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { style: d.style });
    } catch (err) {
      this.reportSyncError("width", err);
    }
  }

  async updateLineStyle(id: string, lineStyle: LineStyleName): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const before = cloneDrawing(d);
    d.style = { ...d.style, lineStyle };
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { style: d.style });
    } catch (err) {
      this.reportSyncError("style", err);
    }
  }

  async updateLabel(id: string, label: string): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const before = cloneDrawing(d);
    d.label = label;
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { label });
    } catch (err) {
      this.reportSyncError("label", err);
    }
  }

  async updateStyle(id: string, patch: Partial<DrawingStyle>): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const before = cloneDrawing(d);
    d.style = { ...d.style, ...patch };
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { style: d.style });
    } catch (err) {
      this.reportSyncError("style", err);
    }
  }

  async updatePoints(id: string, pts: AnchorPoint[]): Promise<void> {
    const d = this._drawings.find((x) => x.id === id);
    if (!d) return;
    const clean = sanitizePoints(pts);
    if (clean.length === 0) return;
    const before = cloneDrawing(d);
    d.points = clean;
    this.markLocalMutation(id);
    this.pushUndo({ type: "UPDATE", before, after: cloneDrawing(d) });
    this.emit();
    try {
      await apiClient.patchDrawing(id, { points: clean });
    } catch (err) {
      this.reportSyncError("coords", err);
    }
  }

  async duplicateDrawing(id: string): Promise<DrawingObject | null> {
    const src = this._drawings.find((x) => x.id === id);
    if (!src) return null;
    const now = new Date().toISOString();
    const stepSec =
      this._bars.length >= 2
        ? Math.max(60, this._bars[this._bars.length - 1].time - this._bars[this._bars.length - 2].time)
        : 900;
    const priceOff = Math.abs(src.points[0]?.price || 1) * 0.0012;
    const copy: DrawingObject = {
      ...cloneDrawing(src),
      id: `drw_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
      points: sanitizePoints(
        src.points.map((p) => ({
          time: Math.round(p.time + stepSec * (src.style.variant === "vline" ? 2 : 0)),
          price: src.style.variant === "vline" ? p.price : p.price + priceOff,
        })),
      ),
      locked: false,
      alert_triggered: false,
      created_at_utc: now,
      updated_at_utc: now,
    };
    this._drawings.push(copy);
    this._selectedId = copy.id;
    this.markLocalMutation(copy.id);
    this._unconfirmedIds.add(copy.id);
    this.pushUndo({ type: "CREATE", before: null, after: cloneDrawing(copy) });
    this.emit();
    try {
      await apiClient.upsertDrawing(copy);
      this._unconfirmedIds.delete(copy.id);
      this.markLocalMutation(copy.id);
    } catch (err) {
      this._unconfirmedIds.delete(copy.id);
      this.reportSyncError("duplicate", err);
    }
    return copy;
  }

  async deleteDrawing(id: string): Promise<void> {
    const idx = this._drawings.findIndex((x) => x.id === id);
    if (idx < 0) return;
    const [removed] = this._drawings.splice(idx, 1);
    if (this._selectedId === id) this._selectedId = null;
    this._unconfirmedIds.delete(id);
    this.markLocalMutation(id);
    this._deletedLocallyAt.set(id, Date.now());
    this.pushUndo({ type: "DELETE", before: cloneDrawing(removed), after: null });
    this.emit();
    try {
      await apiClient.deleteDrawing(id);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (!msg.includes("404")) {
        this.reportSyncError("delete", err);
      }
    }
  }

  selectDrawing(id: string | null): void {
    this._selectedId = id;
    this.emit();
  }

  async deleteSelected(): Promise<void> {
    if (this._selectedId) {
      await this.deleteDrawing(this._selectedId);
    }
  }

  clearAllForSymbol(symbol: string): number {
    const symU = symbol.toUpperCase();
    const toRemove = this._drawings.filter((d) => d.symbol.toUpperCase() === symU);
    const now = Date.now();
    for (const d of toRemove) {
      this._unconfirmedIds.delete(d.id);
      this._localMutatedAt.set(d.id, now);
      this._deletedLocallyAt.set(d.id, now);
    }
    this._drawings = this._drawings.filter((d) => d.symbol.toUpperCase() !== symU);
    if (this._selectedId && toRemove.some((d) => d.id === this._selectedId)) {
      this._selectedId = null;
    }
    this._undoStack = this._undoStack.filter((cmd) => {
      const refSym = (cmd.after?.symbol ?? cmd.before?.symbol ?? "").toUpperCase();
      return refSym !== symU;
    });
    this._redoStack = this._redoStack.filter((cmd) => {
      const refSym = (cmd.after?.symbol ?? cmd.before?.symbol ?? "").toUpperCase();
      return refSym !== symU;
    });
    this.emit();
    return toRemove.length;
  }

  async undo(): Promise<void> {
    const cmd = this._undoStack.pop();
    if (!cmd) return;
    this._redoStack.push(cmd);
    if (cmd.type === "CREATE" && cmd.after) {
      this._drawings = this._drawings.filter((d) => d.id !== cmd.after!.id);
      if (this._selectedId === cmd.after.id) this._selectedId = null;
      this.markLocalMutation(cmd.after.id);
      this._deletedLocallyAt.set(cmd.after.id, Date.now());
      this.emit();
      await apiClient.deleteDrawing(cmd.after.id).catch((err) => this.reportSyncError("undo", err));
    } else if (cmd.type === "DELETE" && cmd.before) {
      const restored = cloneDrawing(cmd.before);
      this._drawings.push(restored);
      this._deletedLocallyAt.delete(restored.id);
      this.markLocalMutation(restored.id);
      this.emit();
      await apiClient.upsertDrawing(restored).catch((err) => this.reportSyncError("undo", err));
    } else if (cmd.type === "UPDATE" && cmd.before) {
      const restored = cloneDrawing(cmd.before);
      const idx = this._drawings.findIndex((d) => d.id === restored.id);
      if (idx >= 0) this._drawings[idx] = restored;
      this.markLocalMutation(restored.id);
      this.emit();
      await apiClient.upsertDrawing(restored).catch((err) => this.reportSyncError("undo", err));
    }
  }

  async redo(): Promise<void> {
    const cmd = this._redoStack.pop();
    if (!cmd) return;
    this._undoStack.push(cmd);
    if (cmd.type === "CREATE" && cmd.after) {
      const restored = cloneDrawing(cmd.after);
      this._drawings.push(restored);
      this._deletedLocallyAt.delete(restored.id);
      this.markLocalMutation(restored.id);
      this.emit();
      await apiClient.upsertDrawing(restored).catch((err) => this.reportSyncError("redo", err));
    } else if (cmd.type === "DELETE" && cmd.before) {
      this._drawings = this._drawings.filter((d) => d.id !== cmd.before!.id);
      if (this._selectedId === cmd.before.id) this._selectedId = null;
      this.markLocalMutation(cmd.before.id);
      this._deletedLocallyAt.set(cmd.before.id, Date.now());
      this.emit();
      await apiClient.deleteDrawing(cmd.before.id).catch((err) => this.reportSyncError("redo", err));
    } else if (cmd.type === "UPDATE" && cmd.after) {
      const restored = cloneDrawing(cmd.after);
      const idx = this._drawings.findIndex((d) => d.id === restored.id);
      if (idx >= 0) this._drawings[idx] = restored;
      this.markLocalMutation(restored.id);
      this.emit();
      await apiClient.upsertDrawing(restored).catch((err) => this.reportSyncError("redo", err));
    }
  }
}
