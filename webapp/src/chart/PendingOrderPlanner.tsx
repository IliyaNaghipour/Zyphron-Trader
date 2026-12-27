import { useEffect, useRef, useState } from "react";
import type { IChartApi, ISeriesApi, SeriesType } from "lightweight-charts";
import { apiClient } from "../api/client";
import { estimateUsdRisk, formatPrice, getDefaultSlOffset, getSymbolDigits } from "../utils/symbolFormat";

import { t, type AppLanguage } from "../i18n";

interface PendingOrderPlannerProps {
  lang?: AppLanguage;
  symbol: string;
  lastPrice: number;
  chart: IChartApi | null;
  series: ISeriesApi<SeriesType> | null;
  containerEl: HTMLDivElement | null;
  onPlaced: () => void;
  onCancel: () => void;
  onNotify: (msg: string) => void;
}

type LineKind = "ENTRY" | "SL" | "TP";

export function PendingOrderPlanner({
  lang = "fa",
  symbol,
  lastPrice,
  chart,
  series,
  containerEl,
  onPlaced,
  onCancel,
  onNotify,
}: PendingOrderPlannerProps) {
  const digits = getSymbolDigits(symbol);
  const offset = getDefaultSlOffset(symbol);

  const [entryPx, setEntryPx] = useState<number>(() => Number((lastPrice - offset * 0.8).toFixed(digits)));
  const [slPx, setSlPx] = useState<number>(() => Number((lastPrice - offset * 1.8).toFixed(digits)));
  const [tpPx, setTpPx] = useState<number>(() => Number((lastPrice + offset * 1.2).toFixed(digits)));
  const [lots, setLots] = useState<number>(0.01);
  const [submitting, setSubmitting] = useState(false);
  const [, setTick] = useState(0);

  const draggingRef = useRef<LineKind | null>(null);
  const prevSymbolRef = useRef<string>(symbol);
  const hasPriceInitRef = useRef<boolean>(lastPrice > 0);

  useEffect(() => {
    const symChanged = prevSymbolRef.current !== symbol;
    if (symChanged) {
      prevSymbolRef.current = symbol;
      hasPriceInitRef.current = false;
    }
    if (lastPrice > 0 && (symChanged || !hasPriceInitRef.current)) {
      hasPriceInitRef.current = true;
      setEntryPx(Number((lastPrice - offset * 0.8).toFixed(digits)));
      setSlPx(Number((lastPrice - offset * 1.8).toFixed(digits)));
      setTpPx(Number((lastPrice + offset * 1.2).toFixed(digits)));
    }
  }, [symbol, lastPrice, offset, digits]);

  useEffect(() => {
    if (!chart || !containerEl) return;
    let raf = 0;
    const bump = () => {
      if (raf) cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => setTick((n) => n + 1));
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
    return () => {
      if (raf) cancelAnimationFrame(raf);
      ts.unsubscribeVisibleLogicalRangeChange(bump);
      if (ro) {
        ro.disconnect();
      } else {
        window.removeEventListener("resize", bump);
      }
      containerEl.removeEventListener("wheel", bump);
    };
  }, [chart, containerEl]);

  if (!chart || !series || !containerEl) return null;

  const isBuy = tpPx > entryPx;
  const direction: "BUY" | "SELL" = isBuy ? "BUY" : "SELL";
  const orderType: "LIMIT" | "STOP" =
    direction === "BUY" ? (entryPx <= lastPrice ? "LIMIT" : "STOP") : entryPx >= lastPrice ? "LIMIT" : "STOP";

  const slDist = Math.abs(entryPx - slPx);
  const tpDist = Math.abs(tpPx - entryPx);
  const rr = slDist > 0 ? tpDist / slDist : 0;
  const estRisk = estimateUsdRisk(symbol, lots, entryPx, slPx);

  const startDrag = (e: React.PointerEvent<HTMLDivElement>, kind: LineKind) => {
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    draggingRef.current = kind;
    chart.applyOptions({ handleScroll: false, handleScale: false });
  };

  const moveDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    const kind = draggingRef.current;
    if (!kind || !series || !containerEl) return;
    e.preventDefault();
    const rect = containerEl.getBoundingClientRect();
    const y = Math.max(10, Math.min(rect.height - 10, e.clientY - rect.top));
    const px = series.coordinateToPrice(y);
    if (px !== null && Number.isFinite(Number(px))) {
      const val = Number(Number(px).toFixed(digits));
      if (kind === "ENTRY") setEntryPx(val);
      else if (kind === "SL") setSlPx(val);
      else setTpPx(val);
    }
  };

  const endDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    draggingRef.current = null;
    chart.applyOptions({
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: true },
      handleScale: { axisPressedMouseMove: { time: true, price: true }, mouseWheel: true, pinch: true },
    });
  };

  const submit = async () => {
    setSubmitting(true);
    try {
      const res = await apiClient.submitPendingOrder({
        symbol,
        direction,
        order_type: orderType,
        lots,
        target_price: entryPx,
        sl_price: slPx,
        tp_price: tpPx,
      });
      onNotify(`${direction} ${orderType} ${lots} ${symbol} @ ${formatPrice(symbol, entryPx)}: ${res.status}`);
      onPlaced();
    } catch (err) {
      onNotify(`Pending rejected: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSubmitting(false);
    }
  };

  const height = containerEl.clientHeight;
  const lines: { kind: LineKind; px: number; color: string; label: string }[] = [
    { kind: "TP", px: tpPx, color: "#089981", label: `⇅ TP ${formatPrice(symbol, tpPx)}` },
    { kind: "ENTRY", px: entryPx, color: "#60a5fa", label: `⇅ ${direction} ${orderType} ${formatPrice(symbol, entryPx)}` },
    { kind: "SL", px: slPx, color: "#f23645", label: `⇅ SL ${formatPrice(symbol, slPx)}` },
  ];

  return (
    <div style={{ position: "absolute", inset: 0, pointerEvents: "none", zIndex: 12 }}>
      {lines.map((ln) => {
        const y = series.priceToCoordinate(ln.px);
        if (y === null || y < -20 || y > height + 20) return null;
        return (
          <div
            key={ln.kind}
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
            <div style={{ flex: 1, height: 2, borderTop: `2px dashed ${ln.color}` }} />
            <div
              onPointerDown={(e) => startDrag(e, ln.kind)}
              onPointerMove={moveDrag}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="tabular-nums"
              style={{
                pointerEvents: "auto",
                touchAction: "none",
                cursor: "ns-resize",
                background: ln.color,
                color: "#fff",
                fontSize: 10,
                fontWeight: 800,
                padding: "5px 9px",
                minHeight: 24,
                borderRadius: 4,
                boxShadow: "0 2px 8px rgba(0,0,0,0.5)",
                userSelect: "none",
                whiteSpace: "nowrap",
              }}
            >
              {ln.label}
            </div>
          </div>
        );
      })}

      {/* Floating Confirm Bar */}
      <div
        className="tabular-nums"
        style={{
          position: "absolute",
          left: 10,
          right: 10,
          bottom: 58,
          pointerEvents: "auto",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 6,
          background: "rgba(18, 22, 31, 0.96)",
          border: "1px solid var(--border-strong)",
          borderRadius: 10,
          padding: "8px 10px",
          boxShadow: "0 8px 24px rgba(0,0,0,0.6)",
          fontSize: 11,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <span className={`pill ${direction === "BUY" ? "pill-bull" : "pill-bear"}`}>
            {direction} {orderType}
          </span>
          <select
            value={lots}
            onChange={(e) => setLots(Number(e.target.value))}
            style={{ background: "var(--bg-2)", color: "var(--text-1)", border: "1px solid var(--border)", borderRadius: 4, padding: "2px 4px", fontSize: 11 }}
          >
            {[0.01, 0.02, 0.05, 0.1].map((l) => (
              <option key={l} value={l}>
                {l.toFixed(2)} lot
              </option>
            ))}
          </select>
          <span style={{ color: "var(--text-2)", fontSize: 10 }}>
            {t(lang, "planner_risk")} ${estRisk.toFixed(2)} · 1:{rr.toFixed(1)}
          </span>
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          <button
            type="button"
            disabled={submitting}
            className="btn btn-primary"
            style={{ padding: "5px 10px", fontSize: 11 }}
            onClick={() => void submit()}
          >
            {submitting ? "…" : t(lang, "planner_place")}
          </button>
          <button type="button" className="btn" style={{ padding: "5px 8px", fontSize: 11 }} onClick={onCancel}>
            {t(lang, "cancel")}
          </button>
        </div>
      </div>
    </div>
  );
}
