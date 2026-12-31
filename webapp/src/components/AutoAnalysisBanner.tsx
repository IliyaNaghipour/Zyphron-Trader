import { useEffect, useState } from "react";
import { apiClient, type AutoAnalysisResponse } from "../api/client";

export type AutoAnalysisData = AutoAnalysisResponse;

interface AutoAnalysisBannerProps {
  symbol: string;
  timeframe: string;
  enabled: boolean;
  lang?: "fa" | "en";
  refreshKey?: string;
  onData?: (data: AutoAnalysisData | null) => void;
}

export function AutoAnalysisBanner({ symbol, timeframe, enabled, lang = "en", refreshKey = "", onData }: AutoAnalysisBannerProps) {
  const [data, setData] = useState<AutoAnalysisData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const isFa = lang === "fa";

  useEffect(() => {
    if (!enabled) {
      setData(null);
      onData?.(null);
      return;
    }
    let alive = true;
    const load = () => {
      apiClient
        .getChartAutoAnalysis(symbol, timeframe)
        .then((res) => {
          if (alive) {
            setData(res);
            setErr(null);
            onData?.(res);
          }
        })
        .catch((e) => {
          if (alive) {
            setErr(e instanceof Error ? e.message : "Failed");
            onData?.(null);
          }
        });
    };
    const debounce = window.setTimeout(load, refreshKey ? 220 : 0);
    const id = window.setInterval(load, 20000);
    return () => {
      alive = false;
      window.clearTimeout(debounce);
      window.clearInterval(id);
    };
  }, [symbol, timeframe, enabled, refreshKey, onData]);

  if (!enabled) return null;

  const stState = data?.summary?.structure_state || data?.summary?.bias || "RANGING";
  const isBull = stState.includes("BULL");
  const isBear = stState.includes("BEAR");
  const armed = data?.armed_setup && data.armed_setup.status === "ARMED" ? data.armed_setup : null;

  return (
    <div className="auto-analysis-strip" role="status" aria-live="polite">
      {err && <span style={{ color: "#fb7185", flexShrink: 0 }}>{err}</span>}
      {!err && !data && <span style={{ flexShrink: 0 }}>{isFa ? "تحلیل ساختار..." : "Analyzing..."}</span>}
      {!err && data && !data.available && (
        <span style={{ flexShrink: 0 }}>{isFa ? `داده کم (${data.reason ?? ""})` : `Low bars (${data.reason ?? ""})`}</span>
      )}
      {!err && data && data.available && data.summary && (
        <>
          <span className={`pill ${isBull ? "pill-bull" : isBear ? "pill-bear" : ""}`} style={{ flexShrink: 0, padding: "1px 6px" }}>
            {stState}
          </span>
          <span className={`pill ${data.summary.is_mid_range ? "pill-warn" : "pill-accent"}`} style={{ flexShrink: 0, padding: "1px 6px" }}>
            {data.summary.range_zone} {Math.round(data.summary.range_pos * 100)}%
          </span>
          {armed && (
            <span className="pill pill-warn ltr-val" style={{ flexShrink: 0, padding: "1px 6px" }}>
              {armed.direction === 1 ? "ARM▲" : "ARM▼"} R:{armed.retest_zone} · B:{armed.breakout_level} ({armed.ttl_bars}b)
            </span>
          )}
          <span className="ltr-val" style={{ color: "var(--text-3)", flexShrink: 0 }}>
            TL:{data.trendlines?.length ?? 0} · SR:{data.sr_zones.length}
            {(data.fvg_zones?.length ?? 0) > 0 ? ` · FVG:${data.fvg_zones?.length}` : ""}
            {(data.order_blocks?.length ?? 0) > 0 ? ` · OB:${data.order_blocks?.length}` : ""}
            {data.bars_analyzed ? ` · ${data.bars_analyzed}b` : ""}
            {data.summary.trendline_break_dir ? (data.summary.trendline_break_dir === 1 ? " · BRK▲" : " · BRK▼") : ""}
          </span>
          {data.summary.magnetic_target_price > 0 && (
            <span className="ltr-val" style={{ color: "var(--text-3)", flexShrink: 0 }}>
              {data.summary.magnetic_target_kind === "LOWER_1_POOL" ? "1L" : "3H"}: {data.summary.magnetic_target_price}
            </span>
          )}
        </>
      )}
    </div>
  );
}
