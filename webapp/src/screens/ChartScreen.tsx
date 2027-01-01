import { useEffect, useMemo, useRef, useState } from "react";
import type { SeriesMarker, Time } from "lightweight-charts";
import { apiClient, type CandleIndicators, type MarketGuardrailsResponse, type PredictiveHeatmapResponse, type UiPreferences, type UnifiedEvaluation, type WatchlistGroup } from "../api/client";
import type { EnabledIndicators } from "../chart/ChartPane";
import { type PositionSltpAmend } from "../chart/PositionOverlay";
import { MultiChartGrid } from "../chart/MultiChartGrid";
import { DrawingManager } from "../chart/drawing/DrawingManager";
import type { DrawingObject, DrawingToolPreset, LineStyleName } from "../chart/drawing/types";
import type { OhlcBar } from "../chart/heikinAshi";
import type { ZoneItem } from "../chart/zonePrimitive";
import { DEFAULT_AUTO_STRUCT_OPTIONS, type AutoStructureLayerOptions } from "../chart/autoStructurePrimitive";
import { CandleCountdownBadge } from "../components/CandleCountdownBadge";
import { FloatingChartToolbar } from "../components/FloatingChartToolbar";
import {
  BellIcon,
  CloseIcon,
  CopyIcon,
  FibIcon,
  HLineIcon,
  LockIcon,
  MagnetIcon,
  PencilIcon,
  RectIcon,
  RulerIcon,
  SlidersIcon,
  TextIcon,
  TrashIcon,
  TrendlineIcon,
  UnlockIcon,
} from "../components/Icons";
import { AutoAnalysisBanner, type AutoAnalysisData } from "../components/AutoAnalysisBanner";
import { OneClickTradeBar } from "../components/OneClickTradeBar";
import { AnalysisHubSheet } from "../sheets/AnalysisHubSheet";
import { ChartTypeSheet } from "../sheets/ChartTypeSheet";
import { DrawingPropertiesSheet } from "../sheets/DrawingPropertiesSheet";
import { IntervalSheet } from "../sheets/IntervalSheet";
import { LayoutSheet } from "../sheets/LayoutSheet";
import { ObjectManagerSheet } from "../sheets/ObjectManagerSheet";
import { OrderTicketSheet } from "../sheets/OrderTicketSheet";
import { SymbolSheet } from "../sheets/SymbolSheet";
import { t, type AppLanguage } from "../i18n";
import { formatPrice } from "../utils/symbolFormat";

interface LiveTickItem {
  symbol: string;
  bid: number;
  ask: number;
  tsMs: number;
}

interface ChartScreenProps {
  lang?: AppLanguage;
  symbol: string;
  timeframe: string;
  regime: string;
  bars: OhlcBar[];
  availableTfs: string[];
  candlesLoading: boolean;
  loadingMoreHistory?: boolean;
  isVisible?: boolean;
  zones: ZoneItem[];
  markers: SeriesMarker<Time>[];
  indicators?: CandleIndicators | null;
  enabledIndicators: EnabledIndicators;
  liveTick?: LiveTickItem | null;
  liveTicksBySymbol?: Record<string, LiveTickItem>;
  liveBar?: { symbol: string; tf: string; closed?: boolean; bar: OhlcBar } | null;
  watchlist?: WatchlistGroup[];
  onToggleIndicator: (key: keyof EnabledIndicators) => void;
  lastPrice: number;
  prefs: UiPreferences;
  brokerConnected: boolean;
  wsConnected: boolean;
  strategyCount: number;
  envName: string;
  equity?: number | null;
  marketStatus?: { is_open: boolean; status: string; label: string } | null;
  openPositions?: Record<string, unknown>[];
  pendingOrders?: Record<string, unknown>[];
  focusTimeSec?: number | null;
  structure?: { pdh?: number | null; pdl?: number | null; session_ranges?: ZoneItem[] } | null;
  unifiedEval?: UnifiedEvaluation | null;
  showHeatmap?: boolean;
  onToggleHeatmap?: () => void;
  heatmapData?: PredictiveHeatmapResponse | null;
  autoAnalysisRefreshNonce?: number;
  onAmendPositionSltp?: (posId: number, opts: PositionSltpAmend) => void;
  onClosePosition?: (posId: number) => void;
  onCancelPendingOrder?: (orderId: number) => void;
  onOrderSubmitted?: (positions?: Record<string, unknown>[], equity?: number | null) => void;
  macroInfo?: { mins_to_tier1: number | null; news_blocked: boolean } | null;
  drawingManager: DrawingManager;
  onChangeSymbol: (sym: string) => void;
  onChangeTimeframe: (tf: string) => void;
  onSavePrefs: (next: UiPreferences) => void;
  onDeleteAllDrawings: () => void;
  onGoWatchlist: () => void;
  onGoStrategies: () => void;
  onLoadMoreHistory?: () => void;
  onNotify: (msg: string) => void;
}

const SWATCHES = ["#3b82f6", "#10b981", "#f43f5e", "#f59e0b", "#e6edf3"];
const LINE_STYLES: { id: LineStyleName; glyph: string }[] = [
  { id: "solid", glyph: "—" },
  { id: "dashed", glyph: "- -" },
  { id: "dotted", glyph: "···" },
];
const LINE_WIDTHS = [1, 2, 3];

