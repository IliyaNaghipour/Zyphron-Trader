import { useEffect, useRef, useState } from "react";
import type { IChartApi, ISeriesApi, SeriesType } from "lightweight-charts";
import { estimateUsdPnl, formatLots, formatPrice, getDefaultSlOffset, getSymbolDigits } from "../utils/symbolFormat";

export interface PositionSltpAmend {
  sl?: number | null;
  tp?: number | null;
  clearSl?: boolean;
  clearTp?: boolean;
}

import { t, type AppLanguage } from "../i18n";

interface PositionOverlayProps {
  lang?: AppLanguage;
  symbol: string;
  chart: IChartApi | null;
  series: ISeriesApi<SeriesType> | null;
  containerEl: HTMLDivElement | null;
  openPositions: Record<string, unknown>[];
  pendingOrders?: Record<string, unknown>[];
  liveTick?: { symbol: string; bid: number; ask: number; tsMs: number } | null;
  barsLen?: number;
  isVisible?: boolean;
  visibilityTick?: number;
  onAmendPositionSltp?: (posId: number, opts: PositionSltpAmend) => void;
  onClosePosition?: (posId: number) => void;
  onCancelPendingOrder?: (orderId: number) => void;
}

interface DragState {
  posId: number;
  kind: "SL" | "TP";
  curPx: number;
  otherPx: number | null;
  entryPx: number;
  dir: number;
  lots: number;
}

