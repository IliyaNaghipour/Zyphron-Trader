import { useEffect, useRef, useState } from "react";
import {
  apiClient,
  type LearningStatus,
  type LearningSummary,
  type PredictiveStatusResponse,
  type PredictiveTrainStatus,
  type StrategyInfo,
  type UnifiedStatusResponse,
} from "../api/client";
import { t, tRegime, tSession, tTrendArrow, type AppLanguage } from "../i18n";
import { translateSkipReason } from "../utils/timeFormat";

type StratTab = "AUTO" | "LABS" | "CATALOG";

export function StrategiesScreen({
  lang = "fa",
  equity = null,
  balance = null,
  brokerConnected = false,
  envName = "DEMO",
  onGoPositions,
  onNotify,
}: {
  lang?: AppLanguage;
  equity?: number | null;
  balance?: number | null;
  brokerConnected?: boolean;
  envName?: string;
  onGoPositions?: () => void;
  onNotify: (msg: string) => void;
}) {
  const [items, setItems] = useState<StrategyInfo[]>([]);
  const [activeLive, setActiveLive] = useState(0);
  const [maxLive, setMaxLive] = useState(8);
  const [tab, setTab] = useState<StratTab>("AUTO");
  const [uniSym, setUniSym] = useState<string>("XAUUSD");
  const [unified, setUnified] = useState<UnifiedStatusResponse | null>(null);
  const [calibrating, setCalibrating] = useState(false);
  const [savingConfirms, setSavingConfirms] = useState(false);
  const [learning, setLearning] = useState<LearningSummary | null>(null);
  const [learnStatus, setLearnStatus] = useState<LearningStatus | null>(null);
  const [predStatus, setPredStatus] = useState<PredictiveStatusResponse | null>(null);
  const [predTrainStatus, setPredTrainStatus] = useState<PredictiveTrainStatus | null>(null);
  const [expandedRules, setExpandedRules] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const pollRef = useRef<number | null>(null);
  const predPollRef = useRef<number | null>(null);

  const isFa = lang === "fa";

  const load = () => {
    setError(null);
    void apiClient
      .getStrategies()
      .then((res) => {
        setItems(res.strategies);
        setActiveLive(res.active_live_count);
        setMaxLive(res.max_live_allowed);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
    void apiClient.getUnifiedStatus(uniSym).then(setUnified).catch(() => {});
    void apiClient.getLearningSummary().then(setLearning).catch(() => {});
    void apiClient.getPredictiveStatus(uniSym).then(setPredStatus).catch(() => {});
  };

  const pollStatus = () => {
    void apiClient
      .getLearningStatus()
      .then((st) => {
        setLearnStatus(st);
        if (!st.running && pollRef.current !== null) {
          window.clearInterval(pollRef.current);
          pollRef.current = null;
          load();
          if (st.stage === "COMPLETED") onNotify(st.message || (isFa ? "یادگیری کوانت تکمیل شد!" : "Learning completed!"));
          if (st.stage === "FAILED") onNotify(`${isFa ? "یادگیری ناموفق: " : "Learning failed: "}${st.last_error ?? st.message}`);
        }
      })
      .catch(() => {});
  };

  const pollPredStatus = () => {
    void apiClient
      .getPredictiveTrainStatus()
      .then((st) => {
        setPredTrainStatus(st);
        if (!st.running && predPollRef.current !== null) {
          window.clearInterval(predPollRef.current);
          predPollRef.current = null;
          load();
          if (st.stage === "COMPLETED" || st.stage === "REJECTED") {
            onNotify(st.message || `${isFa ? "آموزش پیش‌بینی: " : "Predictive Learn: "}${st.stage}`);
          } else if (st.stage === "FAILED") {
            onNotify(`${isFa ? "آموزش پیش‌بینی ناموفق: " : "Predictive failed: "}${st.last_error ?? st.message}`);
          }
        }
      })
      .catch(() => {});
  };

  useEffect(() => {
    load();
    void apiClient.getLearningStatus().then((st) => {
      setLearnStatus(st);
      if (st.running && pollRef.current === null) pollRef.current = window.setInterval(pollStatus, 2000);
    }).catch(() => {});
    void apiClient.getPredictiveTrainStatus().then((st) => {
      setPredTrainStatus(st);
      if (st.running && predPollRef.current === null) predPollRef.current = window.setInterval(pollPredStatus, 2000);
    }).catch(() => {});
    return () => {
      if (pollRef.current !== null) window.clearInterval(pollRef.current);
      if (predPollRef.current !== null) window.clearInterval(predPollRef.current);
    };
  }, []);

  const setMode = async (id: string, mode: "OFF" | "SHADOW" | "LIVE", eligible: boolean) => {
    try {
      await apiClient.setStrategyMode(id, mode, mode === "LIVE" && !eligible);
      setItems((prev) => prev.map((s) => (s.id === id ? { ...s, mode } : s)));
      onNotify(`${id} → ${mode}`);
      load();
    } catch (err) {
      onNotify(`${isFa ? "خطای تغییر حالت: " : "Switch error: "}${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const runLearning = async () => {
    try {
      const res = await apiClient.triggerLearningRun();
      onNotify(`${isFa ? "مغز کوانت: " : "Quant Brain: "}${res.status}`);
      pollStatus();
      if (pollRef.current === null) pollRef.current = window.setInterval(pollStatus, 2000);
    } catch (err) {
      onNotify(`${isFa ? "خطای یادگیری: " : "Learning error: "}${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const runPredictiveLearning = async () => {
    try {
      const res = await apiClient.triggerPredictiveTrain(uniSym, 100);
      onNotify(`${isFa ? "موتور پیش‌بینی: " : "Predictive Engine: "}${res.status}`);
      pollPredStatus();
      if (predPollRef.current === null) predPollRef.current = window.setInterval(pollPredStatus, 2000);
    } catch (err) {
      onNotify(`${isFa ? "خطای موتور پیش‌بینی: " : "Predictive error: "}${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const isRunning = Boolean(learnStatus?.running);
  const isPredRunning = Boolean(predTrainStatus?.running);
  const learnedMap = new Map(learning?.strategies?.map((x) => [x.strategy_id, x]) ?? []);
  const legacyItems = items.filter((s) => s.id !== "PIP_UNIFIED");
  const uniStrat = items.find((s) => s.id === "PIP_UNIFIED");
  const uniEval = unified?.evaluation ?? null;
  const scalpEval = unified?.scalp_evaluation ?? null;
  const autoOn = Boolean(unified?.auto_trade);
  const scalpOn = Boolean(unified?.scalp_trade);

  return (
    <div className="screen-scroll zt-fade-in">
      <div className="screen-header">
        <div>
          <div className="screen-title">{isFa ? "اتوترید و مغز کوانت" : "Auto-Trade & Quant Brain"}</div>
          <div style={{ fontSize: 11, color: "var(--text-3)" }}>
            ZyphronTrade 3.5 · {envName} · {brokerConnected ? (isFa ? "بروکر متصل" : "Broker Online") : (isFa ? "آفلاین" : "Offline")}
            {equity !== null ? ` · Eq $${equity.toFixed(2)}` : balance !== null ? ` · Bal $${balance.toFixed(2)}` : ""}
          </div>
        </div>
        <button type="button" className="btn" style={{ padding: "6px 12px", fontSize: 12 }} onClick={load}>
          {t(lang, "refresh")}
        </button>
      </div>

      {error && (
        <div className="card" style={{ marginBottom: 10, borderColor: "var(--bear)", color: "#fb7185", fontSize: 12 }}>
          {error}
        </div>
      )}

      {/* Command Hero Card for Auto-Trade */}
      <div
        className="hero-portfolio-card"
        style={{ borderColor: autoOn && !unified?.paused && !unified?.shadow ? "rgba(16,185,129,0.5)" : "rgba(59,130,246,0.35)" }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10, gap: 8 }}>
          <div>
            <div style={{ fontSize: 11, color: "var(--text-3)", fontWeight: 700 }}>
              {isFa ? "وضعیت معامله خودکار" : "AUTO-TRADE COMMAND"}
            </div>
            <div style={{ fontSize: 17, fontWeight: 900, display: "flex", alignItems: "center", gap: 8, marginTop: 2 }}>
              <span className={`pulse-dot ${autoOn && !unified?.paused ? "live" : ""}`} style={{ color: autoOn && !unified?.paused ? "#34d399" : "#fbbf24" }} />
              <span>
                {!autoOn
                  ? isFa ? "خاموش" : "OFF"
                  : unified?.paused
                    ? isFa ? "متوقف موقت" : "PAUSED"
                    : unified?.shadow
                      ? isFa ? "فعال (حالت سایه)" : "ON (SHADOW)"
                      : isFa ? "فعال و آماده اجرا" : "ARMED LIVE"}
              </span>
            </div>
          </div>
          {onGoPositions && (
            <button type="button" className="pill pill-accent" style={{ cursor: "pointer" }} onClick={onGoPositions}>
              {isFa ? `باز: ${unified?.open_positions_count ?? 0}/${unified?.max_concurrent_positions ?? 2}` : `Open ${unified?.open_positions_count ?? 0}/${unified?.max_concurrent_positions ?? 2}`}
            </button>
          )}
        </div>

        <div className="deck-grid">
          <button
            type="button"
            className={`deck-tile ${autoOn ? "on-bull" : ""}`}
            style={{ minBlockSize: 52 }}
            onClick={() =>
              void apiClient.toggleAutoTrade().then((st) => {
                onNotify(`${t(lang, "hub_auto_trade")}: ${st.auto_trade ? t(lang, "on") : t(lang, "off")}`);
                load();
              }).catch((e) => onNotify(String(e)))
            }
          >
            <div className="deck-tile-top">
              <span className="deck-tile-title">{isFa ? "موتور اصلی 15m" : "Master 15m"}</span>
              <span style={{ fontSize: 11, fontWeight: 800, color: autoOn ? "#34d399" : "var(--text-3)" }}>
                {autoOn ? t(lang, "on") : t(lang, "off")}
              </span>
            </div>
            <span className="deck-tile-sub ltr-val">{unified?.fixed_lot ?? 0.01} lot · {uniStrat?.mode ?? unified?.mode ?? "SHADOW"}</span>
          </button>

          <button
            type="button"
            className={`deck-tile ${scalpOn ? "on-bull" : ""}`}
            style={{ minBlockSize: 52 }}
            onClick={() =>
              void apiClient.toggleScalpTrade().then((st) => {
                onNotify(`${t(lang, "hub_scalp")}: ${st.scalp_trade ? t(lang, "on") : t(lang, "off")}`);
                load();
              }).catch((e) => onNotify(String(e)))
            }
          >
            <div className="deck-tile-top">
              <span className="deck-tile-title">{isFa ? "اسکلپ سریع M5" : "M5 Scalp"}</span>
              <span style={{ fontSize: 11, fontWeight: 800, color: scalpOn ? "#34d399" : "var(--text-3)" }}>
                {scalpOn ? t(lang, "on") : t(lang, "off")}
              </span>
            </div>
            <span className="deck-tile-sub">
              {scalpEval?.confidence ? `${scalpEval.confidence.toFixed(0)}% · ${scalpEval.setup_name || "READY"}` : isFa ? "آماده بررسی" : "Monitoring"}
            </span>
          </button>
        </div>
      </div>

      {/* Human-Readable Diagnostic Banner (Last Skip Reason) */}
      {(unified?.last_auto_trade_skip_reason || unified?.last_scalp_skip_reason) && (
        <div className="diagnostic-banner">
          <span>💡</span>
          <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            {unified.last_auto_trade_skip_reason && (
              <div>
                <strong>{isFa ? "علت آخرین رد خودکار:" : "Last Auto Skip:"}</strong>{" "}
                {translateSkipReason(unified.last_auto_trade_skip_reason, lang)}
              </div>
            )}
            {unified.last_scalp_skip_reason && (
              <div style={{ fontSize: 11, opacity: 0.9 }}>
                <strong>{isFa ? "اسکلپ:" : "Scalp:"}</strong>{" "}
                {translateSkipReason(unified.last_scalp_skip_reason, lang)}
              </div>
            )}
          </div>
        </div>
      )}

      {/* 3 Clean Tabs */}
      <div className="segmented" style={{ display: "flex", width: "100%", marginBottom: 12 }}>
        {(
          [
            { id: "AUTO", label: isFa ? "رادار همگرایی" : "Live Radar" },
            { id: "LABS", label: isFa ? "آزمایشگاه AI" : "AI Labs" },
            { id: "CATALOG", label: isFa ? `کاتالوگ (${legacyItems.length})` : `Catalog (${legacyItems.length})` },
          ] as { id: StratTab; label: string }[]
        ).map((tb) => (
          <button
            key={tb.id}
            type="button"
            className={`segmented-btn ${tab === tb.id ? "active-shadow" : ""}`}
            style={{ flex: 1, padding: "8px 6px", fontSize: 12 }}
            onClick={() => setTab(tb.id)}
          >
            {tb.label}
          </button>
        ))}
      </div>

      {/* TAB 1: Live Auto-Trade & Confluence Radar */}
      {tab === "AUTO" && (
        <>
          <div className="card" style={{ borderColor: unified?.mode === "LIVE" ? "var(--bull)" : "var(--border)" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 10 }}>
              <div>
                <div style={{ fontWeight: 800, fontSize: 14 }}>PIP_UNIFIED · {uniSym}</div>
                <div style={{ fontSize: 11, color: "var(--text-3)" }}>
                  {isFa ? "اجماع ۵ ماژول کوانت + فیلتر سشن و اخبار" : "5-module confluence + session/news gates"}
                </div>
              </div>
              <div style={{ display: "flex", gap: 4 }}>
                {(["OFF", "LIVE"] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    className={`pill ${(uniStrat?.mode ?? unified?.mode ?? "SHADOW") === m ? (m === "LIVE" ? "pill-bull" : "pill-bear") : ""}`}
                    style={{ cursor: "pointer", border: "1px solid var(--border)" }}
                    onClick={() => void setMode("PIP_UNIFIED", m, true)}
                  >
                    {m}
                  </button>
                ))}
              </div>
            </div>

            {/* Symbol Radar Selector */}
            <div className="filter-chip-row">
              {(["XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "USDJPY"] as const).map((symOpt) => {
                const sInfo = unified?.symbols_summary?.[symOpt];
                return (
                  <button
                    key={symOpt}
                    type="button"
                    onClick={() => {
                      setUniSym(symOpt);
                      void apiClient.getUnifiedStatus(symOpt).then(setUnified).catch(() => {});
                    }}
                    className={`filter-chip ltr-val ${uniSym === symOpt ? "active" : ""}`}
                  >
                    <span>{symOpt}</span>
                    {sInfo && (
                      <span style={{ color: sInfo.confluence_score >= 70 ? "#34d399" : "var(--text-3)", fontSize: 11 }}>
                        {sInfo.confluence_score.toFixed(0)}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>

            {/* Confluence Score Gauge */}
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 12 }}>
              <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: 10 }}>
                <div className="kpi-label">{t(lang, "strat_confluence")}</div>
                <div className="ltr-val tabular-nums" style={{ fontSize: 18, fontWeight: 900, color: (uniEval?.confluence_score ?? 0) >= 70 ? "#34d399" : "var(--text-1)" }}>
                  {uniEval ? `${uniEval.confluence_score.toFixed(0)} / 100` : "—"}
                </div>
                <div className="gauge-bar" style={{ marginTop: 6 }}>
                  <div
                    className="gauge-fill"
                    style={{
                      width: `${Math.min(100, uniEval?.confluence_score ?? 0)}%`,
                      background: (uniEval?.confluence_score ?? 0) >= 70 ? "var(--bull)" : "var(--accent)",
                    }}
                  />
                </div>
              </div>
              <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: 10 }}>
                <div className="kpi-label">{t(lang, "strat_regime_sess")}</div>
                <div style={{ fontSize: 13, fontWeight: 800, marginTop: 2 }}>
                  {uniEval ? tRegime(lang, uniEval.regime) : "—"}
                </div>
                <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 2 }}>
                  {uniEval ? `${tSession(lang, uniEval.session)} · ${uniEval.agreeing_modules}/${uniEval.min_confirmations ?? unified?.min_confirmations ?? 3} ${isFa ? "تأیید" : "confirm"}` : "—"}
                </div>
              </div>
            </div>

            {/* Manual Confirmation Count Selector */}
            <div style={{ background: "var(--bg-2)", borderRadius: 10, padding: "10px 10px 11px", marginBottom: 12, border: "1px solid var(--border)" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <span style={{ fontSize: 11.5, fontWeight: 700, color: "var(--text-1)" }}>
                  {isFa ? "تعداد تایید لازم برای ورود" : "Required Confirmations"}
                </span>
                <span className="pill pill-accent ltr-val" style={{ fontSize: 10.5 }}>
                  {unified?.min_confirmations ?? uniEval?.min_confirmations ?? 3} / 5
                </span>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(5, 1fr)", gap: 6 }}>
                {[1, 2, 3, 4, 5].map((n) => {
                  const activeN = unified?.min_confirmations ?? uniEval?.min_confirmations ?? 3;
                  const isActive = activeN === n;
                  return (
                    <button
                      key={n}
                      type="button"
                      disabled={savingConfirms}
                      className={`btn ltr-val ${isActive ? "btn-primary" : ""}`}
                      style={{
                        minBlockSize: 34,
                        padding: "4px 0",
                        fontSize: 13,
                        fontWeight: 800,
                        border: isActive ? "1px solid var(--accent)" : "1px solid var(--border)",
                        background: isActive ? undefined : "var(--bg-1)",
                      }}
                      onClick={() => {
                        setSavingConfirms(true);
                        void apiClient
                          .updateUnifiedSettings({ min_confirmations: n })
                          .then((res) => {
                            setUnified((prev) =>
                              prev
                                ? {
                                    ...prev,
                                    min_confirmations: res.min_confirmations,
                                    evaluation: prev.evaluation
                                      ? { ...prev.evaluation, min_confirmations: res.min_confirmations }
                                      : prev.evaluation,
                                  }
                                : prev,
                            );
                            onNotify(
                              isFa
                                ? `تعداد تایید لازم روی ${res.min_confirmations} تنظیم شد`
                                : `Required confirmations set to ${res.min_confirmations}`,
                            );
                            void apiClient.getUnifiedStatus(uniSym).then(setUnified).catch(() => {});
                          })
                          .catch((e) => onNotify(String(e)))
                          .finally(() => setSavingConfirms(false));
                      }}
                    >
                      {n}
                    </button>
                  );
                })}
              </div>
              <div style={{ fontSize: 10.5, color: "var(--text-3)", marginTop: 6 }}>
                {isFa
                  ? "هرچه عدد کمتر باشد، سیستم سریع‌تر و با تاییدهای کمتر وارد معامله می‌شود."
                  : "Lower values allow faster entries with fewer agreeing modules."}
              </div>
            </div>

            {/* 5-Module Vote Cards */}
            {uniEval && (
              <>
                <div className="section-label">
                  {t(lang, "strat_sub_votes")} ({uniEval.filter_reason ? translateSkipReason(uniEval.filter_reason, lang) : isFa ? "سیگنال فعال" : "ACTIVE"})
                </div>
                <div className="deck-grid" style={{ marginBottom: 10 }}>
                  {uniEval.modules.map((mod) => {
                    const ms = unified?.module_stats?.find((x) => x.module === mod.module);
                    return (
                      <div
                        key={mod.module}
                        style={{
                          background: "var(--bg-2)",
                          border: `1px solid ${mod.direction === 1 ? "rgba(16,185,129,0.5)" : mod.direction === -1 ? "rgba(244,63,94,0.5)" : "var(--border)"}`,
                          borderRadius: 10,
                          padding: "9px 10px",
                        }}
                      >
                        <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11.5, fontWeight: 800 }}>
                          <span>{mod.module}</span>
                          <span style={{ color: mod.direction === 1 ? "#34d399" : mod.direction === -1 ? "#fb7185" : "var(--text-3)" }}>
                            {mod.direction === 1 ? "BUY" : mod.direction === -1 ? "SELL" : "WAIT"}
                          </span>
                        </div>
                        <div style={{ fontSize: 10.5, color: "var(--text-3)", marginTop: 3 }}>
                          {mod.detail} {ms ? `· ${ms.multiplier.toFixed(2)}x` : ""}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            )}

            <button
              type="button"
              disabled={calibrating}
              className="btn btn-primary"
              style={{ width: "100%", fontSize: 12 }}
              onClick={() => {
                setCalibrating(true);
                void apiClient
                  .triggerUnifiedCalibration()
                  .then((r) => {
                    onNotify(`${isFa ? "کالیبراسیون: " : "Calibration: "}${r.status}`);
                    window.setTimeout(() => {
                      setCalibrating(false);
                      load();
                    }, 4000);
                  })
                  .catch((e) => {
                    setCalibrating(false);
                    onNotify(String(e));
                  });
              }}
            >
              {calibrating ? t(lang, "strat_calibrating") : t(lang, "strat_calibrate")}
            </button>
          </div>

          {/* MTF Alignment Card */}
          {unified?.mtf_snapshot && (
            <div className="card" style={{ borderColor: "rgba(96,165,250,0.4)" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <span className="section-label" style={{ marginBottom: 0 }}>🧭 {t(lang, "strat_mtf_title")}</span>
                <span
                  className={`pill ltr-val ${
                    unified.mtf_snapshot.bias_label === "BULLISH"
                      ? "pill-bull"
                      : unified.mtf_snapshot.bias_label === "BEARISH"
                        ? "pill-bear"
                        : "pill-warn"
                  }`}
                >
                  {unified.mtf_snapshot.bias_label} ({unified.mtf_snapshot.vote_score >= 0 ? "+" : ""}{unified.mtf_snapshot.vote_score}/3)
                </span>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6, fontSize: 11.5 }} className="tabular-nums">
                {(
                  [
                    { tf: "D1", ema: unified.mtf_snapshot.d1_ema_trend, fr: unified.mtf_snapshot.d1_fractal_state, warm: unified.mtf_snapshot.d1_warm },
                    { tf: "4H", ema: unified.mtf_snapshot.h4_ema_trend, fr: unified.mtf_snapshot.h4_fractal_state, warm: unified.mtf_snapshot.h4_warm },
                    { tf: "1H", ema: unified.mtf_snapshot.h1_ema_trend, fr: unified.mtf_snapshot.h1_fractal_state, warm: unified.mtf_snapshot.h1_warm },
                  ] as const
                ).map((row) => (
                  <div key={row.tf} style={{ background: "var(--bg-2)", borderRadius: 10, padding: 9 }}>
                    <div style={{ fontWeight: 800, fontSize: 12.5, marginBottom: 3 }}>{row.tf} {!row.warm ? "⏳" : ""}</div>
                    <div style={{ color: row.ema > 0 ? "#34d399" : row.ema < 0 ? "#fb7185" : "var(--text-3)" }}>
                      EMA: {tTrendArrow(lang, row.ema)}
                    </div>
                    <div style={{ fontSize: 10.5, color: row.fr > 0 ? "#34d399" : row.fr < 0 ? "#fb7185" : "var(--text-3)", marginTop: 2 }}>
                      FR: {tTrendArrow(lang, row.fr)}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}

      {/* TAB 2: AI & Quant Labs */}
      {tab === "LABS" && (
        <>
          <div className="card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 800, fontSize: 13.5 }}>{t(lang, "strat_quant_title")}</div>
                <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 3 }}>
                  {learning && learning.total_bars
                    ? `${learning.total_bars.toLocaleString()} bars · ${learning.learning_rounds} + ${learning.validation_runs}`
                    : "100 Learn + 500 Validation Runs"}
                </div>
              </div>
              <button type="button" onClick={() => void runLearning()} disabled={isRunning} className="btn btn-primary" style={{ padding: "8px 12px", fontSize: 12, flexShrink: 0 }}>
                {isRunning ? `${learnStatus?.progress_pct ?? 0}%…` : t(lang, "strat_run_learn")}
              </button>
            </div>
            {(isRunning || (learnStatus && learnStatus.stage !== "IDLE")) && (
              <div style={{ marginTop: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>
                  <span>{learnStatus?.message || learnStatus?.stage}</span>
                  <span className="tabular-nums ltr-val">{learnStatus?.elapsed_sec ?? 0}s</span>
                </div>
                <div className="gauge-bar">
                  <div
                    className="gauge-fill"
                    style={{
                      width: `${Math.max(4, Math.min(100, learnStatus?.progress_pct ?? 0))}%`,
                      background: learnStatus?.stage === "FAILED" ? "var(--bear)" : "var(--bull)",
                    }}
                  />
                </div>
              </div>
            )}
            {learning?.top_lessons && learning.top_lessons.length > 0 && (
              <div style={{ marginTop: 10, fontSize: 11.5, color: "var(--text-2)", lineHeight: 1.55 }}>
                <b>{t(lang, "strat_learned_rules")}:</b> {learning.top_lessons.slice(0, 3).join(" · ")}
              </div>
            )}
          </div>

          <div className="card" style={{ borderColor: predStatus?.model_ready ? "rgba(56,189,248,0.45)" : "var(--border)" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 800, fontSize: 13.5, display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                  <span>{t(lang, "strat_pred_title")}</span>
                  <span className={`pill ${predStatus?.mode === "ACTIVE" ? "pill-bull" : "pill-warn"}`} style={{ fontSize: 10.5 }}>
                    {predStatus?.mode ?? "SHADOW"}
                  </span>
                </div>
                <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 3 }} className="tabular-nums">
                  {predStatus?.metadata
                    ? `Brier ${Number(predStatus.metadata.oos_brier ?? 0).toFixed(4)} · Acc ${(Number(predStatus.metadata.oos_accuracy ?? 0) * 100).toFixed(1)}% · ${Number(predStatus.metadata.usable_samples ?? 0).toLocaleString()} samples`
                    : "100-Ep Purged Walk-Forward · Zero Mock"}
                </div>
              </div>
              <button type="button" onClick={() => void runPredictiveLearning()} disabled={isPredRunning} className="btn btn-primary" style={{ padding: "8px 12px", fontSize: 12, flexShrink: 0 }}>
                {isPredRunning ? `${predTrainStatus?.progress_pct ?? 0}%…` : t(lang, "strat_run_pred")}
              </button>
            </div>
            {(isPredRunning || (predTrainStatus && predTrainStatus.stage !== "IDLE")) && (
              <div style={{ marginTop: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>
                  <span>{predTrainStatus?.message || predTrainStatus?.stage}</span>
                  <span className="tabular-nums ltr-val">{predTrainStatus?.elapsed_sec ?? 0}s</span>
                </div>
                <div className="gauge-bar">
                  <div
                    className="gauge-fill"
                    style={{
                      width: `${Math.max(4, Math.min(100, predTrainStatus?.progress_pct ?? 0))}%`,
                      background: predTrainStatus?.stage === "FAILED" || predTrainStatus?.stage === "REJECTED" ? "var(--bear)" : "#38bdf8",
                    }}
                  />
                </div>
              </div>
            )}
            {predStatus?.shadow_summary && predStatus.shadow_summary.total_logged > 0 && (
              <div style={{ marginTop: 10, fontSize: 11.5, color: "var(--text-2)" }} className="tabular-nums">
                Shadow Log: {predStatus.shadow_summary.total_logged} bars · Aligned WR {predStatus.shadow_summary.aligned_win_rate_pct}% (PF {predStatus.shadow_summary.aligned_pf})
              </div>
            )}
          </div>
        </>
      )}

      {/* TAB 3: Strategy Catalog & Empirical Gating */}
      {tab === "CATALOG" && (
        <>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, marginBottom: 12 }} className="tabular-nums">
            <div className="card" style={{ padding: 11 }}>
              <div style={{ fontSize: 11, color: "var(--text-2)" }}>{t(lang, "strat_live_lbl")}</div>
              <div className="ltr-val" style={{ fontSize: 17, fontWeight: 800, color: "#34d399" }}>{activeLive}/{maxLive}</div>
            </div>
            <div className="card" style={{ padding: 11, marginTop: 0 }}>
              <div style={{ fontSize: 11, color: "var(--text-2)" }}>{t(lang, "strat_shadow_lbl")}</div>
              <div className="ltr-val" style={{ fontSize: 17, fontWeight: 800, color: "#60a5fa" }}>{items.filter((s) => s.mode === "SHADOW").length}</div>
            </div>
            <div className="card" style={{ padding: 11, marginTop: 0 }}>
              <div style={{ fontSize: 11, color: "var(--text-2)" }}>{t(lang, "strat_synth_lbl")}</div>
              <div className="ltr-val" style={{ fontSize: 17, fontWeight: 800, color: "var(--warn)" }}>{items.filter((s) => s.family === "SYNTHESIZED" || s.synthesized).length}</div>
            </div>
          </div>

          {unified?.empirical_gating?.matrix && unified.empirical_gating.matrix.length > 0 && (
            <details className="ux-accordion" style={{ marginBottom: 12 }}>
              <summary>
                <span>🛡️ {t(lang, "strat_gating_title")}</span>
                <span className="pill ltr-val" style={{ marginInlineStart: "auto" }}>{unified.empirical_gating.matrix.length}</span>
              </summary>
              <div className="ux-accordion-body" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {unified.empirical_gating.matrix.slice(0, 12).map((row) => (
                  <div
                    key={row.key}
                    className="tabular-nums"
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      flexWrap: "wrap",
                      gap: 6,
                      fontSize: 11,
                      padding: "7px 9px",
                      borderRadius: 8,
                      background: row.status === "AUTO_SHADOW" ? "rgba(244,63,94,0.09)" : "rgba(16,185,129,0.07)",
                    }}
                  >
                    <span><b>{row.engine}</b> · {row.session} · {row.regime} ({row.trades}t)</span>
                    <span className={`pill ${row.status === "AUTO_SHADOW" ? "pill-bear" : "pill-bull"}`} style={{ fontSize: 10 }}>
                      {row.status}
                    </span>
                  </div>
                ))}
              </div>
            </details>
          )}

          {legacyItems.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 24 }}>{t(lang, "strat_no_legacy")}</div>
          ) : (
            legacyItems.map((s) => {
              const lr = learnedMap.get(s.id);
              const pf = typeof s.profit_factor === "number" && s.profit_factor > 0 ? s.profit_factor : lr?.profit_factor;
              const surv = typeof s.survival_rate_pct === "number" && s.survival_rate_pct > 0 ? s.survival_rate_pct : lr?.survival_rate_pct;
              const isEvaluated = s.wfe > 0 || s.oos_trades > 0 || Boolean(pf);
              const rulesOpen = Boolean(expandedRules[s.id]);
              return (
                <div key={s.id} className="card perf-region">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 700, fontSize: 13 }}>{s.id} · {s.name}</div>
                      <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 2 }}>
                        {s.family} {s.oos_trades > 0 ? `· ${s.oos_trades} OOS` : ""}
                      </div>
                    </div>
                    <div className="segmented" style={{ flexShrink: 0 }}>
                      {(["OFF", "SHADOW", "LIVE"] as const).map((m) => (
                        <button
                          key={m}
                          type="button"
                          className={`segmented-btn ${s.mode === m ? (m === "LIVE" ? "active-live" : m === "SHADOW" ? "active-shadow" : "active-off") : ""}`}
                          onClick={() => void setMode(s.id, m, s.eligible_for_live)}
                        >
                          {m}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }} className="tabular-nums">
                    {isEvaluated ? (
                      <>
                        {pf !== undefined && <span className={`pill ${pf >= 1.2 ? "pill-bull" : "pill-warn"}`}>PF {pf.toFixed(2)}</span>}
                        {surv !== undefined && <span className="pill">Surv {surv.toFixed(0)}%</span>}
                        <span className="pill">WFE {Number(s.wfe ?? 0).toFixed(2)}</span>
                        <span className="pill">DD {Number(s.mc95_dd_pct ?? 0).toFixed(1)}%</span>
                      </>
                    ) : (
                      <span className="pill">{t(lang, "strat_not_eval")}</span>
                    )}
                    <span className={`pill ${s.drift_status === "OK" ? "pill-bull" : "pill-warn"}`}>Drift {s.drift_status}</span>
                  </div>
                  {s.rules && s.rules.length > 0 && (
                    <div style={{ marginTop: 8 }}>
                      <button
                        type="button"
                        style={{ fontSize: 11.5, color: "#60a5fa", fontWeight: 600 }}
                        onClick={() => setExpandedRules((p) => ({ ...p, [s.id]: !p[s.id] }))}
                      >
                        {rulesOpen ? `${t(lang, "strat_hide_rules")} ▲` : `${t(lang, "strat_show_rules")} (${s.rules.length}) ▼`}
                      </button>
                      {rulesOpen && (
                        <div style={{ marginTop: 6, fontSize: 11, color: "var(--text-2)", lineHeight: 1.55 }}>
                          {s.rules.map((r, i) => (
                            <div key={i}>• {r}</div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </>
      )}
    </div>
  );
}
