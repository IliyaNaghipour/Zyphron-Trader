import { useEffect, useState } from "react";

const TF_SECONDS: Record<string, number> = {
  "10s": 10,
  "30s": 30,
  "1m": 60,
  "5m": 300,
  "15m": 900,
  "30m": 1800,
  "1h": 3600,
  "1H": 3600,
  "4h": 14400,
  "4H": 14400,
  "1d": 86400,
  "1D": 86400,
};

function secondsUntilCandleClose(timeframe: string, nowMs: number): number {
  const nowSec = Math.floor(nowMs / 1000);
  const tf = timeframe.trim();
  if (tf === "1W" || tf === "1w") {
    const d = new Date(nowMs);
    const utcDay = d.getUTCDay(); // 0=Sun, 1=Mon, ...
    const daysToNextMon = utcDay === 0 ? 1 : 8 - utcDay;
    const nextMonMs = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() + daysToNextMon, 0, 0, 0);
    return Math.max(0, Math.floor((nextMonMs - nowMs) / 1000));
  }
  if (tf === "1M") {
    const d = new Date(nowMs);
    const nextMonthMs = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1, 0, 0, 0);
    return Math.max(0, Math.floor((nextMonthMs - nowMs) / 1000));
  }
  const period = TF_SECONDS[tf] ?? 900;
  return period - (nowSec % period);
}

function formatRemaining(totalSec: number): string {
  const s = Math.max(0, Math.floor(totalSec));
  const days = Math.floor(s / 86400);
  const hrs = Math.floor((s % 86400) / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  const hh = String(hrs).padStart(2, "0");
  const mm = String(mins).padStart(2, "0");
  const ss = String(secs).padStart(2, "0");
  if (days > 0) return `${days}d ${hh}:${mm}:${ss}`;
  if (hrs > 0) return `${hh}:${mm}:${ss}`;
  return `${mm}:${ss}`;
}

import { t, type AppLanguage } from "../i18n";

export function CandleCountdownBadge({ timeframe, compact = false, lang = "fa" }: { timeframe: string; compact?: boolean; lang?: AppLanguage }) {
  const [rem, setRem] = useState("00:00");

  useEffect(() => {
    const tick = () => {
      setRem(formatRemaining(secondsUntilCandleClose(timeframe, Date.now())));
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [timeframe]);

  return (
    <div
      className="countdown-badge tabular-nums"
      title={`${t(lang, "chart_countdown_tip")} (${timeframe})`}
      style={compact ? { fontSize: 10, padding: "1px 5px", lineHeight: 1.3 } : undefined}
    >
      ⏱ {rem}
    </div>
  );
}
