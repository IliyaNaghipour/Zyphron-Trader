import { useEffect, useState } from "react";
import { apiClient, type DeepHealthResponse, type MacroSnapshotResponse, type ReadinessResponse, type StatusResponse } from "../api/client";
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

export function HubScreen({
  lang = "fa",
  onChangeLang,
  wsConnected = false,
  onNotify,
  onGoBrokers,
  onGoWatchlist,
  showSecurityCard = false,
  showBiometricOption = false,
  biometricEnabled = false,
  onToggleBiometric,
  onLogout,
}: {
  lang?: AppLanguage;
  onChangeLang?: (l: AppLanguage) => void;
  wsConnected?: boolean;
  onNotify: (msg: string) => void;
  onGoBrokers?: () => void;
  onGoWatchlist?: () => void;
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
  const [houseMoney, setHouseMoney] = useState<Awaited<ReturnType<typeof apiClient.getHouseMoney>> | null>(null);
  const [realBacktest, setRealBacktest] = useState<Awaited<ReturnType<typeof apiClient.getRealBacktestReport>> | null>(null);
  const [eqCurve, setEqCurve] = useState<{ ts_utc: number; equity: number }[]>([]);
  const [attribution, setAttribution] = useState<{ tag: string; trades: number; wins: number; net_profit: number }[]>([]);
  const [sessionStats, setSessionStats] = useState<Awaited<ReturnType<typeof apiClient.getSessionAnalytics>> | null>(null);
  const [audit, setAudit] = useState<Awaited<ReturnType<typeof apiClient.getReconciliationAudit>> | null>(null);
  const [authInfo, setAuthInfo] = useState<{ configured: boolean; authorize_url: string | null; oauth_days_remaining: number | null } | null>(null);
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [deepHealth, setDeepHealth] = useState<DeepHealthResponse | null>(null);
  const [confirmKill, setConfirmKill] = useState(false);
  const [error, setError] = useState<string | null>(null);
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

  const loadAll = () => {
    setError(null);
    void apiClient
      .getStatus()
      .then((st) => {
        setStatus(st);
        if (st.role === "admin") {
          void apiClient.getCtraderAuthUrl().then(setAuthInfo).catch(() => {});
          void apiClient.getReadiness().then(setReadiness).catch(() => {});
        } else {
          setAuthInfo(null);
          setReadiness(null);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
    void apiClient.getMacro().then(setMacro).catch(() => {});
    void apiClient.getPropGuard().then(setPropGuard).catch(() => {});
    void apiClient.getHouseMoney().then(setHouseMoney).catch(() => {});
    void apiClient.getRealBacktestReport().then(setRealBacktest).catch(() => {});
    void apiClient.getEquityCurve().then((r) => setEqCurve(r.snapshots)).catch(() => {});
    void apiClient.getAttribution().then((r) => setAttribution(r.attribution)).catch(() => {});
    void apiClient.getSessionAnalytics().then(setSessionStats).catch(() => {});
    void apiClient.getReconciliationAudit().then(setAudit).catch(() => {});
    void apiClient.getStats().then(setStats).catch(() => {});
    void apiClient.getMtf().then((r) => setMtfRows(r.rows)).catch(() => {});
    void apiClient.getJournal().then((r) => setJournal(r.trades.slice(0, 8))).catch(() => {});
    void apiClient.getCalendar().then((r) => setEvents(r.events.slice(0, 10))).catch(() => {});
    void apiClient.getDeepHealth().then(setDeepHealth).catch(() => {});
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

  const handleKillSwitch = async () => {
    if (!confirmKill) {
      setConfirmKill(true);
      window.setTimeout(() => setConfirmKill(false), 5000);
      return;
    }
    setConfirmKill(false);
    try {
      const res = await apiClient.flattenAll();
      onNotify(
        lang === "fa"
          ? `همه پوزیشن‌ها بسته شدند (${res.closed})`
          : `FLATTEN_ALL executed (closed=${res.closed})`,
      );
      loadAll();
    } catch (err) {
      onNotify(String(err));
    }
  };

  const netPl = Number(stats.net_profit ?? 0);
  const bt = realBacktest?.report?.status === "COMPLETED" ? realBacktest.report : null;
  const totalTrades = Number(stats.total_trades ?? 0);
  const showOnboarding = !hideOnboarding && (!status.broker_connected || totalTrades === 0);

  const dismissOnboarding = () => {
    setHideOnboarding(true);
    try {
      window.localStorage.setItem("pip_hide_onboarding_v1", "1");
    } catch {
      // ignore storage errors
    }
  };

  return (
    <div className="screen-scroll">
      {/* Clean Header */}
      <div className="screen-header">
        <span className="screen-title">{t(lang, "hub_title")}</span>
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
        <div className="card" style={{ marginBottom: 12, borderColor: "var(--bear)", color: "#fb7185", fontSize: 13 }}>
          {error}
        </div>
      )}

      {/* 1. First-Run Onboarding Checklist (only until broker connected + first trade, or dismissed) */}
      {showOnboarding && (
        <div className="card" style={{ marginBottom: 12, borderColor: "var(--accent)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <span className="section-label" style={{ marginBottom: 0, color: "#60a5fa" }}>
              {lang === "fa" ? "راهنمای شروع سریع" : "Quick-Start Checklist"}
            </span>
            <button
              type="button"
              style={{ fontSize: 11, color: "var(--text-3)" }}
              onClick={dismissOnboarding}
            >
              {lang === "fa" ? "بستن" : "Dismiss"}
            </button>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: 12.5 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ color: status.broker_connected ? "#34d399" : "var(--text-1)" }}>
                {status.broker_connected ? "✓" : "1."} {lang === "fa" ? "اتصال حساب بروکر (DEMO/LIVE)" : "Connect broker account (DEMO/LIVE)"}
              </span>
              {!status.broker_connected && onGoBrokers && (
                <button type="button" className="pill pill-accent" onClick={onGoBrokers}>
                  {lang === "fa" ? "اتصال" : "Connect"}
                </button>
              )}
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ color: wsConnected && ctrl.auto_be !== false ? "#34d399" : "var(--text-1)" }}>
                {wsConnected && ctrl.auto_be !== false ? "✓" : "2."} {lang === "fa" ? "بررسی فید زنده و ریسک‌فری خودکار" : "Verify live feed & Auto-BE"}
              </span>
              <span className="ltr-val" style={{ fontSize: 11, color: "var(--text-3)" }}>
                {wsConnected ? "WS OK" : "WS…"} · BE {ctrl.auto_be !== false ? "ON" : "OFF"}
              </span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ color: totalTrades > 0 ? "#34d399" : "var(--text-1)" }}>
                {totalTrades > 0 ? "✓" : "3."} {lang === "fa" ? "بررسی نمادها و ثبت اولین معامله دمو" : "Review watchlist & place first demo trade"}
              </span>
              {totalTrades === 0 && onGoWatchlist && (
                <button type="button" className="pill" onClick={onGoWatchlist}>
                  {lang === "fa" ? "بازار" : "Watch"}
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 2. Executive 2x2 KPI Strip — 2-Second Clarity */}
      <div className="kpi-strip">
        <div className="kpi-card">
          <span className="kpi-label">{t(lang, "hub_equity")}</span>
          <span className="kpi-value tabular-nums ltr-val" style={{ color: "#34d399" }}>
            ${Number(status.equity ?? 0).toFixed(2)}
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">{t(lang, "hub_net_pl")}</span>
          <span className="kpi-value tabular-nums ltr-val" style={{ color: netPl >= 0 ? "#34d399" : "#fb7185" }}>
            {netPl >= 0 ? "+" : ""}${netPl.toFixed(2)}
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">{t(lang, "hub_broker_conn")}</span>
          <span className="kpi-value" style={{ fontSize: 13.5, color: status.broker_connected ? "#34d399" : "#fbbf24" }}>
            {status.broker_connected
              ? `● ${lang === "fa" ? "متصل" : "Connected"}`
              : `○ ${t(lang, "standby")}`}{" "}
            · {String(status.env || "DEMO").toUpperCase()} · {wsConnected ? "WS" : "…"}
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">{t(lang, "hub_anti_hedge")}</span>
          <span className="kpi-value" style={{ fontSize: 13.5, color: "#60a5fa" }}>
            🛡️ {t(lang, "hub_anti_hedge_active")}
          </span>
        </div>
      </div>

      {/* 2. Large Thumb-Friendly Execution Controls */}
      <div className="card" style={{ marginBottom: 12 }}>
        <div className="section-label">{t(lang, "hub_controls")}</div>
        <div className="control-grid" style={{ marginBottom: 8 }}>
          <button
            type="button"
            className={`control-tile ${ctrl.auto_trade ? "on-bull" : ""}`}
            onClick={() => void apiClient.toggleAutoTrade().then(() => { onNotify(t(lang, "hub_auto_trade")); loadAll(); })}
          >
            <span className="control-tile-title">{t(lang, "hub_auto_trade")}</span>
            <span className="control-tile-state" style={{ color: ctrl.auto_trade ? "#34d399" : "var(--text-3)" }}>
              {ctrl.auto_trade ? `● ${t(lang, "on")}` : `○ ${t(lang, "off")}`}
            </span>
          </button>
          <button
            type="button"
            className={`control-tile ${ctrl.scalp_trade !== false ? "on-bull" : ""}`}
            onClick={() => void apiClient.toggleScalpTrade().then(() => { onNotify(t(lang, "hub_scalp")); loadAll(); })}
          >
            <span className="control-tile-title">{t(lang, "hub_scalp")}</span>
            <span className="control-tile-state" style={{ color: ctrl.scalp_trade !== false ? "#34d399" : "var(--text-3)" }}>
              {ctrl.scalp_trade !== false ? `● ${t(lang, "on")}` : `○ ${t(lang, "off")}`}
            </span>
          </button>
          <button
            type="button"
            className={`control-tile ${ctrl.auto_be !== false ? "on-accent" : ""}`}
            onClick={() => void apiClient.toggleAutoBe().then(() => { onNotify(t(lang, "hub_auto_be")); loadAll(); })}
          >
            <span className="control-tile-title">{t(lang, "hub_auto_be")}</span>
            <span className="control-tile-state" style={{ color: ctrl.auto_be !== false ? "#60a5fa" : "var(--text-3)" }}>
              {ctrl.auto_be !== false ? `● ${t(lang, "on")}` : `○ ${t(lang, "off")}`}
            </span>
          </button>
          <button
            type="button"
            className={`control-tile ${ctrl.paused ? "on-bear" : ""}`}
            onClick={() => void apiClient.togglePause().then(() => { onNotify(t(lang, "hub_controls")); loadAll(); })}
          >
            <span className="control-tile-title">{ctrl.paused ? t(lang, "hub_entries_paused") : t(lang, "hub_entries_active")}</span>
            <span className="control-tile-state" style={{ color: ctrl.paused ? "#fb7185" : "#34d399" }}>
              {ctrl.paused ? "⏸" : "▶"}
            </span>
          </button>
        </div>
        <div className="control-grid">
          <button
            type="button"
            className={`btn ${ctrl.shadow ? "btn-primary" : ""}`}
            style={{ fontSize: 12 }}
            onClick={() => void apiClient.toggleShadow().then(() => { onNotify(t(lang, "hub_controls")); loadAll(); })}
          >
            {ctrl.shadow ? t(lang, "hub_shadow_on") : t(lang, "hub_shadow_off")}
          </button>
          <button
            type="button"
            className={`btn ${ctrl.trailing_sl ? "btn-primary" : ""}`}
            style={{ fontSize: 12 }}
            onClick={() => void apiClient.toggleTrailing().then(() => { onNotify(t(lang, "hub_trailing")); loadAll(); })}
          >
            {t(lang, "hub_trailing")}: {ctrl.trailing_sl ? t(lang, "on") : t(lang, "off")}
          </button>
        </div>
      </div>

      {/* 3. Quick Broker Action + Emergency Kill Switch */}
      <div style={{ display: "grid", gridTemplateColumns: onGoBrokers ? "1fr 1fr" : "1fr", gap: 8, marginBottom: 14 }}>
        {onGoBrokers && (
          <button type="button" className="btn btn-primary btn-lg" onClick={onGoBrokers}>
            {t(lang, "hub_connect_broker")}
          </button>
        )}
        <button
          type="button"
          className="btn btn-bear btn-lg"
          onClick={() => void handleKillSwitch()}
        >
          <ShieldAlertIcon size={16} />
          <span>{confirmKill ? t(lang, "hub_kill_confirm") : (lang === "fa" ? "توقف اضطراری" : "Kill Switch")}</span>
        </button>
      </div>

      {/* 4. Clean Native Collapsible Accordions (Progressive Disclosure) */}
      <details className="ux-accordion">
        <summary>
          📊 {lang === "fa" ? "بکتست ۶ ساله و عملکرد واقعی" : "6-Year Backtest & Performance"}
          {bt?.combined && (
            <span className="pill pill-bull ltr-val" style={{ marginInlineStart: "auto", fontSize: 11 }}>
              PF {bt.combined.profit_factor}
            </span>
          )}
        </summary>
        <div className="ux-accordion-body">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 10 }}>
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
                    onNotify(`${lang === "fa" ? "بکتست: " : "Backtest: "}${r.status}`);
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
                {bt.date_from} → {bt.date_to} · {bt.trading_weekdays}d · Cost ${bt.spread_commission_usd}
              </div>
              {bt.anti_hedge_audit && (
                <div
                  style={{
                    background: "rgba(16,185,129,0.09)",
                    border: "1px solid rgba(16,185,129,0.35)",
                    borderRadius: 8,
                    padding: "8px 10px",
                    marginBottom: 10,
                    fontSize: 12,
                  }}
                >
                  <div style={{ fontWeight: 700, color: "#34d399", marginBottom: 4 }}>🛡️ {t(lang, "hub_before_after")}</div>
                  <div className="tabular-nums ltr-val">
                    PF {bt.anti_hedge_audit.before_pf} → <b style={{ color: "#34d399" }}>{bt.anti_hedge_audit.after_pf}</b>
                    {" · "}DD {bt.anti_hedge_audit.before_max_dd_pct}% → <b style={{ color: "#34d399" }}>{bt.anti_hedge_audit.after_max_dd_pct}%</b>
                  </div>
                </div>
              )}
              <div className="kpi-strip" style={{ marginBottom: 8 }}>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: 10 }}>
                  <div className="kpi-label">{t(lang, "hub_wr_pf")}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800 }}>
                    {bt.combined.win_rate_pct}% · PF {bt.combined.profit_factor}
                  </div>
                </div>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: 10 }}>
                  <div className="kpi-label">{t(lang, "hub_max_dd")}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800, color: "#fb7185" }}>
                    {bt.max_dd_pct}%
                  </div>
                </div>
              </div>
              {Array.isArray(bt.equity_curve) && bt.equity_curve.length >= 2 && (
                <svg viewBox="0 0 300 50" style={{ width: "100%", height: 50, display: "block", marginBottom: 10 }}>
                  {(() => {
                    const vals = bt.equity_curve.map((p) => p.equity);
                    const mn = Math.min(...vals);
                    const mx = Math.max(...vals);
                    const span = Math.max(0.01, mx - mn);
                    const pts = vals
                      .map((v, i) => `${((i / (vals.length - 1)) * 296 + 2).toFixed(1)},${(46 - ((v - mn) / span) * 42).toFixed(1)}`)
                      .join(" ");
                    return <polyline fill="none" stroke="var(--bull)" strokeWidth="2.2" points={pts} />;
                  })()}
                </svg>
              )}
            </>
          ) : (
            <div style={{ fontSize: 12.5, color: "var(--text-3)", marginBottom: 10 }}>
              {lang === "fa" ? "برای مشاهده گزارش کامل روی «اجرای بکتست واقعی» بزنید." : "Tap Run Real Test to simulate on Dukascopy data."}
            </div>
          )}

          {/* Ledger Summary + Export CSV */}
          <div style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "hub_ledger")}</span>
              <button
                type="button"
                className="btn"
                style={{ fontSize: 11.5, padding: "5px 10px" }}
                onClick={() => void apiClient.downloadJournalCsv().catch((e) => onNotify(String(e)))}
              >
                {lang === "fa" ? "دانلود CSV" : "Export CSV"}
              </button>
            </div>
            <div className="kpi-strip" style={{ marginBottom: eqCurve.length >= 2 ? 8 : 0 }}>
              <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: 10 }}>
                <div className="kpi-label">{t(lang, "hub_trades")}</div>
                <div className="tabular-nums ltr-val" style={{ fontSize: 15, fontWeight: 800 }}>{String(stats.total_trades ?? 0)}</div>
              </div>
              <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: 10 }}>
                <div className="kpi-label">{t(lang, "hub_wr_pf")}</div>
                <div className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800 }}>
                  {String(stats.win_rate_pct ?? 0)}% · {String(stats.profit_factor ?? "—")}
                </div>
              </div>
            </div>
            {eqCurve.length >= 2 && (
              <svg viewBox="0 0 300 56" style={{ width: "100%", height: 56, display: "block" }}>
                {(() => {
                  const vals = eqCurve.map((p) => p.equity);
                  const mn = Math.min(...vals);
                  const mx = Math.max(...vals);
                  const span = Math.max(0.01, mx - mn);
                  const pts = vals
                    .map((v, i) => `${((i / (vals.length - 1)) * 296 + 2).toFixed(1)},${(52 - ((v - mn) / span) * 46).toFixed(1)}`)
                    .join(" ");
                  return <polyline fill="none" stroke="#60a5fa" strokeWidth="2.2" points={pts} />;
                })()}
              </svg>
            )}
            {attribution.length > 0 && (
              <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 4 }}>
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
          </div>
        </div>
      </details>

      <details className="ux-accordion">
        <summary>
          🧭 {t(lang, "hub_mtf")} &amp; {lang === "fa" ? "اخبار کلان" : "Macro"}
          {macro?.snapshot.news_blocked ? (
            <span className="pill pill-bear" style={{ marginInlineStart: "auto" }}>{t(lang, "hub_news_blocked")}</span>
          ) : null}
        </summary>
        <div className="ux-accordion-body">
          {macro?.snapshot && (
            <div style={{ marginBottom: 12, paddingBottom: 10, borderBottom: "1px solid var(--border)" }}>
              <div className="section-label">{t(lang, "hub_macro")}</div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8 }}>
                <div>
                  <div className="kpi-label">{t(lang, "hub_macro_bias")}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 15, fontWeight: 800, color: Number(macro.snapshot.macro_score ?? 0) >= 0 ? "#34d399" : "#fb7185" }}>
                    {Number(macro.snapshot.macro_score ?? 0) >= 0 ? "+" : ""}{Number(macro.snapshot.macro_score ?? 0).toFixed(1)}
                  </div>
                </div>
                <div>
                  <div className="kpi-label">{t(lang, "hub_news_guard")}</div>
                  <div style={{ fontSize: 13, fontWeight: 700, color: macro.snapshot.news_blocked ? "#fb7185" : "#34d399" }}>
                    {macro.snapshot.news_blocked ? t(lang, "hub_news_blocked") : t(lang, "hub_news_clear")}
                  </div>
                </div>
                <div>
                  <div className="kpi-label">{t(lang, "hub_next_tier1")}</div>
                  <div style={{ fontSize: 13, fontWeight: 700 }}>
                    {macro.snapshot.mins_to_tier1 !== null ? `${macro.snapshot.mins_to_tier1}m` : t(lang, "hub_none_soon")}
                  </div>
                </div>
              </div>
              {macro.snapshot.fed_headlines && macro.snapshot.fed_headlines.length > 0 && (
                <div style={{ marginTop: 8, fontSize: 12, color: "var(--text-2)" }}>
                  {macro.snapshot.fed_headlines[0]}
                </div>
              )}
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
                padding: "8px 0",
                borderBottom: idx < mtfRows.length - 1 ? "1px solid var(--border)" : "none",
                fontSize: 13,
              }}
            >
              <strong className="ltr-val" style={{ width: 42 }}>{r.tf}</strong>
              <span className={`pill ${r.trend === 1 ? "pill-bull" : r.trend === -1 ? "pill-bear" : ""}`}>
                {r.status === "READY" ? (r.trend === 1 ? t(lang, "hm_bull") : r.trend === -1 ? t(lang, "hm_bear") : t(lang, "hm_range")) : r.status}
              </span>
              <span className="tabular-nums ltr-val" style={{ color: "var(--text-2)", fontSize: 12 }}>
                {r.ema_dist_pct !== null ? `EMA ${r.ema_dist_pct >= 0 ? "+" : ""}${r.ema_dist_pct}%` : "—"}
              </span>
              <span className="tabular-nums ltr-val" style={{ color: "var(--text-3)", fontSize: 12 }}>
                {r.atr !== null ? `ATR ${r.atr}` : ""}
              </span>
            </div>
          ))}

          <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
            <div className="section-label">{t(lang, "hub_calendar")}</div>
            {events.length === 0 ? (
              <div style={{ color: "var(--text-3)", fontSize: 12.5 }}>{t(lang, "hub_no_events")}</div>
            ) : (
              events.map((ev, idx) => (
                <div
                  key={idx}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "8px 0",
                    borderBottom: idx < events.length - 1 ? "1px solid var(--border)" : "none",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 12.5 }}>{String(ev.name ?? "")}</div>
                    <div style={{ fontSize: 11, color: "var(--text-3)" }}>
                      {String(ev.currency ?? "USD")} · Tier {String(ev.tier ?? "")}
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

      <details className="ux-accordion">
        <summary>
          🛡️ {t(lang, "hub_prop_guard")} &amp; {lang === "fa" ? "مدیریت سرمایه" : "Capital"}
          {propGuard && (
            <span className={`pill ${propGuard.locked ? "pill-bear" : "pill-bull"}`} style={{ marginInlineStart: "auto" }}>
              {propGuard.locked ? t(lang, "locked_state") : t(lang, "hub_prop_protected")}
            </span>
          )}
        </summary>
        <div className="ux-accordion-body">
          {propGuard && (
            <div style={{ marginBottom: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "hub_prop_guard")}</span>
                {propGuard.locked && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    style={{ fontSize: 11.5, padding: "4px 10px" }}
                    onClick={() => {
                      const isMaxDd = String(propGuard.lock_reason ?? "").toUpperCase().includes("MAX_DD");
                      const promptMsg =
                        lang === "fa"
                          ? "دلیل باز کردن قفل PropGuard را بنویسید (حداقل ۳ کاراکتر):"
                          : "Enter unlock reason for PropGuard (min 3 chars):";
                      const rawReason = window.prompt(promptMsg, "Manual unlock from Zyphron Hub");
                      if (rawReason === null) return;
                      const reason = rawReason.trim();
                      if (reason.length < 3) {
                        onNotify(lang === "fa" ? "دلیل باید حداقل ۳ کاراکتر باشد." : "Reason must be at least 3 characters.");
                        return;
                      }
                      const forcePeakReset = isMaxDd
                        ? window.confirm(
                            lang === "fa"
                              ? "قفل به دلیل MAX_DD است. آیا سقف اکوئیتی (Peak) هم ریست شود؟"
                              : "Locked due to MAX_DD. Reset peak equity as well?",
                          )
                        : false;
                      void apiClient
                        .unlockPropGuard(reason, forcePeakReset)
                        .then(() => {
                          onNotify(t(lang, "hub_prop_unlock"));
                          loadAll();
                        })
                        .catch((e) => onNotify(String(e)));
                    }}
                  >
                    {t(lang, "hub_prop_unlock")}
                  </button>
                )}
              </div>
              <div className="kpi-strip" style={{ marginBottom: 6 }}>
                <div>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11.5, color: "var(--text-2)", marginBottom: 4 }}>
                    <span>{t(lang, "hub_daily_loss")}</span>
                    <span className="ltr-val">{Number(propGuard.daily_loss_pct ?? 0).toFixed(2)}% / {Number(propGuard.max_daily_loss_pct ?? 0)}%</span>
                  </div>
                  <div style={{ height: 7, borderRadius: 4, background: "var(--bg-3)", overflow: "hidden" }}>
                    <div style={{ width: `${Math.min(100, (Number(propGuard.daily_loss_pct ?? 0) / Math.max(0.1, Number(propGuard.max_daily_loss_pct ?? 0))) * 100)}%`, height: "100%", background: "var(--warn)" }} />
                  </div>
                </div>
                <div>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11.5, color: "var(--text-2)", marginBottom: 4 }}>
                    <span>{t(lang, "hub_trailing_dd")}</span>
                    <span className="ltr-val">{Number(propGuard.trailing_dd_pct ?? 0).toFixed(2)}% / {Number(propGuard.max_dd_pct ?? 0)}%</span>
                  </div>
                  <div style={{ height: 7, borderRadius: 4, background: "var(--bg-3)", overflow: "hidden" }}>
                    <div style={{ width: `${Math.min(100, (Number(propGuard.trailing_dd_pct ?? 0) / Math.max(0.1, Number(propGuard.max_dd_pct ?? 0))) * 100)}%`, height: "100%", background: "var(--bear)" }} />
                  </div>
                </div>
              </div>
            </div>
          )}

          {houseMoney && (
            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "hub_house_money")}</span>
                <span className={`pill ltr-val ${houseMoney.brake_active ? "pill-bear" : "pill-accent"}`}>
                  {Number(houseMoney.lots ?? 0).toFixed(2)} LOT
                </span>
              </div>
              <div className="kpi-strip" style={{ marginBottom: 6 }}>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: 10 }}>
                  <div className="kpi-label">{lang === "fa" ? "کف سرمایه قفل‌شده" : "Locked Floor"}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800 }}>${Number(houseMoney.principal_floor_usd ?? 0).toFixed(2)}</div>
                </div>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: 10 }}>
                  <div className="kpi-label">{lang === "fa" ? "حاشیه سود آزاد" : "Free Cushion"}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800, color: Number(houseMoney.free_cushion_usd ?? 0) > 0 ? "#34d399" : "var(--text-1)" }}>
                    ${Number(houseMoney.free_cushion_usd ?? 0).toFixed(2)}
                  </div>
                </div>
              </div>
              <div style={{ fontSize: 12, color: "var(--text-2)" }}>{houseMoney.reason}</div>
            </div>
          )}
        </div>
      </details>

      <details className="ux-accordion">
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
                {status.role === "admin" && authInfo?.oauth_days_remaining !== null && authInfo?.oauth_days_remaining !== undefined
                  ? `${authInfo.oauth_days_remaining}d`
                  : status.oauth_days_remaining !== null && status.oauth_days_remaining !== undefined
                    ? `${status.oauth_days_remaining}d`
                    : t(lang, "hub_not_authorized")}
              </div>
            </div>
            <div>
              <div className="kpi-label">{lang === "fa" ? "حافظه سرور (RAM)" : "VPS RAM"}</div>
              <div className="tabular-nums ltr-val" style={{ fontWeight: 700 }}>{deepHealth ? `${deepHealth.rss_mb} MB` : "—"}</div>
            </div>
          </div>

          {audit && (
            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 10, marginBottom: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "hub_audit")}</span>
                <span className={`pill ${audit.ok ? "pill-bull" : "pill-bear"}`}>
                  {audit.ok ? (lang === "fa" ? "دفتر سالم" : "LEDGER OK") : `ORPHANS: ${audit.orphan_count}`}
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
              <div style={{ color: "var(--text-3)", fontSize: 12.5 }}>{t(lang, "hub_no_trades")}</div>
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
                  <span><b>{String(tr.direction)}</b> · {String(tr.setup)}</span>
                  <span className="tabular-nums ltr-val" style={{ color: Number(tr.net_pl ?? 0) >= 0 ? "#34d399" : "#fb7185", fontWeight: 700 }}>
                    ${String(tr.net_pl ?? 0)}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      </details>

      {showSecurityCard && (
        <div className="card" style={{ marginTop: 12 }}>
          <div className="section-label">{lang === "fa" ? "امنیت، دستگاه‌های فعال و آپدیت" : "Security, Devices & Updates"}</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {showBiometricOption && onToggleBiometric && (
              <button
                type="button"
                className={`control-tile ${biometricEnabled ? "on-accent" : ""}`}
                style={{ width: "100%", flexDirection: "row", justifyContent: "space-between", alignItems: "center", padding: "12px 14px" }}
                onClick={() => onToggleBiometric(!biometricEnabled)}
              >
                <span className="control-tile-title">
                  {lang === "fa" ? "قفل اثر انگشت / رمز گوشی (۵ دقیقه)" : "Biometric / Passcode Lock (5m)"}
                </span>
                <span className="control-tile-state" style={{ color: biometricEnabled ? "#60a5fa" : "var(--text-3)" }}>
                  {biometricEnabled ? `● ${t(lang, "on")}` : `○ ${t(lang, "off")}`}
                </span>
              </button>
            )}

            <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <span style={{ fontSize: 12, fontWeight: 700, color: "var(--text-2)" }}>
                  {lang === "fa" ? `دستگاه‌های فعال (${activeSessions.length})` : `Active Devices (${activeSessions.length})`}
                </span>
                {activeSessions.length > 1 && (
                  <button
                    type="button"
                    style={{ fontSize: 11, color: "#fb7185", fontWeight: 600 }}
                    onClick={() =>
                      void apiClient
                        .revokeAllSessions()
                        .then((r) => {
                          setActiveSessions([]);
                          onNotify(
                            lang === "fa"
                              ? `${r.revoked_count} نشست لغو شد`
                              : `Revoked ${r.revoked_count} sessions`,
                          );
                        })
                        .catch((e) => onNotify(String(e)))
                    }
                  >
                    {lang === "fa" ? "لغو همه" : "Revoke All"}
                  </button>
                )}
              </div>
              {activeSessions.length === 0 ? (
                <div style={{ fontSize: 11.5, color: "var(--text-3)" }}>
                  {lang === "fa" ? "نشست ذخیره‌شده‌ای یافت نشد." : "No saved device sessions."}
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
                          {s.client_type.toUpperCase()} · {new Date(s.last_used_utc * 1000).toISOString().slice(0, 10)}
                        </div>
                      </div>
                      <button
                        type="button"
                        className="pill pill-bear"
                        style={{ cursor: "pointer", flexShrink: 0 }}
                        onClick={() =>
                          void apiClient
                            .revokeSession(s.id)
                            .then(() => {
                              setActiveSessions((prev) => prev.filter((x) => x.id !== s.id));
                              onNotify(lang === "fa" ? "دستگاه لغو دسترسی شد" : "Device session revoked");
                            })
                            .catch((e) => onNotify(String(e)))
                        }
                      >
                        {lang === "fa" ? "لغو" : "Revoke"}
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {pureNative && (
              <button
                type="button"
                className={`control-tile ${nativeAlerts ? "on-accent" : ""}`}
                style={{ width: "100%", flexDirection: "row", justifyContent: "space-between", alignItems: "center", padding: "12px 14px" }}
                onClick={() => {
                  const next = !nativeAlerts;
                  if (setNativeAlertsEnabled(next)) {
                    setNativeAlerts(next);
                    onNotify(
                      lang === "fa"
                        ? next
                          ? "هشدار زنده اندروید فعال شد"
                          : "هشدار زنده اندروید غیرفعال شد"
                        : next
                          ? "Native Android live alerts enabled"
                          : "Native Android live alerts disabled",
                    );
                  }
                }}
              >
                <span className="control-tile-title">
                  {lang === "fa" ? "هشدار زنده اندروید (نوتیفیکیشن پس‌زمینه)" : "Android Live Alerts (Background Push)"}
                </span>
                <span className="control-tile-state" style={{ color: nativeAlerts ? "#60a5fa" : "var(--text-3)" }}>
                  {nativeAlerts ? `● ${t(lang, "on")}` : `○ ${t(lang, "off")}`}
                </span>
              </button>
            )}

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, background: "var(--bg-2)", borderRadius: 10, padding: "9px 12px", fontSize: 12 }}>
              <div>
                <div style={{ fontWeight: 600 }}>
                  {lang === "fa" ? `نسخه فعلی اپ: v${appVer.versionName}` : `App Version: v${appVer.versionName}`}
                </div>
                {apkChecked && latestApk && (
                  <div style={{ fontSize: 11, color: latestApk.version_code > appVer.versionCode ? "#fbbf24" : "#34d399" }}>
                    {latestApk.version_code > appVer.versionCode
                      ? lang === "fa"
                        ? `نسخه جدید موجود است: v${latestApk.version_name}`
                        : `Update available: v${latestApk.version_name}`
                      : lang === "fa"
                        ? "به‌روز هستید ✓"
                        : "Up to date ✓"}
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
                    {lang === "fa" ? "دانلود و نصب" : "Install Update"}
                  </button>
                ) : (
                  <a href="/download" className="pill pill-accent" style={{ textDecoration: "none" }}>
                    {lang === "fa" ? "دانلود" : "Download"}
                  </a>
                )
              ) : (
                <button
                  type="button"
                  className="pill"
                  style={{ cursor: "pointer" }}
                  onClick={() => {
                    if (pureNative) {
                      triggerNativeUpdateCheck();
                    }
                    void apiClient.checkLatestApk().then((info) => {
                      setApkChecked(true);
                      setLatestApk(
                        info
                          ? {
                              version_name: info.version_name,
                              version_code: info.version_code,
                              filename: info.filename,
                              sha256: info.sha256,
                            }
                          : null,
                      );
                      if (!info) {
                        onNotify(lang === "fa" ? "بررسی آپدیت در دسترس نیست." : "Update check unavailable.");
                      }
                    });
                  }}
                >
                  {lang === "fa" ? "بررسی آپدیت" : "Check Update"}
                </button>
              )}
            </div>

            {onLogout && (
              <button
                type="button"
                className="btn"
                style={{ width: "100%", borderColor: "var(--bear)", color: "#fda4af", minBlockSize: 42, fontWeight: 700 }}
                onClick={onLogout}
              >
                {lang === "fa" ? "خروج از حساب کاربری" : "Sign Out"}
              </button>
            )}

            <details className="card" style={{ marginTop: 10, padding: 12, fontSize: 11.5, color: "var(--text-2)", lineHeight: 1.65 }}>
              <summary style={{ cursor: "pointer", fontWeight: 700, color: "var(--text-1)" }}>
                {lang === "fa" ? "⚖️ افشای ریسک، قوانین و سوالات متداول (Zyphron Trader)" : "⚖️ Risk Disclosure, Terms & FAQ (Zyphron Trader)"}
              </summary>
              <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 6 }}>
                <div>
                  <strong style={{ color: "var(--warn)" }}>{lang === "fa" ? "هشدار ریسک:" : "Risk Warning:"}</strong>{" "}
                  {lang === "fa"
                    ? "معاملات با اهرم در طلا، فارکس و رمزارز دارای ریسک بالای زیان است. بکتست و آمار گذشته تضمینی برای سود آینده نیست."
                    : "Leveraged trading carries a high risk of loss. Backtests and historical metrics do not guarantee future profits."}
                </div>
                <div>
                  <strong style={{ color: "var(--text-1)" }}>{lang === "fa" ? "حریم خصوصی و قوانین:" : "Privacy & Terms:"}</strong>{" "}
                  {lang === "fa"
                    ? "توکن‌های بروکر به‌صورت رمزنگاری‌شده ذخیره می‌شوند. مسئولیت تصمیم‌های معاملاتی و فعال‌سازی معامله خودکار بر عهده کاربر است."
                    : "Broker tokens are encrypted at rest. Users remain solely responsible for all trading decisions and enabling auto-trading."}
                </div>
                <div>
                  <strong style={{ color: "var(--text-1)" }}>{lang === "fa" ? "پیش‌فرض ایمنی:" : "Safety Defaults:"}</strong>{" "}
                  {lang === "fa"
                    ? "معامله خودکار و One-Click به‌صورت پیش‌فرض خاموش هستند و اجرای لایو نیازمند عبور از ۸ گیت Graduation و دوره Shadow است."
                    : "Auto-trade and One-Click default OFF. Live execution requires passing all 8 Graduation Gates and the Shadow soak period."}
                </div>
              </div>
            </details>
          </div>
        </div>
      )}
    </div>
  );
}
