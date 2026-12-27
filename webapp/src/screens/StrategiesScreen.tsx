import { useEffect, useRef, useState } from "react";
import { apiClient, type LearningStatus, type LearningSummary, type PredictiveStatusResponse, type PredictiveTrainStatus, type StrategyInfo, type UnifiedStatusResponse } from "../api/client";
import { t, tRegime, tSession, tTrendArrow, type AppLanguage } from "../i18n";

type StratTab = "UNIFIED" | "LEGACY";

export function StrategiesScreen({ lang = "fa", onNotify }: { lang?: AppLanguage; onNotify: (msg: string) => void }) {
  const [items, setItems] = useState<StrategyInfo[]>([]);
  const [activeLive, setActiveLive] = useState(0);
  const [maxLive, setMaxLive] = useState(8);
  const [tab, setTab] = useState<StratTab>("UNIFIED");
  const [uniSym, setUniSym] = useState<string>("XAUUSD");
  const [unified, setUnified] = useState<UnifiedStatusResponse | null>(null);
  const [calibrating, setCalibrating] = useState(false);
  const [learning, setLearning] = useState<LearningSummary | null>(null);
  const [learnStatus, setLearnStatus] = useState<LearningStatus | null>(null);
  const [predStatus, setPredStatus] = useState<PredictiveStatusResponse | null>(null);
  const [predTrainStatus, setPredTrainStatus] = useState<PredictiveTrainStatus | null>(null);
  const [expandedRules, setExpandedRules] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const pollRef = useRef<number | null>(null);
  const predPollRef = useRef<number | null>(null);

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
          if (st.stage === "COMPLETED") {
            onNotify(st.message || (lang === "fa" ? "یادگیری کوانت تکمیل شد!" : "Learning completed!"));
          }
          if (st.stage === "FAILED") {
            const detail = st.last_error ?? st.message;
            onNotify(lang === "fa" ? `یادگیری ناموفق: ${detail}` : `Learning failed: ${detail}`);
          }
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
            onNotify(st.message || (lang === "fa" ? `آموزش پیش‌بینی: ${st.stage}` : `Predictive Learn: ${st.stage}`));
          } else if (st.stage === "FAILED") {
            const detail = st.last_error ?? st.message;
            onNotify(lang === "fa" ? `آموزش پیش‌بینی ناموفق: ${detail}` : `Predictive Learn failed: ${detail}`);
          }
        }
      })
      .catch(() => {});
  };

  useEffect(() => {
    load();
    void apiClient.getLearningStatus().then((st) => {
      setLearnStatus(st);
      if (st.running && pollRef.current === null) {
        pollRef.current = window.setInterval(pollStatus, 2000);
      }
    }).catch(() => {});
    void apiClient.getPredictiveTrainStatus().then((st) => {
      setPredTrainStatus(st);
      if (st.running && predPollRef.current === null) {
        predPollRef.current = window.setInterval(pollPredStatus, 2000);
      }
    }).catch(() => {});
    return () => {
      if (pollRef.current !== null) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
      if (predPollRef.current !== null) {
        window.clearInterval(predPollRef.current);
        predPollRef.current = null;
      }
    };
  }, []);

  const setMode = async (id: string, mode: "OFF" | "SHADOW" | "LIVE", eligible: boolean) => {
    try {
      await apiClient.setStrategyMode(id, mode, mode === "LIVE" && !eligible);
      setItems((prev) => prev.map((s) => (s.id === id ? { ...s, mode } : s)));
      onNotify(`${id} -> ${mode}`);
      load();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      onNotify(lang === "fa" ? `خطای تغییر حالت: ${msg}` : `Switch error: ${msg}`);
    }
  };

  const runLearning = async () => {
    try {
      const res = await apiClient.triggerLearningRun();
      onNotify(lang === "fa" ? `مغز کوانت: ${res.status}` : `Quant Brain: ${res.status}`);
      pollStatus();
      if (pollRef.current === null) {
        pollRef.current = window.setInterval(pollStatus, 2000);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      onNotify(lang === "fa" ? `خطای یادگیری: ${msg}` : `Learning error: ${msg}`);
    }
  };

  const runPredictiveLearning = async () => {
    try {
      const res = await apiClient.triggerPredictiveTrain(uniSym, 100);
      onNotify(lang === "fa" ? `موتور پیش‌بینی: ${res.status}` : `Predictive Engine: ${res.status}`);
      pollPredStatus();
      if (predPollRef.current === null) {
        predPollRef.current = window.setInterval(pollPredStatus, 2000);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      onNotify(lang === "fa" ? `خطای موتور پیش‌بینی: ${msg}` : `Predictive error: ${msg}`);
    }
  };

  const isRunning = Boolean(learnStatus?.running);
  const isPredRunning = Boolean(predTrainStatus?.running);
  const learnedMap = new Map(learning?.strategies?.map((x) => [x.strategy_id, x]) ?? []);

  const synthCount = items.filter((s) => s.family === "SYNTHESIZED" || s.synthesized).length;
  const shadowCount = items.filter((s) => s.mode === "SHADOW").length;
  const legacyItems = items.filter((s) => s.id !== "PIP_UNIFIED");
  const uniStrat = items.find((s) => s.id === "PIP_UNIFIED");
  const uniEval = unified?.evaluation ?? null;

  return (
    <div className="screen-scroll">
      <div className="screen-header">
        <span className="screen-title">{t(lang, "strat_title")}</span>
        <button type="button" className="btn" style={{ padding: "4px 8px", fontSize: 11 }} onClick={load}>
          {t(lang, "refresh")}
        </button>
      </div>

      {error && (
        <div className="card" style={{ marginBottom: 10, borderColor: "var(--bear)", color: "var(--bear)", fontSize: 12 }}>
          Failed to load strategies: {error}
        </div>
      )}

      {/* Summary Strip */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, marginBottom: 12 }} className="tabular-nums">
        <div className="card" style={{ padding: 11 }}>
          <div style={{ fontSize: 11, color: "var(--text-2)" }}>{t(lang, "strat_live_lbl")}</div>
          <div className="ltr-val" style={{ fontSize: 17, fontWeight: 800, color: "var(--bull)" }}>
            {activeLive}/{maxLive}
          </div>
        </div>
        <div className="card" style={{ padding: 11, marginTop: 0 }}>
          <div style={{ fontSize: 11, color: "var(--text-2)" }}>{t(lang, "strat_shadow_lbl")}</div>
          <div className="ltr-val" style={{ fontSize: 17, fontWeight: 800, color: "#60a5fa" }}>{shadowCount}</div>
        </div>
        <div className="card" style={{ padding: 11, marginTop: 0 }}>
          <div style={{ fontSize: 11, color: "var(--text-2)" }}>{t(lang, "strat_synth_lbl")}</div>
          <div className="ltr-val" style={{ fontSize: 17, fontWeight: 800, color: "var(--warn)" }}>{synthCount}</div>
        </div>
      </div>

      {/* Quant Brain Learning Runner Card */}
      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontWeight: 700, fontSize: 13, color: "var(--text-1)" }}>
              {t(lang, "strat_quant_title")}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 3 }}>
              {learning && learning.total_bars
                ? `${learning.total_bars.toLocaleString()} bars · ${learning.learning_rounds} + ${learning.validation_runs}`
                : "100 Learn + 500 Val"}
            </div>
          </div>
          <button
            type="button"
            onClick={() => void runLearning()}
            disabled={isRunning}
            className="btn btn-primary"
            style={{ padding: "8px 12px", fontSize: 12, flexShrink: 0 }}
          >
            {isRunning ? `${learnStatus?.progress_pct ?? 0}%…` : t(lang, "strat_run_learn")}
          </button>
        </div>

        {(isRunning || (learnStatus && learnStatus.stage !== "IDLE")) && (
          <div style={{ marginTop: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>
              <span>{learnStatus?.message || learnStatus?.stage}</span>
              <span className="tabular-nums ltr-val">{learnStatus?.elapsed_sec ?? 0}s</span>
            </div>
            <div style={{ width: "100%", height: 6, borderRadius: 3, background: "var(--bg-3)", overflow: "hidden" }}>
              <div
                style={{
                  width: `${Math.max(4, Math.min(100, learnStatus?.progress_pct ?? 0))}%`,
                  height: "100%",
                  background: learnStatus?.stage === "FAILED" ? "var(--bear)" : "var(--bull)",
                  transition: "width 0.3s ease",
                }}
              />
            </div>
          </div>
        )}

        {learning && learning.top_lessons && learning.top_lessons.length > 0 && (
          <div style={{ marginTop: 8, fontSize: 11, color: "var(--text-2)", lineHeight: 1.55 }}>
            <b>{t(lang, "strat_learned_rules")}:</b> {learning.top_lessons.slice(0, 3).join(" · ")}
          </div>
        )}
      </div>

      {/* Predictive Heatmap 100-Episode Walk-Forward Engine Card */}
      <div className="card" style={{ marginBottom: 12, borderColor: predStatus?.model_ready ? "rgba(56,189,248,0.45)" : "var(--border)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontWeight: 700, fontSize: 13, color: "var(--text-1)", display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
              <span>{t(lang, "strat_pred_title")}</span>
              <span className={`pill ${predStatus?.mode === "ACTIVE" ? "pill-bull" : "pill-warn"}`} style={{ fontSize: 10.5 }}>
                {predStatus?.mode ?? "SHADOW"}
              </span>
            </div>
            <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 3, lineHeight: 1.45 }} className="tabular-nums">
              {predStatus?.metadata
                ? `${predStatus.metadata.date_from ?? "2021"}→${predStatus.metadata.date_to ?? "Now"} · ${Number(predStatus.metadata.usable_samples ?? 0).toLocaleString()} samples · Brier ${Number(predStatus.metadata.oos_brier ?? 0).toFixed(4)} (Base ${Number(predStatus.metadata.baseline_brier ?? 0).toFixed(4)}) · Acc ${(Number(predStatus.metadata.oos_accuracy ?? 0) * 100).toFixed(1)}%`
                : "100-Ep Purged Walk-Forward · 2021→Now · Zero Mock"}
            </div>
            {predStatus?.metadata && typeof predStatus.metadata.pred_bull_share === "number" && (
              <div style={{ fontSize: 11, color: "#94a3b8", marginTop: 3 }} className="tabular-nums">
                {t(lang, "strat_bias_balance")}: <span className="ltr-val">{(predStatus.metadata.pred_bull_share * 100).toFixed(1)}% / {((1 - predStatus.metadata.pred_bull_share) * 100).toFixed(1)}%</span>
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={() => void runPredictiveLearning()}
            disabled={isPredRunning}
            className="btn btn-primary"
            style={{ padding: "8px 11px", fontSize: 11.5, flexShrink: 0 }}
          >
            {isPredRunning ? `${predTrainStatus?.progress_pct ?? 0}%…` : t(lang, "strat_run_pred")}
          </button>
        </div>

        {(isPredRunning || (predTrainStatus && predTrainStatus.stage !== "IDLE")) && (
          <div style={{ marginTop: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>
              <span>{predTrainStatus?.message || predTrainStatus?.stage}</span>
              <span className="tabular-nums ltr-val">{predTrainStatus?.elapsed_sec ?? 0}s</span>
            </div>
            <div style={{ width: "100%", height: 6, borderRadius: 3, background: "var(--bg-3)", overflow: "hidden" }}>
              <div
                style={{
                  width: `${Math.max(4, Math.min(100, predTrainStatus?.progress_pct ?? 0))}%`,
                  height: "100%",
                  background: predTrainStatus?.stage === "FAILED" || predTrainStatus?.stage === "REJECTED" ? "var(--bear)" : "#38bdf8",
                  transition: "width 0.3s ease",
                }}
              />
            </div>
          </div>
        )}

        {predStatus?.shadow_summary && predStatus.shadow_summary.total_logged > 0 && (
          <div style={{ marginTop: 8, fontSize: 11, color: "var(--text-2)" }} className="tabular-nums">
            Shadow Log: {predStatus.shadow_summary.total_logged} bars · Resolved {predStatus.shadow_summary.resolved_trades} · Aligned WR {predStatus.shadow_summary.aligned_win_rate_pct}% (PF {predStatus.shadow_summary.aligned_pf})
          </div>
        )}
      </div>

      {/* Empirical Gating Matrix (AUTO_SHADOW) — collapsible so screen stays calm */}
      {unified?.empirical_gating?.matrix && unified.empirical_gating.matrix.length > 0 && (
        <details className="ux-accordion" style={{ marginBottom: 12 }}>
          <summary>
            <span>🛡️ {t(lang, "strat_gating_title")}</span>
            <span className="pill ltr-val" style={{ marginInlineStart: "auto" }}>{unified.empirical_gating.matrix.length}</span>
          </summary>
          <div className="ux-accordion-body" style={{ display: "flex", flexDirection: "column", gap: 6 }} >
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
                  padding: "6px 8px",
                  borderRadius: 6,
                  background: row.status === "AUTO_SHADOW" ? "rgba(244,63,94,0.09)" : "rgba(16,185,129,0.07)",
                }}
              >
                <span>
                  <b>{row.engine}</b> · {row.session} · {row.regime} ({row.trades}t)
                </span>
                <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <span className="ltr-val">WR {row.win_rate_pct}% · PF {row.profit_factor}</span>
                  <span className={`pill ${row.status === "AUTO_SHADOW" ? "pill-bear" : "pill-bull"}`} style={{ fontSize: 10, padding: "2px 6px" }}>
                    {row.status}
                  </span>
                </span>
              </div>
            ))}
          </div>
        </details>
      )}

      {/* Live MTF Context Card (D1 / 4H / 1H EMA + Causal Fractals + ADR info) */}
      {unified?.mtf_snapshot && (
        <div className="card" style={{ marginBottom: 12, borderColor: "rgba(96,165,250,0.4)" }}>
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
              style={{ fontSize: 10.5 }}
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
              <div key={row.tf} style={{ background: "var(--bg-2)", borderRadius: 8, padding: "8px" }}>
                <div style={{ fontWeight: 800, fontSize: 12, marginBottom: 3 }}>{row.tf} {!row.warm ? "⏳" : ""}</div>
                <div style={{ color: row.ema > 0 ? "var(--bull)" : row.ema < 0 ? "var(--bear)" : "var(--text-3)" }}>
                  EMA: {tTrendArrow(lang, row.ema)}
                </div>
                <div style={{ fontSize: 10.5, color: row.fr > 0 ? "var(--bull)" : row.fr < 0 ? "var(--bear)" : "var(--text-3)", marginTop: 2 }}>
                  FR: {tTrendArrow(lang, row.fr)}
                </div>
              </div>
            ))}
          </div>
          <div style={{ marginTop: 8, fontSize: 11, color: "var(--text-3)", display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 4 }} className="tabular-nums">
            <span>{t(lang, "strat_adr_info")}: <span className="ltr-val">{(Number(unified.mtf_snapshot.adr_range_pct ?? 0) * 100).toFixed(0)}% (ATR {Number(unified.mtf_snapshot.adr14 ?? 0).toFixed(1)})</span></span>
            <span>Mode: {unified.mtf_mode ?? "STRICT"}</span>
          </div>
        </div>
      )}

      {/* 2 Clean Tabs */}
      <div className="segmented" style={{ display: "flex", width: "100%", marginBottom: 12 }}>
        {(
          [
            { id: "UNIFIED", label: t(lang, "strat_tab_unified") },
            { id: "LEGACY", label: `${t(lang, "strat_tab_legacy")} (${legacyItems.length})` },
          ] as { id: StratTab; label: string }[]
        ).map((tb) => (
          <button
            key={tb.id}
            type="button"
            className={`segmented-btn ${tab === tb.id ? "active-shadow" : ""}`}
            style={{ flex: 1, padding: "7px 4px", fontSize: 11 }}
            onClick={() => setTab(tb.id)}
          >
            {tb.label}
          </button>
        ))}
      </div>

      {tab === "UNIFIED" ? (
        <div className="card" style={{ borderColor: unified?.mode === "LIVE" ? "var(--bull)" : "var(--border)" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <div>
              <div style={{ fontWeight: 800, fontSize: 14, color: "var(--text-1)" }}>
                PIP_UNIFIED · Master Confluence Engine
              </div>
              <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 2 }}>
                Strict Multi-Module · 0.01 Lot Fixed · Max 2 Pos · Auto-BE
              </div>
            </div>
            <div style={{ display: "flex", gap: 4 }}>
              {(["OFF", "LIVE"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  className={`pill ${ (uniStrat?.mode ?? unified?.mode ?? "LIVE") === m ? (m === "LIVE" ? "pill-bull" : "pill-bear") : "" }`}
                  style={{ cursor: "pointer", border: "1px solid var(--border)" }}
                  onClick={() => void setMode("PIP_UNIFIED", m, true)}
                >
                  {m}
                </button>
              ))}
            </div>
          </div>

          {/* Multi-Symbol Selector */}
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap", marginBottom: 8 }}>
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
                  className={`toolbar-chip ${uniSym === symOpt ? "active" : ""}`}
                  style={{ minBlockSize: 30, fontSize: 11, padding: "0 9px" }}
                >
                  {symOpt} {sInfo ? `${sInfo.confluence_score.toFixed(0)}` : ""}
                </button>
              );
            })}
            <button
              type="button"
              disabled={calibrating}
              onClick={() => {
                setCalibrating(true);
                void apiClient
                  .triggerUnifiedCalibration()
                  .then((r) => {
                    onNotify(lang === "fa" ? `کالیبراسیون: ${r.status}` : `Calibration: ${r.status}`);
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
              className="btn btn-primary"
              style={{ marginInlineStart: "auto", padding: "5px 10px", fontSize: 11 }}
            >
              {calibrating ? t(lang, "strat_calibrating") : t(lang, "strat_calibrate")}
            </button>
          </div>

          {unified?.calibration && unified.calibration.status === "COMPLETED" && (
            <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 8 }} className="tabular-nums">
              WF Calibrated ({unified.calibration.best_profile} ≥{unified.calibration.best_threshold}): WFE <b>{unified.calibration.wfe}</b> · PF <b>{unified.calibration.profit_factor}</b> · MC95 DD <b>{unified.calibration.mc95_dd_pct}%</b>
            </div>
          )}

          <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6, marginBottom: 10 }} className="tabular-nums">
            <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "8px" }}>
              <div style={{ fontSize: 10.5, color: "var(--text-3)" }}>{t(lang, "strat_confluence")}</div>
              <div className="ltr-val" style={{ fontSize: 14, fontWeight: 800, color: (uniEval?.confluence_score ?? 0) >= 70 ? "var(--bull)" : "var(--text-1)" }}>
                {uniEval ? `${uniEval.confluence_score.toFixed(0)} / 100` : t(lang, "strat_waiting_bar")}
              </div>
            </div>
            <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "8px" }}>
              <div style={{ fontSize: 10.5, color: "var(--text-3)" }}>{t(lang, "strat_regime_sess")}</div>
              <div style={{ fontSize: 11.5, fontWeight: 700 }}>
                {uniEval ? `${tRegime(lang, uniEval.regime)} · ${tSession(lang, uniEval.session)}` : "—"}
              </div>
            </div>
            <button
              type="button"
              onClick={() =>
                void apiClient
                  .toggleAutoTrade()
                  .then((st) => {
                    onNotify(`${t(lang, "hub_auto_trade")}: ${st.auto_trade ? t(lang, "on") : t(lang, "off")}`);
                    load();
                  })
                  .catch((e) => onNotify(String(e)))
              }
              style={{
                background: "var(--bg-2)",
                border: `1px solid ${unified?.auto_trade ? "rgba(8,153,129,0.5)" : "rgba(245,158,11,0.5)"}`,
                borderRadius: 8,
                padding: "8px",
                textAlign: "start",
                cursor: "pointer",
              }}
            >
              <div style={{ fontSize: 10.5, color: "var(--text-3)" }}>{t(lang, "strat_auto_tap")}</div>
              <div style={{ fontSize: 11.5, fontWeight: 700, color: unified?.auto_trade ? "var(--bull)" : "var(--warn)" }}>
                {unified?.auto_trade ? `${t(lang, "on")} (${unified.open_positions_count}/${unified.max_concurrent_positions})` : t(lang, "off")}
              </div>
            </button>
          </div>

          {unified?.last_auto_trade_skip_reason && (
            <div style={{ fontSize: 11, color: "var(--warn)", marginBottom: 8 }}>
              {t(lang, "strat_last_skip")}: <b>{unified.last_auto_trade_skip_reason}</b>
            </div>
          )}

          {uniEval && (
            <>
              <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 6 }}>
                <b>{t(lang, "strat_sub_votes")}</b> ({uniEval.filter_reason ?? "SIGNAL_ACTIVE"}):
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                {uniEval.modules.map((mod) => {
                  const ms = unified?.module_stats?.find((x) => x.module === mod.module);
                  return (
                    <div
                      key={mod.module}
                      style={{
                        background: "var(--bg-2)",
                        border: `1px solid ${mod.direction === 1 ? "rgba(8,153,129,0.5)" : mod.direction === -1 ? "rgba(242,54,69,0.5)" : "var(--border)"}`,
                        borderRadius: 8,
                        padding: "8px",
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11.5, fontWeight: 700 }}>
                        <span>{mod.module}</span>
                        <span style={{ color: mod.direction === 1 ? "var(--bull)" : mod.direction === -1 ? "var(--bear)" : "var(--text-3)" }}>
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
        </div>
      ) : legacyItems.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 20 }}>
          {t(lang, "strat_no_legacy")}
        </div>
      ) : (
        legacyItems.map((s) => {
          const lr = learnedMap.get(s.id);
          const pf = typeof s.profit_factor === "number" && s.profit_factor > 0 ? s.profit_factor : lr?.profit_factor;
          const surv = typeof s.survival_rate_pct === "number" && s.survival_rate_pct > 0 ? s.survival_rate_pct : lr?.survival_rate_pct;
          const isEvaluated = s.wfe > 0 || s.oos_trades > 0 || Boolean(pf);
          const rulesOpen = Boolean(expandedRules[s.id]);

          return (
            <div key={s.id} className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 13, color: "var(--text-1)" }}>
                    {s.id} · {s.name}
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 2 }}>
                    {s.family} {s.oos_trades > 0 ? `· ${s.oos_trades} OOS trades` : ""}
                  </div>
                </div>
                <div className="segmented" style={{ flexShrink: 0 }}>
                  {(["OFF", "SHADOW", "LIVE"] as const).map((m) => {
                    const cls =
                      s.mode === m ? (m === "LIVE" ? "active-live" : m === "SHADOW" ? "active-shadow" : "active-off") : "";
                    return (
                      <button key={m} type="button" className={`segmented-btn ${cls}`} onClick={() => void setMode(s.id, m, s.eligible_for_live)}>
                        {m}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }} className="tabular-nums">
                {isEvaluated ? (
                  <>
                    {pf !== undefined && (
                      <span className={`pill ${pf >= 1.2 ? "pill-bull" : "pill-warn"}`}>PF {pf.toFixed(2)}</span>
                    )}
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
    </div>
  );
}