const QUICK_DRAW_TOOLS: { preset: DrawingToolPreset; fa: string; en: string; Icon: typeof TrendlineIcon }[] = [
  { preset: "trendline", fa: "روند", en: "Trend", Icon: TrendlineIcon },
  { preset: "ray", fa: "پرتو", en: "Ray", Icon: TrendlineIcon },
  { preset: "extended", fa: "خط باز", en: "Extend", Icon: TrendlineIcon },
  { preset: "arrow", fa: "فلش", en: "Arrow", Icon: TrendlineIcon },
  { preset: "hline", fa: "افقی", en: "HLine", Icon: HLineIcon },
  { preset: "vline", fa: "عمودی", en: "VLine", Icon: HLineIcon },
  { preset: "rectangle", fa: "باکس", en: "Zone", Icon: RectIcon },
  { preset: "measure", fa: "خط‌کش", en: "Ruler", Icon: RulerIcon },
  { preset: "fib_retrace", fa: "فیبو", en: "Fib", Icon: FibIcon },
  { preset: "fib_ext", fa: "فیب‌اکس", en: "FibExt", Icon: FibIcon },
  { preset: "rr_long", fa: "خرید R:R", en: "Long", Icon: RulerIcon },
  { preset: "rr_short", fa: "فروش R:R", en: "Short", Icon: RulerIcon },
  { preset: "text", fa: "متن", en: "Text", Icon: TextIcon },
];

