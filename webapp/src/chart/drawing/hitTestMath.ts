import type { DrawingObject, HitTestResult } from "./types";
import { TOUCH_HIT_RADIUS_PX } from "./types";

export interface ScreenPoint {
  x: number;
  y: number;
}

export function distancePointToPoint(a: ScreenPoint, b: ScreenPoint): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

export function distancePointToSegment(p: ScreenPoint, a: ScreenPoint, b: ScreenPoint): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const lenSq = dx * dx + dy * dy;
  if (lenSq <= 1e-9) {
    return distancePointToPoint(p, a);
  }
  const t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / lenSq));
  const projX = a.x + t * dx;
  const projY = a.y + t * dy;
  return Math.hypot(p.x - projX, p.y - projY);
}

export function distancePointToRectEdgeOrInside(p: ScreenPoint, a: ScreenPoint, b: ScreenPoint): number {
  const minX = Math.min(a.x, b.x);
  const maxX = Math.max(a.x, b.x);
  const minY = Math.min(a.y, b.y);
  const maxY = Math.max(a.y, b.y);
  if (p.x >= minX && p.x <= maxX && p.y >= minY && p.y <= maxY) {
    return 0;
  }
  const dx = p.x < minX ? minX - p.x : p.x > maxX ? p.x - maxX : 0;
  const dy = p.y < minY ? minY - p.y : p.y > maxY ? p.y - maxY : 0;
  return Math.hypot(dx, dy);
}

export function hitTestScreenDrawing(
  pointer: ScreenPoint,
  drawing: DrawingObject,
  screenAnchors: (ScreenPoint | null)[],
  radiusPx: number = TOUCH_HIT_RADIUS_PX,
): HitTestResult | null {
  if (!drawing.visible) return null;

  // 1. Check anchor handles first (highest priority)
  let bestAnchorIdx: number | null = null;
  let bestAnchorDist = Infinity;
  for (let i = 0; i < screenAnchors.length; i++) {
    const pt = screenAnchors[i];
    if (!pt) continue;
    const d = distancePointToPoint(pointer, pt);
    if (d <= radiusPx && d < bestAnchorDist) {
      bestAnchorDist = d;
      bestAnchorIdx = i;
    }
  }
  if (bestAnchorIdx !== null) {
    return {
      drawingId: drawing.id,
      anchorIndex: bestAnchorIdx,
      distancePx: bestAnchorDist,
    };
  }

  // 2. Check body / segment
  if (drawing.tool_type === "hline" && screenAnchors[0]) {
    if (drawing.style.variant === "vline") {
      const d = Math.abs(pointer.x - screenAnchors[0].x);
      if (d <= radiusPx) {
        return { drawingId: drawing.id, anchorIndex: null, distancePx: d };
      }
      return null;
    }
    const d = Math.abs(pointer.y - screenAnchors[0].y);
    if (d <= radiusPx) {
      return { drawingId: drawing.id, anchorIndex: null, distancePx: d };
    }
    return null;
  }

  if (drawing.tool_type === "text" && screenAnchors[0]) {
    const p0 = screenAnchors[0];
    const estWidth = Math.max(54, (drawing.label?.length || 4) * 7.5 + 14);
    const d = distancePointToRectEdgeOrInside(pointer, { x: p0.x, y: p0.y - 16 }, { x: p0.x + estWidth, y: p0.y + 8 });
    if (d <= radiusPx) {
      return { drawingId: drawing.id, anchorIndex: null, distancePx: d };
    }
    return null;
  }

  if ((drawing.tool_type === "rr_long" || drawing.tool_type === "rr_short") && screenAnchors[0] && screenAnchors[1]) {
    const pEntry = screenAnchors[0];
    const pTp = screenAnchors[1];
    const pSl = screenAnchors[2] ?? pEntry;
    const minX = Math.min(pEntry.x, pTp.x);
    const maxX = Math.max(minX + 40, Math.max(pEntry.x, pTp.x));
    const minY = Math.min(pEntry.y, pTp.y, pSl.y);
    const maxY = Math.max(pEntry.y, pTp.y, pSl.y);
    const d = distancePointToRectEdgeOrInside(pointer, { x: minX, y: minY }, { x: maxX, y: maxY });
    if (d <= radiusPx) {
      return { drawingId: drawing.id, anchorIndex: null, distancePx: d };
    }
    return null;
  }

  if ((drawing.tool_type === "fib_retrace" || drawing.tool_type === "fib_ext") && screenAnchors[0] && screenAnchors[1]) {
    const valid = screenAnchors.filter((pt): pt is ScreenPoint => pt !== null);
    const minX = Math.min(...valid.map((p) => p.x));
    const maxX = Math.max(minX + 32, ...valid.map((p) => p.x));
    const minY = Math.min(...valid.map((p) => p.y));
    const maxY = Math.max(...valid.map((p) => p.y));
    const d = distancePointToRectEdgeOrInside(pointer, { x: minX, y: minY }, { x: maxX, y: maxY });
    if (d <= radiusPx) {
      return { drawingId: drawing.id, anchorIndex: null, distancePx: d };
    }
    return null;
  }

  if (screenAnchors.length >= 2 && screenAnchors[0] && screenAnchors[1]) {
    const p1 = screenAnchors[0];
    const p2 = screenAnchors[1];
    if (drawing.tool_type === "rectangle" || drawing.style.variant === "measure") {
      const maxX = drawing.style.extendRight ? Math.max(pointer.x + 1, p1.x, p2.x) : Math.max(p1.x, p2.x);
      const minX = drawing.style.extendLeft ? Math.min(pointer.x - 1, p1.x, p2.x) : Math.min(p1.x, p2.x);
      const d = distancePointToRectEdgeOrInside(
        pointer,
        { x: minX, y: Math.min(p1.y, p2.y) },
        { x: maxX, y: Math.max(p1.y, p2.y) },
      );
      if (d <= radiusPx) {
        return { drawingId: drawing.id, anchorIndex: null, distancePx: d };
      }
      return null;
    }
    const extLeft = Boolean(drawing.style.extendLeft || drawing.style.variant === "extended");
    const extRight = Boolean(
      drawing.style.extendRight || drawing.style.variant === "ray" || drawing.style.variant === "extended",
    );
    if (extLeft || extRight) {
      const dx = p2.x - p1.x;
      const dy = p2.y - p1.y;
      const lenSq = dx * dx + dy * dy;
      if (lenSq > 1e-9) {
        let t = ((pointer.x - p1.x) * dx + (pointer.y - p1.y) * dy) / lenSq;
        if (!extLeft) t = Math.max(0, t);
        if (!extRight) t = Math.min(1, t);
        const projX = p1.x + t * dx;
        const projY = p1.y + t * dy;
        const d = Math.hypot(pointer.x - projX, pointer.y - projY);
        if (d <= radiusPx) {
          return { drawingId: drawing.id, anchorIndex: null, distancePx: d };
        }
        return null;
      }
    }
    const d = distancePointToSegment(pointer, p1, p2);
    if (d <= radiusPx) {
      return { drawingId: drawing.id, anchorIndex: null, distancePx: d };
    }
  }

  return null;
}
