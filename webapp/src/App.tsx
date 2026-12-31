import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SeriesMarker, Time } from "lightweight-charts";
import {
  apiClient,
  authenticateTma,
  clearAuthToken,
  clearStoredRefreshToken,
  getAuthToken,
  getStoredRefreshToken,
  refreshAuthToken,
  type CandleIndicators,
  type PredictiveHeatmapResponse,
  type UiPreferences,
  type UnifiedEvaluation,
  type WatchlistGroup,
} from "./api/client";
import { LiveWsClient } from "./api/wsClient";
import { BiometricLockOverlay } from "./components/BiometricLockOverlay";
import { SectionErrorBoundary } from "./components/SectionErrorBoundary";
import type { EnabledIndicators } from "./chart/ChartPane";
import { normalizeChartTf } from "./chart/liveCandleSync";
import { type PositionSltpAmend } from "./chart/PositionOverlay";
import { DrawingManager } from "./chart/drawing/DrawingManager";
import type { DrawingObject } from "./chart/drawing/types";
import type { OhlcBar } from "./chart/heikinAshi";
import type { ZoneItem } from "./chart/zonePrimitive";
import { getInitialLang, getSavedLangOrNull, persistLang, type AppLanguage } from "./i18n";
import { estimateUsdPnl } from "./utils/symbolFormat";
import { BottomTabBar, type NavTab } from "./navigation/BottomTabBar";
import {
  closeExternalBrowser,
  isBiometricAvailable,
  isNativeAndroid,
  isTelegramMiniApp,
  minimizeApp,
  onAppStateChange,
  onAppUrlOpen,
  onBackButton,
  secureGet,
  secureSet,
  triggerHaptic,
  verifyBiometric,
} from "./platform/capacitorBridge";
import { ChartScreen } from "./screens/ChartScreen";
import { LoginScreen } from "./screens/LoginScreen";

const BrokersScreen = lazy(() => import("./screens/BrokersScreen").then((m) => ({ default: m.BrokersScreen })));
const HubScreen = lazy(() => import("./screens/HubScreen").then((m) => ({ default: m.HubScreen })));
const PositionsScreen = lazy(() => import("./screens/PositionsScreen").then((m) => ({ default: m.PositionsScreen })));
const StrategiesScreen = lazy(() => import("./screens/StrategiesScreen").then((m) => ({ default: m.StrategiesScreen })));
const WatchlistScreen = lazy(() => import("./screens/WatchlistScreen").then((m) => ({ default: m.WatchlistScreen })));

function TabSkeleton({ label }: { label: string }) {
  return (
    <div className="screen-scroll">
      <p className="sr-only" role="status">{label}</p>
      <div className="skeleton-stack" aria-busy="true" aria-hidden="true">
        <div className="skeleton-bar" style={{ width: "48%", height: 24 }} />
        <div className="skeleton-card" />
        <div className="skeleton-card" />
        <div className="skeleton-bar" style={{ width: "76%" }} />
        <div className="skeleton-bar" style={{ width: "60%" }} />
      </div>
    </div>
  );
}

const BIOMETRIC_PREF_KEY = "pip_biometric_lock_enabled";
const BIOMETRIC_LOCK_AFTER_MS = 5 * 60 * 1000;

const DEFAULT_PREFS: UiPreferences = {
  user_id: "admin",
  favorite_intervals: ["1m", "5m", "15m", "1H", "4H", "1D"],
  favorite_objects: ["trendline", "hline", "rectangle", "fib_retrace", "fib_ext", "text", "rr_long"],
  chart_type: "candles",
  layout_config: { panes: 1, mode: "single", sync: { symbol: false, interval: false, crosshair: true } },
  one_click_enabled: false,
  magnet_enabled: true,
};

function normalizePrefs(raw: Partial<UiPreferences> | null | undefined, effectiveLang: AppLanguage): UiPreferences {
  const lc = raw?.layout_config;
  const sync = lc?.sync;
  const mode =
    lc?.mode === "2-vertical" || lc?.mode === "2-horizontal" || lc?.mode === "4-grid" ? lc.mode : "single";
  const panes: 1 | 2 | 4 = lc?.panes === 2 || lc?.panes === 4 ? lc.panes : mode === "4-grid" ? 4 : mode === "single" ? 1 : 2;
  return {
    user_id: typeof raw?.user_id === "string" && raw.user_id ? raw.user_id : DEFAULT_PREFS.user_id,
    favorite_intervals: Array.isArray(raw?.favorite_intervals) ? raw.favorite_intervals : DEFAULT_PREFS.favorite_intervals,
    favorite_objects: Array.isArray(raw?.favorite_objects) ? raw.favorite_objects : DEFAULT_PREFS.favorite_objects,
    chart_type: raw?.chart_type || DEFAULT_PREFS.chart_type,
    layout_config: {
      panes,
      mode,
      sync: {
        symbol: Boolean(sync?.symbol ?? false),
        interval: Boolean(sync?.interval ?? false),
        crosshair: Boolean(sync?.crosshair ?? true),
      },
      slots: Array.isArray(lc?.slots) ? lc.slots : undefined,
    },
    one_click_enabled: Boolean(raw?.one_click_enabled),
    magnet_enabled: raw?.magnet_enabled !== false,
    language: effectiveLang,
  };
}

