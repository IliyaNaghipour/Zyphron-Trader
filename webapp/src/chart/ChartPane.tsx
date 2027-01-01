import { useEffect, useRef, useState } from "react";
import {
  AreaSeries,
  BarSeries,
  BaselineSeries,
  CandlestickSeries,
  ColorType,
  LineSeries,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type SeriesType,
  type Time,
} from "lightweight-charts";
import { ZonePrimitive, type ZoneItem } from "./zonePrimitive";
import { HeatmapPrimitive } from "./heatmapPrimitive";
import { AutoStructurePrimitive, DEFAULT_AUTO_STRUCT_OPTIONS, type AutoStructureLayerOptions } from "./autoStructurePrimitive";
import { toHeikinAshi, type OhlcBar } from "./heikinAshi";
import { applyLiveTickToBar, mergeAndDedupeBars, mergeLiveBarUpdate, normalizeChartTf } from "./liveCandleSync";
import { DrawingManager } from "./drawing/DrawingManager";
import { PositionOverlay, type PositionSltpAmend } from "./PositionOverlay";
import { PendingOrderPlanner } from "./PendingOrderPlanner";
import type { AutoAnalysisResponse, CandleIndicators, PredictiveHeatmapResponse, UiPreferences, UnifiedEvaluation } from "../api/client";
import { CandleCountdownBadge } from "../components/CandleCountdownBadge";
import { formatPrice, getSymbolDigits } from "../utils/symbolFormat";

export interface EnabledIndicators {
  ema50: boolean;
  ema200: boolean;
  bb: boolean;
}

import { t, tTrendArrow, type AppLanguage } from "../i18n";

export interface ChartPaneProps {
  lang?: AppLanguage;
  symbol: string;
  timeframe: string;
  regime?: string;
  chartType: UiPreferences["chart_type"];
  bars: OhlcBar[];
  loading?: boolean;
  isVisible?: boolean;
  zones?: ZoneItem[];
  markers?: SeriesMarker<Time>[];
  indicators?: CandleIndicators | null;
  enabledIndicators?: EnabledIndicators;
  liveTick?: { symbol: string; bid: number; ask: number; tsMs: number } | null;
  liveBar?: { symbol: string; tf: string; closed?: boolean; bar: OhlcBar } | null;
  drawingManager?: DrawingManager;
  syncCrosshairTime?: Time | null;
  onCrosshairMove?: (time: Time | null) => void;
  onLoadMoreHistory?: () => void;
  openPositions?: Record<string, unknown>[];
  pendingOrders?: Record<string, unknown>[];
  focusTimeSec?: number | null;
  marketClosed?: boolean;
  structure?: { pdh?: number | null; pdl?: number | null; session_ranges?: ZoneItem[] } | null;
  showSmc?: boolean;
  showPdh?: boolean;
  showSess?: boolean;
  showHeatmap?: boolean;
  heatmapData?: PredictiveHeatmapResponse | null;
  autoStructureData?: AutoAnalysisResponse | null;
  autoStructureOptions?: AutoStructureLayerOptions;
  wideFitTrigger?: number;
  showPendingPlanner?: boolean;
  unifiedEval?: UnifiedEvaluation | null;
  onGoStrategies?: () => void;
  onClosePendingPlanner?: () => void;
  onOrderSubmitted?: () => void;
  onNotify?: (msg: string) => void;
  onAmendPositionSltp?: (posId: number, opts: PositionSltpAmend) => void;
  onClosePosition?: (posId: number) => void;
  onCancelPendingOrder?: (orderId: number) => void;
  showPaneHeader?: boolean;
  isActivePane?: boolean;
  loadingMore?: boolean;
  onActivatePane?: () => void;
  onClickPaneSymbol?: () => void;
  onClickPaneTf?: () => void;
  onExpandPane?: () => void;
}

