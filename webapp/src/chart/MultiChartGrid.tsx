import { useCallback, useEffect, useRef, useState } from "react";
import type { SeriesMarker, Time } from "lightweight-charts";
import { apiClient, type AutoAnalysisResponse, type CandleIndicators, type PredictiveHeatmapResponse, type UiPreferences, type UnifiedEvaluation } from "../api/client";
import type { AutoStructureLayerOptions } from "./autoStructurePrimitive";
import type { AppLanguage } from "../i18n";
import { ChartPane, type EnabledIndicators } from "./ChartPane";
import { type PositionSltpAmend } from "./PositionOverlay";
import { DrawingManager } from "./drawing/DrawingManager";
import type { OhlcBar } from "./heikinAshi";
import type { ZoneItem } from "./zonePrimitive";

interface LiveTickItem {
  symbol: string;
  bid: number;
  ask: number;
  tsMs: number;
}

interface SecondaryChartPaneProps {
  lang: AppLanguage;
  symbol: string;
  timeframe: string;
  chartType: UiPreferences["chart_type"];
  isVisible: boolean;
  enabledIndicators?: EnabledIndicators;
  liveTick: LiveTickItem | null;
  liveBar: { symbol: string; tf: string; closed?: boolean; bar: OhlcBar } | null;
  syncCrosshairTime: Time | null;
  onCrosshairMove?: (time: Time | null) => void;
  marketClosed: boolean;
  showSmc: boolean;
  showPdh: boolean;
  showSess: boolean;
  isActivePane: boolean;
  onActivatePane: () => void;
  onClickPaneSymbol: () => void;
  onClickPaneTf: () => void;
  onExpandPane: () => void;
}