export function ChartScreen({
  lang = "fa",
  symbol,
  timeframe,
  regime,
  bars,
  availableTfs,
  candlesLoading,
  loadingMoreHistory = false,
  isVisible = true,
  zones,
  markers,
  indicators,
  enabledIndicators,
  liveTick,
  liveTicksBySymbol = {},
  liveBar,
  watchlist = [],
  onToggleIndicator,
  lastPrice,
  prefs,
  brokerConnected,
  wsConnected,
  strategyCount,
  envName,
  equity = null,
  marketStatus = null,
  openPositions = [],
  pendingOrders = [],
  focusTimeSec = null,
  structure = null,
  unifiedEval = null,
  showHeatmap = false,
  onToggleHeatmap,
  heatmapData = null,
  autoAnalysisRefreshNonce = 0,
  onAmendPositionSltp,
  onClosePosition,
  onCancelPendingOrder,
  onOrderSubmitted,
  macroInfo = null,
  drawingManager,
  onChangeSymbol,
  onChangeTimeframe,
  onSavePrefs,
  onDeleteAllDrawings,
  onGoStrategies,
  onLoadMoreHistory,
  onNotify,
}: ChartScreenProps) {
  const [sheet, setSheet] = useState<"symbol" | "interval" | "chartType" | "layout" | "hub" | "objects" | "order" | "drawProps" | null>(null);
  const [sheetTargetPane, setSheetTargetPane] = useState<number>(0);
  const [activePaneIdx, setActivePaneIdx] = useState<number>(0);
  const [drawStripOpen, setDrawStripOpen] = useState<boolean>(false);
  const [showSmc, setShowSmc] = useState(true);
  const [showPdh, setShowPdh] = useState(false);
  const [showSess, setShowSess] = useState(false);
  const [showAutoStruct, setShowAutoStruct] = useState(false);
  const [autoStructOpts, setAutoStructOpts] = useState<Omit<AutoStructureLayerOptions, "enabled">>({
    trendlines: DEFAULT_AUTO_STRUCT_OPTIONS.trendlines,
    zones: DEFAULT_AUTO_STRUCT_OPTIONS.zones,
    choch: DEFAULT_AUTO_STRUCT_OPTIONS.choch,
    density: DEFAULT_AUTO_STRUCT_OPTIONS.density,
  });
  const [wideFitTrigger, setWideFitTrigger] = useState(0);
  const [autoStructData, setAutoStructData] = useState<AutoAnalysisData | null>(null);
  const [showPendingPlanner, setShowPendingPlanner] = useState(false);
  const [layersOpen, setLayersOpen] = useState(false);
  const [confirmClearOnChart, setConfirmClearOnChart] = useState(false);
  const [guardrails, setGuardrails] = useState<MarketGuardrailsResponse | null>(null);
  const [textModal, setTextModal] = useState<{ title: string; value: string; editId?: string } | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const pendingTextCbRef = useRef<((val: string | null) => void) | null>(null);
  const [, setTick] = useState(0);

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 10_000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => drawingManager.subscribe(() => setTick((n) => n + 1)), [drawingManager]);

  useEffect(() => {
    drawingManager.setSyncErrorHandler(onNotify);
    drawingManager.setDeleteSuccessHandler(() =>
      onNotify(lang === "fa" ? "ترسیم حذف شد (بازگشت با ↶)" : "Drawing deleted (Undo with ↶)"),
    );
    return () => {
      drawingManager.setSyncErrorHandler(null);
      drawingManager.setDeleteSuccessHandler(null);
    };
  }, [drawingManager, onNotify, lang]);

  useEffect(() => {
    const tg = (window as unknown as { Telegram?: { WebApp?: { disableVerticalSwipes?: () => void } } }).Telegram?.WebApp;
    tg?.disableVerticalSwipes?.();
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Delete" && e.key !== "Backspace") return;
      const tag = (document.activeElement?.tagName ?? "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (drawingManager.selectedId) {
        e.preventDefault();
        void drawingManager.deleteSelected();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [drawingManager]);

  useEffect(() => {
    drawingManager.setTextPromptHandler((defVal, cb) => {
      pendingTextCbRef.current = cb;
      setTextModal({
        title: lang === "fa" ? "متن یادداشت روی چارت" : "Chart Note Text",
        value: defVal,
      });
    });
    return () => drawingManager.setTextPromptHandler(null);
  }, [drawingManager, lang]);

  useEffect(() => {
    let cancelled = false;
    const pullGuardrails = () => {
      void apiClient
        .getMarketGuardrails(symbol)
        .then((res) => {
          if (!cancelled) setGuardrails(res);
        })
        .catch(() => {
          if (!cancelled) setGuardrails(null);
        });
    };
    pullGuardrails();
    const timer = window.setInterval(pullGuardrails, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [symbol]);

  // Build effective multi-chart slots with distinct default Forex symbols
  const safeLayout = prefs.layout_config ?? { panes: 1 as const, mode: "single" as const, sync: { symbol: false, interval: false, crosshair: true } };
  const safeSync = safeLayout.sync ?? { symbol: false, interval: false, crosshair: true };
  const safeWatchlist = Array.isArray(watchlist) ? watchlist : [];
  const effectiveSlots = useMemo(() => {
    const allSyms = Array.from(
      new Set([
        symbol,
        ...safeWatchlist.flatMap((g) => (Array.isArray(g?.items) ? g.items.map((it) => it.symbol) : [])),
        "XAUUSD",
        "EURUSD",
        "GBPUSD",
        "USDJPY",
      ]),
    );
    const saved = Array.isArray(safeLayout.slots) ? safeLayout.slots : [];
    const out: { symbol: string; timeframe: string }[] = [];
    for (let i = 0; i < 4; i++) {
      if (i === 0) {
        out.push({ symbol, timeframe });
      } else if (saved[i] && saved[i].symbol) {
        out.push({ symbol: saved[i].symbol, timeframe: saved[i].timeframe || timeframe });
      } else {
        const pick = allSyms.find((s) => !out.some((o) => o.symbol === s)) ?? allSyms[i % allSyms.length] ?? "EURUSD";
        out.push({ symbol: pick, timeframe });
      }
    }
    return out;
  }, [symbol, timeframe, safeLayout.slots, safeWatchlist]);

  const updateSlot = (paneIdx: number, patch: Partial<{ symbol: string; timeframe: string }>) => {
    if (paneIdx === 0) {
      if (patch.symbol) onChangeSymbol(patch.symbol);
      if (patch.timeframe) onChangeTimeframe(patch.timeframe);
    }
    const nextSlots = effectiveSlots.map((sl, i) => {
      if (patch.symbol && safeSync.symbol) return { ...sl, symbol: patch.symbol };
      if (patch.timeframe && safeSync.interval) return { ...sl, timeframe: patch.timeframe };
      return i === paneIdx ? { ...sl, ...patch } : sl;
    });
    if (patch.symbol && safeSync.symbol) onChangeSymbol(patch.symbol);
    if (patch.timeframe && safeSync.interval) onChangeTimeframe(patch.timeframe);
    onSavePrefs({
      ...prefs,
      layout_config: { ...safeLayout, sync: safeSync, slots: nextSlots },
    });
  };

  const effectiveAutoStructOptions = useMemo<AutoStructureLayerOptions>(
    () => ({ enabled: showAutoStruct, ...autoStructOpts }),
    [showAutoStruct, autoStructOpts],
  );

  // Route auto-structure drawing exclusively through AutoStructurePrimitive (no noisy boxes in ZonePrimitive)
  const effectiveZones = zones;

  const effectiveMarkers = useMemo<SeriesMarker<Time>[]>(() => {
    // Clean preset hides noisy 1234/sweep arrows by default; shown only when user explicitly selects Full
    if (!showAutoStruct || !autoStructData?.available || autoStructOpts.density !== "full") return markers;
    const extra: SeriesMarker<Time>[] = [];
    for (const lg of (autoStructData.legs_1234 ?? []).slice(-6)) {
      extra.push({
        time: lg.time as Time,
        position: lg.is_high ? "aboveBar" : "belowBar",
        color: lg.is_high ? "#fb7185" : "#34d399",
        shape: lg.is_high ? "arrowDown" : "arrowUp",
        text: lg.label || `${lg.leg_num}`,
      });
    }
    for (const sw of (autoStructData.sweeps ?? []).slice(-3)) {
      extra.push({
        time: sw.time as Time,
        position: sw.direction >= 0 ? "belowBar" : "aboveBar",
        color: "#facc15",
        shape: "circle",
        text: sw.label || "SWP",
      });
    }
    const combined = [...markers, ...extra];
    combined.sort((a, b) => Number(a.time) - Number(b.time));
    return combined;
  }, [markers, showAutoStruct, autoStructData, autoStructOpts.density]);

  const drawings: readonly DrawingObject[] = drawingManager.drawings;
  const activeTool = drawingManager.activeTool;
  const activePreset = drawingManager.activePreset;
  const eraserMode = drawingManager.eraserMode;
  const selected = drawingManager.selectedDrawing;
  const wlItem = safeWatchlist.flatMap((g) => (Array.isArray(g?.items) ? g.items : [])).find((it) => it.symbol === symbol);
  const activeBid = liveTick && liveTick.symbol === symbol ? liveTick.bid : wlItem?.bid ?? null;
  const activeAsk = liveTick && liveTick.symbol === symbol ? liveTick.ask : wlItem?.ask ?? null;
  const hasFreshLiveTick = Boolean(
    liveTick &&
      liveTick.symbol.toUpperCase() === symbol.toUpperCase() &&
      liveTick.tsMs > 0 &&
      nowMs - liveTick.tsMs <= 120_000,
  );
  const marketClosed =
    guardrails?.is_crypto || hasFreshLiveTick
      ? false
      : (guardrails ? !guardrails.market_open : false) || (marketStatus ? !marketStatus.is_open : false);
  const closedStatusCode = (!guardrails?.market_open && guardrails?.market_status) || marketStatus?.status || "CLOSED";
  const closedLabelRaw = (!guardrails?.market_open && guardrails?.market_label) || marketStatus?.label || "";
  const closedShortLabel = (() => {
    const isFa = lang === "fa";
    if (closedStatusCode === "HOLIDAY_CLOSED") {
      if (closedLabelRaw.toLowerCase().includes("new year")) return isFa ? "تعطیلات سال نو" : "New Year Holiday";
      return isFa ? "تعطیلات بازار" : "Market Holiday";
    }
    if (closedStatusCode === "WEEKEND_CLOSED") return isFa ? "تعطیل آخر هفته" : "Weekend Closed";
    if (closedStatusCode === "ROLLOVER") return isFa ? "رول‌اور روزانه" : "Daily Rollover";
    if (closedStatusCode === "NO_LIVE_TICKS") return isFa ? "بدون تیک زنده" : "No Live Ticks";
    return t(lang, "chart_closed");
  })();
  const effectiveNewsBlocked = guardrails?.news_blocked ?? macroInfo?.news_blocked ?? false;
  const effectiveMinsTier1 = guardrails?.mins_to_tier1 ?? macroInfo?.mins_to_tier1 ?? null;
  const multiChartActive = safeLayout.mode !== "single";
  const sessionLabel = guardrails
    ? guardrails.is_crypto && guardrails.session === "NONE"
      ? "24/7"
      : guardrails.session && guardrails.session !== "NONE"
        ? guardrails.is_killzone
          ? `${guardrails.session} KZ`
          : guardrails.session
        : null
    : null;

  const activeToolHint = (preset: DrawingToolPreset | null): string => {
    const p = drawingManager.pendingCount + 1;
    const req = drawingManager.requiredCount;
    if (preset === "rr_long" || preset === "rr_short") {
      return lang === "fa" ? "نقطه ورود را لمس کنید" : "Tap entry price";
    }
    if (preset === "text") {
      return lang === "fa" ? "محل متن را لمس کنید" : "Tap where to place note";
    }
    if (preset === "hline") {
      return lang === "fa" ? "قیمت خط افقی را لمس کنید" : "Tap price for H-Line";
    }
    if (preset === "vline") {
      return lang === "fa" ? "زمان خط عمودی را لمس کنید" : "Tap time for V-Line";
    }
    if (preset === "measure") {
      return lang === "fa"
        ? `نقطه ${p} از ۲ برای اندازه‌گیری (لمس یا درگ)`
        : `Measure pt ${p}/2 (tap or drag)`;
    }
    if (preset === "fib_ext") {
      const stepsFa = ["شروع موج", "انتهای موج", "نقطه اصلاح"];
      const stepsEn = ["Wave start", "Wave end", "Retrace point"];
      return lang === "fa"
        ? `نقطه ${p} از ${req}: ${stepsFa[p - 1] ?? ""}`
        : `Pt ${p}/${req}: ${stepsEn[p - 1] ?? ""}`;
    }
    return lang === "fa"
      ? `نقطه ${p} از ${req} (لمس یا بکشید)`
      : `Point ${p}/${req} (tap or drag)`;
  };

  const closeTextModal = (save: boolean) => {
    if (!textModal) return;
    if (textModal.editId) {
      if (save) {
        void drawingManager.updateLabel(textModal.editId, textModal.value.trim());
      }
    } else if (pendingTextCbRef.current) {
      const cb = pendingTextCbRef.current;
      pendingTextCbRef.current = null;
      cb(save ? textModal.value : null);
    }
    setTextModal(null);
  };

  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", minHeight: 0, background: "var(--bg-0)" }}>
      {/* Ultra-compact single-row chart header (36px) */}
      <div className="chart-topbar">
        <div className="chart-topbar-main">
          <div className="chart-topbar-left">
            <button
              type="button"
              className="chart-mini-btn"
              style={{ fontWeight: 800, padding: "0 7px", color: "#60a5fa", borderColor: "rgba(59,130,246,0.45)" }}
              onClick={() => {
                setSheetTargetPane(0);
                setSheet("symbol");
              }}
            >
              {symbol} ▾
            </button>
            <button
              type="button"
              className="chart-mini-btn ltr-val"
              onClick={() => {
                setSheetTargetPane(0);
                setSheet("interval");
              }}
            >
              {timeframe} ▾
            </button>
            <span className="tabular-nums ltr-val" style={{ fontSize: 12.5, fontWeight: 800, color: "var(--text-1)" }}>
              {formatPrice(symbol, lastPrice)}
            </span>
            <span
              title={
                marketClosed
                  ? closedShortLabel
                  : wsConnected
                    ? "WebSocket Live"
                    : "WebSocket Reconnecting"
              }
              style={{
                width: 6,
                height: 6,
                borderRadius: "50%",
                background: marketClosed ? "var(--bear)" : wsConnected ? "var(--bull)" : "var(--warn)",
                flexShrink: 0,
              }}
            />
            {marketClosed ? (
              <span className="pill pill-bear" style={{ fontSize: 9.5, padding: "1px 5px" }}>{closedShortLabel}</span>
            ) : guardrails?.rollover_blocked ? (
              <span className="pill pill-bear" style={{ fontSize: 9.5, padding: "1px 5px" }}>{t(lang, "chart_rollover")}</span>
            ) : effectiveNewsBlocked ? (
              <span className="pill pill-bear" style={{ fontSize: 9.5, padding: "1px 5px" }}>{t(lang, "chart_news_block")}</span>
            ) : null}
          </div>
          <div className="chart-topbar-right">
            {!marketClosed && <CandleCountdownBadge lang={lang} timeframe={timeframe} compact />}
            <button
              type="button"
              onClick={() => setShowPendingPlanner((v) => !v)}
              className={`chart-mini-btn ${showPendingPlanner ? "active" : ""}`}
              style={{ color: showPendingPlanner ? "#fff" : "#60a5fa" }}
            >
              {t(lang, "chart_lmt_btn")}
            </button>
            <button
              type="button"
              aria-expanded={layersOpen}
              onClick={() => setLayersOpen((v) => !v)}
              className={`chart-mini-btn ${layersOpen ? "active" : ""}`}
            >
              {lang === "fa" ? `لایه‌ها ${layersOpen ? "▴" : "▾"}` : `Layers ${layersOpen ? "▴" : "▾"}`}
            </button>
          </div>
        </div>

        {marketClosed && (
          <div
            role="status"
            aria-live="polite"
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              padding: "4px 10px",
              fontSize: 11,
              background: "rgba(242, 54, 69, 0.14)",
              borderTop: "1px solid rgba(242, 54, 69, 0.35)",
              color: "#fecaca",
              flexWrap: "wrap",
            }}
          >
            <span style={{ fontWeight: 700, display: "inline-flex", alignItems: "center", gap: 6 }}>
              <span style={{ width: 6, height: 6, borderRadius: "50%", background: "var(--bear)", flexShrink: 0 }} />
              {lang === "fa"
                ? `چارت بسته است — ${closedShortLabel}`
                : `Chart Closed — ${closedShortLabel}`}
            </span>
            <span className="ltr-val" style={{ fontSize: 10.5, color: "#fca5a5" }}>
              {lastPrice > 0
                ? `${lang === "fa" ? "آخرین قیمت" : "Last"}: ${formatPrice(symbol, lastPrice)} · `
                : ""}
              {lang === "fa"
                ? "به‌محض بازگشایی بازار به‌صورت خودکار آپدیت می‌شود"
                : "Auto-resumes when live ticks arrive"}
            </span>
          </div>
        )}

        {layersOpen && (
          <div className="chart-layers-drawer" role="toolbar" aria-label={lang === "fa" ? "لایه‌های چارت" : "Chart Layers"}>
            {sessionLabel && (
              <span className={`pill ${guardrails?.is_killzone ? "pill-accent" : ""}`} style={{ fontSize: 10 }}>
                {sessionLabel}
              </span>
            )}
            {guardrails && !guardrails.spread_ok && (
              <span className="pill pill-bear" style={{ fontSize: 10 }} title={guardrails.spread_reason ?? t(lang, "chart_wide_spd")}>
                {t(lang, "chart_wide_spd")}
              </span>
            )}
            {effectiveMinsTier1 !== null && effectiveMinsTier1 <= 120 && !effectiveNewsBlocked && (
              <span className="pill pill-warn" style={{ fontSize: 10 }}>{`${t(lang, "chart_news_in")} ${effectiveMinsTier1}m`}</span>
            )}
            {(["ema50", "ema200", "bb"] as const).map((k) => (
              <button
                key={k}
                type="button"
                aria-pressed={enabledIndicators[k]}
                onClick={() => onToggleIndicator(k)}
                className={`chart-mini-btn ${enabledIndicators[k] ? "active" : ""}`}
              >
                {k.toUpperCase()}
              </button>
            ))}
            <button type="button" aria-pressed={showSmc} onClick={() => setShowSmc((v) => !v)} className={`chart-mini-btn ${showSmc ? "active" : ""}`}>
              SMC
            </button>
            <button type="button" aria-pressed={showPdh} onClick={() => setShowPdh((v) => !v)} className={`chart-mini-btn ${showPdh ? "active" : ""}`}>
              PDH
            </button>
            <button type="button" aria-pressed={showSess} onClick={() => setShowSess((v) => !v)} className={`chart-mini-btn ${showSess ? "active" : ""}`}>
              {t(lang, "chart_sess_btn")}
            </button>
            <button
              type="button"
              aria-pressed={showAutoStruct}
              onClick={() => setShowAutoStruct((v) => !v)}
              className={`chart-mini-btn ${showAutoStruct ? "active" : ""}`}
              style={{ color: showAutoStruct ? "#fff" : "#a78bfa" }}
            >
              Auto
            </button>
            {showAutoStruct && (
              <>
                <button
                  type="button"
                  aria-pressed={autoStructOpts.trendlines}
                  onClick={() => setAutoStructOpts((o) => ({ ...o, trendlines: !o.trendlines }))}
                  className={`chart-mini-btn ${autoStructOpts.trendlines ? "active" : ""}`}
                >
                  TL
                </button>
                <button
                  type="button"
                  aria-pressed={autoStructOpts.zones}
                  onClick={() => setAutoStructOpts((o) => ({ ...o, zones: !o.zones }))}
                  className={`chart-mini-btn ${autoStructOpts.zones ? "active" : ""}`}
                >
                  Zones
                </button>
                <button
                  type="button"
                  aria-pressed={autoStructOpts.choch}
                  onClick={() => setAutoStructOpts((o) => ({ ...o, choch: !o.choch }))}
                  className={`chart-mini-btn ${autoStructOpts.choch ? "active" : ""}`}
                >
                  CHoCH
                </button>
                <button
                  type="button"
                  aria-pressed={autoStructOpts.density === "full"}
                  onClick={() => setAutoStructOpts((o) => ({ ...o, density: o.density === "clean" ? "full" : "clean" }))}
                  className={`chart-mini-btn ${autoStructOpts.density === "full" ? "active" : ""}`}
                >
                  {autoStructOpts.density === "clean" ? "Clean" : "Full"}
                </button>
              </>
            )}
            <button
              type="button"
              aria-pressed={showHeatmap}
              onClick={() => onToggleHeatmap?.()}
              className={`chart-mini-btn ${showHeatmap ? "active" : ""}`}
              style={{ color: showHeatmap ? "#fff" : "#38bdf8" }}
            >
              {t(lang, "chart_heatmap_btn")}
            </button>
            <button
              type="button"
              title={lang === "fa" ? "نمای گسترده چارت" : "Wide Structural View"}
              onClick={() => setWideFitTrigger((n) => n + 1)}
              className="chart-mini-btn"
            >
              Wide ⤢
            </button>
          </div>
        )}
      </div>

      {prefs.one_click_enabled && (
        <OneClickTradeBar
          lang={lang}
          symbol={symbol}
          lastPrice={lastPrice}
          bid={activeBid}
          ask={activeAsk}
          equity={equity}
          marketClosed={marketClosed}
          onOrderSubmitted={onOrderSubmitted}
          onNotify={onNotify}
        />
      )}

      <AutoAnalysisBanner
        symbol={symbol}
        timeframe={timeframe}
        enabled={showAutoStruct}
        lang={lang}
        refreshKey={`${bars.length}:${liveBar?.bar.time ?? 0}:${liveBar?.closed ? 1 : 0}:${autoAnalysisRefreshNonce}`}
        onData={setAutoStructData}
      />

      <div className="chart-stage">
        <MultiChartGrid
          lang={lang}
          symbol={symbol}
          timeframe={timeframe}
          regime={regime}
          chartType={prefs.chart_type}
          layout={prefs.layout_config}
          slots={effectiveSlots}
          activePaneIdx={activePaneIdx}
          bars={bars}
          loading={candlesLoading}
          loadingMore={loadingMoreHistory}
          isVisible={isVisible}
          zones={effectiveZones}
          markers={effectiveMarkers}
          indicators={indicators}
          enabledIndicators={enabledIndicators}
          liveTick={liveTick}
          liveTicksBySymbol={liveTicksBySymbol}
          liveBar={liveBar}
          drawingManager={drawingManager}
          onLoadMoreHistory={onLoadMoreHistory}
          openPositions={openPositions}
          pendingOrders={pendingOrders}
          focusTimeSec={focusTimeSec}
          marketClosed={marketClosed}
          structure={structure}
          showSmc={showSmc}
          showPdh={showPdh}
          showSess={showSess}
          showHeatmap={showHeatmap}
          heatmapData={heatmapData}
          autoStructureData={autoStructData}
          autoStructureOptions={effectiveAutoStructOptions}
          wideFitTrigger={wideFitTrigger}
          showPendingPlanner={showPendingPlanner}
          unifiedEval={unifiedEval}
          onActivatePane={(idx) => setActivePaneIdx(idx)}
          onClickPaneSymbol={(idx) => {
            setSheetTargetPane(idx);
            setSheet("symbol");
          }}
          onClickPaneTf={(idx) => {
            setSheetTargetPane(idx);
            setSheet("interval");
          }}
          onExpandPane={(idx) => {
            const slot = effectiveSlots[idx];
            if (slot) {
              onChangeSymbol(slot.symbol);
              onChangeTimeframe(slot.timeframe);
            }
            onSavePrefs({
              ...prefs,
              layout_config: { ...prefs.layout_config, mode: "single", panes: 1, slots: effectiveSlots },
            });
            setActivePaneIdx(0);
          }}
          onGoStrategies={onGoStrategies}
          onClosePendingPlanner={() => setShowPendingPlanner(false)}
          onOrderSubmitted={() => onOrderSubmitted?.()}
          onNotify={onNotify}
          onAmendPositionSltp={onAmendPositionSltp}
          onClosePosition={onClosePosition}
          onCancelPendingOrder={onCancelPendingOrder}
        />

        {eraserMode && (
          <div className="drawing-banner" style={{ borderColor: "var(--bear)" }}>
            <span style={{ color: "#fb7185" }}>
              {lang === "fa" ? "پاک‌کن: روی هر ترسیم بزنید تا حذف شود" : "Eraser: tap any drawing to delete"}
            </span>
            {drawings.length > 0 && (
              <button
                type="button"
                className="drawing-del-btn"
                style={{ minBlockSize: 22, padding: "0 7px", fontSize: 10 }}
                onClick={() => {
                  onDeleteAllDrawings();
                  drawingManager.setEraserMode(false);
                }}
              >
                {lang === "fa" ? `همه (${drawings.length})` : `All (${drawings.length})`}
              </button>
            )}
            <button
              type="button"
              onClick={() => drawingManager.setEraserMode(false)}
              style={{ color: "var(--text-1)", display: "flex", alignItems: "center", gap: 3, fontWeight: 700 }}
            >
              <CloseIcon size={12} />
              <span>{t(lang, "close")}</span>
            </button>
          </div>
        )}

        {activeTool && (
          <div className="drawing-banner">
            <span>{activeToolHint(activePreset ?? activeTool)}</span>
            <button
              type="button"
              onClick={() => drawingManager.setActiveTool(null)}
              style={{ color: "var(--bear)", display: "flex", alignItems: "center", gap: 3, fontWeight: 700 }}
            >
              <CloseIcon size={12} />
              <span>{t(lang, "cancel")}</span>
            </button>
          </div>
        )}

        {!activeTool && !eraserMode && selected && (
          <div className="drawing-selected-card">
            <div className="drawing-selected-row">
              <button
                type="button"
                className="drawing-del-btn"
                onClick={() => {
                  const id = selected.id;
                  void drawingManager.deleteDrawing(id);
                  if (sheet === "drawProps") setSheet(null);
                  onNotify(lang === "fa" ? "ترسیم حذف شد" : "Drawing deleted");
                }}
              >
                <TrashIcon size={13} color="#fff" />
                <span>{t(lang, "delete")}</span>
              </button>
              <button
                type="button"
                className="drawing-action-btn"
                onClick={() => setSheet("drawProps")}
              >
                <SlidersIcon size={12} color="#60a5fa" />
                <span>{lang === "fa" ? "تنظیمات" : "Props"}</span>
              </button>
              <button
                type="button"
                className="drawing-action-btn"
                onClick={() => void drawingManager.duplicateDrawing(selected.id)}
                title={lang === "fa" ? "کپی" : "Duplicate"}
              >
                <CopyIcon size={12} />
              </button>
              <button
                type="button"
                className="drawing-action-btn"
                onClick={() =>
                  setTextModal({
                    title: lang === "fa" ? "ویرایش متن / برچسب" : "Edit Label",
                    value: selected.label || "",
                    editId: selected.id,
                  })
                }
                title={lang === "fa" ? "متن" : "Label"}
              >
                <PencilIcon size={12} color="#93c5fd" />
              </button>
              <button
                type="button"
                className="drawing-action-btn"
                onClick={() => void drawingManager.toggleLock(selected.id)}
                title="Lock"
              >
                {selected.locked ? <LockIcon size={12} color="#60a5fa" /> : <UnlockIcon size={12} />}
              </button>
              {(selected.tool_type === "hline" || selected.tool_type === "trendline") && selected.style.variant !== "vline" && selected.style.variant !== "measure" && (
                <button
                  type="button"
                  className="drawing-action-btn"
                  onClick={() => void drawingManager.toggleAlert(selected.id)}
                  title="Alert"
                >
                  <BellIcon size={12} color={selected.alert_enabled ? "#f59e0b" : undefined} />
                </button>
              )}
              <button
                type="button"
                className="drawing-action-btn"
                onClick={() => drawingManager.deselect()}
                title={t(lang, "close")}
              >
                <CloseIcon size={12} color="var(--text-2)" />
              </button>
            </div>
            <div className="drawing-selected-row" style={{ justifyContent: "space-between" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                {SWATCHES.map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => void drawingManager.updateColor(selected.id, c)}
                    style={{
                      width: 17,
                      height: 17,
                      borderRadius: "50%",
                      background: c,
                      flexShrink: 0,
                      border: selected.style.color === c ? "2px solid #fff" : "1px solid rgba(255,255,255,0.22)",
                    }}
                    title="Color"
                  />
                ))}
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                {LINE_WIDTHS.map((w) => (
                  <button
                    key={w}
                    type="button"
                    className={`pill ltr-val ${selected.style.width === w ? "pill-accent" : ""}`}
                    style={{ padding: "2px 6px", fontSize: 10, cursor: "pointer" }}
                    onClick={() => void drawingManager.updateWidth(selected.id, w)}
                  >
                    {w}px
                  </button>
                ))}
                {LINE_STYLES.map((st) => (
                  <button
                    key={st.id}
                    type="button"
                    className={`pill ltr-val ${selected.style.lineStyle === st.id ? "pill-accent" : ""}`}
                    style={{ padding: "2px 6px", fontSize: 10, cursor: "pointer" }}
                    onClick={() => void drawingManager.updateLineStyle(selected.id, st.id)}
                  >
                    {st.glyph}
                  </button>
                ))}
                {(selected.tool_type === "fib_retrace" || selected.tool_type === "fib_ext") && (
                  <button
                    type="button"
                    className="pill pill-accent"
                    style={{ cursor: "pointer", padding: "2px 6px", fontSize: 10 }}
                    onClick={() => setSheet("drawProps")}
                  >
                    Fib
                  </button>
                )}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Sleek rapid-draw strip right above bottom toolbar */}
      {drawStripOpen && (
        <div className="draw-strip">
          {QUICK_DRAW_TOOLS.map(({ preset, fa, en, Icon }) => {
            const isAct = activePreset === preset;
            return (
              <button
                key={preset}
                type="button"
                className={`draw-tool-btn ${isAct ? "active" : ""}`}
                onClick={() => drawingManager.setActivePreset(isAct ? null : preset)}
              >
                <Icon size={13} />
                <span>{lang === "fa" ? fa : en}</span>
              </button>
            );
          })}
          <button
            type="button"
            className={`draw-tool-btn ${drawingManager.magnetEnabled ? "active" : ""}`}
            onClick={() => {
              const next = !drawingManager.magnetEnabled;
              drawingManager.setMagnet(next);
              onSavePrefs({ ...prefs, magnet_enabled: next });
            }}
            title={t(lang, "sheet_obj_magnet")}
          >
            <MagnetIcon size={13} />
            <span>{lang === "fa" ? "مگنت" : "Mag"}</span>
          </button>
          <button
            type="button"
            className={`draw-tool-btn ${eraserMode ? "active" : ""}`}
            style={{
              borderColor: eraserMode ? "var(--bear)" : "rgba(244,63,94,0.5)",
              background: eraserMode ? "var(--bear)" : "var(--bear-bg)",
              color: eraserMode ? "#fff" : "#fb7185",
            }}
            onClick={() => drawingManager.setEraserMode(!eraserMode)}
          >
            <TrashIcon size={13} />
            <span>{lang === "fa" ? "پاک‌کن" : "Eraser"}</span>
          </button>
          {drawings.length > 0 && (
            <button
              type="button"
              className="draw-tool-btn"
              style={{
                borderColor: "var(--bear)",
                background: confirmClearOnChart ? "var(--bear)" : "var(--bear-bg)",
                color: confirmClearOnChart ? "#fff" : "#fb7185",
              }}
              onClick={() => {
                if (!confirmClearOnChart) {
                  setConfirmClearOnChart(true);
                  window.setTimeout(() => setConfirmClearOnChart(false), 3000);
                  return;
                }
                setConfirmClearOnChart(false);
                onDeleteAllDrawings();
              }}
            >
              <TrashIcon size={12} />
              <span>
                {confirmClearOnChart
                  ? lang === "fa" ? "تایید حذف؟" : "Confirm?"
                  : lang === "fa" ? `پاک‌کردن (${drawings.length})` : `Clear (${drawings.length})`}
              </span>
            </button>
          )}
        </div>
      )}

      <FloatingChartToolbar
        lang={lang}
        activeTool={activeTool}
        eraserMode={eraserMode}
        drawStripOpen={drawStripOpen}
        drawingCount={drawings.length}
        showHeatmap={showHeatmap}
        multiChartActive={multiChartActive}
        canUndo={drawingManager.canUndo}
        canRedo={drawingManager.canRedo}
        onToggleDrawStrip={() => setDrawStripOpen((v) => !v)}
        onToggleEraser={() => drawingManager.setEraserMode(!eraserMode)}
        onOpenObjects={() => setSheet("objects")}
        onOpenLayout={() => setSheet("layout")}
        onOpenOrderTicket={() => setSheet("order")}
        onToggleHeatmap={onToggleHeatmap}
        onOpenHub={() => setSheet("hub")}
        onUndo={() => void drawingManager.undo()}
        onRedo={() => void drawingManager.redo()}
      />

      {/* Inline Text / Label Editor Modal */}
      {textModal && (
        <div
          className="sheet-backdrop"
          style={{ alignItems: "center", justifyContent: "center", padding: 20, zIndex: 70 }}
          onClick={() => closeTextModal(false)}
        >
          <div
            className="card"
            style={{ width: "100%", maxWidth: 320, background: "var(--bg-2)", borderColor: "var(--border-strong)" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ fontWeight: 800, fontSize: 13.5, marginBottom: 10 }}>{textModal.title}</div>
            <input
              type="text"
              autoFocus
              className="search-input"
              style={{ marginBottom: 10 }}
              placeholder={lang === "fa" ? "مثلاً حمایت روزانه، نقدینگی…" : "e.g. Daily support, Liquidity…"}
              value={textModal.value}
              onChange={(e) => setTextModal((cur) => (cur ? { ...cur, value: e.target.value } : null))}
              onKeyDown={(e) => {
                if (e.key === "Enter") closeTextModal(true);
                if (e.key === "Escape") closeTextModal(false);
              }}
            />
            <div style={{ display: "flex", gap: 8 }}>
              <button type="button" className="btn btn-primary" style={{ flex: 1 }} onClick={() => closeTextModal(true)}>
                {t(lang, "confirm")}
              </button>
              <button type="button" className="btn" onClick={() => closeTextModal(false)}>
                {t(lang, "cancel")}
              </button>
            </div>
          </div>
        </div>
      )}

      <SymbolSheet
        lang={lang}
        open={sheet === "symbol"}
        title={
          multiChartActive
            ? `${lang === "fa" ? "انتخاب نماد چارت" : "Symbol for Pane"} #${sheetTargetPane + 1}`
            : undefined
        }
        currentSymbol={effectiveSlots[sheetTargetPane]?.symbol ?? symbol}
        groups={watchlist}
        onSelect={(nextSym) => updateSlot(sheetTargetPane, { symbol: nextSym })}
        onClose={() => setSheet(null)}
      />

      <IntervalSheet
        lang={lang}
        open={sheet === "interval"}
        current={effectiveSlots[sheetTargetPane]?.timeframe ?? timeframe}
        availableTfs={availableTfs}
        favorites={prefs.favorite_intervals}
        onSelect={(nextTf) => updateSlot(sheetTargetPane, { timeframe: nextTf })}
        onToggleFavorite={(tf) => {
          const exists = prefs.favorite_intervals.includes(tf);
          const nextFavs = exists ? prefs.favorite_intervals.filter((x) => x !== tf) : [...prefs.favorite_intervals, tf];
          onSavePrefs({ ...prefs, favorite_intervals: nextFavs });
        }}
        onClose={() => setSheet(null)}
      />

      <ChartTypeSheet
        lang={lang}
        open={sheet === "chartType"}
        current={prefs.chart_type}
        onSelect={(chart_type) => onSavePrefs({ ...prefs, chart_type })}
        onClose={() => setSheet(null)}
      />

      <LayoutSheet
        lang={lang}
        open={sheet === "layout"}
        layout={prefs.layout_config}
        watchlist={watchlist}
        currentSymbol={symbol}
        currentTimeframe={timeframe}
        onChange={(layout_config) => {
          onSavePrefs({ ...prefs, layout_config });
          if (layout_config.mode === "single") setActivePaneIdx(0);
        }}
        onClose={() => setSheet(null)}
      />

      <AnalysisHubSheet
        lang={lang}
        open={sheet === "hub"}
        oneClickEnabled={prefs.one_click_enabled}
        showHeatmap={showHeatmap}
        brokerConnected={brokerConnected}
        strategyCount={strategyCount}
        envName={envName}
        onToggleOneClick={() => onSavePrefs({ ...prefs, one_click_enabled: !prefs.one_click_enabled })}
        onToggleHeatmap={onToggleHeatmap}
        onOpenLayout={() => setSheet("layout")}
        onOpenChartType={() => setSheet("chartType")}
        onOpenObjects={() => setSheet("objects")}
        onOpenStrategies={() => {
          setSheet(null);
          onGoStrategies();
        }}
        onClose={() => setSheet(null)}
      />

      <ObjectManagerSheet
        lang={lang}
        open={sheet === "objects"}
        drawings={drawings}
        magnetEnabled={drawingManager.magnetEnabled}
        fibLevels={drawingManager.defaultFibLevels}
        selectedDrawing={selected}
        onSelectTool={(t) => {
          setDrawStripOpen(true);
          drawingManager.setActiveTool(t);
        }}
        onToggleMagnet={() => {
          const next = !drawingManager.magnetEnabled;
          drawingManager.setMagnet(next);
          onSavePrefs({ ...prefs, magnet_enabled: next });
        }}
        onUpdateFibLevels={(lvls) => {
          drawingManager.setDefaultFibLevels(lvls);
          if (selected && (selected.tool_type === "fib_retrace" || selected.tool_type === "fib_ext")) {
            void drawingManager.updateFibLevels(selected.id, lvls);
          }
        }}
        onToggleVisibility={(id) => void drawingManager.toggleVisibility(id)}
        onToggleLock={(id) => void drawingManager.toggleLock(id)}
        onToggleAlert={(id) => void drawingManager.toggleAlert(id)}
        onEditDrawing={(id) => {
          drawingManager.selectDrawing(id);
          setSheet("drawProps");
        }}
        onDelete={(id) => void drawingManager.deleteDrawing(id)}
        onDeleteAll={onDeleteAllDrawings}
        onClose={() => setSheet(null)}
      />

      <DrawingPropertiesSheet
        lang={lang}
        open={sheet === "drawProps" && Boolean(selected)}
        drawing={selected}
        onUpdateStyle={(id, patch) => void drawingManager.updateStyle(id, patch)}
        onUpdatePoints={(id, pts) => void drawingManager.updatePoints(id, pts)}
        onUpdateLabel={(id, label) => void drawingManager.updateLabel(id, label)}
        onToggleAlert={(id, cond) => void drawingManager.toggleAlert(id, cond)}
        onToggleLock={(id) => void drawingManager.toggleLock(id)}
        onToggleVisibility={(id) => void drawingManager.toggleVisibility(id)}
        onDuplicate={(id) => void drawingManager.duplicateDrawing(id)}
        onDelete={(id) => void drawingManager.deleteDrawing(id)}
        onClose={() => setSheet(null)}
      />

      <OrderTicketSheet
        lang={lang}
        open={sheet === "order"}
        symbol={symbol}
        lastPrice={lastPrice}
        equity={equity}
        onOrderSubmitted={onOrderSubmitted}
        onNotify={onNotify}
        onClose={() => setSheet(null)}
      />
    </div>
  );
}