export function ChartPane({
  lang = "fa",
  symbol,
  timeframe,
  regime = "RANGING",
  chartType,
  bars,
  loading = false,
  isVisible = true,
  zones = [],
  markers = [],
  indicators = null,
  enabledIndicators = { ema50: true, ema200: true, bb: false },
  liveTick = null,
  liveBar = null,
  drawingManager,
  syncCrosshairTime,
  onCrosshairMove,
  onLoadMoreHistory,
  openPositions = [],
  pendingOrders = [],
  focusTimeSec = null,
  marketClosed = false,
  structure = null,
  showSmc = true,
  showPdh = false,
  showSess = false,
  showHeatmap = false,
  heatmapData = null,
  autoStructureData = null,
  autoStructureOptions = DEFAULT_AUTO_STRUCT_OPTIONS,
  wideFitTrigger = 0,
  showPendingPlanner = false,
  unifiedEval = null,
  onGoStrategies,
  onClosePendingPlanner,
  onOrderSubmitted,
  onNotify,
  onAmendPositionSltp,
  onClosePosition,
  onCancelPendingOrder,
  showPaneHeader = false,
  isActivePane = false,
  loadingMore = false,
  onActivatePane,
  onClickPaneSymbol,
  onClickPaneTf,
  onExpandPane,
}: ChartPaneProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const ema50Ref = useRef<ISeriesApi<"Line"> | null>(null);
  const ema200Ref = useRef<ISeriesApi<"Line"> | null>(null);
  const bbUpRef = useRef<ISeriesApi<"Line"> | null>(null);
  const bbLoRef = useRef<ISeriesApi<"Line"> | null>(null);
  const zonePrimRef = useRef<ZonePrimitive | null>(null);
  const heatmapPrimRef = useRef<HeatmapPrimitive | null>(null);
  const autoStructPrimRef = useRef<AutoStructurePrimitive | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  const barsRef = useRef<OhlcBar[]>(bars);
  const lastLiveBarRef = useRef<OhlcBar | null>(null);
  const lastHudUpdateRef = useRef<number>(0);
  const lastHaAnchorsRef = useRef<{ time: number; prevHaOpen: number; prevHaClose: number } | null>(null);
  const isVisibleRef = useRef<boolean>(isVisible);
  isVisibleRef.current = isVisible;
  const wasVisibleRef = useRef<boolean>(isVisible);
  const didInitialFitRef = useRef<boolean>(false);
  const prevLenRef = useRef<number>(0);
  const prevFirstTimeRef = useRef<number>(0);
  const loadedKeyRef = useRef<string>("");
  const onLoadMoreRef = useRef(onLoadMoreHistory);
  onLoadMoreRef.current = onLoadMoreHistory;
  barsRef.current = bars;

  const [hoverBar, setHoverBar] = useState<OhlcBar | null>(null);
  const [liveHudBar, setLiveHudBar] = useState<OhlcBar | null>(null);
  const [heatmapHudOpen, setHeatmapHudOpen] = useState(false);
  const [heatmapHelpOpen, setHeatmapHelpOpen] = useState(false);
  const [chartError, setChartError] = useState<string | null>(null);
  const [, setChartMountTick] = useState(0);
  const [visibilityBump, setVisibilityBump] = useState(0);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    setChartError(null);
    let chart: IChartApi | null = null;
    let chHandler: ((param: { time?: Time }) => void) | null = null;
    let visHandler: ((range: { from: number; to: number } | null) => void) | null = null;

    try {
    chart = createChart(el, {
      layout: {
        attributionLogo: true,
        background: { type: ColorType.Solid, color: "#000000" },
        textColor: "#8a94a6",
        fontSize: 10,
        fontFamily: "Inter, -apple-system, sans-serif",
      },
      grid: {
        vertLines: { color: "rgba(36, 41, 54, 0.45)" },
        horzLines: { color: "rgba(36, 41, 54, 0.45)" },
      },
      crosshair: {
        vertLine: { color: "#4b5563", labelBackgroundColor: "#2962ff" },
        horzLine: { color: "#4b5563", labelBackgroundColor: "#2962ff" },
      },
      rightPriceScale: {
        borderColor: "#1e222d",
        autoScale: true,
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: {
        timeVisible: true,
        secondsVisible: normalizeChartTf(timeframe) === "10s" || normalizeChartTf(timeframe) === "30s",
        borderColor: "#1e222d",
        rightOffset: 14,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: {
        axisPressedMouseMove: { time: true, price: true },
        mouseWheel: true,
        pinch: true,
      },
      autoSize: true,
    });
    chartRef.current = chart;

    const digits = getSymbolDigits(symbol);
    const priceFormat = { type: "price" as const, precision: digits, minMove: 10 ** -digits };

    let series: ISeriesApi<SeriesType>;
    if (chartType === "bars") {
      series = chart.addSeries(BarSeries, { upColor: "#089981", downColor: "#f23645", priceFormat });
    } else if (chartType === "line") {
      series = chart.addSeries(LineSeries, { color: "#2962ff", lineWidth: 2, priceFormat });
    } else if (chartType === "area") {
      series = chart.addSeries(AreaSeries, { lineColor: "#2962ff", topColor: "rgba(41,98,255,0.35)", bottomColor: "rgba(41,98,255,0.0)", priceFormat });
    } else if (chartType === "baseline") {
      const base = barsRef.current.length > 0 ? barsRef.current[0].close : 0;
      series = chart.addSeries(BaselineSeries, { baseValue: { type: "price", price: base }, priceFormat });
    } else if (chartType === "hollow_candles") {
      series = chart.addSeries(CandlestickSeries, {
        upColor: "transparent",
        downColor: "#f23645",
        borderUpColor: "#089981",
        borderDownColor: "#f23645",
        wickUpColor: "#089981",
        wickDownColor: "#f23645",
        priceFormat,
      });
    } else {
      series = chart.addSeries(CandlestickSeries, {
        upColor: "#089981",
        downColor: "#f23645",
        borderVisible: false,
        wickUpColor: "#089981",
        wickDownColor: "#f23645",
        priceFormat,
      });
    }
    seriesRef.current = series;

    ema50Ref.current = chart.addSeries(LineSeries, { color: "#f59e0b", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    ema200Ref.current = chart.addSeries(LineSeries, { color: "#a855f7", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    bbUpRef.current = chart.addSeries(LineSeries, { color: "rgba(56,189,248,0.55)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    bbLoRef.current = chart.addSeries(LineSeries, { color: "rgba(56,189,248,0.55)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });

    const hp = new HeatmapPrimitive();
    heatmapPrimRef.current = hp;
    series.attachPrimitive(hp);

    const zp = new ZonePrimitive();
    zonePrimRef.current = zp;
    series.attachPrimitive(zp);
    const asp = new AutoStructurePrimitive();
    autoStructPrimRef.current = asp;
    series.attachPrimitive(asp);
    markersRef.current = createSeriesMarkers(series, markers);

    didInitialFitRef.current = false;
    prevLenRef.current = 0;
    prevFirstTimeRef.current = 0;
    lastLiveBarRef.current = null;
    setLiveHudBar(null);
    setHoverBar(null);
    const curKey = `${symbol}:${timeframe}`;
    if (loadedKeyRef.current === curKey && barsRef.current.length > 0) {
      if (chartType === "line" || chartType === "area" || chartType === "baseline") {
        series.setData(barsRef.current.map((b) => ({ time: b.time as Time, value: b.close })));
      } else if (chartType === "heikin_ashi") {
        const ha = toHeikinAshi(barsRef.current);
        series.setData(ha);
        if (ha.length >= 2) {
          const prevHa = ha[ha.length - 2];
          lastHaAnchorsRef.current = {
            time: Number(ha[ha.length - 1].time),
            prevHaOpen: prevHa.open,
            prevHaClose: prevHa.close,
          };
        }
      } else {
        series.setData(barsRef.current.map((b) => ({ ...b, time: b.time as Time })));
      }
      prevLenRef.current = barsRef.current.length;
      prevFirstTimeRef.current = barsRef.current[0].time;
      const totInit = barsRef.current.length;
      const targetSpan = el.clientWidth >= 768 ? 165 : 115;
      if (totInit > targetSpan) {
        chart.timeScale().setVisibleLogicalRange({ from: totInit - targetSpan, to: totInit + 14 });
      } else {
        chart.timeScale().fitContent();
      }
      didInitialFitRef.current = true;
    }

    zp.setZones(zones);

    if (drawingManager) {
      drawingManager.setContext(symbol, timeframe, barsRef.current);
      drawingManager.attach(chart, series, el);
    }

    chHandler = (param: { time?: Time }) => {
      onCrosshairMove?.(param.time ?? null);
      if (param.time !== undefined) {
        const t = Number(param.time);
        const found = barsRef.current.find((b) => b.time === t) ?? null;
        setHoverBar(found);
      } else {
        setHoverBar(null);
      }
    };
    chart.subscribeCrosshairMove(chHandler);

    visHandler = (range: { from: number; to: number } | null) => {
      if (range && barsRef.current.length >= 20 && range.from < 25) {
        onLoadMoreRef.current?.();
      }
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(visHandler);
    setChartMountTick((n) => n + 1);
    } catch (err) {
      setChartError(err instanceof Error ? err.message : String(err));
      try {
        drawingManager?.detach();
        chart?.remove();
      } catch {
        // ignore cleanup failure
      }
      chart = null;
      chartRef.current = null;
      seriesRef.current = null;
      return;
    }

    return () => {
      if (chart) {
        try {
          if (visHandler) chart.timeScale().unsubscribeVisibleLogicalRangeChange(visHandler);
          if (chHandler) chart.unsubscribeCrosshairMove(chHandler);
        } catch {
          // ignore
        }
      }
      try {
        drawingManager?.detach();
      } catch {
        // ignore
      }
      try {
        chart?.remove();
      } catch {
        // ignore
      }
      chartRef.current = null;
      seriesRef.current = null;
      ema50Ref.current = null;
      ema200Ref.current = null;
      bbUpRef.current = null;
      bbLoRef.current = null;
      zonePrimRef.current = null;
      heatmapPrimRef.current = null;
      autoStructPrimRef.current = null;
      markersRef.current = null;
      priceLinesRef.current = [];
    };
  }, [chartType, symbol, timeframe]);

  useEffect(() => {
    const series = seriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart) return;
    if (bars.length > 0) {
      const cleanBars = mergeAndDedupeBars([], bars);
      const curKey = `${symbol}:${timeframe}`;
      const sameSeries = loadedKeyRef.current === curKey;
      const prevLen = prevLenRef.current;
      const prevFirst = prevFirstTimeRef.current;
      const prepended = sameSeries && prevFirst > 0 && cleanBars[0].time < prevFirst && cleanBars.length > prevLen;
      const addedCount = prepended ? cleanBars.length - prevLen : 0;
      const savedRange = prepended ? chart.timeScale().getVisibleLogicalRange() : null;

      const prevLive = lastLiveBarRef.current;
      if (chartType === "line" || chartType === "area" || chartType === "baseline") {
        series.setData(cleanBars.map((b) => ({ time: b.time as Time, value: b.close })));
      } else if (chartType === "heikin_ashi") {
        const ha = toHeikinAshi(cleanBars);
        series.setData(ha);
        if (ha.length >= 2) {
          const prevHa = ha[ha.length - 2];
          lastHaAnchorsRef.current = {
            time: Number(ha[ha.length - 1].time),
            prevHaOpen: prevHa.open,
            prevHaClose: prevHa.close,
          };
        } else {
          lastHaAnchorsRef.current = null;
        }
      } else {
        series.setData(cleanBars.map((b) => ({ ...b, time: b.time as Time })));
      }
      const lastInBars = cleanBars[cleanBars.length - 1];
      let effectiveLast = lastInBars;
      if (sameSeries && prevLive && prevLive.time >= lastInBars.time) {
        if (prevLive.time === lastInBars.time) {
          effectiveLast = {
            time: lastInBars.time,
            open: lastInBars.open,
            high: Math.max(lastInBars.high, prevLive.high),
            low: Math.min(lastInBars.low, prevLive.low),
            close: prevLive.close,
          };
        } else {
          effectiveLast = prevLive;
        }
        if (isVisibleRef.current && (prevLive.time > lastInBars.time || effectiveLast.close !== lastInBars.close || effectiveLast.high !== lastInBars.high || effectiveLast.low !== lastInBars.low)) {
          try {
            if (chartType === "line" || chartType === "area" || chartType === "baseline") {
              series.update({ time: effectiveLast.time as Time, value: effectiveLast.close });
            } else if (chartType !== "heikin_ashi") {
              series.update({ ...effectiveLast, time: effectiveLast.time as Time });
            }
          } catch {
            // ignore
          }
        }
      }
      if (prepended && savedRange && addedCount > 0) {
        chart.timeScale().setVisibleLogicalRange({
          from: savedRange.from + addedCount,
          to: savedRange.to + addedCount,
        });
      } else if (!didInitialFitRef.current) {
        const elW = containerRef.current?.clientWidth ?? 640;
        const targetSpan = elW >= 768 ? 165 : 115;
        if (cleanBars.length > targetSpan) {
          chart.timeScale().setVisibleLogicalRange({ from: cleanBars.length - targetSpan, to: cleanBars.length + 14 });
        } else {
          chart.timeScale().fitContent();
        }
        didInitialFitRef.current = true;
      }
      loadedKeyRef.current = curKey;
      prevLenRef.current = cleanBars.length;
      prevFirstTimeRef.current = cleanBars[0].time;
      lastLiveBarRef.current = effectiveLast;
      setLiveHudBar(effectiveLast);
    } else {
      series.setData([]);
      loadedKeyRef.current = `${symbol}:${timeframe}`;
      prevLenRef.current = 0;
      prevFirstTimeRef.current = 0;
      lastLiveBarRef.current = null;
      lastHaAnchorsRef.current = null;
      setLiveHudBar(null);
    }
    drawingManager?.setContext(symbol, timeframe, bars);
  }, [bars, chartType, symbol, timeframe, drawingManager]);

  useEffect(() => {
    const chart = chartRef.current;
    if (chart) {
      chart.timeScale().applyOptions({ rightOffset: showHeatmap ? 22 : 14 });
    }
    const anchorIdx =
      bars.length === 0
        ? -1
        : liveHudBar && liveHudBar.time > bars[bars.length - 1].time
          ? bars.length
          : bars.length - 1;
    heatmapPrimRef.current?.setHeatmap(showHeatmap ? heatmapData : null, anchorIdx);
    autoStructPrimRef.current?.setState(autoStructureData, autoStructureOptions, anchorIdx);
  }, [showHeatmap, heatmapData, autoStructureData, autoStructureOptions, bars, liveHudBar?.time]);

  useEffect(() => {
    if (!wideFitTrigger) return;
    const chart = chartRef.current;
    if (!chart || barsRef.current.length === 0) return;
    const total = barsRef.current.length;
    const span = Math.min(total, 220);
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, total - span), to: total + (showHeatmap ? 22 : 14) });
    chart.priceScale("right").applyOptions({ autoScale: true });
  }, [wideFitTrigger, showHeatmap]);

  useEffect(() => {
    const mergedZones: ZoneItem[] = [
      ...(showSmc ? zones : []),
      ...(showSess && structure?.session_ranges
        ? structure.session_ranges.map((sr) => ({
            ...sr,
            fillColor: sr.label === "ASIA" ? "rgba(245,158,11,0.08)" : "rgba(59,130,246,0.08)",
            borderColor: sr.label === "ASIA" ? "#f59e0b" : "#3b82f6",
          }))
        : []),
    ];
    zonePrimRef.current?.setZones(mergedZones);
    markersRef.current?.setMarkers(markers);
  }, [zones, markers, showSmc, showSess, structure]);

  useEffect(() => {
    if (!isVisible) {
      wasVisibleRef.current = false;
      return;
    }
    const justBecameVisible = !wasVisibleRef.current;
    wasVisibleRef.current = true;
    let raf2 = 0;
    const raf1 = requestAnimationFrame(() => {
      raf2 = requestAnimationFrame(() => {
        const chart = chartRef.current;
        const series = seriesRef.current;
        const el = containerRef.current;
        if (chart && el && el.clientWidth > 0 && el.clientHeight > 0) {
          chart.resize(el.clientWidth, el.clientHeight);
        }
        if (justBecameVisible && series && lastLiveBarRef.current) {
          const next = lastLiveBarRef.current;
          setLiveHudBar(next);
          try {
            if (chartType === "line" || chartType === "area" || chartType === "baseline") {
              series.update({ time: next.time as Time, value: next.close });
            } else if (chartType === "heikin_ashi") {
              const anc = lastHaAnchorsRef.current;
              const haClose = (next.open + next.high + next.low + next.close) / 4;
              const haOpen = anc ? (anc.prevHaOpen + anc.prevHaClose) / 2 : (next.open + next.close) / 2;
              series.update({
                time: next.time as Time,
                open: haOpen,
                high: Math.max(next.high, haOpen, haClose),
                low: Math.min(next.low, haOpen, haClose),
                close: haClose,
              });
            } else {
              series.update({ time: next.time as Time, open: next.open, high: next.high, low: next.low, close: next.close });
            }
          } catch {
            // ignore out-of-order bar after visibility resume
          }
        }
        setVisibilityBump((n) => n + 1);
      });
    });
    return () => {
      cancelAnimationFrame(raf1);
      if (raf2) cancelAnimationFrame(raf2);
    };
  }, [isVisible, chartType]);

  // PDH / PDL Reference Lines on Chart (Pending Orders rendered by PositionOverlay)
  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    for (const ln of priceLinesRef.current) {
      try {
        series.removePriceLine(ln);
      } catch {
        // ignore
      }
    }
    priceLinesRef.current = [];

    if (showPdh && structure?.pdh) {
      priceLinesRef.current.push(
        series.createPriceLine({
          price: structure.pdh,
          color: "#eab308",
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: "PDH",
        }),
      );
    }
    if (showPdh && structure?.pdl) {
      priceLinesRef.current.push(
        series.createPriceLine({
          price: structure.pdl,
          color: "#eab308",
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: "PDL",
        }),
      );
    }
  }, [showPdh, structure, symbol, chartType, timeframe]);

  // Trade Replay Inspector: jump to focusTimeSec when clicked from History
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !focusTimeSec || barsRef.current.length === 0) return;
    const idx = barsRef.current.findIndex((b) => b.time >= focusTimeSec);
    if (idx >= 0) {
      chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, idx - 30), to: Math.min(barsRef.current.length + 5, idx + 30) });
    }
  }, [focusTimeSec]);

  // Indicator overlays
  useEffect(() => {
    if (!ema50Ref.current || !ema200Ref.current || !bbUpRef.current || !bbLoRef.current) return;
    ema50Ref.current.setData(
      enabledIndicators.ema50 && indicators?.ema50 ? indicators.ema50.map((p) => ({ time: p.time as Time, value: p.value })) : [],
    );
    ema200Ref.current.setData(
      enabledIndicators.ema200 && indicators?.ema200 ? indicators.ema200.map((p) => ({ time: p.time as Time, value: p.value })) : [],
    );
    bbUpRef.current.setData(
      enabledIndicators.bb && indicators?.bb_upper ? indicators.bb_upper.map((p) => ({ time: p.time as Time, value: p.value })) : [],
    );
    bbLoRef.current.setData(
      enabledIndicators.bb && indicators?.bb_lower ? indicators.bb_lower.map((p) => ({ time: p.time as Time, value: p.value })) : [],
    );
  }, [indicators, enabledIndicators]);

  // In-place live bar update (closed bar authoritative; forming bar never reverts MID close to BID)
  useEffect(() => {
    const series = seriesRef.current;
    if (
      !series ||
      !liveBar ||
      liveBar.symbol.toUpperCase() !== symbol.toUpperCase() ||
      normalizeChartTf(liveBar.tf) !== normalizeChartTf(timeframe)
    ) {
      return;
    }
    const prev = lastLiveBarRef.current ?? (barsRef.current.length > 0 ? barsRef.current[barsRef.current.length - 1] : null);
    const next = mergeLiveBarUpdate(prev, liveBar.bar, Boolean(liveBar.closed));
    if (!next) return;
    lastLiveBarRef.current = next;
    if (!isVisibleRef.current) return;
    const nowMs = Date.now();
    if (nowMs - lastHudUpdateRef.current >= 250) {
      lastHudUpdateRef.current = nowMs;
      setLiveHudBar(next);
    }
    try {
      if (chartType === "line" || chartType === "area" || chartType === "baseline") {
        series.update({ time: next.time as Time, value: next.close });
      } else if (chartType === "heikin_ashi") {
        const anc = lastHaAnchorsRef.current;
        let pOpen = anc ? anc.prevHaOpen : (next.open + next.close) / 2;
        let pClose = anc ? anc.prevHaClose : (next.open + next.high + next.low + next.close) / 4;
        if (anc && next.time > anc.time && prev) {
          pOpen = (anc.prevHaOpen + anc.prevHaClose) / 2;
          pClose = (prev.open + prev.high + prev.low + prev.close) / 4;
          lastHaAnchorsRef.current = { time: next.time, prevHaOpen: pOpen, prevHaClose: pClose };
        }
        const haClose = (next.open + next.high + next.low + next.close) / 4;
        const haOpen = anc ? (pOpen + pClose) / 2 : (next.open + next.close) / 2;
        series.update({
          time: next.time as Time,
          open: haOpen,
          high: Math.max(next.high, haOpen, haClose),
          low: Math.min(next.low, haOpen, haClose),
          close: haClose,
        });
      } else {
        series.update({ time: next.time as Time, open: next.open, high: next.high, low: next.low, close: next.close });
      }
    } catch {
      // ignore out-of-order live bar
    }
  }, [liveBar, symbol, timeframe, chartType]);

  // Sub-second live tick update on current candle across ALL timeframes
  useEffect(() => {
    const series = seriesRef.current;
    if (!series || !liveTick || liveTick.symbol.toUpperCase() !== symbol.toUpperCase()) return;
    const digits = getSymbolDigits(symbol);
    const px = Number(((liveTick.bid + liveTick.ask) / 2).toFixed(digits));
    const tSec = Math.floor(liveTick.tsMs / 1000);
    const prev = lastLiveBarRef.current ?? (barsRef.current.length > 0 ? barsRef.current[barsRef.current.length - 1] : null);
    const next = applyLiveTickToBar(prev, px, tSec, timeframe);
    if (!next) return;
    const isFirstSeed = !prev;
    lastLiveBarRef.current = next;
    if (!isVisibleRef.current) return;
    const nowMs = Date.now();
    if (isFirstSeed || nowMs - lastHudUpdateRef.current >= 250) {
      lastHudUpdateRef.current = nowMs;
      setLiveHudBar(next);
    }
    try {
      if (chartType === "line" || chartType === "area" || chartType === "baseline") {
        series.update({ time: next.time as Time, value: next.close });
      } else if (chartType === "heikin_ashi") {
        const anc = lastHaAnchorsRef.current;
        let pOpen = anc ? anc.prevHaOpen : (next.open + next.close) / 2;
        let pClose = anc ? anc.prevHaClose : (next.open + next.high + next.low + next.close) / 4;
        if (anc && next.time > anc.time && prev) {
          pOpen = (anc.prevHaOpen + anc.prevHaClose) / 2;
          pClose = (prev.open + prev.high + prev.low + prev.close) / 4;
          lastHaAnchorsRef.current = { time: next.time, prevHaOpen: pOpen, prevHaClose: pClose };
        }
        const haClose = (next.open + next.high + next.low + next.close) / 4;
        const haOpen = anc ? (pOpen + pClose) / 2 : (next.open + next.close) / 2;
        series.update({
          time: next.time as Time,
          open: haOpen,
          high: Math.max(next.high, haOpen, haClose),
          low: Math.min(next.low, haOpen, haClose),
          close: haClose,
        });
      } else {
        series.update({ time: next.time as Time, open: next.open, high: next.high, low: next.low, close: next.close });
      }
      if (isFirstSeed && barsRef.current.length === 0) {
        chartRef.current?.timeScale().fitContent();
      }
    } catch {
      // ignore out-of-order tick
    }
  }, [liveTick, symbol, timeframe, chartType]);

  useEffect(() => {
    const isSubMin = normalizeChartTf(timeframe) === "10s" || normalizeChartTf(timeframe) === "30s";
    chartRef.current?.timeScale().applyOptions({ timeVisible: true, secondsVisible: isSubMin });
  }, [timeframe]);

  useEffect(() => {
    const chart = chartRef.current;
    const series = seriesRef.current;
    if (!chart || !series) return;
    if (syncCrosshairTime == null) {
      try {
        chart.clearCrosshairPosition();
      } catch {
        // ignore
      }
      return;
    }
    const bar = barsRef.current.find((b) => b.time === Number(syncCrosshairTime));
    if (!bar) return;
    try {
      chart.setCrosshairPosition(bar.close, syncCrosshairTime, series);
    } catch {
      // ignore out-of-range sync
    }
  }, [syncCrosshairTime]);

  const activeBar = hoverBar ?? liveHudBar ?? (bars.length > 0 ? bars[bars.length - 1] : null);
  const isUp = activeBar ? activeBar.close >= activeBar.open : true;

  return (
    <div
      onPointerDown={() => onActivatePane?.()}
      style={{
        display: "flex",
        flexDirection: "column",
        width: "100%",
        height: "100%",
        minHeight: 0,
        minWidth: 0,
        background: "#000000",
        border: showPaneHeader ? (isActivePane ? "1px solid var(--accent)" : "1px solid var(--border)") : "none",
      }}
    >
      {showPaneHeader && (
        <div className="pane-header">
          <div style={{ display: "flex", alignItems: "center", gap: 4, minWidth: 0 }}>
            <button
              type="button"
              className="pane-chip"
              onClick={(e) => {
                e.stopPropagation();
                onActivatePane?.();
                onClickPaneSymbol?.();
              }}
              style={{ color: isActivePane ? "#60a5fa" : "var(--text-1)" }}
            >
              {symbol} ▾
            </button>
            <button
              type="button"
              className="pane-chip ltr-val"
              onClick={(e) => {
                e.stopPropagation();
                onActivatePane?.();
                onClickPaneTf?.();
              }}
            >
              {timeframe} ▾
            </button>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 5, flexShrink: 0 }}>
            {activeBar && (
              <span className="tabular-nums ltr-val" style={{ fontSize: 10.5, fontWeight: 700, color: isUp ? "var(--bull)" : "var(--bear)" }}>
                {formatPrice(symbol, activeBar.close)}
              </span>
            )}
            {onExpandPane && (
              <button
                type="button"
                className="pane-chip"
                title={lang === "fa" ? "تمام‌صفحه" : "Expand"}
                onClick={(e) => {
                  e.stopPropagation();
                  onExpandPane();
                }}
              >
                ⤢
              </button>
            )}
          </div>
        </div>
      )}

      <div style={{ position: "relative", flex: "1 1 auto", minHeight: 0, width: "100%", background: "#000000" }}>
        <div className="ohlc-hud">
          {activeBar && (
            <div className="ohlc-hud-vals tabular-nums ltr-val">
              <span>O <b style={{ color: isUp ? "var(--bull)" : "var(--bear)" }}>{formatPrice(symbol, activeBar.open)}</b></span>
              <span>H <b style={{ color: isUp ? "var(--bull)" : "var(--bear)" }}>{formatPrice(symbol, activeBar.high)}</b></span>
              <span>L <b style={{ color: isUp ? "var(--bull)" : "var(--bear)" }}>{formatPrice(symbol, activeBar.low)}</b></span>
              <span>C <b style={{ color: isUp ? "var(--bull)" : "var(--bear)" }}>{formatPrice(symbol, activeBar.close)}</b></span>
              {showPaneHeader && !marketClosed && <CandleCountdownBadge lang={lang} timeframe={timeframe} compact />}
              {loadingMore && (
                <span style={{ color: "#60a5fa", fontWeight: 700 }}>
                  {lang === "fa" ? "· تاریخچه…" : "· hist…"}
                </span>
              )}
            </div>
          )}
          {!showPaneHeader && unifiedEval && (
            <button
              type="button"
              onClick={onGoStrategies}
              style={{
                pointerEvents: "auto",
                alignSelf: "flex-start",
                display: "inline-flex",
                alignItems: "center",
                gap: 4,
                background: "rgba(12,16,24,0.72)",
                border: "1px solid rgba(57,68,90,0.6)",
                borderRadius: 4,
                padding: "1px 5px",
                fontSize: 9,
                color: unifiedEval.confluence_score >= 70 ? "var(--bull)" : "var(--text-2)",
                cursor: "pointer",
              }}
            >
              <span>UNI {unifiedEval.confluence_score.toFixed(0)}</span>
              <span>· {unifiedEval.agreeing_modules}/{unifiedEval.min_confirmations ?? 3}</span>
              {(unifiedEval.htf_d1_trend !== undefined || unifiedEval.htf_4h_trend !== undefined) && (
                <span style={{ color: "#93c5fd" }}>
                  · D1:{tTrendArrow(lang, unifiedEval.htf_d1_trend ?? 0).slice(0, 1)} 4H:{tTrendArrow(lang, unifiedEval.htf_4h_trend ?? 0).slice(0, 1)} 1H:{tTrendArrow(lang, unifiedEval.htf_1h_trend ?? 0).slice(0, 1)}
                </span>
              )}
              {unifiedEval.direction !== 0 && <b>{unifiedEval.direction === 1 ? (lang === "fa" ? "خرید" : "BUY") : (lang === "fa" ? "فروش" : "SELL")}</b>}
            </button>
          )}
          {showHeatmap && heatmapData && (() => {
            const isReady = Boolean(heatmapData.model_ready);
            const isNeutral = heatmapData.verdict === "NEUTRAL";
            const isBull = (heatmapData.path_a?.direction ?? 0) >= 0;
            const accentColor = !isReady
              ? "#fbbf24"
              : isNeutral
                ? "#cbd5e1"
                : isBull
                  ? "#34d399"
                  : "#fb7185";
            const borderColor = !isReady
              ? "rgba(245,158,11,0.45)"
              : isNeutral
                ? "rgba(148,163,184,0.38)"
                : isBull
                  ? "rgba(16,185,129,0.45)"
                  : "rgba(244,63,94,0.45)";
            const pb = Math.round((heatmapData.probabilities.bull ?? 0) * 100);
            const pn = Math.round((heatmapData.probabilities.neutral ?? 0) * 100);
            const ps = Math.max(0, 100 - pb - pn);
            const barsN = heatmapData.bars_analyzed ?? heatmapData.metrics?.bars_analyzed ?? 0;
            const align = heatmapData.structure_alignment ?? "NEUTRAL";
            const alignColor = align === "ALIGNED" ? "#34d399" : align === "CONFLICT" ? "#fbbf24" : "#94a3b8";
            const alignLabelFa = align === "ALIGNED" ? "همسو با ساختار V5.1" : align === "CONFLICT" ? "تضاد با دیوار ساختاری" : "ساختار خنثی";
            const alignLabelEn = align === "ALIGNED" ? "V5.1 Aligned" : align === "CONFLICT" ? "Wall Conflict" : "V5.1 Neutral";
            const rrVal = typeof heatmapData.rr_estimate === "number" ? heatmapData.rr_estimate : null;
            const confScore = typeof heatmapData.confidence_score === "number" ? heatmapData.confidence_score : null;
            const dirIcon = !isReady ? "⏳" : isNeutral ? "◈" : isBull ? "▲" : "▼";
            const compactLabel = !isReady
              ? (lang === "fa" ? "کالیبراسیون..." : "Calibrating...")
              : isNeutral
                ? (lang === "fa" ? "رنج" : "Range")
                : `${isBull ? (lang === "fa" ? "صعودی" : "Bull") : (lang === "fa" ? "نزولی" : "Bear")} ${((heatmapData.path_a?.prob ?? 0) * 100).toFixed(0)}%`;

            return (
              <div
                dir={lang === "fa" ? "rtl" : "ltr"}
                style={{ position: "relative", pointerEvents: "auto", marginTop: 2 }}
                className="tabular-nums"
              >
                {/* Whisper-quiet single-line compact chip — never blocks candles */}
                <button
                  type="button"
                  onClick={() => setHeatmapHudOpen((v) => !v)}
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 5,
                    height: 21,
                    padding: "0 7px",
                    borderRadius: 999,
                    background: "rgba(11,15,25,0.72)",
                    backdropFilter: "blur(6px)",
                    border: `1px solid ${borderColor}`,
                    color: "#e2e8f0",
                    fontSize: 9,
                    fontWeight: 700,
                    cursor: "pointer",
                    whiteSpace: "nowrap",
                    maxWidth: "calc(100vw - 78px)",
                    overflow: "hidden",
                  }}
                >
                  <span style={{ color: accentColor, fontWeight: 800 }}>
                    HM {dirIcon} {compactLabel}
                  </span>
                  {isReady && (
                    <>
                      <span
                        style={{
                          display: "inline-flex",
                          width: 30,
                          height: 3,
                          borderRadius: 2,
                          overflow: "hidden",
                          background: "rgba(148,163,184,0.2)",
                          flexShrink: 0,
                        }}
                      >
                        <span style={{ width: `${pb}%`, background: "#34d399" }} />
                        <span style={{ width: `${pn}%`, background: "#94a3b8" }} />
                        <span style={{ width: `${ps}%`, background: "#fb7185" }} />
                      </span>
                      {heatmapData.path_a && (
                        <span style={{ color: "#cbd5e1", fontSize: 8.5 }}>
                          T1 {formatPrice(symbol, heatmapData.path_a.t1)}
                        </span>
                      )}
                      {rrVal !== null && rrVal > 0 && (
                        <span style={{ color: "#93c5fd", fontSize: 8.5 }}>
                          R:R {rrVal.toFixed(1)}
                        </span>
                      )}
                      <span
                        title={lang === "fa" ? alignLabelFa : alignLabelEn}
                        style={{
                          width: 6,
                          height: 6,
                          borderRadius: "50%",
                          background: alignColor,
                          flexShrink: 0,
                        }}
                      />
                    </>
                  )}
                  {barsN > 0 && (
                    <span style={{ color: "#94a3b8", fontSize: 8, fontWeight: 600 }}>
                      {barsN}b
                    </span>
                  )}
                  <span style={{ color: "#94a3b8", fontSize: 8 }}>
                    {heatmapHudOpen ? "▴" : "▾"}
                  </span>
                </button>

                {/* Expandable floating detail popover (only when clicked) */}
                {heatmapHudOpen && (
                  <div
                    style={{
                      marginTop: 4,
                      display: "flex",
                      flexDirection: "column",
                      gap: 4,
                      background: "rgba(11,15,25,0.92)",
                      backdropFilter: "blur(8px)",
                      border: `1px solid ${borderColor}`,
                      borderRadius: 8,
                      padding: "6px 8px",
                      fontSize: 9.5,
                      color: "#e2e8f0",
                      width: "min(278px, calc(100vw - 74px))",
                      maxHeight: "62vh",
                      overflowY: "auto",
                      boxShadow: "0 10px 28px rgba(0,0,0,0.45)",
                    }}
                  >
                    {!isReady ? (
                      <>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                          <span style={{ color: "#fbbf24", fontWeight: 800 }}>⚠ {t(lang, "hm_not_ready_title")}</span>
                          <span className="pill pill-warn" style={{ fontSize: 8.5, padding: "1px 5px" }}>NO MOCK</span>
                        </div>
                        <div style={{ fontSize: 9.5, color: "#cbd5e1", lineHeight: 1.45 }}>
                          {(lang === "fa" ? heatmapData.verdict_fa : heatmapData.verdict_en) || t(lang, "hm_not_ready_desc")}
                        </div>
                      </>
                    ) : (
                      <>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                          <span style={{ color: accentColor, fontWeight: 800 }}>
                            {isNeutral
                              ? (lang === "fa" ? heatmapData.verdict_fa : heatmapData.verdict_en) || t(lang, "hm_range")
                              : `${(lang === "fa" ? heatmapData.verdict_fa : heatmapData.verdict_en) || (isBull ? t(lang, "hm_bull") : t(lang, "hm_bear"))} ${((heatmapData.path_a?.prob ?? 0) * 100).toFixed(0)}%`}
                          </span>
                          <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                            <span
                              style={{
                                fontSize: 8,
                                fontWeight: 700,
                                color: alignColor,
                                border: `1px solid ${alignColor}66`,
                                borderRadius: 4,
                                padding: "0 4px",
                              }}
                            >
                              {lang === "fa" ? alignLabelFa : alignLabelEn}
                            </span>
                            <button
                              type="button"
                              onClick={() => setHeatmapHelpOpen((v) => !v)}
                              style={{
                                background: "rgba(56,189,248,0.16)",
                                border: "1px solid rgba(56,189,248,0.45)",
                                color: "#38bdf8",
                                borderRadius: 4,
                                padding: "0 4px",
                                fontSize: 8,
                                fontWeight: 700,
                                cursor: "pointer",
                              }}
                            >
                              {heatmapHelpOpen ? t(lang, "close") : t(lang, "hm_help")}
                            </button>
                          </span>
                        </div>

                        <div>
                          <div className="prob-bar">
                            <div className="prob-bar-bull" style={{ width: `${pb}%` }} />
                            <div className="prob-bar-neut" style={{ width: `${pn}%` }} />
                            <div className="prob-bar-bear" style={{ width: `${ps}%` }} />
                          </div>
                          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 9, fontWeight: 700 }}>
                            <span style={{ color: "#34d399" }}>{t(lang, "hm_bull")} {pb}%</span>
                            <span style={{ color: "#94a3b8" }}>{t(lang, "hm_range")} {pn}%</span>
                            <span style={{ color: "#fb7185" }}>{t(lang, "hm_bear")} {ps}%</span>
                          </div>
                        </div>

                        <div style={{ display: "flex", flexWrap: "wrap", gap: "3px 8px", fontSize: 8.8, color: "#cbd5e1" }}>
                          {heatmapData.path_a && (
                            <span>{t(lang, "hm_target")}: <b style={{ color: accentColor }}>{formatPrice(symbol, heatmapData.path_a.t1)}</b></span>
                          )}
                          {heatmapData.invalidation_price !== null && (
                            <span>{t(lang, "hm_inval")}: <b style={{ color: "#fbbf24" }}>{formatPrice(symbol, heatmapData.invalidation_price)}</b></span>
                          )}
                          {heatmapData.path_b && (
                            <span>Alt: <b>{formatPrice(symbol, heatmapData.path_b.t1)}</b></span>
                          )}
                          {rrVal !== null && <span>R:R: <b style={{ color: "#93c5fd" }}>{rrVal.toFixed(2)}</b></span>}
                          {confScore !== null && <span>{lang === "fa" ? "دقت سیگنال" : "Sharpness"}: <b>{confScore.toFixed(0)}%</b></span>}
                          {barsN > 0 && <span>{lang === "fa" ? "عمق" : "Depth"}: <b>{barsN}</b></span>}
                        </div>

                        {heatmapData.drivers && heatmapData.drivers.length > 0 && (
                          <div style={{ fontSize: 8.8, color: "#94a3b8", lineHeight: 1.4 }}>
                            {t(lang, "hm_reason")}: {heatmapData.drivers.join(" · ")}
                          </div>
                        )}

                        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", fontSize: 8.3, color: "#94a3b8" }}>
                          <span style={{ color: "#38bdf8", fontWeight: 700 }}>
                            Brier {heatmapData.metrics.oos_brier.toFixed(3)}
                            {typeof heatmapData.metrics.oos_accuracy === "number" && heatmapData.metrics.oos_accuracy > 0
                              ? ` · ${t(lang, "hm_acc")} ${(heatmapData.metrics.oos_accuracy * 100).toFixed(1)}%`
                              : ""}
                          </span>
                          {typeof heatmapData.metrics.atr_vol_ratio === "number" && (
                            <span>· Vol ×{heatmapData.metrics.atr_vol_ratio.toFixed(2)}</span>
                          )}
                          {heatmapData.metrics.date_from && heatmapData.metrics.date_to && (
                            <span>· {heatmapData.metrics.date_from}→{heatmapData.metrics.date_to}</span>
                          )}
                          {heatmapData.session_edge && (
                            <span style={{ color: "#a5b4fc" }}>
                              · {t(lang, "hm_session_wr")} {heatmapData.session_edge.session}: {heatmapData.session_edge.win_rate_pct}%
                            </span>
                          )}
                          {heatmapData.news_damped && (
                            <span className="pill pill-warn" style={{ padding: "0 4px", fontSize: 7.5 }}>{t(lang, "hm_news_damped")}</span>
                          )}
                        </div>

                        {heatmapHelpOpen && (
                          <div style={{ borderTop: "1px solid rgba(148,163,184,0.2)", paddingTop: 4, fontSize: 8.5, color: "#cbd5e1", lineHeight: 1.45 }}>
                            <div>• {t(lang, "hm_help_1")}</div>
                            <div>• {t(lang, "hm_help_2")}</div>
                            <div>• {t(lang, "hm_help_3")}</div>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                )}
              </div>
            );
          })()}
      </div>

      {chartError && (
        <div
          style={{
            position: "absolute",
            inset: 0,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            gap: 8,
            padding: 16,
            textAlign: "center",
            color: "#fb7185",
            fontSize: 12,
            background: "#070a0f",
            zIndex: 6,
          }}
        >
          <span>{lang === "fa" ? "خطا در راه‌اندازی چارت" : "Chart initialization error"}</span>
          <span style={{ color: "var(--text-3)", fontSize: 11, direction: "ltr" }}>{chartError}</span>
        </div>
      )}

      {!chartError && bars.length === 0 && !liveHudBar && (
        <div
          style={{
            position: "absolute",
            inset: 0,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            textAlign: "center",
            padding: "0 20px",
            color: "var(--text-2)",
            fontSize: 12,
            zIndex: 4,
            pointerEvents: "none",
          }}
        >
          {loading
            ? `${t(lang, "chart_loading_bars")} ${symbol} ${timeframe}…`
            : normalizeChartTf(timeframe) === "10s" || normalizeChartTf(timeframe) === "30s"
              ? lang === "fa"
                ? `تایم‌فریم ${timeframe} زنده — در انتظار تیک جدید بازار برای رسم کندل (در زمان بسته بودن بازار کندلی تولید نمی‌شود)`
                : `Live ${timeframe} — waiting for incoming market ticks (no fabricated bars while market is closed)`
              : `${t(lang, "chart_waiting_bars")} ${symbol}`}
        </div>
      )}

      <div ref={containerRef} style={{ width: "100%", height: "100%" }} />

      <PositionOverlay
        lang={lang}
        symbol={symbol}
        chart={chartRef.current}
        series={seriesRef.current}
        containerEl={containerRef.current}
        openPositions={openPositions}
        pendingOrders={pendingOrders}
        liveTick={liveTick}
        barsLen={bars.length}
        isVisible={isVisible}
        visibilityTick={visibilityBump}
        onAmendPositionSltp={onAmendPositionSltp}
        onClosePosition={onClosePosition}
        onCancelPendingOrder={onCancelPendingOrder}
      />

      {showPendingPlanner && activeBar && (
        <PendingOrderPlanner
          lang={lang}
          symbol={symbol}
          lastPrice={liveTick && liveTick.symbol === symbol ? (liveTick.bid + liveTick.ask) / 2 : activeBar.close}
          chart={chartRef.current}
          series={seriesRef.current}
          containerEl={containerRef.current}
          onPlaced={() => {
            onOrderSubmitted?.();
            onClosePendingPlanner?.();
          }}
          onCancel={() => onClosePendingPlanner?.()}
          onNotify={(m) => onNotify?.(m)}
        />
      )}
      </div>
    </div>
  );
}