function SecondaryChartPane({
  lang,
  symbol,
  timeframe,
  chartType,
  isVisible,
  enabledIndicators,
  liveTick,
  liveBar,
  syncCrosshairTime,
  onCrosshairMove,
  marketClosed,
  showSmc,
  showPdh,
  showSess,
  isActivePane,
  onActivatePane,
  onClickPaneSymbol,
  onClickPaneTf,
  onExpandPane,
}: SecondaryChartPaneProps) {
  const [bars, setBars] = useState<OhlcBar[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [regime, setRegime] = useState("UNKNOWN");
  const [indicators, setIndicators] = useState<CandleIndicators | null>(null);
  const [zones, setZones] = useState<ZoneItem[]>([]);
  const [structure, setStructure] = useState<{ pdh?: number | null; pdl?: number | null; session_ranges?: ZoneItem[] } | null>(null);
  const loadingMoreRef = useRef(false);
  const lastLoadMoreAtRef = useRef(0);

  useEffect(() => {
    let stale = false;
    setLoading(true);
    setBars([]);
    setZones([]);
    setIndicators(null);
    setHasMore(false);
    void apiClient
      .getCandles(timeframe, 300, symbol)
      .then((res) => {
        if (stale) return;
        setBars(res.bars);
        setIndicators(res.indicators ?? null);
        setRegime(res.regime);
        setHasMore(Boolean(res.has_more));
        setZones(
          res.zones.map((z) => ({
            ...z,
            startTime: z.startTime as Time,
            endTime: z.endTime as Time,
          })),
        );
        if (res.structure) {
          setStructure({
            pdh: res.structure.pdh,
            pdl: res.structure.pdl,
            session_ranges: res.structure.session_ranges.map((sr) => ({
              ...sr,
              startTime: sr.startTime as Time,
              endTime: sr.endTime as Time,
              fillColor: "rgba(59,130,246,0.08)",
              borderColor: "#3b82f6",
            })),
          });
        } else {
          setStructure(null);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!stale) setLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [symbol, timeframe]);

  const handleLoadMore = useCallback(() => {
    const now = Date.now();
    if (!hasMore || loadingMoreRef.current || bars.length === 0 || now - lastLoadMoreAtRef.current < 800) return;
    loadingMoreRef.current = true;
    lastLoadMoreAtRef.current = now;
    setLoadingMore(true);
    const oldest = bars[0].time;
    void apiClient
      .getCandles(timeframe, 300, symbol, oldest)
      .then((res) => {
        setHasMore(Boolean(res.has_more));
        if (res.bars.length === 0) return;
        setBars((prev) => {
          const first = prev.length > 0 ? prev[0].time : Infinity;
          const older = res.bars.filter((b) => b.time < first);
          return older.length > 0 ? [...older, ...prev] : prev;
        });
      })
      .catch(() => {})
      .finally(() => {
        loadingMoreRef.current = false;
        setLoadingMore(false);
      });
  }, [hasMore, bars, timeframe, symbol]);

  return (
    <ChartPane
      lang={lang}
      symbol={symbol}
      timeframe={timeframe}
      regime={regime}
      chartType={chartType}
      bars={bars}
      loading={loading}
      loadingMore={loadingMore}
      isVisible={isVisible}
      zones={zones}
      indicators={indicators}
      enabledIndicators={enabledIndicators}
      liveTick={liveTick}
      liveBar={liveBar}
      syncCrosshairTime={syncCrosshairTime}
      onCrosshairMove={onCrosshairMove}
      onLoadMoreHistory={handleLoadMore}
      marketClosed={marketClosed}
      structure={structure}
      showSmc={showSmc}
      showPdh={showPdh}
      showSess={showSess}
      showPaneHeader
      isActivePane={isActivePane}
      onActivatePane={onActivatePane}
      onClickPaneSymbol={onClickPaneSymbol}
      onClickPaneTf={onClickPaneTf}
      onExpandPane={onExpandPane}
    />
  );
}

interface MultiChartGridProps {
  lang?: AppLanguage;
  symbol: string;
  timeframe: string;
  regime?: string;
  chartType: UiPreferences["chart_type"];
  layout: UiPreferences["layout_config"];
  slots: { symbol: string; timeframe: string }[];
  activePaneIdx: number;
  bars: OhlcBar[];
  loading?: boolean;
  loadingMore?: boolean;
  isVisible?: boolean;
  zones: ZoneItem[];
  markers: SeriesMarker<Time>[];
  indicators?: CandleIndicators | null;
  enabledIndicators?: EnabledIndicators;
  liveTick?: LiveTickItem | null;
  liveTicksBySymbol?: Record<string, LiveTickItem>;
  liveBar?: { symbol: string; tf: string; closed?: boolean; bar: OhlcBar } | null;
  drawingManager: DrawingManager;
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
  onActivatePane?: (idx: number) => void;
  onClickPaneSymbol?: (idx: number) => void;
  onClickPaneTf?: (idx: number) => void;
  onExpandPane?: (idx: number) => void;
  onGoStrategies?: () => void;
  onClosePendingPlanner?: () => void;
  onOrderSubmitted?: () => void;
  onNotify?: (msg: string) => void;
  onAmendPositionSltp?: (posId: number, opts: PositionSltpAmend) => void;
  onClosePosition?: (posId: number) => void;
  onCancelPendingOrder?: (orderId: number) => void;
}

export function MultiChartGrid({
  lang = "fa",
  symbol,
  timeframe,
  regime,
  chartType,
  layout,
  slots,
  activePaneIdx,
  bars,
  loading = false,
  loadingMore = false,
  isVisible = true,
  zones,
  markers,
  indicators,
  enabledIndicators,
  liveTick,
  liveTicksBySymbol = {},
  liveBar,
  drawingManager,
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
  autoStructureOptions,
  wideFitTrigger = 0,
  showPendingPlanner = false,
  unifiedEval = null,
  onActivatePane,
  onClickPaneSymbol,
  onClickPaneTf,
  onExpandPane,
  onGoStrategies,
  onClosePendingPlanner,
  onOrderSubmitted,
  onNotify,
  onAmendPositionSltp,
  onClosePosition,
  onCancelPendingOrder,
}: MultiChartGridProps) {
  const [syncTime, setSyncTime] = useState<Time | null>(null);
  const mode = layout.mode;
  const paneCount = mode === "single" ? 1 : mode === "4-grid" ? 4 : 2;
  const gridTemplateColumns = mode === "2-vertical" || mode === "4-grid" ? "1fr 1fr" : "1fr";
  const gridTemplateRows = mode === "2-horizontal" || mode === "4-grid" ? "1fr 1fr" : "1fr";

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns,
        gridTemplateRows,
        gap: paneCount > 1 ? 2 : 0,
        width: "100%",
        height: "100%",
        background: "#1c2128",
      }}
    >
      {Array.from({ length: paneCount }).map((_, idx) => {
        const slot = slots[idx] ?? { symbol, timeframe };
        const effSym = layout.sync.symbol ? symbol : (idx === 0 ? symbol : slot.symbol);
        const effTf = layout.sync.interval ? timeframe : (idx === 0 ? timeframe : slot.timeframe);

        if (idx === 0) {
          return (
            <div key={`p0`} style={{ width: "100%", height: "100%", minHeight: 0, minWidth: 0 }}>
              <ChartPane
                lang={lang}
                symbol={effSym}
                timeframe={effTf}
                regime={regime}
                chartType={chartType}
                bars={bars}
                loading={loading}
                loadingMore={loadingMore}
                isVisible={isVisible}
                zones={zones}
                markers={markers}
                indicators={indicators}
                enabledIndicators={enabledIndicators}
                liveTick={liveTicksBySymbol[effSym.toUpperCase()] ?? liveTick}
                liveBar={liveBar ?? null}
                drawingManager={drawingManager}
                syncCrosshairTime={layout.sync.crosshair ? syncTime : null}
                onCrosshairMove={layout.sync.crosshair ? setSyncTime : undefined}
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
                autoStructureData={autoStructureData}
                autoStructureOptions={autoStructureOptions}
                wideFitTrigger={wideFitTrigger}
                showPendingPlanner={showPendingPlanner}
                unifiedEval={unifiedEval}
                showPaneHeader={paneCount > 1}
                isActivePane={activePaneIdx === 0}
                onActivatePane={() => onActivatePane?.(0)}
                onClickPaneSymbol={() => onClickPaneSymbol?.(0)}
                onClickPaneTf={() => onClickPaneTf?.(0)}
                onExpandPane={() => onExpandPane?.(0)}
                onGoStrategies={onGoStrategies}
                onClosePendingPlanner={onClosePendingPlanner}
                onOrderSubmitted={onOrderSubmitted}
                onNotify={onNotify}
                onAmendPositionSltp={onAmendPositionSltp}
                onClosePosition={onClosePosition}
                onCancelPendingOrder={onCancelPendingOrder}
              />
            </div>
          );
        }

        return (
          <div key={`p${idx}`} style={{ width: "100%", height: "100%", minHeight: 0, minWidth: 0 }}>
            <SecondaryChartPane
              lang={lang}
              symbol={effSym}
              timeframe={effTf}
              chartType={chartType}
              isVisible={isVisible}
              enabledIndicators={enabledIndicators}
              liveTick={liveTicksBySymbol[effSym.toUpperCase()] ?? null}
              liveBar={liveBar ?? null}
              syncCrosshairTime={layout.sync.crosshair ? syncTime : null}
              onCrosshairMove={layout.sync.crosshair ? setSyncTime : undefined}
              marketClosed={marketClosed}
              showSmc={showSmc}
              showPdh={showPdh}
              showSess={showSess}
              isActivePane={activePaneIdx === idx}
              onActivatePane={() => onActivatePane?.(idx)}
              onClickPaneSymbol={() => onClickPaneSymbol?.(idx)}
              onClickPaneTf={() => onClickPaneTf?.(idx)}
              onExpandPane={() => onExpandPane?.(idx)}
            />
          </div>
        );
      })}
    </div>
  );
}