export function PositionOverlay({
  lang = "fa",
  symbol,
  chart,
  series,
  containerEl,
  openPositions,
  pendingOrders = [],
  liveTick,
  barsLen = 0,
  isVisible = true,
  visibilityTick = 0,
  onAmendPositionSltp,
  onClosePosition,
  onCancelPendingOrder,
}: PositionOverlayProps) {
  const [, setLayoutTick] = useState(0);
  const [dragState, setDragState] = useState<DragState | null>(null);
  const [confirmCloseId, setConfirmCloseId] = useState<number | null>(null);
  const dragRef = useRef<DragState | null>(null);
  dragRef.current = dragState;

  const digits = getSymbolDigits(symbol);
  const symU = symbol.toUpperCase();
  const defaultOffset = getDefaultSlOffset(symbol);

  // Sync Y-coordinates on chart pan/zoom/resize
  useEffect(() => {
    if (!chart || !containerEl) return;
    let rafId = 0;
    const bump = () => {
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => setLayoutTick((n) => n + 1));
    };
    const ts = chart.timeScale();
    ts.subscribeVisibleLogicalRangeChange(bump);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(bump) : null;
    if (ro) {
      ro.observe(containerEl);
    } else {
      window.addEventListener("resize", bump);
    }
    containerEl.addEventListener("wheel", bump, { passive: true });
    containerEl.addEventListener("pointermove", bump, { passive: true });
    bump();
    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      ts.unsubscribeVisibleLogicalRangeChange(bump);
      if (ro) {
        ro.disconnect();
      } else {
        window.removeEventListener("resize", bump);
      }
      containerEl.removeEventListener("wheel", bump);
      containerEl.removeEventListener("pointermove", bump);
    };
  }, [chart, containerEl]);

  useEffect(() => {
    if (!isVisible) return;
    const raf = requestAnimationFrame(() => setLayoutTick((n) => n + 1));
    return () => cancelAnimationFrame(raf);
  }, [openPositions.length, pendingOrders.length, barsLen, isVisible, visibilityTick]);

  const matchedPositions = openPositions.filter(
    (p) => String(p.symbol ?? "").toUpperCase() === symU,
  );
  const matchedPending = pendingOrders.filter(
    (po) => String(po.symbol ?? "").toUpperCase() === symU,
  );

  if (!series || !chart || !containerEl || (matchedPositions.length === 0 && matchedPending.length === 0)) {
    return null;
  }

  const height = containerEl.clientHeight;

  const startDrag = (
    e: React.PointerEvent<HTMLDivElement>,
    posId: number,
    kind: "SL" | "TP",
    startPx: number,
    otherPx: number | null,
    entryPx: number,
    dir: number,
    lots: number,
  ) => {
    if ((e.target as HTMLElement).closest("button")) return;
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    chart.applyOptions({ handleScroll: false, handleScale: false });
    const next: DragState = { posId, kind, curPx: startPx, otherPx, entryPx, dir, lots };
    dragRef.current = next;
    setDragState(next);
  };

  const moveDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    const cur = dragRef.current;
    if (!cur || !series || !containerEl) return;
    e.preventDefault();
    const rect = containerEl.getBoundingClientRect();
    const y = Math.max(8, Math.min(rect.height - 8, e.clientY - rect.top));
    const px = series.coordinateToPrice(y);
    if (px !== null && Number.isFinite(Number(px))) {
      const rounded = Number(Number(px).toFixed(digits));
      const next = { ...cur, curPx: rounded };
      dragRef.current = next;
      setDragState(next);
    }
  };

  const endDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    const cur = dragRef.current;
    if (!cur) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    dragRef.current = null;
    setDragState(null);
    chart.applyOptions({
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: true },
      handleScale: { axisPressedMouseMove: { time: true, price: true }, mouseWheel: true, pinch: true },
    });
    if (cur.kind === "SL") {
      onAmendPositionSltp?.(cur.posId, { sl: cur.curPx, tp: cur.otherPx });
    } else {
      onAmendPositionSltp?.(cur.posId, { sl: cur.otherPx, tp: cur.curPx });
    }
  };

  return (
    <div
      style={{
        position: "absolute",
        inset: 0,
        pointerEvents: "none",
        overflow: "hidden",
        zIndex: 10,
      }}
    >
      {matchedPositions.map((p, idx) => {
        const pid = Number(p.broker_position_id ?? idx);
        const dir = Number(p.direction ?? 1);
        const entry = Number(p.entry_price ?? 0);
        const lots = typeof p.lots === "number" ? p.lots : 0.01;
        const volCents = Number(p.volume_cents ?? 0);
        const lotsBadge = typeof p.lots === "number" ? lots.toFixed(2) : volCents > 0 ? formatLots(symbol, volCents).replace(" lot", "") : "0.01";
        const storedSl = typeof p.stop_loss === "number" && p.stop_loss > 0 ? p.stop_loss : null;
        const storedTp = typeof p.take_profit === "number" && p.take_profit > 0 ? p.take_profit : null;

        const activeSlDrag = dragState?.posId === pid && dragState.kind === "SL" ? dragState.curPx : null;
        const activeTpDrag = dragState?.posId === pid && dragState.kind === "TP" ? dragState.curPx : null;

        const slPx = activeSlDrag ?? storedSl;
        const tpPx = activeTpDrag ?? storedTp;

        const livePx =
          liveTick && liveTick.symbol.toUpperCase() === symU
            ? dir === 1
              ? liveTick.bid
              : liveTick.ask
            : typeof p.current_price === "number"
              ? p.current_price
              : entry;
        const livePnl =
          entry > 0 && livePx > 0
            ? estimateUsdPnl(symbol, dir, lots, entry, livePx)
            : typeof p.unrealized_pnl === "number"
              ? p.unrealized_pnl
              : 0;

        const entryY = entry > 0 ? series.priceToCoordinate(entry) : null;
        const slY = slPx !== null ? series.priceToCoordinate(slPx) : null;
        const tpY = tpPx !== null ? series.priceToCoordinate(tpPx) : null;

        const slUsd = slPx !== null && entry > 0 ? estimateUsdPnl(symbol, dir, lots, entry, slPx) : null;
        const tpUsd = tpPx !== null && entry > 0 ? estimateUsdPnl(symbol, dir, lots, entry, tpPx) : null;

        return (
          <div key={pid}>
            {/* Entry Line */}
            {entryY !== null && entryY >= -20 && entryY <= height + 20 && (
              <div
                style={{
                  position: "absolute",
                  left: 0,
                  right: 54,
                  top: Number(entryY),
                  transform: "translateY(-50%)",
                  display: "flex",
                  alignItems: "center",
                }}
              >
                <div
                  style={{
                    flex: 1,
                    height: 1,
                    borderTop: `1px dashed ${dir === 1 ? "#2962ff" : "#f59e0b"}`,
                  }}
                />
                <div
                  className="tabular-nums"
                  style={{
                    pointerEvents: "auto",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 4,
                    background: dir === 1 ? "rgba(41,98,255,0.92)" : "rgba(245,158,11,0.92)",
                    color: "#fff",
                    fontSize: 10,
                    fontWeight: 700,
                    padding: "2px 6px",
                    borderRadius: 4,
                    boxShadow: "0 2px 6px rgba(0,0,0,0.45)",
                    whiteSpace: "nowrap",
                  }}
                >
                  <span>
                    {dir === 1 ? "BUY" : "SELL"} {lotsBadge}
                  </span>
                  <span style={{ color: livePnl >= 0 ? "#bbf7d0" : "#fecaca" }}>
                    {livePnl >= 0 ? "+" : ""}${livePnl.toFixed(2)}
                  </span>
                  {slPx === null && (
                    <button
                      type="button"
                      onClick={() =>
                        onAmendPositionSltp?.(pid, {
                          sl: Number((entry - dir * defaultOffset).toFixed(digits)),
                          tp: tpPx,
                        })
                      }
                      style={{
                        background: "rgba(242,54,69,0.9)",
                        color: "#fff",
                        border: "none",
                        borderRadius: 3,
                        padding: "1px 4px",
                        fontSize: 9,
                        fontWeight: 800,
                        cursor: "pointer",
                      }}
                    >
                      +SL
                    </button>
                  )}
                  {tpPx === null && (
                    <button
                      type="button"
                      onClick={() =>
                        onAmendPositionSltp?.(pid, {
                          sl: slPx,
                          tp: Number((entry + dir * defaultOffset * 2).toFixed(digits)),
                        })
                      }
                      style={{
                        background: "rgba(8,153,129,0.95)",
                        color: "#fff",
                        border: "none",
                        borderRadius: 3,
                        padding: "1px 4px",
                        fontSize: 9,
                        fontWeight: 800,
                        cursor: "pointer",
                      }}
                    >
                      +TP
                    </button>
                  )}
                  {onClosePosition && (
                    <button
                      type="button"
                      title={confirmCloseId === pid ? "Tap again to close" : "Close position"}
                      onClick={() => {
                        if (confirmCloseId !== pid) {
                          setConfirmCloseId(pid);
                          window.setTimeout(() => setConfirmCloseId((c) => (c === pid ? null : c)), 3000);
                          return;
                        }
                        setConfirmCloseId(null);
                        onClosePosition(pid);
                      }}
                      style={{
                        background: confirmCloseId === pid ? "#f23645" : "rgba(0,0,0,0.35)",
                        color: "#fff",
                        border: "none",
                        borderRadius: 3,
                        padding: "1px 5px",
                        fontSize: 10,
                        fontWeight: 800,
                        cursor: "pointer",
                      }}
                    >
                      {confirmCloseId === pid ? "CLOSE?" : "×"}
                    </button>
                  )}
                </div>
              </div>
            )}

            {/* SL Draggable Line */}
            {slY !== null && slPx !== null && slY >= -20 && slY <= height + 20 && (
              <div
                style={{
                  position: "absolute",
                  left: 0,
                  right: 54,
                  top: Number(slY),
                  transform: "translateY(-50%)",
                  display: "flex",
                  alignItems: "center",
                }}
              >
                <div
                  style={{
                    flex: 1,
                    height: activeSlDrag !== null ? 2 : 1,
                    borderTop: `${activeSlDrag !== null ? 2 : 1}px solid #f23645`,
                  }}
                />
                <div
                  onPointerDown={(e) => startDrag(e, pid, "SL", slPx, tpPx, entry, dir, lots)}
                  onPointerMove={moveDrag}
                  onPointerUp={endDrag}
                  onPointerCancel={endDrag}
                  className="tabular-nums"
                  style={{
                    pointerEvents: "auto",
                    touchAction: "none",
                    cursor: "ns-resize",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 5,
                    background: activeSlDrag !== null ? "#dc2626" : "rgba(242,54,69,0.92)",
                    color: "#fff",
                    fontSize: 10,
                    fontWeight: 700,
                    padding: "5px 9px",
                    minHeight: 24,
                    borderRadius: 4,
                    boxShadow: "0 2px 8px rgba(0,0,0,0.5)",
                    whiteSpace: "nowrap",
                    userSelect: "none",
                  }}
                >
                  <span>⇅ SL {formatPrice(symbol, slPx)}</span>
                  {slUsd !== null && (
                    <span style={{ opacity: 0.9 }}>
                      ({slUsd >= 0 ? "+" : ""}${slUsd.toFixed(2)})
                    </span>
                  )}
                  <button
                    type="button"
                    title="Delete Stop Loss"
                    onClick={() => onAmendPositionSltp?.(pid, { clearSl: true, tp: tpPx })}
                    style={{
                      background: "rgba(0,0,0,0.35)",
                      color: "#fff",
                      border: "none",
                      borderRadius: 3,
                      padding: "1px 5px",
                      fontSize: 10,
                      fontWeight: 800,
                      cursor: "pointer",
                    }}
                  >
                    ×
                  </button>
                </div>
              </div>
            )}

            {/* TP Draggable Line */}
            {tpY !== null && tpPx !== null && tpY >= -20 && tpY <= height + 20 && (
              <div
                style={{
                  position: "absolute",
                  left: 0,
                  right: 54,
                  top: Number(tpY),
                  transform: "translateY(-50%)",
                  display: "flex",
                  alignItems: "center",
                }}
              >
                <div
                  style={{
                    flex: 1,
                    height: activeTpDrag !== null ? 2 : 1,
                    borderTop: `${activeTpDrag !== null ? 2 : 1}px solid #089981`,
                  }}
                />
                <div
                  onPointerDown={(e) => startDrag(e, pid, "TP", tpPx, slPx, entry, dir, lots)}
                  onPointerMove={moveDrag}
                  onPointerUp={endDrag}
                  onPointerCancel={endDrag}
                  className="tabular-nums"
                  style={{
                    pointerEvents: "auto",
                    touchAction: "none",
                    cursor: "ns-resize",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 5,
                    background: activeTpDrag !== null ? "#059669" : "rgba(8,153,129,0.94)",
                    color: "#fff",
                    fontSize: 10,
                    fontWeight: 700,
                    padding: "5px 9px",
                    minHeight: 24,
                    borderRadius: 4,
                    boxShadow: "0 2px 8px rgba(0,0,0,0.5)",
                    whiteSpace: "nowrap",
                    userSelect: "none",
                  }}
                >
                  <span>⇅ TP {formatPrice(symbol, tpPx)}</span>
                  {tpUsd !== null && (
                    <span style={{ opacity: 0.9 }}>
                      ({tpUsd >= 0 ? "+" : ""}${tpUsd.toFixed(2)})
                    </span>
                  )}
                  <button
                    type="button"
                    title={t(lang, "planner_del_tp")}
                    onClick={() => onAmendPositionSltp?.(pid, { sl: slPx, clearTp: true })}
                    style={{
                      background: "rgba(0,0,0,0.35)",
                      color: "#fff",
                      border: "none",
                      borderRadius: 3,
                      padding: "1px 5px",
                      fontSize: 10,
                      fontWeight: 800,
                      cursor: "pointer",
                    }}
                  >
                    ×
                  </button>
                </div>
              </div>
            )}
          </div>
        );
      })}

      {matchedPending.map((po, idx) => {
        const oid = Number(po.order_id ?? idx);
        const dir = Number(po.direction ?? 1);
        const target = Number(po.target_price ?? 0);
        const otype = String(po.order_type ?? "LIMIT");
        const y = target > 0 ? series.priceToCoordinate(target) : null;
        if (y === null || y < -20 || y > height + 20) return null;
        return (
          <div
            key={`po-${oid}`}
            style={{
              position: "absolute",
              left: 0,
              right: 54,
              top: Number(y),
              transform: "translateY(-50%)",
              display: "flex",
              alignItems: "center",
            }}
          >
            <div style={{ flex: 1, height: 1, borderTop: "1px dotted #60a5fa" }} />
            <div
              className="tabular-nums"
              style={{
                pointerEvents: "auto",
                display: "inline-flex",
                alignItems: "center",
                gap: 5,
                background: "rgba(37, 99, 235, 0.9)",
                color: "#fff",
                fontSize: 10,
                fontWeight: 700,
                padding: "3px 7px",
                borderRadius: 4,
                boxShadow: "0 2px 6px rgba(0,0,0,0.45)",
              }}
            >
              <span>
                {dir === 1 ? "BUY" : "SELL"} {otype} {formatPrice(symbol, target)}
              </span>
              {onCancelPendingOrder && (
                <button
                  type="button"
                  title={t(lang, "planner_cancel_order")}
                  onClick={() => onCancelPendingOrder(oid)}
                  style={{
                    background: "rgba(0,0,0,0.35)",
                    color: "#fff",
                    border: "none",
                    borderRadius: 3,
                    padding: "1px 5px",
                    fontSize: 10,
                    fontWeight: 800,
                    cursor: "pointer",
                  }}
                >
                  ×
                </button>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