export function App() {
  const [authState, setAuthState] = useState<"loading" | "authenticated" | "unauthenticated" | "error">("loading");
  const [authError, setAuthError] = useState<string | null>(null);
  const [authSessionKey, setAuthSessionKey] = useState(0);
  const [deepLinkAuth, setDeepLinkAuth] = useState<{ challenge: string; code: string } | null>(null);
  const [biometricEnabled, setBiometricEnabled] = useState(false);
  const [appLocked, setAppLocked] = useState(false);
  const backgroundedAtRef = useRef<number | null>(null);
  const tabRef = useRef<NavTab>("chart");
  const [tab, setTab] = useState<NavTab>(() => {
    try {
      const qTab = new URLSearchParams(window.location.search).get("tab");
      if (qTab === "brokers" || qTab === "watchlist" || qTab === "positions" || qTab === "strategies" || qTab === "hub") {
        return qTab;
      }
    } catch {
      // ignore malformed URL
    }
    return "chart";
  });
  const [symbol, setSymbol] = useState("XAUUSD");
  const [timeframe, setTimeframe] = useState("15m");
  const [regime, setRegime] = useState("RANGING");
  const [bars, setBars] = useState<OhlcBar[]>([]);
  const [zones, setZones] = useState<ZoneItem[]>([]);
  const [markers, setMarkers] = useState<SeriesMarker<Time>[]>([]);
  const [lastPrice, setLastPrice] = useState(0);
  const [indicators, setIndicators] = useState<CandleIndicators | null>(null);
  const [enabledIndicators, setEnabledIndicators] = useState<EnabledIndicators>({ ema50: true, ema200: true, bb: false });
  const [liveTicksBySymbol, setLiveTicksBySymbol] = useState<Record<string, { symbol: string; bid: number; ask: number; tsMs: number }>>({});
  const [liveBar, setLiveBar] = useState<{ symbol: string; tf: string; closed?: boolean; bar: OhlcBar } | null>(null);
  const activeLiveTick = liveTicksBySymbol[symbol.toUpperCase()] ?? null;
  const [watchlist, setWatchlist] = useState<WatchlistGroup[]>([]);
  const [prefs, setPrefs] = useState<UiPreferences>({ ...DEFAULT_PREFS, language: getInitialLang() });
  const lang: AppLanguage = prefs.language === "en" ? "en" : "fa";
  const [brokerConnected, setBrokerConnected] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [availableTfs, setAvailableTfs] = useState<string[]>(["1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M"]);
  const [candlesLoading, setCandlesLoading] = useState(true);
  const [loadingMoreHistory, setLoadingMoreHistory] = useState(false);
  const [hasMoreHistory, setHasMoreHistory] = useState(false);
  const loadingMoreRef = useRef(false);
  const lastLoadMoreAtRef = useRef(0);
  const [strategyCount, setStrategyCount] = useState<number>(0);
  const [envName, setEnvName] = useState("DEMO");
  const [balance, setBalance] = useState<number | null>(null);
  const [equity, setEquity] = useState<number | null>(null);
  const [freeMargin, setFreeMargin] = useState<number | null>(null);
  const [usedMargin, setUsedMargin] = useState<number | null>(null);
  const lastCandleSyncAtRef = useRef<number>(0);
  const [marketStatus, setMarketStatus] = useState<{ is_open: boolean; status: string; label: string } | null>(null);
  const [openPositions, setOpenPositions] = useState<Record<string, unknown>[]>([]);
  const [pendingOrders, setPendingOrders] = useState<Record<string, unknown>[]>([]);
  const [focusTimeSec, setFocusTimeSec] = useState<number | null>(null);
  const [structure, setStructure] = useState<{ pdh?: number | null; pdl?: number | null; session_ranges?: ZoneItem[] } | null>(null);
  const [unifiedEval, setUnifiedEval] = useState<UnifiedEvaluation | null>(null);
  const [showHeatmap, setShowHeatmap] = useState<boolean>(false);
  const [heatmapData, setHeatmapData] = useState<PredictiveHeatmapResponse | null>(null);
  const [heatmapRefreshNonce, setHeatmapRefreshNonce] = useState<number>(0);
  const [autoAnalysisRefreshNonce, setAutoAnalysisRefreshNonce] = useState<number>(0);
  const [macroInfo, setMacroInfo] = useState<{ mins_to_tier1: number | null; news_blocked: boolean } | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const symbolRef = useRef(symbol);
  symbolRef.current = symbol;
  const timeframeRef = useRef(timeframe);
  timeframeRef.current = timeframe;
  const langRef = useRef<AppLanguage>(lang);
  langRef.current = lang;
  tabRef.current = tab;

  const drawingManager = useMemo(() => new DrawingManager(), []);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 3200);
  }, []);

  const refreshWatchlist = useCallback(() => {
    void apiClient.getWatchlist().then((w) => setWatchlist(w.groups)).catch(() => {});
  }, []);

  const refreshPositionsNow = useCallback((immediatePositions?: Record<string, unknown>[], immediateEquity?: number | null) => {
    if (Array.isArray(immediatePositions)) {
      setOpenPositions(immediatePositions);
    }
    if (typeof immediateEquity === "number") {
      setEquity(immediateEquity);
    }
    const pull = () => {
      void apiClient
        .getPositions()
        .then((r) => {
          setOpenPositions(r.positions);
          if (typeof r.balance === "number" || r.balance === null) setBalance(r.balance ?? null);
          if (typeof r.equity === "number" || r.equity === null) setEquity(r.equity);
          if (typeof r.free_margin === "number" || r.free_margin === null) setFreeMargin(r.free_margin ?? null);
          if (typeof r.used_margin === "number" || r.used_margin === null) setUsedMargin(r.used_margin ?? null);
          if (typeof r.broker_connected === "boolean") setBrokerConnected(r.broker_connected);
        })
        .catch(() => {});
      void apiClient.getPendingOrders().then((r) => setPendingOrders(r.orders)).catch(() => {});
    };
    pull();
    window.setTimeout(pull, 1200);
  }, []);

  const handleAmendPositionSltp = useCallback(
    (posId: number, opts: PositionSltpAmend) => {
      setOpenPositions((prev) =>
        prev.map((p) =>
          Number(p.broker_position_id) === posId
            ? {
                ...p,
                stop_loss: opts.clearSl ? null : (opts.sl ?? p.stop_loss),
                take_profit: opts.clearTp ? null : (opts.tp ?? p.take_profit),
              }
            : p,
        ),
      );
      void apiClient
        .amendPositionSltp(posId, {
          stop_loss: opts.clearSl ? null : (opts.sl ?? null),
          take_profit: opts.clearTp ? null : (opts.tp ?? null),
          clear_sl: Boolean(opts.clearSl),
          clear_tp: Boolean(opts.clearTp),
        })
        .then((res) => {
          if (Array.isArray(res.positions)) {
            setOpenPositions(res.positions);
          }
          notify(
            lang === "fa"
              ? opts.clearSl
                ? "حد ضرر (SL) روی cTrader حذف شد"
                : opts.clearTp
                  ? "حد سود (TP) روی cTrader حذف شد"
                  : "SL / TP روی cTrader به‌روزرسانی شد"
              : opts.clearSl
                ? "SL removed on cTrader"
                : opts.clearTp
                  ? "TP removed on cTrader"
                  : "SL / TP updated on cTrader",
          );
          refreshPositionsNow();
        })
        .catch((err) => {
          notify(`${lang === "fa" ? "خطای ویرایش: " : "Amend failed: "}${err instanceof Error ? err.message : String(err)}`);
          refreshPositionsNow();
        });
    },
    [notify, refreshPositionsNow, lang],
  );

  const handleClosePosition = useCallback(
    (posId: number) => {
      void apiClient
        .closePositionFull(posId)
        .then(() => {
          notify(lang === "fa" ? "پوزیشن ۱۰۰٪ بسته شد" : "Position closed 100%");
          refreshPositionsNow();
        })
        .catch((err) => notify(`${lang === "fa" ? "خطای بستن: " : "Close failed: "}${err instanceof Error ? err.message : String(err)}`));
    },
    [notify, refreshPositionsNow, lang],
  );

  const handleCancelPendingOrder = useCallback(
    (orderId: number) => {
      void apiClient
        .cancelPendingOrder(orderId)
        .then(() => {
          notify(lang === "fa" ? `سفارش معوق #${orderId} لغو شد` : `Pending order #${orderId} cancelled`);
          refreshPositionsNow();
        })
        .catch((err) => notify(`${lang === "fa" ? "خطای لغو: " : "Cancel failed: "}${err instanceof Error ? err.message : String(err)}`));
    },
    [notify, refreshPositionsNow, lang],
  );

  const handleLogout = useCallback(async () => {
    const stored = await getStoredRefreshToken();
    if (stored) {
      await apiClient.logoutSession(stored).catch(() => {});
    }
    await clearStoredRefreshToken();
    clearAuthToken();
    setAppLocked(false);
    setOpenPositions([]);
    setPendingOrders([]);
    setBalance(null);
    setEquity(null);
    setFreeMargin(null);
    setUsedMargin(null);
    setBrokerConnected(false);
    setAuthError(null);
    setAuthState("unauthenticated");
  }, []);

  const handleToggleBiometric = useCallback(
    async (next: boolean) => {
      if (!isNativeAndroid()) return;
      if (next) {
        const available = await isBiometricAvailable();
        if (!available) {
          notify(lang === "fa" ? "اثر انگشت یا رمز گوشی روی این دستگاه فعال نیست." : "No biometric/device lock enrolled on this device.");
          return;
        }
        const ok = await verifyBiometric(
          lang === "fa" ? "فعال‌سازی قفل امنیتی" : "Enable Security Lock",
          lang === "fa" ? "برای تایید، هویت خود را بررسی کنید" : "Verify your identity to enable app lock",
        );
        if (!ok) {
          notify(lang === "fa" ? "تایید هویت انجام نشد." : "Verification canceled or failed.");
          return;
        }
      }
      setBiometricEnabled(next);
      await secureSet(BIOMETRIC_PREF_KEY, next ? "1" : "0");
      notify(
        lang === "fa"
          ? next
            ? "قفل اثر انگشت/رمز گوشی فعال شد (پس از ۵ دقیقه در پس‌زمینه)"
            : "قفل اثر انگشت غیرفعال شد"
          : next
            ? "Biometric lock enabled (5m background timeout)"
            : "Biometric lock disabled",
      );
    },
    [lang, notify],
  );

  const handleUnlockBiometric = useCallback(async () => {
    const ok = await verifyBiometric(
      lang === "fa" ? "باز کردن Zyphron Trader" : "Unlock Zyphron Trader",
      lang === "fa" ? "هویت خود را تایید کنید" : "Confirm your identity",
    );
    if (ok) {
      setAppLocked(false);
      triggerHaptic("light");
    }
    return ok;
  }, [lang]);

  useEffect(() => {
    if (!isNativeAndroid()) return;
    let alive = true;
    void secureGet(BIOMETRIC_PREF_KEY).then((val) => {
      if (alive && val === "1") {
        setBiometricEnabled(true);
        setAppLocked(true);
      }
    });
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (!isNativeAndroid()) return;
    const unsubState = onAppStateChange((isActive) => {
      if (!isActive) {
        backgroundedAtRef.current = Date.now();
        return;
      }
      const bgAt = backgroundedAtRef.current;
      backgroundedAtRef.current = null;
      if (biometricEnabled && bgAt !== null && Date.now() - bgAt >= BIOMETRIC_LOCK_AFTER_MS) {
        setAppLocked(true);
      }
    });
    const unsubUrl = onAppUrlOpen((rawUrl) => {
      try {
        const u = new URL(rawUrl);
        if (u.protocol !== "zyphron:") return;
        const route = `${u.hostname}${u.pathname}`.replace(/\/+$/, "");
        if (route === "auth") {
          const ch = u.searchParams.get("challenge") || "";
          const cd = (u.searchParams.get("code") || "").replace(/\D/g, "").slice(0, 6);
          if (ch && cd.length === 6) {
            setDeepLinkAuth({ challenge: ch, code: cd });
          }
        } else if (route === "ctrader/callback") {
          void closeExternalBrowser();
          setTab("brokers");
          refreshPositionsNow();
          notify(lang === "fa" ? "اتصال cTrader تایید شد — حساب خود را انتخاب کنید." : "cTrader authorized — select your account.");
        }
      } catch {
        // ignore malformed deep link
      }
    });
    const unsubBack = onBackButton(() => {
      const backdrop = document.querySelector(".sheet-backdrop") as HTMLElement | null;
      if (backdrop) {
        backdrop.click();
        return;
      }
      if (tabRef.current !== "chart") {
        setTab("chart");
        return;
      }
      minimizeApp();
    });
    return () => {
      unsubState();
      unsubUrl();
      unsubBack();
    };
  }, [biometricEnabled, lang, notify, refreshPositionsNow]);

  useEffect(() => {
    let ws: LiveWsClient | null = null;
    let statusTimer: number | null = null;
    let refreshTimer: number | null = null;
    let cancelled = false;

    const resyncCandles = () => {
      if (cancelled) return;
      const sym = symbolRef.current;
      const tf = timeframeRef.current;
      void apiClient
        .getCandles(tf, 600, sym)
        .then((res) => {
          if (cancelled || sym !== symbolRef.current || tf !== timeframeRef.current) return;
          if (res.bars.length > 0) {
            setBars((prev) => {
              const incomingLast = res.bars[res.bars.length - 1];
              if (prev.length > 0 && prev[prev.length - 1].time > incomingLast.time) {
                const keptNewer = prev.filter((b) => b.time > incomingLast.time);
                return [...res.bars, ...keptNewer];
              }
              return res.bars;
            });
            setLastPrice(res.last_price ?? res.bars[res.bars.length - 1].close);
          }
          setIndicators(res.indicators ?? null);
          setRegime(res.regime);
          setHasMoreHistory(Boolean(res.has_more));
          lastCandleSyncAtRef.current = Date.now();
        })
        .catch(() => {});
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible" && !cancelled) {
        ws?.ensureConnected();
        resyncCandles();
      }
    };

    void authenticateTma()
      .then((tok) => {
        if (cancelled) return;
        if (!tok) {
          setAuthState("unauthenticated");
          return;
        }
        setAuthState("authenticated");

        void apiClient.getPreferences().then((p) => {
          const saved = getSavedLangOrNull();
          const effectiveLang: AppLanguage = saved ?? (p?.language === "en" ? "en" : "fa");
          const normalized = normalizePrefs(p, effectiveLang);
          setPrefs(normalized);
          drawingManager.setMagnet(normalized.magnet_enabled);
        }).catch(() => {});
        refreshWatchlist();
        void apiClient.getStrategies().then((s) => setStrategyCount(s.strategies.length)).catch(() => {});
        const pullStatus = () => {
          void apiClient.getStatus().then((st) => {
            const hasBroker = Boolean(st.broker_connected || st.active_broker);
            setBrokerConnected(Boolean(st.broker_connected));
            setEnvName(String(st.env ?? "DEMO"));
            if (!hasBroker) {
              setBalance(null);
              setEquity(null);
              setFreeMargin(null);
              setUsedMargin(null);
            } else {
              if (typeof st.balance === "number") setBalance(st.balance);
              if (typeof st.equity === "number") setEquity(st.equity);
              else setEquity(null);
              if (typeof st.free_margin === "number") setFreeMargin(st.free_margin);
              if (typeof st.used_margin === "number") setUsedMargin(st.used_margin);
            }
            if (st.market_status && typeof st.market_status === "object") {
              setMarketStatus(st.market_status);
            }
          }).catch(() => {});
          void apiClient.getPositions().then((r) => {
            setOpenPositions(r.positions);
            if (typeof r.balance === "number") setBalance(r.balance);
            if (typeof r.equity === "number" || r.equity === null) setEquity(r.equity);
            if (typeof r.free_margin === "number") setFreeMargin(r.free_margin);
            if (typeof r.used_margin === "number") setUsedMargin(r.used_margin);
          }).catch(() => {});
          void apiClient.getPendingOrders().then((r) => setPendingOrders(r.orders)).catch(() => {});
          void apiClient.getMacro().then((m) => setMacroInfo({ mins_to_tier1: m.snapshot.mins_to_tier1, news_blocked: Boolean(m.snapshot.news_blocked) })).catch(() => {});
          void apiClient.getUnifiedStatus(symbolRef.current).then((u) => { if (u.evaluation) setUnifiedEval(u.evaluation); }).catch(() => {});
        };
        pullStatus();
        statusTimer = window.setInterval(pullStatus, 30_000);
        refreshTimer = window.setInterval(() => {
          void refreshAuthToken();
        }, 21_600_000);
        document.addEventListener("visibilitychange", onVisibility);

        ws = new LiveWsClient();
        ws.onStatusChange(setWsConnected);
        ws.onReconnect(resyncCandles);
        ws.subscribe((ev) => {
          if (ev.type === "drawing_upsert" && ev.payload?.drawing) {
            drawingManager.applyRemoteUpsert(ev.payload.drawing as DrawingObject);
          } else if (ev.type === "drawing_delete" && ev.payload?.id) {
            drawingManager.applyRemoteDelete(String(ev.payload.id));
          } else if (ev.type === "drawing_alert" && ev.payload) {
            const sym = String(ev.payload.symbol);
            const lbl = String(ev.payload.label);
            const px = String(ev.payload.price);
            notify(
              langRef.current === "fa"
                ? `هشدار ${sym}: ${lbl} @ ${px}`
                : `Alert ${sym}: ${lbl} @ ${px}`,
            );
          } else if (ev.type === "proposal_new" && ev.payload) {
            const pr = ev.payload as { symbol?: string; direction?: number; entry_price?: number };
            const sym = pr.symbol ?? "XAUUSD";
            const side = pr.direction === 1 ? (langRef.current === "fa" ? "خرید" : "BUY") : (langRef.current === "fa" ? "فروش" : "SELL");
            notify(
              langRef.current === "fa"
                ? `پیشنهاد جدید ${sym}: ${side} @ ${pr.entry_price ?? ""}`
                : `New ${sym} Proposal: ${side} @ ${pr.entry_price ?? ""}`,
            );
          } else if (ev.type === "positions_update" && ev.payload) {
            const pu = ev.payload as {
              positions?: Record<string, unknown>[];
              pending_orders?: Record<string, unknown>[];
              balance?: number | null;
              equity?: number | null;
              free_margin?: number | null;
              used_margin?: number | null;
              broker_connected?: boolean;
            };
            if (Array.isArray(pu.positions)) setOpenPositions(pu.positions);
            if (Array.isArray(pu.pending_orders)) setPendingOrders(pu.pending_orders);
            if (typeof pu.balance === "number" || pu.balance === null) setBalance(pu.balance ?? null);
            if (typeof pu.equity === "number" || pu.equity === null) setEquity(pu.equity);
            if (typeof pu.free_margin === "number" || pu.free_margin === null) setFreeMargin(pu.free_margin ?? null);
            if (typeof pu.used_margin === "number" || pu.used_margin === null) setUsedMargin(pu.used_margin ?? null);
            if (typeof pu.broker_connected === "boolean") setBrokerConnected(pu.broker_connected);
          } else if (ev.type === "order_error" && ev.payload) {
            const oe = ev.payload as { code?: string; description?: string };
            const detail = oe.description ?? oe.code ?? (langRef.current === "fa" ? "سفارش رد شد" : "Order rejected");
            notify(langRef.current === "fa" ? `خطای بروکر: ${detail}` : `Broker Error: ${detail}`);
          } else if (ev.type === "macro_update" && ev.payload) {
            const mp = ev.payload as { mins_to_tier1?: number | null; news_blocked?: boolean };
            setMacroInfo({ mins_to_tier1: mp.mins_to_tier1 ?? null, news_blocked: Boolean(mp.news_blocked) });
          } else if (ev.type === "unified_status" && ev.payload) {
            setUnifiedEval(ev.payload as unknown as UnifiedEvaluation);
          } else if (ev.type === "heatmap_refresh") {
            const hr = (ev.payload ?? ev) as { symbol?: string; tf?: string };
            const hrSym = (hr.symbol ?? "").toUpperCase();
            const hrTf = (hr.tf ?? "").toLowerCase();
            if (
              (!hrSym || hrSym === symbolRef.current.toUpperCase()) &&
              (!hrTf || hrTf === timeframeRef.current.toLowerCase())
            ) {
              setHeatmapRefreshNonce((n) => n + 1);
            }
          } else if (ev.type === "auto_analysis_refresh") {
            const ar = (ev.payload ?? ev) as { symbol?: string; tf?: string };
            const arSym = (ar.symbol ?? "").toUpperCase();
            const arTf = (ar.tf ?? "").toLowerCase();
            if (
              (!arSym || arSym === symbolRef.current.toUpperCase()) &&
              (!arTf || arTf === timeframeRef.current.toLowerCase())
            ) {
              setAutoAnalysisRefreshNonce((n) => n + 1);
            }
          } else if (ev.type === "watchlist_tick" && ev.payload) {
            const p = ev.payload as { symbol?: string; bid?: number; ask?: number; spread?: number };
            if (p.symbol && typeof p.bid === "number" && typeof p.ask === "number") {
              const symU = p.symbol.toUpperCase();
              setWatchlist((prev) =>
                prev.map((grp) => ({
                  ...grp,
                  items: grp.items.map((it) =>
                    it.symbol === symU
                      ? {
                          ...it,
                          bid: p.bid!,
                          ask: p.ask!,
                          spread: typeof p.spread === "number" ? p.spread : Math.max(0, p.ask! - p.bid!),
                          has_live_quote: true,
                        }
                      : it,
                  ),
                })),
              );
            }
          } else if (ev.type === "tick" && typeof ev.bid === "number" && typeof ev.ask === "number") {
            const sym = String(ev.symbol ?? "XAUUSD").toUpperCase();
            const midPx = (ev.bid + ev.ask) / 2;
            if (sym === symbolRef.current.toUpperCase()) setLastPrice(midPx);
            const tickObj = { symbol: sym, bid: ev.bid, ask: ev.ask, tsMs: Number(ev.ts_ms ?? Date.now()) };
            setLiveTicksBySymbol((prev) => ({ ...prev, [sym]: tickObj }));
          } else if (ev.type === "bar" && ev.bar && typeof ev.bar === "object") {
            const b = ev.bar as OhlcBar;
            const sym = String(ev.symbol ?? "XAUUSD").toUpperCase();
            const tfStr = String(ev.tf ?? "15m");
            const isClosed = Boolean(ev.closed);
            setLiveBar({ symbol: sym, tf: tfStr, closed: isClosed, bar: b });
            if (sym === symbolRef.current.toUpperCase() && normalizeChartTf(tfStr) === normalizeChartTf(timeframeRef.current) && isClosed) {
              setLastPrice(b.close);
              setBars((prev) => {
                if (prev.length === 0) return [b];
                const last = prev[prev.length - 1];
                if (b.time < last.time) return prev;
                if (b.time === last.time) {
                  return [...prev.slice(0, -1), b];
                }
                return [...prev, b];
              });
            }
          }
        });
        ws.connect();
      })
      .catch((err) => {
        if (cancelled) return;
        setAuthError(err instanceof Error ? err.message : String(err));
        setAuthState("error");
      });

    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVisibility);
      if (statusTimer !== null) window.clearInterval(statusTimer);
      if (refreshTimer !== null) window.clearInterval(refreshTimer);
      ws?.disconnect();
    };
  }, [authSessionKey, drawingManager, notify, refreshWatchlist]);

  useEffect(() => {
    if (authState !== "authenticated") return;
    let stale = false;
    setCandlesLoading(true);
    setBars([]);
    void apiClient
      .getCandles(timeframe, 600, symbol)
      .then((res) => {
        if (stale) return;
        setBars(res.bars);
        lastCandleSyncAtRef.current = Date.now();
        setIndicators(res.indicators ?? null);
        setRegime(res.regime);
        setHasMoreHistory(Boolean(res.has_more));
        if (res.available_tfs && res.available_tfs.length > 0) {
          setAvailableTfs(res.available_tfs);
        }
        setLastPrice(res.last_price ?? (res.bars.length ? res.bars[res.bars.length - 1].close : 0));
        setZones(
          (Array.isArray(res.zones) ? res.zones : []).map((z) => ({
            ...z,
            startTime: z.startTime as Time,
            endTime: z.endTime as Time,
          })),
        );
        if (res.structure) {
          setStructure({
            pdh: res.structure.pdh,
            pdl: res.structure.pdl,
            session_ranges: (Array.isArray(res.structure.session_ranges) ? res.structure.session_ranges : []).map((sr) => ({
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
        setMarkers(
          (Array.isArray(res.markers) ? res.markers : []).map((m) => ({
            time: m.time as Time,
            position: (m.position === "aboveBar" ? "aboveBar" : "belowBar") as "aboveBar" | "belowBar",
            color: m.color,
            shape: (m.shape === "arrowDown" ? "arrowDown" : "arrowUp") as "arrowUp" | "arrowDown",
            text: m.text,
          })),
        );
      })
      .catch((err) => {
        if (!stale) {
          const msg = err instanceof Error ? err.message : String(err);
          notify(langRef.current === "fa" ? `خطای دریافت کندل: ${msg}` : `Candles error: ${msg}`);
        }
      })
      .finally(() => {
        if (!stale) setCandlesLoading(false);
      });

    void apiClient
      .getDrawings(symbol)
      .then((res) => {
        if (!stale) drawingManager.loadDrawings(symbol, res.drawings);
      })
      .catch(() => {});

    return () => {
      stale = true;
    };
  }, [authState, symbol, timeframe, drawingManager, notify]);

  useEffect(() => {
    if (authState !== "authenticated" || !showHeatmap) {
      if (!showHeatmap) setHeatmapData(null);
      return;
    }
    let stale = false;
    const pullHeatmap = () => {
      void apiClient
        .getPredictiveHeatmap(symbol, timeframe)
        .then((res) => {
          if (!stale) setHeatmapData(res);
        })
        .catch(() => {});
    };
    const debounce = window.setTimeout(pullHeatmap, heatmapRefreshNonce === 0 ? 0 : 250);
    const timer = window.setInterval(pullHeatmap, 20_000);
    return () => {
      stale = true;
      window.clearTimeout(debounce);
      window.clearInterval(timer);
    };
  }, [authState, showHeatmap, symbol, timeframe, liveBar?.bar.time, liveBar?.closed, bars.length, heatmapRefreshNonce]);

  const handleLoadMoreHistory = useCallback(() => {
    const now = Date.now();
    if (!hasMoreHistory || loadingMoreRef.current || bars.length === 0 || now - lastLoadMoreAtRef.current < 800) return;
    loadingMoreRef.current = true;
    lastLoadMoreAtRef.current = now;
    setLoadingMoreHistory(true);
    const oldest = bars[0].time;
    const reqSym = symbol;
    const reqTf = timeframe;
    void apiClient
      .getCandles(reqTf, 500, reqSym, oldest)
      .then((res) => {
        if (symbolRef.current !== reqSym || timeframeRef.current !== reqTf) return;
        setHasMoreHistory(Boolean(res.has_more));
        if (res.bars.length === 0) return;
        setBars((prev) => {
          const first = prev.length > 0 ? prev[0].time : Infinity;
          const older = res.bars.filter((b) => b.time < first);
          return older.length > 0 ? [...older, ...prev] : prev;
        });
        if (res.indicators) {
          setIndicators((prev) => {
            if (!prev) return res.indicators ?? null;
            const mergeSeries = (a: { time: number; value: number }[] = [], b: { time: number; value: number }[] = []) => {
              const first = b.length > 0 ? b[0].time : Infinity;
              return [...a.filter((p) => p.time < first), ...b];
            };
            return {
              ema50: mergeSeries(res.indicators!.ema50, prev.ema50),
              ema200: mergeSeries(res.indicators!.ema200, prev.ema200),
              bb_upper: mergeSeries(res.indicators!.bb_upper, prev.bb_upper),
              bb_lower: mergeSeries(res.indicators!.bb_lower, prev.bb_lower),
              rsi14: mergeSeries(res.indicators!.rsi14, prev.rsi14),
            };
          });
        }
      })
      .catch(() => {})
      .finally(() => {
        loadingMoreRef.current = false;
        setLoadingMoreHistory(false);
      });
  }, [hasMoreHistory, bars, timeframe, symbol]);

  // Resync candles cleanly when returning to the chart tab after browsing other tabs
  useEffect(() => {
    if (authState !== "authenticated" || tab !== "chart") return;
    if (Date.now() - lastCandleSyncAtRef.current < 3000) return;
    const reqSym = symbol;
    const reqTf = timeframe;
    let stale = false;
    void apiClient
      .getCandles(reqTf, 600, reqSym)
      .then((res) => {
        if (stale || reqSym !== symbolRef.current || reqTf !== timeframeRef.current) return;
        if (res.bars.length > 0) {
          setBars((prev) => {
            const incomingLast = res.bars[res.bars.length - 1];
            if (prev.length > 0 && prev[prev.length - 1].time > incomingLast.time) {
              const keptNewer = prev.filter((b) => b.time > incomingLast.time);
              return [...res.bars, ...keptNewer];
            }
            return res.bars;
          });
          setLastPrice(res.last_price ?? res.bars[res.bars.length - 1].close);
        }
        setIndicators(res.indicators ?? null);
        setRegime(res.regime);
        setHasMoreHistory(Boolean(res.has_more));
        lastCandleSyncAtRef.current = Date.now();
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [authState, tab, symbol, timeframe]);

  // Single Source of Truth live account figures synced across ALL screens
  const liveAccount = useMemo(() => {
    let totalUnrealized = 0;
    for (const p of openPositions) {
      const symP = String(p.symbol ?? "XAUUSD").toUpperCase();
      const dirP = Number(p.direction ?? 1);
      const entryP = Number(p.entry_price ?? p.actual_entry ?? 0);
      const lotsP = typeof p.lots === "number" ? p.lots : 0.01;
      const tk = liveTicksBySymbol[symP];
      const exitPx = tk ? (dirP === 1 ? tk.bid : tk.ask) : typeof p.current_price === "number" ? p.current_price : null;
      if (exitPx !== null && exitPx > 0 && entryP > 0) {
        totalUnrealized += estimateUsdPnl(symP, dirP, lotsP, entryP, exitPx);
      } else if (typeof p.unrealized_pnl === "number") {
        totalUnrealized += p.unrealized_pnl;
      }
    }
    const unrealizedRounded = Number(totalUnrealized.toFixed(2));
    const computedEquity =
      balance !== null && openPositions.length > 0
        ? Number((balance + unrealizedRounded).toFixed(2))
        : equity !== null
          ? Number(equity.toFixed(2))
          : balance !== null
            ? Number(balance.toFixed(2))
            : null;
    const computedFreeMargin =
      computedEquity !== null && usedMargin !== null
        ? Number(Math.max(0, computedEquity - usedMargin).toFixed(2))
        : freeMargin;
    return {
      balance,
      equity: computedEquity,
      unrealizedPnl: unrealizedRounded,
      usedMargin,
      freeMargin: computedFreeMargin,
    };
  }, [balance, equity, usedMargin, freeMargin, openPositions, liveTicksBySymbol]);

  const handleSavePrefs = (next: UiPreferences) => {
    setPrefs(next);
    void apiClient.savePreferences(next).catch(() => {});
  };

  const handleChangeLang = useCallback((nextLang: AppLanguage) => {
    persistLang(nextLang);
    setPrefs((prev) => {
      const updated = { ...prev, language: nextLang };
      if (getAuthToken()) {
        void apiClient.savePreferences(updated).catch(() => {});
      }
      return updated;
    });
  }, []);

  if (authState === "loading") {
    return (
      <div className="app-shell" dir={lang === "fa" ? "rtl" : "ltr"} style={{ alignItems: "center", justifyContent: "center", color: "var(--text-2)", gap: 10 }}>
        <span>{lang === "fa" ? "در حال اتصال به Zyphron Trader…" : "Connecting to Zyphron Trader…"}</span>
      </div>
    );
  }

  if (authState === "unauthenticated" || authState === "error") {
    return (
      <LoginScreen
        lang={lang}
        onChangeLang={handleChangeLang}
        initialError={authError}
        deepLinkAuth={deepLinkAuth}
        onClearDeepLink={() => setDeepLinkAuth(null)}
        onRetryAuth={() => {
          setAuthError(null);
          setAuthState("loading");
          setAuthSessionKey((k) => k + 1);
        }}
        onAuthenticated={() => {
          setAuthError(null);
          setAuthState("authenticated");
          setAuthSessionKey((k) => k + 1);
        }}
      />
    );
  }

  return (
    <div className="app-shell" dir={lang === "fa" ? "rtl" : "ltr"}>
      {appLocked && biometricEnabled && (
        <BiometricLockOverlay
          lang={lang}
          onUnlock={handleUnlockBiometric}
          onLogout={() => void handleLogout()}
        />
      )}
      {toast && <div className="toast-banner">{toast}</div>}

      {tab === "watchlist" && (
        <SectionErrorBoundary sectionName={lang === "fa" ? "بازار" : "Watchlist"}>
          <Suspense fallback={<TabSkeleton label={lang === "fa" ? "در حال بارگذاری واچ‌لیست…" : "Loading watchlist…"} />}>
            <WatchlistScreen
              lang={lang}
              groups={watchlist}
              activeSymbol={symbol}
              onRefresh={refreshWatchlist}
              onNotify={notify}
              onSelectSymbol={(sym) => {
                setSymbol(sym);
                setTab("chart");
              }}
            />
          </Suspense>
        </SectionErrorBoundary>
      )}
      <div style={{ display: tab === "chart" ? "flex" : "none", flex: 1, minHeight: 0, flexDirection: "column" }}>
        <SectionErrorBoundary sectionName={lang === "fa" ? "چارت" : "Chart"}>
          <ChartScreen
          lang={lang}
          symbol={symbol}
          timeframe={timeframe}
          regime={regime}
          bars={bars}
          availableTfs={availableTfs}
          candlesLoading={candlesLoading}
          loadingMoreHistory={loadingMoreHistory}
          isVisible={tab === "chart"}
          zones={zones}
          markers={markers}
          indicators={indicators}
          enabledIndicators={enabledIndicators}
          liveTick={activeLiveTick}
          liveTicksBySymbol={liveTicksBySymbol}
          liveBar={liveBar}
          watchlist={watchlist}
          onToggleIndicator={(k) => setEnabledIndicators((prev) => ({ ...prev, [k]: !prev[k] }))}
          lastPrice={lastPrice}
          prefs={prefs}
          brokerConnected={brokerConnected}
          wsConnected={wsConnected}
          strategyCount={strategyCount}
          envName={envName}
          equity={liveAccount.equity}
          marketStatus={marketStatus}
          openPositions={openPositions}
          pendingOrders={pendingOrders}
          focusTimeSec={focusTimeSec}
          structure={structure}
          unifiedEval={unifiedEval}
          showHeatmap={showHeatmap}
          onToggleHeatmap={() => setShowHeatmap((v) => !v)}
          heatmapData={heatmapData}
          autoAnalysisRefreshNonce={autoAnalysisRefreshNonce}
          onAmendPositionSltp={handleAmendPositionSltp}
          onClosePosition={handleClosePosition}
          onCancelPendingOrder={handleCancelPendingOrder}
          onOrderSubmitted={refreshPositionsNow}
          macroInfo={macroInfo}
          drawingManager={drawingManager}
          onChangeSymbol={setSymbol}
          onChangeTimeframe={setTimeframe}
          onSavePrefs={handleSavePrefs}
          onDeleteAllDrawings={() => {
            const count = drawingManager.clearAllForSymbol(symbol);
            void apiClient
              .deleteDrawingsBySymbol(symbol)
              .then(() => {
                notify(lang === "fa" ? `${count} ترسیم ${symbol} حذف شد` : `Cleared ${count} drawings on ${symbol}`);
              })
              .catch((err) => notify(String(err)));
          }}
          onGoWatchlist={() => setTab("watchlist")}
          onGoStrategies={() => setTab("strategies")}
          onLoadMoreHistory={handleLoadMoreHistory}
          onNotify={notify}
        />
        </SectionErrorBoundary>
      </div>
      {tab === "positions" && (
        <SectionErrorBoundary sectionName={lang === "fa" ? "معاملات" : "Positions"}>
          <Suspense fallback={<TabSkeleton label={lang === "fa" ? "در حال بارگذاری معاملات…" : "Loading positions…"} />}>
            <PositionsScreen
              lang={lang}
              openPositions={openPositions}
              pendingOrders={pendingOrders}
              balance={liveAccount.balance}
              equity={liveAccount.equity}
              unrealizedPnl={liveAccount.unrealizedPnl}
              freeMargin={liveAccount.freeMargin}
              brokerConnected={brokerConnected}
              liveTick={activeLiveTick}
              liveTicksBySymbol={liveTicksBySymbol}
              onRefreshPositions={refreshPositionsNow}
              onAmendPositionSltp={handleAmendPositionSltp}
              onNotify={notify}
              onInspectTrade={(tsSec, sym) => {
                if (sym && sym.trim()) setSymbol(sym.trim().toUpperCase());
                setFocusTimeSec(tsSec);
                setTab("chart");
              }}
            />
          </Suspense>
        </SectionErrorBoundary>
      )}
      {tab === "strategies" && (
        <SectionErrorBoundary sectionName={lang === "fa" ? "استراتژی‌ها" : "Strategies"}>
          <Suspense fallback={<TabSkeleton label={lang === "fa" ? "در حال بارگذاری استراتژی‌ها…" : "Loading strategies…"} />}>
            <StrategiesScreen
              lang={lang}
              onNotify={notify}
              equity={liveAccount.equity}
              balance={liveAccount.balance}
              brokerConnected={brokerConnected}
              envName={envName}
              onGoPositions={() => setTab("positions")}
            />
          </Suspense>
        </SectionErrorBoundary>
      )}
      {tab === "brokers" && (
        <SectionErrorBoundary sectionName={lang === "fa" ? "بروکر" : "Brokers"}>
          <Suspense fallback={<TabSkeleton label={lang === "fa" ? "در حال بارگذاری بروکر…" : "Loading brokers…"} />}>
            <BrokersScreen
              lang={lang}
              equity={liveAccount.equity}
              balance={liveAccount.balance}
              onNotify={notify}
              onBrokerChanged={() => {
                refreshWatchlist();
                refreshPositionsNow();
                void apiClient.getStatus().then((st) => {
                  const hasBroker = Boolean(st.broker_connected || st.active_broker);
                  setBrokerConnected(Boolean(st.broker_connected));
                  setEnvName(String(st.env ?? "DEMO"));
                  if (!hasBroker) {
                    setBalance(null);
                    setEquity(null);
                    setFreeMargin(null);
                    setUsedMargin(null);
                  } else {
                    if (typeof st.balance === "number") setBalance(st.balance);
                    if (typeof st.equity === "number") setEquity(st.equity);
                    else setEquity(null);
                    if (typeof st.free_margin === "number") setFreeMargin(st.free_margin);
                    if (typeof st.used_margin === "number") setUsedMargin(st.used_margin);
                  }
                }).catch(() => {});
              }}
            />
          </Suspense>
        </SectionErrorBoundary>
      )}
      {tab === "hub" && (
        <SectionErrorBoundary sectionName={lang === "fa" ? "مرکز کنترل" : "Hub"}>
          <Suspense fallback={<TabSkeleton label={lang === "fa" ? "در حال بارگذاری مرکز کنترل…" : "Loading hub…"} />}>
            <HubScreen
              lang={lang}
              onChangeLang={handleChangeLang}
              wsConnected={wsConnected}
              balance={liveAccount.balance}
              equity={liveAccount.equity}
              unrealizedPnl={liveAccount.unrealizedPnl}
              freeMargin={liveAccount.freeMargin}
              usedMargin={liveAccount.usedMargin}
              openPositionsCount={openPositions.length}
              brokerConnected={brokerConnected}
              envName={envName}
              marketStatus={marketStatus}
              macroInfo={macroInfo}
              onNotify={notify}
              onGoBrokers={() => setTab("brokers")}
              onGoWatchlist={() => setTab("watchlist")}
              onGoPositions={() => setTab("positions")}
              onGoStrategies={() => setTab("strategies")}
              showSecurityCard={!isTelegramMiniApp()}
              showBiometricOption={isNativeAndroid()}
              biometricEnabled={biometricEnabled}
              onToggleBiometric={(next) => void handleToggleBiometric(next)}
              onLogout={() => void handleLogout()}
            />
          </Suspense>
        </SectionErrorBoundary>
      )}

      <BottomTabBar
        active={tab}
        lang={lang}
        compact={tab === "chart"}
        onChange={(nextTab) => {
          triggerHaptic("light");
          setTab(nextTab);
        }}
      />
    </div>
  );
}
