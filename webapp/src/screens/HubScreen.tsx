import { useEffect, useState } from "react";
import { apiClient, type DeepHealthResponse, type MacroSnapshotResponse, type ReadinessResponse, type StatusResponse } from "../api/client";
import { BrandLogo } from "../components/BrandLogo";
import { BullBearGauge } from "../components/BullBearGauge";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { ShieldAlertIcon } from "../components/Icons";
import { t, type AppLanguage } from "../i18n";
import {
  getNativeAppVersion,
  isNativeAlertsEnabled,
  isPureNativeAndroid,
  setNativeAlertsEnabled,
  startNativeInAppUpdate,
  triggerNativeUpdateCheck,
} from "../platform/capacitorBridge";
import { formatLocalTime } from "../utils/timeFormat";

export function HubScreen({
  lang = "fa",
  onChangeLang,
  wsConnected = false,
  balance: propBalance,
  equity: propEquity,
  unrealizedPnl: propUnrealizedPnl = 0,
  freeMargin: propFreeMargin,
  usedMargin: propUsedMargin,
  openPositionsCount: propOpenCount,
  brokerConnected: propBrokerConnected,
  envName: propEnvName,
  marketStatus: propMarketStatus,
  macroInfo: propMacroInfo,
  onNotify,
  onGoBrokers,
  onGoWatchlist,
  onGoPositions,
  onGoStrategies,
  showSecurityCard = false,
  showBiometricOption = false,
  biometricEnabled = false,
  onToggleBiometric,
  onLogout,
}: {
  lang?: AppLanguage;
  onChangeLang?: (l: AppLanguage) => void;
  wsConnected?: boolean;
  balance?: number | null;
  equity?: number | null;
  unrealizedPnl?: number;
  freeMargin?: number | null;
  usedMargin?: number | null;
  openPositionsCount?: number;
  brokerConnected?: boolean;
  envName?: string;
  marketStatus?: { is_open: boolean; status: string; label: string } | null;
  macroInfo?: { mins_to_tier1: number | null; news_blocked: boolean } | null;
  onNotify: (msg: string) => void;
  onGoBrokers?: () => void;
  onGoWatchlist?: () => void;
  onGoPositions?: () => void;
  onGoStrategies?: () => void;
  showSecurityCard?: boolean;
  showBiometricOption?: boolean;
  biometricEnabled?: boolean;
  onToggleBiometric?: (next: boolean) => void;
  onLogout?: () => void;
}) {
  const [status, setStatus] = useState<Partial<StatusResponse>>({});
  const [stats, setStats] = useState<Record<string, unknown>>({});
  const [mtfRows, setMtfRows] = useState<{ tf: string; status: string; trend: number; ema_dist_pct: number | null; atr: number | null }[]>([]);
  const [journal, setJournal] = useState<Record<string, unknown>[]>([]);
  const [events, setEvents] = useState<Record<string, unknown>[]>([]);
  const [macro, setMacro] = useState<MacroSnapshotResponse | null>(null);
  const [propGuard, setPropGuard] = useState<Awaited<ReturnType<typeof apiClient.getPropGuard>> | null>(null);
  const [riskControls, setRiskControls] = useState<Awaited<ReturnType<typeof apiClient.getRiskControls>> | null>(null);
  const [brainInsights, setBrainInsights] = useState<Awaited<ReturnType<typeof apiClient.getBrainInsights>> | null>(null);
  const [rcDraft, setRcDraft] = useState<{
    daily_profit_target_usd: string;
    daily_profit_target_mode: "HARD_STOP" | "TRAIL_LOCK";
    daily_profit_trail_lock_pct: string;
    max_single_trade_risk_pct: string;
    small_account_strict_skip: boolean;
    max_consecutive_losses_session: string;
    auto_be_min_r: string;
  }>({
    daily_profit_target_usd: "0",
    daily_profit_target_mode: "HARD_STOP",
    daily_profit_trail_lock_pct: "75",
    max_single_trade_risk_pct: "3.0",
    small_account_strict_skip: true,
    max_consecutive_losses_session: "3",
    auto_be_min_r: "1.0",
  });
  const [rcSaving, setRcSaving] = useState(false);
  const [rcMsg, setRcMsg] = useState<string | null>(null);
  const [houseMoney, setHouseMoney] = useState<Awaited<ReturnType<typeof apiClient.getHouseMoney>> | null>(null);
  const [realBacktest, setRealBacktest] = useState<Awaited<ReturnType<typeof apiClient.getRealBacktestReport>> | null>(null);
  const [eqCurve, setEqCurve] = useState<{ ts_utc: number; equity: number }[]>([]);
  const [attribution, setAttribution] = useState<{ tag: string; trades: number; wins: number; net_profit: number }[]>([]);
  const [sessionStats, setSessionStats] = useState<Awaited<ReturnType<typeof apiClient.getSessionAnalytics>> | null>(null);
  const [audit, setAudit] = useState<Awaited<ReturnType<typeof apiClient.getReconciliationAudit>> | null>(null);
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [deepHealth, setDeepHealth] = useState<DeepHealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [killDialogOpen, setKillDialogOpen] = useState(false);
  const [unlockDialogOpen, setUnlockDialogOpen] = useState(false);
  const [activeSessions, setActiveSessions] = useState<
    { id: string; device_label: string; client_type: string; last_used_utc: number; expires_at_utc: number }[]
  >([]);
  const [latestApk, setLatestApk] = useState<{ version_name: string; version_code: number; filename?: string; sha256?: string } | null>(null);
  const [apkChecked, setApkChecked] = useState(false);
  const [appVer] = useState(() => getNativeAppVersion());
  const [nativeAlerts, setNativeAlerts] = useState<boolean>(() => isNativeAlertsEnabled());
  const pureNative = isPureNativeAndroid();
  const [hideOnboarding, setHideOnboarding] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("pip_hide_onboarding_v1") === "1";
    } catch {
      return false;
    }
  });

  const isFa = lang === "fa";

  const loadAll = () => {
    setError(null);
    void apiClient
      .getStatus()
      .then((st) => {
        setStatus(st);
        if (st.role === "admin") {
          void apiClient.getReadiness().then(setReadiness).catch(() => {});
          void apiClient.getDeepHealth().then(setDeepHealth).catch(() => {});
        } else {
          setReadiness(null);
          setDeepHealth(null);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
    void apiClient.getMacro().then(setMacro).catch(() => {});
    void apiClient.getPropGuard().then(setPropGuard).catch(() => {});
    void apiClient
      .getRiskControls()
      .then((rc) => {
        setRiskControls(rc);
        setRcDraft({
          daily_profit_target_usd: String(rc.daily_profit_target_usd ?? 0),
          daily_profit_target_mode: rc.daily_profit_target_mode === "TRAIL_LOCK" ? "TRAIL_LOCK" : "HARD_STOP",
          daily_profit_trail_lock_pct: String(Math.round((rc.daily_profit_trail_lock_pct ?? 0.75) * 100)),
          max_single_trade_risk_pct: String(rc.max_single_trade_risk_pct ?? 3.0),
          small_account_strict_skip: Boolean(rc.small_account_strict_skip),
          max_consecutive_losses_session: String(rc.max_consecutive_losses_session ?? 3),
          auto_be_min_r: String(rc.auto_be_min_r ?? 1.0),
        });
      })
      .catch(() => {});
    void apiClient.getBrainInsights().then(setBrainInsights).catch(() => {});
    void apiClient.getHouseMoney().then(setHouseMoney).catch(() => {});
    void apiClient.getRealBacktestReport().then(setRealBacktest).catch(() => {});
    void apiClient.getEquityCurve().then((r) => setEqCurve(r.snapshots)).catch(() => {});
    void apiClient.getAttribution().then((r) => setAttribution(r.attribution)).catch(() => {});
    void apiClient.getSessionAnalytics().then(setSessionStats).catch(() => {});
    void apiClient.getReconciliationAudit().then(setAudit).catch(() => {});
    void apiClient.getStats().then(setStats).catch(() => {});
    void apiClient.getMtf().then((r) => setMtfRows(r.rows)).catch(() => {});
    void apiClient.getJournal({ limit: 8 }).then((r) => setJournal(r.trades.slice(0, 8))).catch(() => {});
    void apiClient.getCalendar().then((r) => setEvents(r.events.slice(0, 10))).catch(() => {});
    if (showSecurityCard) {
      void apiClient.getSessions().then((r) => setActiveSessions(r.sessions)).catch(() => {});
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const ctrl =
    (status.control as {
      paused?: boolean;
      shadow?: boolean;
      auto_trade?: boolean;
      scalp_trade?: boolean;
      auto_be?: boolean;
      trailing_sl?: boolean;
    } | undefined) ?? {};

  // Unified Single Source of Truth values (prefer live props from App.tsx)
  const displayEquity =
    propEquity !== undefined && propEquity !== null
      ? propEquity
      : typeof status.equity === "number"
        ? status.equity
        : null;
  const displayBalance =
    propBalance !== undefined && propBalance !== null
      ? propBalance
      : typeof status.balance === "number"
        ? status.balance
        : displayEquity;
  const displayUnrealized =
    propOpenCount !== undefined && propOpenCount > 0
      ? propUnrealizedPnl
      : typeof status.unrealized_pnl === "number"
        ? status.unrealized_pnl
        : propUnrealizedPnl;
  const displayFreeMargin =
    propFreeMargin !== undefined && propFreeMargin !== null
      ? propFreeMargin
      : typeof status.free_margin === "number"
        ? status.free_margin
        : null;
  const displayUsedMargin =
    propUsedMargin !== undefined && propUsedMargin !== null
      ? propUsedMargin
      : typeof status.used_margin === "number"
        ? status.used_margin
        : null;
  const brokerUp = propBrokerConnected !== undefined ? propBrokerConnected : Boolean(status.broker_connected);
  const envLabel = (propEnvName || String(status.env || "DEMO")).toUpperCase();
  const openCnt = propOpenCount !== undefined ? propOpenCount : Number(status.open_positions_count ?? 0);
  const mktOpen = propMarketStatus ? propMarketStatus.is_open : status.market_status ? status.market_status.is_open : true;
  const newsBlocked = Boolean(macro?.snapshot?.news_blocked ?? propMacroInfo?.news_blocked);
  const minsToTier1 = macro?.snapshot?.mins_to_tier1 ?? propMacroInfo?.mins_to_tier1 ?? null;

  const netPl = Number(stats.net_profit ?? 0);
  const totalTrades = Number(stats.total_trades ?? 0);
  const winRate = Number(stats.win_rate_pct ?? 0);
  const bt = realBacktest?.report?.status === "COMPLETED" ? realBacktest.report : null;
  const showOnboarding = !hideOnboarding && (!brokerUp || totalTrades === 0);
  const isMaxDdLock = String(propGuard?.lock_reason ?? "").toUpperCase().includes("MAX_DD");

  const marginUsedPct =
    displayEquity && displayEquity > 0 && displayUsedMargin !== null
      ? Math.min(100, (displayUsedMargin / displayEquity) * 100)
      : 0;

  const dismissOnboarding = () => {
    setHideOnboarding(true);
    try {
      window.localStorage.setItem("pip_hide_onboarding_v1", "1");
    } catch {
      // ignore storage errors
    }
  };

  return (
    <div className="screen-scroll zt-fade-in">
      {/* Header */}
      <div className="screen-header">
        <div>
          <BrandLogo variant="compact" size={28} />
          <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 2 }}>
            {t(lang, "hub_title")} · {envLabel} {status.reconciled ? "· Reconciled" : ""}
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          {onChangeLang && (
            <div className="lang-toggle" role="group" aria-label={t(lang, "hub_lang")}>
              <button type="button" className={lang === "fa" ? "active" : ""} onClick={() => onChangeLang("fa")}>
                فا
              </button>
              <button type="button" className={lang === "en" ? "active" : ""} onClick={() => onChangeLang("en")}>
                EN
              </button>
            </div>
          )}
          <button type="button" className="btn" style={{ padding: "6px 12px", fontSize: 12 }} onClick={loadAll}>
            {t(lang, "refresh")}
          </button>
        </div>
      </div>

      {error && (
        <div className="card" style={{ marginBottom: 12, borderColor: "var(--bear)", color: "#fb7185", fontSize: 12.5 }}>
          {error}
        </div>
      )}

      {/* 1. Institutional Hero Portfolio Card (Synced with Positions & Brokers) */}
      <div className="hero-portfolio-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
          <div>
            <div style={{ fontSize: 11, color: "var(--text-3)", fontWeight: 700, marginBottom: 4 }}>
              {isFa ? "ارزش کل حساب (Equity زنده)" : "LIVE ACCOUNT EQUITY"}
            </div>
            <div className="hero-equity-val tabular-nums ltr-val">
              {displayEquity !== null ? `$${displayEquity.toFixed(2)}` : brokerUp ? "$0.00" : t(lang, "offline")}
            </div>
          </div>
          <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 5 }}>
            <span className={`pill ${brokerUp ? "pill-bull" : "pill-warn"}`}>
              <span className={`pulse-dot ${brokerUp && wsConnected ? "live" : ""}`} />
              <span>{brokerUp ? (isFa ? "بروکر متصل" : "Connected") : t(lang, "standby")}</span>
            </span>
            <span
              className={`pill ltr-val ${displayUnrealized > 0 ? "pill-bull" : displayUnrealized < 0 ? "pill-bear" : ""}`}
              style={{ fontSize: 11.5 }}
            >
              {displayUnrealized >= 0 ? "+" : ""}${displayUnrealized.toFixed(2)} {isFa ? "شناور" : "PnL"}
            </span>
          </div>
        </div>

        <div className="hero-sub-grid tabular-nums">
          <div className="hero-sub-item">
            <div className="hero-sub-label">{isFa ? "بالانس" : "Balance"}</div>
            <div className="hero-sub-val ltr-val">
              {displayBalance !== null ? `$${displayBalance.toFixed(2)}` : "—"}
            </div>
          </div>
          <div className="hero-sub-item">
            <div className="hero-sub-label">{isFa ? "سود/زیان کل" : "Realized"}</div>
            <div className="hero-sub-val ltr-val" style={{ color: netPl > 0 ? "#34d399" : netPl < 0 ? "#fb7185" : "var(--text-1)" }}>
              {netPl >= 0 ? "+" : ""}${netPl.toFixed(2)}
            </div>
          </div>
          <div className="hero-sub-item">
            <div className="hero-sub-label">{isFa ? "حاشیه آزاد" : "Free Margin"}</div>
            <div className="hero-sub-val ltr-val">
              {displayFreeMargin !== null ? `$${displayFreeMargin.toFixed(2)}` : "—"}
            </div>
          </div>
        </div>

        {displayUsedMargin !== null && displayEquity !== null && displayEquity > 0 && (
          <div style={{ marginTop: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "var(--text-3)", marginBottom: 4 }}>
              <span>{isFa ? "مصرف مارجین" : "Margin Usage"}</span>
              <span className="ltr-val tabular-nums">
                ${displayUsedMargin.toFixed(2)} ({marginUsedPct.toFixed(1)}%)
              </span>
            </div>
            <div className="gauge-bar">
              <div
                className="gauge-fill"
                style={{
                  width: `${Math.max(2, marginUsedPct)}%`,
                  background: marginUsedPct > 70 ? "var(--bear)" : marginUsedPct > 40 ? "var(--warn)" : "var(--accent)",
                }}
              />
            </div>
          </div>
        )}
      </div>

      {/* 2. Market Pulse Strip */}
      <div className="pulse-strip">
        <span className={`pulse-chip ${mktOpen ? "ok" : "danger"}`}>
          <span className={`pulse-dot ${mktOpen ? "live" : ""}`} />
          {mktOpen ? (isFa ? "بازار باز" : "Market Open") : (isFa ? "بازار بسته" : "Closed")}
        </span>
        <span className={`pulse-chip ${wsConnected ? "ok" : "warn"}`}>
          {wsConnected ? (isFa ? "WS زنده" : "WS Live") : (isFa ? "اتصال مجدد…" : "WS…")}
        </span>
        <span className={`pulse-chip ${newsBlocked ? "danger" : minsToTier1 !== null && minsToTier1 <= 90 ? "warn" : "info"}`}>
          {newsBlocked
            ? isFa ? "بلک‌اوت خبر" : "News Block"
            : minsToTier1 !== null
              ? isFa ? `خبر مهم: ${minsToTier1}د` : `Tier-1 in ${minsToTier1}m`
              : isFa ? "اخبار آرام" : "News Clear"}
        </span>
        <span className="pulse-chip info">🛡️ {isFa ? "ضد-هج فعال" : "Anti-Hedge"}</span>
        <span className="pulse-chip">
          {isFa ? `پوزیشن باز: ${openCnt}` : `Open: ${openCnt}`}
        </span>
      </div>

      {/* 3. Quick Navigation Shortcuts */}
      <div className="quick-nav-grid">
        <button type="button" className="quick-nav-btn" onClick={onGoPositions}>
          <span style={{ fontSize: 16 }}>📂</span>
          <span>{isFa ? `معاملات (${openCnt})` : `Trades (${openCnt})`}</span>
        </button>
        <button type="button" className="quick-nav-btn" onClick={onGoStrategies}>
          <span style={{ fontSize: 16 }}>🤖</span>
          <span>{isFa ? "اتوترید و هوش" : "Auto-Trade"}</span>
        </button>
        <button type="button" className="quick-nav-btn" onClick={onGoBrokers}>
          <span style={{ fontSize: 16 }}>🔗</span>
          <span>{isFa ? "بروکرها" : "Brokers"}</span>
        </button>
      </div>

      {/* Onboarding Checklist */}
      {showOnboarding && (
        <div className="card" style={{ marginBottom: 12, borderColor: "rgba(59,130,246,0.45)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <span className="section-label" style={{ marginBottom: 0, color: "#60a5fa" }}>
              {isFa ? "چک‌لیست راه‌اندازی سریع" : "Quick-Start Checklist"}
            </span>
            <button type="button" style={{ fontSize: 11, color: "var(--text-3)" }} onClick={dismissOnboarding}>
              {isFa ? "بستن" : "Dismiss"}
            </button>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 7, fontSize: 12.5 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ color: brokerUp ? "#34d399" : "var(--text-1)" }}>
                {brokerUp ? "✓" : "1."} {isFa ? "اتصال حساب بروکر (DEMO/LIVE)" : "Connect broker account"}
              </span>
              {!brokerUp && onGoBrokers && (
                <button type="button" className="pill pill-accent" onClick={onGoBrokers}>
                  {isFa ? "اتصال" : "Connect"}
                </button>
              )}
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ color: wsConnected && ctrl.auto_be !== false ? "#34d399" : "var(--text-1)" }}>
                {wsConnected && ctrl.auto_be !== false ? "✓" : "2."} {isFa ? "فید زنده و ریسک‌فری خودکار" : "Live feed & Auto-BE"}
              </span>
              <span className="ltr-val" style={{ fontSize: 11, color: "var(--text-3)" }}>
                {wsConnected ? "WS OK" : "WS…"} · BE {ctrl.auto_be !== false ? "ON" : "OFF"}
              </span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ color: totalTrades > 0 ? "#34d399" : "var(--text-1)" }}>
                {totalTrades > 0 ? "✓" : "3."} {isFa ? "ثبت اولین معامله دمو" : "Place first demo trade"}
              </span>
              {totalTrades === 0 && onGoWatchlist && (
                <button type="button" className="pill" onClick={onGoWatchlist}>
                  {isFa ? "بازار" : "Markets"}
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 4. Execution Control Deck */}
      <div className="card" style={{ marginBottom: 12 }}>
        <div className="section-label">{t(lang, "hub_controls")}</div>
        <div className="deck-grid">
          <button
            type="button"
            className={`deck-tile ${ctrl.auto_trade ? "on-bull" : ""}`}
            onClick={() => void apiClient.toggleAutoTrade().then(() => { onNotify(t(lang, "hub_auto_trade")); loadAll(); })}
          >
            <div className="deck-tile-top">
              <span className="deck-tile-title">{t(lang, "hub_auto_trade")}</span>
              <span style={{ fontSize: 11, fontWeight: 800, color: ctrl.auto_trade ? "#34d399" : "var(--text-3)" }}>
                {ctrl.auto_trade ? t(lang, "on") : t(lang, "off")}
              </span>
            </div>
            <span className="deck-tile-sub">{isFa ? "اجرای خودکار PIP_UNIFIED" : "PIP_UNIFIED auto-exec"}</span>
          </button>

          <button
            type="button"
            className={`deck-tile ${ctrl.scalp_trade !== false ? "on-bull" : ""}`}
            onClick={() => void apiClient.toggleScalpTrade().then(() => { onNotify(t(lang, "hub_scalp")); loadAll(); })}
          >
            <div className="deck-tile-top">
              <span className="deck-tile-title">{t(lang, "hub_scalp")}</span>
              <span style={{ fontSize: 11, fontWeight: 800, color: ctrl.scalp_trade !== false ? "#34d399" : "var(--text-3)" }}>
                {ctrl.scalp_trade !== false ? t(lang, "on") : t(lang, "off")}
              </span>
            </div>
            <span className="deck-tile-sub">{isFa ? "موتور اسکلپ ۵ دقیقه" : "5m scalp engine"}</span>
          </button>

          <button
            type="button"
            className={`deck-tile ${ctrl.auto_be !== false ? "on-accent" : ""}`}
            onClick={() => void apiClient.toggleAutoBe().then(() => { onNotify(t(lang, "hub_auto_be")); loadAll(); })}
          >
            <div className="deck-tile-top">
              <span className="deck-tile-title">{t(lang, "hub_auto_be")}</span>
              <span style={{ fontSize: 11, fontWeight: 800, color: ctrl.auto_be !== false ? "#60a5fa" : "var(--text-3)" }}>
                {ctrl.auto_be !== false ? t(lang, "on") : t(lang, "off")}
              </span>
            </div>
            <span className="deck-tile-sub">{isFa ? "پوشش اسپرد و کمیسیون" : "Spread + comm covered"}</span>
          </button>

          <button
            type="button"
            className={`deck-tile ${ctrl.trailing_sl ? "on-accent" : ""}`}
            onClick={() => void apiClient.toggleTrailing().then(() => { onNotify(t(lang, "hub_trailing")); loadAll(); })}
          >
            <div className="deck-tile-top">
              <span className="deck-tile-title">{t(lang, "hub_trailing")}</span>
              <span style={{ fontSize: 11, fontWeight: 800, color: ctrl.trailing_sl ? "#60a5fa" : "var(--text-3)" }}>
                {ctrl.trailing_sl ? t(lang, "on") : t(lang, "off")}
              </span>
            </div>
            <span className="deck-tile-sub">{isFa ? "قفل سود پلکانی" : "Dynamic profit trail"}</span>
          </button>

          <button
            type="button"
            className={`deck-tile ${ctrl.shadow ? "on-warn" : ""}`}
            onClick={() => void apiClient.toggleShadow().then(() => { onNotify(t(lang, "hub_controls")); loadAll(); })}
          >
            <div className="deck-tile-top">
              <span className="deck-tile-title">{isFa ? "حالت سایه" : "Shadow Mode"}</span>
              <span style={{ fontSize: 11, fontWeight: 800, color: ctrl.shadow ? "#fbbf24" : "var(--text-3)" }}>
                {ctrl.shadow ? t(lang, "on") : t(lang, "off")}
              </span>
            </div>
            <span className="deck-tile-sub">{ctrl.shadow ? (isFa ? "فقط تحلیل" : "Analysis only") : (isFa ? "ارسال به بروکر" : "Broker live")}</span>
          </button>

          <button
            type="button"
            className={`deck-tile ${ctrl.paused ? "on-bear" : ""}`}
            onClick={() => void apiClient.togglePause().then(() => { onNotify(t(lang, "hub_controls")); loadAll(); })}
          >
            <div className="deck-tile-top">
              <span className="deck-tile-title">{isFa ? "ورود جدید" : "New Entries"}</span>
              <span style={{ fontSize: 11, fontWeight: 800, color: ctrl.paused ? "#fb7185" : "#34d399" }}>
                {ctrl.paused ? (isFa ? "متوقف" : "PAUSED") : (isFa ? "فعال" : "ACTIVE")}
              </span>
            </div>
            <span className="deck-tile-sub">{ctrl.paused ? (isFa ? "معامله جدید بسته" : "Entries halted") : (isFa ? "آماده اجرا" : "Ready")}</span>
          </button>
        </div>
      </div>

      {/* 5. Prop-Guard Live Risk Card + Emergency Kill Switch */}
      <div className="card" style={{ marginBottom: 12, borderColor: propGuard?.locked ? "var(--bear)" : "var(--border)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <span className="section-label" style={{ marginBottom: 0 }}>🛡️ {t(lang, "hub_prop_guard")}</span>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <span className={`pill ${propGuard?.locked ? "pill-bear" : "pill-bull"}`}>
              {propGuard?.locked ? t(lang, "locked_state") : t(lang, "hub_prop_protected")}
            </span>
            {propGuard?.locked && (
              <button
                type="button"
                className="pill pill-accent"
                style={{ cursor: "pointer" }}
                onClick={() => setUnlockDialogOpen(true)}
              >
                {t(lang, "hub_prop_unlock")}
              </button>
            )}
          </div>
        </div>

        {propGuard && (
          <div className="deck-grid" style={{ marginBottom: 12 }}>
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>
                <span>{t(lang, "hub_daily_loss")}</span>
                <span className="ltr-val tabular-nums">
                  {Number(propGuard.daily_loss_pct ?? 0).toFixed(2)}% / {Number(propGuard.max_daily_loss_pct ?? 0)}%
                </span>
              </div>
              <div className="gauge-bar">
                <div
                  className="gauge-fill"
                  style={{
                    width: `${Math.min(100, (Number(propGuard.daily_loss_pct ?? 0) / Math.max(0.1, Number(propGuard.max_daily_loss_pct ?? 0))) * 100)}%`,
                    background: "var(--warn)",
                  }}
                />
              </div>
            </div>
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>
                <span>{t(lang, "hub_trailing_dd")}</span>
                <span className="ltr-val tabular-nums">
                  {Number(propGuard.trailing_dd_pct ?? 0).toFixed(2)}% / {Number(propGuard.max_dd_pct ?? 0)}%
                </span>
              </div>
              <div className="gauge-bar">
                <div
                  className="gauge-fill"
                  style={{
                    width: `${Math.min(100, (Number(propGuard.trailing_dd_pct ?? 0) / Math.max(0.1, Number(propGuard.max_dd_pct ?? 0))) * 100)}%`,
                    background: "var(--bear)",
                  }}
                />
              </div>
            </div>
          </div>
        )}

        <button
          type="button"
          className="btn btn-bear btn-lg"
          style={{ width: "100%", minBlockSize: 44 }}
          onClick={() => setKillDialogOpen(true)}
        >
          <ShieldAlertIcon size={16} />
          <span>{isFa ? "توقف اضطراری و بستن همه پوزیشن‌ها (Kill Switch)" : "Emergency Kill Switch (Flatten All)"}</span>
        </button>
      </div>

      {/* 5b. Daily Profit Target & Risk Controls (All Modes User-Controllable) */}
      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <span className="section-label" style={{ marginBottom: 0 }}>
            {isFa ? "🎯 تارگت سود روزانه و کنترل کامل ریسک" : "🎯 Daily Profit Target & Risk Controls"}
          </span>
          {riskControls && riskControls.daily_profit_target_usd > 0 && (
            <span className={`pill ltr-val ${riskControls.daily_target_reached ? "pill-bull" : "pill-accent"}`} style={{ fontSize: 10.5 }}>
              ${riskControls.daily_profit_usd.toFixed(2)} / ${riskControls.daily_profit_target_usd.toFixed(2)}
            </span>
          )}
        </div>

        {riskControls && riskControls.daily_profit_target_usd > 0 && (
          <div style={{ marginBottom: 10 }}>
            <div className="gauge-bar">
              <div
                className="gauge-fill"
                style={{
                  width: `${Math.max(0, Math.min(100, (riskControls.daily_profit_usd / Math.max(1, riskControls.daily_profit_target_usd)) * 100))}%`,
                  background: "var(--bull)",
                }}
              />
            </div>
            {riskControls.daily_trail_floor_usd > 0 && (
              <div style={{ fontSize: 10.5, color: "var(--text-3)", marginTop: 4 }}>
                {isFa
                  ? `کف قفل سود تریلینگ: $${riskControls.daily_trail_floor_usd.toFixed(2)}`
                  : `Trailing Profit Lock Floor: $${riskControls.daily_trail_floor_usd.toFixed(2)}`}
              </div>
            )}
          </div>
        )}

        {riskControls?.profit_target_realism_warning && (
          <div style={{ fontSize: 11, color: "#fbbf24", background: "rgba(251,191,36,0.10)", borderRadius: 8, padding: "6px 8px", marginBottom: 10 }}>
            ⚠️ {riskControls.profit_target_realism_warning}
          </div>
        )}

        <div className="deck-grid" style={{ gap: 8, marginBottom: 10 }}>
          <label style={{ display: "flex", flexDirection: "column", gap: 3, fontSize: 11, color: "var(--text-2)" }}>
            <span>{isFa ? "هدف سود روزانه ($ دلخواه)" : "Daily Profit Target ($)"}</span>
            <input
              type="number"
              min={0}
              step={1}
              value={rcDraft.daily_profit_target_usd}
              onChange={(e) => setRcDraft((d) => ({ ...d, daily_profit_target_usd: e.target.value }))}
              style={{ padding: "7px 9px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--surface-2)", color: "var(--text-1)" }}
            />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 3, fontSize: 11, color: "var(--text-2)" }}>
            <span>{isFa ? "حالت پس از رسیدن به هدف" : "Target Hit Mode"}</span>
            <select
              value={rcDraft.daily_profit_target_mode}
              onChange={(e) => setRcDraft((d) => ({ ...d, daily_profit_target_mode: e.target.value === "TRAIL_LOCK" ? "TRAIL_LOCK" : "HARD_STOP" }))}
              style={{ padding: "7px 9px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--surface-2)", color: "var(--text-1)" }}
            >
              <option value="HARD_STOP">{isFa ? "توقف کامل تا فردا (HARD_STOP)" : "HARD_STOP (Lock Day)"}</option>
              <option value="TRAIL_LOCK">{isFa ? "قفل درصدی + نصف ریسک (TRAIL_LOCK)" : "TRAIL_LOCK (Half Risk)"}</option>
            </select>
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 3, fontSize: 11, color: "var(--text-2)" }}>
            <span>{isFa ? "حداکثر ریسک تک‌معامله (%)" : "Max Single-Trade Risk (%)"}</span>
            <input
              type="number"
              min={0.25}
              max={10}
              step={0.25}
              value={rcDraft.max_single_trade_risk_pct}
              onChange={(e) => setRcDraft((d) => ({ ...d, max_single_trade_risk_pct: e.target.value }))}
              style={{ padding: "7px 9px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--surface-2)", color: "var(--text-1)" }}
            />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 3, fontSize: 11, color: "var(--text-2)" }}>
            <span>{isFa ? "درصد قفل سود در TRAIL_LOCK" : "Trail Lock %"}</span>
            <input
              type="number"
              min={25}
              max={95}
              step={5}
              value={rcDraft.daily_profit_trail_lock_pct}
              onChange={(e) => setRcDraft((d) => ({ ...d, daily_profit_trail_lock_pct: e.target.value }))}
              style={{ padding: "7px 9px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--surface-2)", color: "var(--text-1)" }}
            />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 3, fontSize: 11, color: "var(--text-2)" }}>
            <span>{isFa ? "توقف بعد از باخت متوالی" : "Max Consecutive Losses"}</span>
            <input
              type="number"
              min={1}
              max={10}
              step={1}
              value={rcDraft.max_consecutive_losses_session}
              onChange={(e) => setRcDraft((d) => ({ ...d, max_consecutive_losses_session: e.target.value }))}
              style={{ padding: "7px 9px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--surface-2)", color: "var(--text-1)" }}
            />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 3, fontSize: 11, color: "var(--text-2)" }}>
            <span>{isFa ? "حداقل R برای ریسک‌فری (BE)" : "Min R for Auto-BE"}</span>
            <input
              type="number"
              min={0.5}
              max={2.5}
              step={0.1}
              value={rcDraft.auto_be_min_r}
              onChange={(e) => setRcDraft((d) => ({ ...d, auto_be_min_r: e.target.value }))}
              style={{ padding: "7px 9px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--surface-2)", color: "var(--text-1)" }}
            />
          </label>
        </div>

        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 11.5, color: "var(--text-2)", marginBottom: 10, cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={rcDraft.small_account_strict_skip}
            onChange={(e) => setRcDraft((d) => ({ ...d, small_account_strict_skip: e.target.checked }))}
          />
          <span>
            {isFa
              ? "رد سخت معامله پرریسک در حساب کوچک (جلوگیری از ضرر سنگین روی 0.01 لات)"
              : "Strict Skip over-risked trades on small accounts (0.01 lot guard)"}
          </span>
        </label>

        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn btn-bull"
            disabled={rcSaving}
            onClick={() => {
              setRcSaving(true);
              setRcMsg(null);
              void apiClient
                .updateRiskControls({
                  daily_profit_target_usd: Number(rcDraft.daily_profit_target_usd) || 0,
                  daily_profit_target_mode: rcDraft.daily_profit_target_mode,
                  daily_profit_trail_lock_pct: Math.min(0.95, Math.max(0.25, (Number(rcDraft.daily_profit_trail_lock_pct) || 75) / 100)),
                  max_single_trade_risk_pct: Number(rcDraft.max_single_trade_risk_pct) || 3.0,
                  small_account_strict_skip: rcDraft.small_account_strict_skip,
                  max_consecutive_losses_session: Number(rcDraft.max_consecutive_losses_session) || 3,
                  auto_be_min_r: Number(rcDraft.auto_be_min_r) || 1.0,
                })
                .then(() => {
                  setRcMsg(isFa ? "ذخیره شد ✅" : "Saved ✅");
                  loadAll();
                })
                .catch((err) => setRcMsg(err instanceof Error ? err.message : "Error"))
                .finally(() => setRcSaving(false));
            }}
          >
            {rcSaving ? "..." : isFa ? "ذخیره تنظیمات ریسک و تارگت" : "Save Risk & Target"}
          </button>
          <button
            type="button"
            className="btn"
            style={{ fontSize: 11, padding: "6px 10px" }}
            onClick={() => setRcDraft((d) => ({ ...d, daily_profit_target_usd: "20" }))}
          >
            $20
          </button>
          <button
            type="button"
            className="btn"
            style={{ fontSize: 11, padding: "6px 10px" }}
            onClick={() => setRcDraft((d) => ({ ...d, daily_profit_target_usd: "50" }))}
          >
            $50
          </button>
          {rcMsg && <span style={{ fontSize: 11.5, color: "var(--text-2)" }}>{rcMsg}</span>}
        </div>
      </div>

      {/* 5b-2. Reward/Penalty Self-Correction Engine & Live Entry Gate Diagnostics */}
      {(brainInsights?.reward_engine || brainInsights?.entry_gate_diagnostics) && (
        <div className="card" style={{ marginBottom: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <span className="section-label" style={{ marginBottom: 0 }}>
              {isFa ? "🏆 موتور امتیازدهی و خوداصلاحی / وضعیت گیت ورود" : "🏆 Reward Engine & Entry Gate Diagnostics"}
            </span>
            {brainInsights?.reward_engine && (
              <button
                type="button"
                className="pill"
                style={{ cursor: "pointer", fontSize: 10.5 }}
                onClick={() => {
                  void apiClient.resetRewardEngine().then(() => loadAll()).catch(() => {});
                }}
              >
                {isFa ? "ریست امتیاز" : "Reset Score"}
              </button>
            )}
          </div>
          {brainInsights?.reward_engine && (() => {
            const rw = brainInsights.reward_engine;
            const adj = rw.active_adjustments;
            const tone = rw.score >= 15 ? "pill-bull" : rw.score <= -15 ? "pill-bear" : "pill-accent";
            return (
              <div style={{ marginBottom: brainInsights.entry_gate_diagnostics ? 10 : 0 }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center", marginBottom: 6 }}>
                  <span className={`pill ltr-val ${tone}`} style={{ fontSize: 11, fontWeight: 700 }}>
                    {rw.score >= 0 ? "+" : ""}{rw.score.toFixed(1)} · {rw.mode}
                  </span>
                  <span className="pill ltr-val" style={{ fontSize: 10.5 }}>
                    Risk ×{Number(adj?.risk_multiplier ?? 1).toFixed(2)}
                  </span>
                  <span className="pill ltr-val" style={{ fontSize: 10.5 }}>
                    W:{rw.total_wins} / L:{rw.total_losses} / BE:{rw.total_be}
                  </span>
                  <span className="pill ltr-val" style={{ fontSize: 10.5 }}>
                    XP {Math.round(rw.xp)}
                  </span>
                </div>
                <div style={{ fontSize: 11, color: "var(--text-2)" }}>
                  {rw.quarantined_hours.length > 0 ? (
                    <span className="ltr-val">
                      {isFa ? "ساعت‌های قرنطینه (UTC): " : "Quarantined Hours (UTC): "}
                      {rw.quarantined_hours.join(", ")}
                    </span>
                  ) : (
                    <span>
                      {isFa ? "هیچ ساعتی قرنطینه نشده · " : "No quarantined hours · "}
                      <span className="ltr-val">
                        ConfΔ {adj?.confluence_offset >= 0 ? "+" : ""}{Number(adj?.confluence_offset ?? 0).toFixed(1)} · BEΔ {adj?.be_r_offset >= 0 ? "+" : ""}{Number(adj?.be_r_offset ?? 0).toFixed(2)}R
                      </span>
                    </span>
                  )}
                </div>
              </div>
            );
          })()}
          {brainInsights?.entry_gate_diagnostics && (() => {
            const eg = brainInsights.entry_gate_diagnostics;
            return (
              <div style={{ paddingTop: brainInsights.reward_engine ? 8 : 0, borderTop: brainInsights.reward_engine ? "1px solid var(--border)" : "none", fontSize: 11, color: "var(--text-2)" }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 4 }}>
                  <span className={`pill ltr-val ${eg.trading_enabled && !eg.prop_guard_locked ? "pill-bull" : "pill-bear"}`} style={{ fontSize: 10 }}>
                    {eg.trading_enabled ? (eg.prop_guard_locked ? "LOCKED" : "READY") : "HALTED"}
                  </span>
                  <span className="pill ltr-val" style={{ fontSize: 10 }}>
                    TFs: {eg.active_timeframes.join("/")}
                  </span>
                  <span className="pill ltr-val" style={{ fontSize: 10 }}>
                    Scalp 5m: {eg.scalp_trade ? "ON" : "OFF"}
                  </span>
                  <span className="pill ltr-val" style={{ fontSize: 10 }}>
                    4H:{eg.htf_warm_status.h4_warm ? "✓" : "…"} D1:{eg.htf_warm_status.d1_warm ? "✓" : "…"}
                  </span>
                </div>
                {(eg.prop_guard_reason || eg.last_auto_trade_skip_reason || eg.last_scalp_skip_reason) && (
                  <div className="ltr-val" style={{ fontSize: 10.5, color: "var(--text-3)" }}>
                    {eg.prop_guard_reason ? `Guard: ${eg.prop_guard_reason} ` : ""}
                    {eg.last_auto_trade_skip_reason ? `Skip: ${eg.last_auto_trade_skip_reason} ` : ""}
                    {eg.scalp_trade && eg.last_scalp_skip_reason ? `ScalpSkip: ${eg.last_scalp_skip_reason}` : ""}
                  </div>
                )}
              </div>
            );
          })()}
          {brainInsights?.zyphron3_governance && (() => {
            const z3 = brainInsights.zyphron3_governance;
            const orch = brainInsights.unified_orchestrator_6m;
            const modLabels: Record<string, string> = {
              quant_math: isFa ? "تکنیکال و ریاضی" : "QuantMath",
              news_macro: isFa ? "نگهبان اخبار" : "NewsMacro",
              predictive_meta: isFa ? "پیش‌بینی متا" : "PredictiveMeta",
              decision_arbiter: isFa ? "تصمیم‌گیرنده" : "Arbiter",
              execution: isFa ? "اجرای سفارش" : "Execution",
              sync_supervisor: isFa ? "ناظر همگام‌سازی" : "Sync",
            };
            return (
              <div style={{ paddingTop: 8, marginTop: 8, borderTop: "1px solid var(--border)" }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                  <span className="pill pill-bull ltr-val" style={{ fontSize: 10, display: "inline-flex", alignItems: "center", gap: 5 }}>
                    <span className="zt-live-dot" />
                    ZyphronTrade 3.5
                  </span>
                  <span className={`pill ltr-val ${z3.order_lifecycle_tracker_enabled ? "pill-bull" : ""}`} style={{ fontSize: 10 }}>
                    Order FSM: {z3.order_lifecycle_tracker_enabled ? `ON (${z3.tracked_orders_count})` : "OFF"}
                  </span>
                  <span className={`pill ltr-val ${z3.model_governance_gate_enabled ? "pill-bull" : ""}`} style={{ fontSize: 10 }}>
                    Model Gate: {z3.model_governance_gate_enabled ? "ON" : "OFF"}
                  </span>
                  <span className={`pill ltr-val ${z3.experiment_registry_enabled ? "pill-bull" : ""}`} style={{ fontSize: 10 }}>
                    Exp Registry: {z3.experiment_registry_enabled ? "ON" : "OFF"}
                  </span>
                </div>
                {orch?.modules && (
                  <div className="zt-orch-grid">
                    {Object.entries(orch.modules).map(([k, st]) => (
                      <div key={k} className="zt-orch-tile" data-state={st}>
                        <span style={{ color: "var(--text-2)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {modLabels[k] || k}
                        </span>
                        <strong
                          className="ltr-val"
                          style={{
                            fontSize: 9.5,
                            color: st === "VETO" || st === "HALTED" || st === "BLOCKED"
                              ? "var(--bear)"
                              : st === "OK" || st === "ACTIVE"
                                ? "var(--bull)"
                                : "var(--text-3)",
                          }}
                        >
                          {st}
                        </strong>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })()}
        </div>
      )}

      {/* 5c. Oil/Gold Macro & Active Mistake-Memory Insights */}
      {brainInsights && (
        <div className="card" style={{ marginBottom: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <span className="section-label" style={{ marginBottom: 0 }}>
              {isFa ? "🧠 شاخص گاوی/خرسی، حافظه اشتباهات و نفت/طلا" : "🧠 Bull/Bear Index, Mistake-Memory & Oil/Gold"}
            </span>
            {brainInsights.mistake_memory.total_fingerprints > 0 && (
              <button
                type="button"
                className="pill"
                style={{ cursor: "pointer", fontSize: 10.5 }}
                onClick={() => {
                  void apiClient.resetBrainMistakes().then(() => loadAll()).catch(() => {});
                }}
              >
                {isFa ? "ریست حافظه" : "Reset Memory"}
              </button>
            )}
          </div>
          <BullBearGauge data={brainInsights.bull_bear_index} lang={lang} />
          <div style={{ fontSize: 11.5, color: "var(--text-2)", marginBottom: 8 }}>
            <strong>{isFa ? "نفت/طلا:" : "Oil/Gold:"}</strong>{" "}
            {brainInsights.oil_gold_macro.available ? (
              <span className="ltr-val">
                {brainInsights.oil_gold_macro.source} · Ratio {brainInsights.oil_gold_macro.gold_oil_ratio} (Z={brainInsights.oil_gold_macro.gold_oil_ratio_z}) · 5dOil {brainInsights.oil_gold_macro.oil_chg_5d_pct}% · {brainInsights.oil_gold_macro.regime}
              </span>
            ) : (
              <span>{isFa ? "فید زنده نفت در بروکر موجود نیست (داده واقعی بدون ماک)" : "Live oil feed unavailable on broker (no mock data)"}</span>
            )}
          </div>
          <div style={{ fontSize: 11.5, color: "var(--text-2)" }}>
            {brainInsights.mistake_memory.lessons.length > 0 ? (
              <ul style={{ margin: "4px 0 0", paddingInlineStart: 18 }}>
                {brainInsights.mistake_memory.lessons.map((ls, idx) => (
                  <li key={idx} style={{ marginBottom: 2 }}>{ls}</li>
                ))}
              </ul>
            ) : (
              <span>
                {isFa
                  ? `الگوهای ثبت‌شده: ${brainInsights.mistake_memory.total_fingerprints} · فعلاً خطای تکراری مسدودشده وجود ندارد.`
                  : `Tracked fingerprints: ${brainInsights.mistake_memory.total_fingerprints} · No blocked repeating mistakes yet.`}
              </span>
            )}
          </div>
          {(() => {
            const rep = brainInsights.training_report_2020 as {
              schema_version?: string;
              protocol_tag?: string;
              params_sha256?: string;
              timeframes?: Record<string, {
                strategy_id?: string;
                champion_id?: string;
                graduation_passed?: boolean;
                best_policy?: {
                  tp_mode?: string;
                  blocked_regimes?: string[];
                };
              }>;
            } | null;
            const tfEntries = rep?.timeframes ? Object.entries(rep.timeframes) : [];
            if (tfEntries.length === 0) return null;
            const ordered = ["15m", "1H"];
            const sorted = ordered
              .filter((k) => rep?.timeframes && k in rep.timeframes)
              .map((k) => [k, rep!.timeframes![k]] as const);
            if (sorted.length === 0) return null;
            return (
              <div style={{ marginTop: 10, paddingTop: 8, borderTop: "1px solid var(--border)" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 6 }}>
                  <div style={{ fontSize: 11, fontWeight: 700, color: "var(--text-1)" }}>
                    {isFa ? "🛡️ پروتکل قفل‌شده‌ی 2027_FORWARD_SHADOW_ONLY" : "🛡️ Locked 2027_FORWARD_SHADOW_ONLY Protocol"}
                  </div>
                  {rep?.params_sha256 && (
                    <span className="pill ltr-val" style={{ fontSize: 9.5, padding: "1px 6px" }}>
                      SHA {rep.params_sha256.slice(0, 8)}
                    </span>
                  )}
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: 6 }}>
                  {sorted.map(([tfKey, info]) => {
                    const isLive = info.graduation_passed === true;
                    const champ = info.champion_id || (tfKey === "15m" ? "T35-011" : "T35-047");
                    const tpMode = info.best_policy?.tp_mode || (tfKey === "15m" ? "SPLIT_TP2_TP3" : "TP3");
                    const blkReg = info.best_policy?.blocked_regimes || [];
                    return (
                      <div
                        key={tfKey}
                        style={{
                          padding: "8px 10px",
                          borderRadius: 10,
                          background: "var(--bg-2)",
                          border: `1px solid ${isLive ? "rgba(34,197,94,0.45)" : "rgba(41,98,255,0.28)"}`,
                          fontSize: 11,
                        }}
                      >
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 3 }}>
                          <strong className="ltr-val">{tfKey} · {champ}</strong>
                          <span className={`pill ${isLive ? "pill-bull" : "pill-warn"}`} style={{ fontSize: 9.5, padding: "1px 6px" }}>
                            {isLive ? "LIVE" : "SHADOW"}
                          </span>
                        </div>
                        <div className="ltr-val" style={{ color: "var(--text-2)", fontSize: 10 }}>
                          {tpMode}{blkReg.length > 0 ? ` · No ${blkReg.join("/")}` : ""}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })()}
        </div>
      )}

      {/* 6. Analytics & Performance Accordions */}
      <details className="ux-accordion perf-region">
        <summary>
          📊 {isFa ? "عملکرد واقعی، نمودار Equity و بکتست ۶ ساله" : "Performance, Equity Curve & 6Y Backtest"}
          <span className="pill ltr-val" style={{ marginInlineStart: "auto", fontSize: 11 }}>
            {totalTrades}t · {winRate}%
          </span>
        </summary>
        <div className="ux-accordion-body">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "hub_ledger")}</span>
            <button
              type="button"
              className="btn"
              style={{ fontSize: 11.5, padding: "5px 10px" }}
              onClick={() => void apiClient.downloadJournalCsv().catch((e) => onNotify(String(e)))}
            >
              {isFa ? "دانلود CSV" : "Export CSV"}
            </button>
          </div>
          <div className="kpi-strip" style={{ marginBottom: eqCurve.length >= 2 ? 10 : 8 }}>
            <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: 10 }}>
              <div className="kpi-label">{t(lang, "hub_trades")}</div>
              <div className="tabular-nums ltr-val" style={{ fontSize: 15, fontWeight: 800 }}>{totalTrades}</div>
            </div>
            <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: 10 }}>
              <div className="kpi-label">{t(lang, "hub_wr_pf")}</div>
              <div className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800 }}>
                {winRate}% · {String(stats.profit_factor ?? "—")}
              </div>
            </div>
          </div>
          {eqCurve.length >= 2 && (
            <svg viewBox="0 0 300 62" style={{ width: "100%", height: 62, display: "block", marginBottom: 10 }}>
              <defs>
                <linearGradient id="hubEqGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#3b82f6" stopOpacity="0.35" />
                  <stop offset="100%" stopColor="#3b82f6" stopOpacity="0.02" />
                </linearGradient>
              </defs>
              {(() => {
                const vals = eqCurve.map((p) => p.equity);
                const mn = Math.min(...vals);
                const mx = Math.max(...vals);
                const span = Math.max(0.01, mx - mn);
                const pts = vals
                  .map((v, i) => `${((i / (vals.length - 1)) * 296 + 2).toFixed(1)},${(54 - ((v - mn) / span) * 46).toFixed(1)}`)
                  .join(" ");
                const area = `2,60 ${pts} 298,60`;
                return (
                  <>
                    <polygon points={area} fill="url(#hubEqGrad)" />
                    <polyline fill="none" stroke="#60a5fa" strokeWidth="2.2" points={pts} />
                  </>
                );
              })()}
            </svg>
          )}
          {attribution.length > 0 && (
            <div style={{ marginBottom: 10, display: "flex", flexDirection: "column", gap: 4 }}>
              {attribution.map((a) => (
                <div key={a.tag} style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                  <span>{a.tag} ({a.trades})</span>
                  <span className="tabular-nums ltr-val" style={{ color: a.net_profit >= 0 ? "#34d399" : "#fb7185", fontWeight: 700 }}>
                    {a.net_profit >= 0 ? "+" : ""}${a.net_profit.toFixed(2)}
                  </span>
                </div>
              ))}
            </div>
          )}

          {/* Real 6Y Backtest */}
          <div style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "hub_backtest_title")}</span>
              <button
                type="button"
                className="btn btn-primary"
                style={{ fontSize: 11.5, padding: "6px 12px" }}
                disabled={Boolean(realBacktest?.running)}
                onClick={() =>
                  void apiClient
                    .runRealBacktest()
                    .then((r) => {
                      onNotify(`${isFa ? "بکتست: " : "Backtest: "}${r.status}`);
                      window.setTimeout(loadAll, 2500);
                    })
                    .catch((e) => onNotify(String(e)))
                }
              >
                {realBacktest?.running ? t(lang, "hub_running") : t(lang, "hub_run_backtest")}
              </button>
            </div>
            {bt?.combined ? (
              <>
                <div style={{ fontSize: 11.5, color: "var(--text-2)", marginBottom: 8 }} className="ltr-val">
                  {bt.date_from} → {bt.date_to} · WR {bt.combined.win_rate_pct}% · PF {bt.combined.profit_factor} · DD {bt.max_dd_pct}%
                </div>
                {Array.isArray(bt.equity_curve) && bt.equity_curve.length >= 2 && (
                  <svg viewBox="0 0 300 48" style={{ width: "100%", height: 48, display: "block" }}>
                    {(() => {
                      const vals = bt.equity_curve.map((p) => p.equity);
                      const mn = Math.min(...vals);
                      const mx = Math.max(...vals);
                      const span = Math.max(0.01, mx - mn);
                      const pts = vals
                        .map((v, i) => `${((i / (vals.length - 1)) * 296 + 2).toFixed(1)},${(44 - ((v - mn) / span) * 40).toFixed(1)}`)
                        .join(" ");
                      return <polyline fill="none" stroke="var(--bull)" strokeWidth="2.2" points={pts} />;
                    })()}
                  </svg>
                )}
              </>
            ) : (
              <div style={{ fontSize: 12, color: "var(--text-3)" }}>
                {isFa ? "برای مشاهده گزارش کامل روی «اجرای بکتست واقعی» بزنید." : "Tap Run Real Test to simulate on Dukascopy data."}
              </div>
            )}
          </div>
        </div>
      </details>

      {/* House-Money Vault Accordion */}
      {houseMoney && (
        <details className="ux-accordion perf-region">
          <summary>
            💰 {t(lang, "hub_house_money")}
            <span className={`pill ltr-val ${houseMoney.brake_active ? "pill-bear" : "pill-accent"}`} style={{ marginInlineStart: "auto" }}>
              {Number(houseMoney.lots ?? 0).toFixed(2)} LOT
            </span>
          </summary>
          <div className="ux-accordion-body">
            <div className="kpi-strip" style={{ marginBottom: 8 }}>
              <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: 10 }}>
                <div className="kpi-label">{isFa ? "کف سرمایه قفل‌شده" : "Locked Floor"}</div>
                <div className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800 }}>
                  ${Number(houseMoney.principal_floor_usd ?? 0).toFixed(2)}
                </div>
              </div>
              <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: 10 }}>
                <div className="kpi-label">{isFa ? "حاشیه سود آزاد" : "Free Cushion"}</div>
                <div className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800, color: Number(houseMoney.free_cushion_usd ?? 0) > 0 ? "#34d399" : "var(--text-1)" }}>
                  ${Number(houseMoney.free_cushion_usd ?? 0).toFixed(2)}
                </div>
              </div>
            </div>
            <div style={{ fontSize: 12, color: "var(--text-2)" }}>{houseMoney.reason}</div>
          </div>
        </details>
      )}

      {/* MTF + Macro Accordion */}
      <details className="ux-accordion perf-region">
        <summary>
          🧭 {t(lang, "hub_mtf")} &amp; {isFa ? "تقویم اقتصادی" : "Macro Calendar"}
          {newsBlocked ? <span className="pill pill-bear" style={{ marginInlineStart: "auto" }}>{t(lang, "hub_news_blocked")}</span> : null}
        </summary>
        <div className="ux-accordion-body">
          {macro?.snapshot && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, marginBottom: 12, paddingBottom: 10, borderBottom: "1px solid var(--border)" }}>
              <div>
                <div className="kpi-label">{t(lang, "hub_macro_bias")}</div>
                <div className="tabular-nums ltr-val" style={{ fontSize: 15, fontWeight: 800, color: Number(macro.snapshot.macro_score ?? 0) >= 0 ? "#34d399" : "#fb7185" }}>
                  {Number(macro.snapshot.macro_score ?? 0) >= 0 ? "+" : ""}{Number(macro.snapshot.macro_score ?? 0).toFixed(1)}
                </div>
              </div>
              <div>
                <div className="kpi-label">{t(lang, "hub_news_guard")}</div>
                <div style={{ fontSize: 13, fontWeight: 700, color: newsBlocked ? "#fb7185" : "#34d399" }}>
                  {newsBlocked ? t(lang, "hub_news_blocked") : t(lang, "hub_news_clear")}
                </div>
              </div>
              <div>
                <div className="kpi-label">{t(lang, "hub_next_tier1")}</div>
                <div style={{ fontSize: 13, fontWeight: 700 }}>
                  {minsToTier1 !== null ? `${minsToTier1}m` : t(lang, "hub_none_soon")}
                </div>
              </div>
            </div>
          )}

          <div className="section-label">{t(lang, "hub_mtf")}</div>
          {mtfRows.map((r, idx) => (
            <div
              key={r.tf}
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                padding: "7px 0",
                borderBottom: idx < mtfRows.length - 1 ? "1px solid var(--border)" : "none",
                fontSize: 12.5,
              }}
            >
              <strong className="ltr-val" style={{ width: 42 }}>{r.tf}</strong>
              <span className={`pill ${r.trend === 1 ? "pill-bull" : r.trend === -1 ? "pill-bear" : ""}`}>
                {r.status === "READY" ? (r.trend === 1 ? t(lang, "hm_bull") : r.trend === -1 ? t(lang, "hm_bear") : t(lang, "hm_range")) : r.status}
              </span>
              <span className="tabular-nums ltr-val" style={{ color: "var(--text-2)", fontSize: 11.5 }}>
                {r.ema_dist_pct !== null ? `EMA ${r.ema_dist_pct >= 0 ? "+" : ""}${r.ema_dist_pct}%` : "—"}
              </span>
              <span className="tabular-nums ltr-val" style={{ color: "var(--text-3)", fontSize: 11.5 }}>
                {r.atr !== null ? `ATR ${r.atr}` : ""}
              </span>
            </div>
          ))}

          <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
            <div className="section-label">{t(lang, "hub_calendar")}</div>
            {events.length === 0 ? (
              <div style={{ color: "var(--text-3)", fontSize: 12 }}>{t(lang, "hub_no_events")}</div>
            ) : (
              events.map((ev, idx) => (
                <div
                  key={idx}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "7px 0",
                    borderBottom: idx < events.length - 1 ? "1px solid var(--border)" : "none",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 12.5 }}>{String(ev.name ?? "")}</div>
                    <div style={{ fontSize: 11, color: "var(--text-3)" }}>
                      {String(ev.currency ?? "USD")} · Tier {String(ev.tier ?? "")} ·{" "}
                      <span className="ltr-val">{formatLocalTime(Number(ev.release_at_utc ?? 0), lang)}</span>
                    </div>
                  </div>
                  <span className={`pill ${String(ev.impact).toUpperCase() === "HIGH" ? "pill-bear" : "pill-warn"}`}>
                    {String(ev.impact ?? "MED")}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      </details>

      {/* System Diagnostics & Graduation Gate Accordion */}
      <details className="ux-accordion perf-region">
        <summary>
          ⚙️ {t(lang, "hub_more_details")}
          {readiness && (
            <span className={`pill ltr-val ${readiness.ready_for_micro_live ? "pill-bull" : "pill-warn"}`} style={{ marginInlineStart: "auto" }}>
              {readiness.passed_count}/{readiness.total_gates}
            </span>
          )}
        </summary>
        <div className="ux-accordion-body">
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginBottom: 12, fontSize: 12.5 }}>
            <div>
              <div className="kpi-label">{t(lang, "hub_feed")}</div>
              <div style={{ fontWeight: 700 }}>{String(status.feed_source ?? "OFFLINE")} · {wsConnected ? "WS OK" : "WS…"}</div>
            </div>
            <div>
              <div className="kpi-label">{t(lang, "hub_reconciled_gate")}</div>
              <div style={{ fontWeight: 700 }}>{status.reconciled ? t(lang, "yes") : t(lang, "no")} · {status.trading_enabled ? t(lang, "open_state") : t(lang, "locked_state")}</div>
            </div>
            <div>
              <div className="kpi-label">{t(lang, "hub_oauth_token")}</div>
              <div className="ltr-val" style={{ fontWeight: 700 }}>
                {status.oauth_days_remaining !== null && status.oauth_days_remaining !== undefined
                  ? `${status.oauth_days_remaining}d`
                  : t(lang, "hub_not_authorized")}
              </div>
            </div>
            <div>
              <div className="kpi-label">{isFa ? "حافظه سرور (RAM)" : "VPS RAM"}</div>
              <div className="tabular-nums ltr-val" style={{ fontWeight: 700 }}>{deepHealth ? `${deepHealth.rss_mb} MB` : "—"}</div>
            </div>
          </div>

          {audit && (
            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 10, marginBottom: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "hub_audit")}</span>
                <span className={`pill ${audit.ok ? "pill-bull" : "pill-bear"}`}>
                  {audit.ok ? (isFa ? "دفتر سالم" : "LEDGER OK") : `ORPHANS: ${audit.orphan_count}`}
                </span>
              </div>
              <div style={{ fontSize: 12, color: "var(--text-2)" }} className="tabular-nums ltr-val">
                MAE {sessionStats ? Number(sessionStats.avg_mae_r ?? 0).toFixed(2) : "0.00"}R · MFE {sessionStats ? Number(sessionStats.avg_mfe_r ?? 0).toFixed(2) : "0.00"}R · Slip {sessionStats ? Number(sessionStats.avg_slippage_pts ?? 0).toFixed(2) : "0.00"} · {audit.total_executions} execs
              </div>
            </div>
          )}

          {readiness && (
            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 10, marginBottom: 12 }}>
              <div className="section-label">{t(lang, "hub_graduation")} ({readiness.passed_count}/{readiness.total_gates})</div>
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {readiness.gates.map((g) => (
                  <div key={g.id} style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
                    <span style={{ color: g.passed ? "#34d399" : "var(--text-2)" }}>
                      {g.passed ? "✓" : "○"} {g.label}
                    </span>
                    <span className="ltr-val" style={{ color: "var(--text-3)", fontSize: 11 }}>{g.detail}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
            <div className="section-label">{t(lang, "hub_recent_trades")}</div>
            {journal.length === 0 ? (
              <div style={{ color: "var(--text-3)", fontSize: 12 }}>{t(lang, "hub_no_trades")}</div>
            ) : (
              journal.map((tr, idx) => (
                <div
                  key={idx}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    padding: "7px 0",
                    borderBottom: idx < journal.length - 1 ? "1px solid var(--border)" : "none",
                    fontSize: 12.5,
                  }}
                >
                  <span>
                    <b>{String(tr.symbol || tr.direction)}</b> · {String(tr.setup)}
                    {typeof tr.exec_ts_ms === "number" && tr.exec_ts_ms > 0 && (
                      <span className="ltr-val" style={{ color: "var(--text-3)", fontSize: 10.5, marginInlineStart: 6 }}>
                        {formatLocalTime(tr.exec_ts_ms, lang)}
                      </span>
                    )}
                  </span>
                  <span className="tabular-nums ltr-val" style={{ color: Number(tr.net_pl ?? 0) >= 0 ? "#34d399" : "#fb7185", fontWeight: 700 }}>
                    ${Number(tr.net_pl ?? 0).toFixed(2)}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      </details>

      {/* Security, Devices & Updates */}
      {showSecurityCard && (
        <div className="card" style={{ marginTop: 12 }}>
          <div className="section-label">{isFa ? "امنیت، دستگاه‌های فعال و آپدیت" : "Security, Devices & Updates"}</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {showBiometricOption && onToggleBiometric && (
              <button
                type="button"
                className={`deck-tile ${biometricEnabled ? "on-accent" : ""}`}
                style={{ width: "100%", flexDirection: "row", justifyContent: "space-between", alignItems: "center", minBlockSize: 50 }}
                onClick={() => onToggleBiometric(!biometricEnabled)}
              >
                <span className="deck-tile-title">
                  {isFa ? "قفل اثر انگشت / رمز گوشی (۵ دقیقه)" : "Biometric / Passcode Lock (5m)"}
                </span>
                <span style={{ fontSize: 11.5, fontWeight: 800, color: biometricEnabled ? "#60a5fa" : "var(--text-3)" }}>
                  {biometricEnabled ? t(lang, "on") : t(lang, "off")}
                </span>
              </button>
            )}

            {pureNative && (
              <button
                type="button"
                className={`deck-tile ${nativeAlerts ? "on-accent" : ""}`}
                style={{ width: "100%", flexDirection: "row", justifyContent: "space-between", alignItems: "center", minBlockSize: 50 }}
                onClick={() => {
                  const next = !nativeAlerts;
                  if (setNativeAlertsEnabled(next)) {
                    setNativeAlerts(next);
                    onNotify(
                      isFa
                        ? next ? "هشدار زنده اندروید فعال شد" : "هشدار زنده اندروید غیرفعال شد"
                        : next ? "Native live alerts enabled" : "Native live alerts disabled",
                    );
                  }
                }}
              >
                <span className="deck-tile-title">
                  {isFa ? "هشدار زنده اندروید (پس‌زمینه)" : "Android Live Alerts"}
                </span>
                <span style={{ fontSize: 11.5, fontWeight: 800, color: nativeAlerts ? "#60a5fa" : "var(--text-3)" }}>
                  {nativeAlerts ? t(lang, "on") : t(lang, "off")}
                </span>
              </button>
            )}

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, background: "var(--bg-2)", borderRadius: 10, padding: "10px 12px", fontSize: 12 }}>
              <div>
                <div style={{ fontWeight: 700 }}>
                  {isFa ? `نسخه فعلی اپ: v${appVer.versionName}` : `App Version: v${appVer.versionName}`}
                </div>
                {apkChecked && latestApk && (
                  <div style={{ fontSize: 11, color: latestApk.version_code > appVer.versionCode ? "#fbbf24" : "#34d399" }}>
                    {latestApk.version_code > appVer.versionCode
                      ? isFa ? `نسخه جدید موجود است: v${latestApk.version_name}` : `Update available: v${latestApk.version_name}`
                      : isFa ? "به‌روز هستید ✓" : "Up to date ✓"}
                  </div>
                )}
              </div>
              {apkChecked && latestApk && latestApk.version_code > appVer.versionCode ? (
                pureNative ? (
                  <button
                    type="button"
                    className="pill pill-accent"
                    style={{ cursor: "pointer" }}
                    onClick={() => {
                      const file = latestApk.filename || "zyphron-trader-latest.apk";
                      const url = `${window.location.origin}/downloads/${encodeURIComponent(file)}`;
                      startNativeInAppUpdate(url, latestApk.sha256 || "", latestApk.version_name);
                    }}
                  >
                    {isFa ? "دانلود و نصب" : "Install"}
                  </button>
                ) : (
                  <a href="/download" className="pill pill-accent" style={{ textDecoration: "none" }}>
                    {isFa ? "دانلود" : "Download"}
                  </a>
                )
              ) : (
                <button
                  type="button"
                  className="pill"
                  style={{ cursor: "pointer" }}
                  onClick={() => {
                    if (pureNative) triggerNativeUpdateCheck();
                    void apiClient.checkLatestApk().then((info) => {
                      setApkChecked(true);
                      setLatestApk(
                        info
                          ? { version_name: info.version_name, version_code: info.version_code, filename: info.filename, sha256: info.sha256 }
                          : null,
                      );
                      if (!info) onNotify(isFa ? "بررسی آپدیت در دسترس نیست." : "Update check unavailable.");
                    });
                  }}
                >
                  {isFa ? "بررسی آپدیت" : "Check Update"}
                </button>
              )}
            </div>

            <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <span style={{ fontSize: 12, fontWeight: 700, color: "var(--text-2)" }}>
                  {isFa ? `دستگاه‌های فعال (${activeSessions.length})` : `Active Devices (${activeSessions.length})`}
                </span>
                {activeSessions.length > 1 && (
                  <button
                    type="button"
                    style={{ fontSize: 11, color: "#fb7185", fontWeight: 600 }}
                    onClick={() =>
                      void apiClient.revokeAllSessions().then((r) => {
                        setActiveSessions([]);
                        onNotify(isFa ? `${r.revoked_count} نشست لغو شد` : `Revoked ${r.revoked_count} sessions`);
                      }).catch((e) => onNotify(String(e)))
                    }
                  >
                    {isFa ? "لغو همه" : "Revoke All"}
                  </button>
                )}
              </div>
              {activeSessions.length === 0 ? (
                <div style={{ fontSize: 11.5, color: "var(--text-3)" }}>
                  {isFa ? "نشست ذخیره‌شده‌ای یافت نشد." : "No saved device sessions."}
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  {activeSessions.slice(0, 6).map((s) => (
                    <div key={s.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, fontSize: 12 }}>
                      <div style={{ minWidth: 0 }}>
                        <div style={{ fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {s.device_label || s.client_type}
                        </div>
                        <div className="ltr-val" style={{ fontSize: 10.5, color: "var(--text-3)" }}>
                          {s.client_type.toUpperCase()} · {formatLocalTime(s.last_used_utc, lang)}
                        </div>
                      </div>
                      <button
                        type="button"
                        className="pill pill-bear"
                        style={{ cursor: "pointer", flexShrink: 0 }}
                        onClick={() =>
                          void apiClient.revokeSession(s.id).then(() => {
                            setActiveSessions((prev) => prev.filter((x) => x.id !== s.id));
                            onNotify(isFa ? "دستگاه لغو دسترسی شد" : "Session revoked");
                          }).catch((e) => onNotify(String(e)))
                        }
                      >
                        {isFa ? "لغو" : "Revoke"}
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {onLogout && (
              <button
                type="button"
                className="btn"
                style={{ width: "100%", borderColor: "var(--bear)", color: "#fda4af", minBlockSize: 44, fontWeight: 700 }}
                onClick={onLogout}
              >
                {isFa ? "خروج از حساب کاربری" : "Sign Out"}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Legal & FAQ Accordion */}
      <details className="ux-accordion" style={{ marginTop: 12 }}>
        <summary>
          {isFa ? "⚖️ افشای ریسک، قوانین و سوالات متداول" : "⚖️ Risk Disclosure, Terms & FAQ"}
        </summary>
        <div className="ux-accordion-body" style={{ fontSize: 12, color: "var(--text-2)", lineHeight: 1.65, display: "flex", flexDirection: "column", gap: 6 }}>
          <div>
            <strong style={{ color: "var(--warn)" }}>{isFa ? "هشدار ریسک:" : "Risk Warning:"}</strong>{" "}
            {isFa
              ? "معاملات با اهرم در طلا، فارکس و رمزارز دارای ریسک بالای زیان است. بکتست و آمار گذشته تضمینی برای سود آینده نیست."
              : "Leveraged trading carries a high risk of loss. Backtests do not guarantee future profits."}
          </div>
          <div>
            <strong style={{ color: "var(--text-1)" }}>{isFa ? "امنیت و حریم خصوصی:" : "Privacy & Security:"}</strong>{" "}
            {isFa
              ? "کلیدها و توکن‌های بروکر رمزنگاری‌شده ذخیره می‌شوند. مسئولیت تصمیم‌های معاملاتی بر عهده کاربر است."
              : "Broker credentials are encrypted at rest. Users are responsible for all trading decisions."}
          </div>
        </div>
      </details>

      {/* Accessible Native Dialogs (No window.prompt / window.confirm) */}
      <ConfirmDialog
        open={killDialogOpen}
        lang={lang}
        variant="danger"
        title={isFa ? "توقف اضطراری و بستن همه معاملات؟" : "Emergency Flatten All Positions?"}
        description={
          isFa
            ? `این عملیات تمام ${openCnt} پوزیشن باز را فوراً با قیمت بازار می‌بندد و معامله خودکار را متوقف می‌کند.`
            : `This immediately closes all ${openCnt} open positions at market and halts trading.`
        }
        confirmLabel={isFa ? "بله، همه را ببند" : "Yes, Flatten All"}
        onClose={() => setKillDialogOpen(false)}
        onConfirm={() => {
          setKillDialogOpen(false);
          void apiClient
            .flattenAll()
            .then((res) => {
              onNotify(isFa ? `همه پوزیشن‌ها بسته شدند (${res.closed})` : `FLATTEN_ALL executed (closed=${res.closed})`);
              loadAll();
            })
            .catch((e) => onNotify(String(e)));
        }}
      />

      <ConfirmDialog
        open={unlockDialogOpen}
        lang={lang}
        variant="primary"
        title={isFa ? "باز کردن قفل Prop-Guard" : "Unlock Prop-Guard"}
        description={isFa ? "دلیل آزادسازی قفل را ثبت کنید تا در لاگ ممیزی ذخیره شود." : "Record an audit reason for unlocking Prop-Guard."}
        inputLabel={isFa ? "دلیل (حداقل ۳ کاراکتر)" : "Reason (min 3 chars)"}
        inputDefault="Manual review in Zyphron Hub"
        inputMinLength={3}
        checkboxLabel={isMaxDdLock ? (isFa ? "بازنشانی سقف اکوئیتی (Peak Equity Reset)" : "Reset peak equity baseline") : undefined}
        confirmLabel={isFa ? "آزادسازی قفل" : "Unlock"}
        onClose={() => setUnlockDialogOpen(false)}
        onConfirm={({ inputValue, checked }) => {
          setUnlockDialogOpen(false);
          void apiClient
            .unlockPropGuard(inputValue, checked)
            .then(() => {
              onNotify(t(lang, "hub_prop_unlock"));
              loadAll();
            })
            .catch((e) => onNotify(String(e)));
        }}
      />
    </div>
  );
}
