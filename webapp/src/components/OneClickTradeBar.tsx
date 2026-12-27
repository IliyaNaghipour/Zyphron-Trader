import { useState } from "react";
import { apiClient } from "../api/client";
import { estimateUsdRisk, formatPrice, getContractMultiplier, getDefaultSlOffset, getSymbolDigits } from "../utils/symbolFormat";

import { t, type AppLanguage } from "../i18n";

interface OneClickTradeBarProps {
  lang?: AppLanguage;
  symbol: string;
  lastPrice: number;
  bid?: number | null;
  ask?: number | null;
  equity?: number | null;
  marketClosed?: boolean;
  onOrderSubmitted?: (positions?: Record<string, unknown>[], equity?: number | null) => void;
  onNotify: (msg: string) => void;
}

const LOT_PRESETS = [0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0];
const RISK_PRESETS = [0.25, 0.5, 1.0, 2.0];

export function OneClickTradeBar({
  lang = "fa",
  symbol,
  lastPrice,
  bid,
  ask,
  equity,
  marketClosed = false,
  onOrderSubmitted,
  onNotify,
}: OneClickTradeBarProps) {
  const [sizingMode, setSizingMode] = useState<"LOTS" | "RISK_PCT">("LOTS");
  const [lots, setLots] = useState(0.01);
  const [riskPct, setRiskPct] = useState(0.5);
  const [armedSide, setArmedSide] = useState<"BUY" | "SELL" | null>(null);

  const sellPx = bid && bid > 0 ? bid : lastPrice;
  const buyPx = ask && ask > 0 ? ask : lastPrice;
  const digits = getSymbolDigits(symbol);
  const hasPrice = sellPx > 0 && buyPx > 0;
  const disabled = !hasPrice || marketClosed;
  const spreadLabel = bid && ask && ask >= bid ? (ask - bid).toFixed(digits) : null;
  const slOffset = getDefaultSlOffset(symbol);
  const refMidPx = sellPx > 0 && buyPx > 0 ? (sellPx + buyPx) / 2 : lastPrice;
  const estRiskUsd =
    sizingMode === "LOTS"
      ? refMidPx > 0
        ? estimateUsdRisk(symbol, lots, refMidPx, refMidPx + slOffset)
        : lots * slOffset * getContractMultiplier(symbol)
      : ((equity && equity > 0 ? equity : 100) * riskPct) / 100;

  const submit = async (side: "BUY" | "SELL") => {
    if (disabled) return;
    if (armedSide !== side) {
      setArmedSide(side);
      window.setTimeout(() => setArmedSide((cur) => (cur === side ? null : cur)), 2500);
      return;
    }
    setArmedSide(null);
    const refPx = side === "BUY" ? buyPx : sellPx;
    const sl = side === "BUY" ? refPx - slOffset : refPx + slOffset;
    const slRounded = Number(sl.toFixed(digits));
    try {
      const prev = await apiClient.previewTrade({
        symbol,
        direction: side,
        sizing_mode: sizingMode,
        lots: sizingMode === "LOTS" ? Math.max(0.01, lots) : undefined,
        risk_pct: sizingMode === "RISK_PCT" ? riskPct : 0.5,
        sl_price: slRounded,
      });
      if (!prev.confirm_token) {
        throw new Error(prev.error || "Missing server confirm token");
      }
      const res = await apiClient.quickOrder({
        symbol,
        direction: side,
        sizing_mode: sizingMode,
        lots: sizingMode === "LOTS" ? Math.max(0.01, lots) : undefined,
        risk_pct: sizingMode === "RISK_PCT" ? riskPct : 0.5,
        sl_price: slRounded,
        confirm_token: prev.confirm_token,
      });
      onNotify(`${side} ${symbol} (${sizingMode === "LOTS" ? `${lots} lot` : `${riskPct}%`}): ${res.status}`);
      onOrderSubmitted?.(res.positions, res.equity);
    } catch (err) {
      onNotify(`Blocked: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  return (
    <div style={{ background: "var(--bg-1)", borderBottom: "1px solid var(--border)", flexShrink: 0, padding: "4px 8px" }}>
      <div style={{ display: "grid", gridTemplateColumns: "1fr auto 1fr", gap: 6, alignItems: "center" }}>
        <button
          type="button"
          disabled={disabled}
          className={`oc-btn oc-btn-sell tabular-nums ${armedSide === "SELL" ? "armed" : ""}`}
          style={{ minBlockSize: 34, padding: "3px 8px", flexDirection: "row", gap: 5 }}
          onClick={() => void submit("SELL")}
        >
          <span style={{ fontSize: 10, opacity: 0.9 }}>
            {marketClosed ? t(lang, "chart_closed") : armedSide === "SELL" ? t(lang, "oc_confirm_sell") : "SELL"}
          </span>
          <span className="ltr-val" style={{ fontSize: 12 }}>{formatPrice(symbol, sellPx)}</span>
        </button>

        <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
          <button
            type="button"
            className="pill"
            style={{ fontSize: 9.5, padding: "2px 6px", cursor: "pointer", background: "var(--bg-3)" }}
            title={lang === "fa" ? "تغییر بین لات / درصد ریسک" : "Switch lots / risk %"}
            onClick={() => setSizingMode((m) => (m === "LOTS" ? "RISK_PCT" : "LOTS"))}
          >
            {sizingMode === "LOTS" ? t(lang, "oc_lots") : "%"}
          </button>
          {sizingMode === "LOTS" ? (
            <select
              value={LOT_PRESETS.includes(lots) ? lots : "custom"}
              onChange={(e) => {
                if (e.target.value !== "custom") setLots(Number(e.target.value));
              }}
              className="ltr-val"
              style={{
                background: "var(--bg-2)",
                color: "var(--text-1)",
                border: "1px solid var(--border-strong)",
                borderRadius: 6,
                padding: "4px 4px",
                fontSize: 11,
                fontWeight: 700,
              }}
            >
              {LOT_PRESETS.map((v) => (
                <option key={v} value={v}>
                  {v.toFixed(2)}
                </option>
              ))}
            </select>
          ) : (
            <select
              value={riskPct}
              onChange={(e) => setRiskPct(Number(e.target.value))}
              className="ltr-val"
              style={{
                background: "var(--bg-2)",
                color: "var(--text-1)",
                border: "1px solid var(--border-strong)",
                borderRadius: 6,
                padding: "4px 4px",
                fontSize: 11,
                fontWeight: 700,
              }}
            >
              {RISK_PRESETS.map((r) => (
                <option key={r} value={r}>
                  {r.toFixed(2)}%
                </option>
              ))}
            </select>
          )}
        </div>

        <button
          type="button"
          disabled={disabled}
          className={`oc-btn oc-btn-buy tabular-nums ${armedSide === "BUY" ? "armed" : ""}`}
          style={{ minBlockSize: 34, padding: "3px 8px", flexDirection: "row", gap: 5 }}
          onClick={() => void submit("BUY")}
        >
          <span style={{ fontSize: 10, opacity: 0.9 }}>
            {marketClosed ? t(lang, "chart_closed") : armedSide === "BUY" ? t(lang, "oc_confirm_buy") : "BUY"}
          </span>
          <span className="ltr-val" style={{ fontSize: 12 }}>{formatPrice(symbol, buyPx)}</span>
        </button>
      </div>
      <div
        className="tabular-nums"
        style={{
          display: "flex",
          justifyContent: "center",
          gap: 10,
          fontSize: 9.5,
          color: "var(--text-3)",
          paddingTop: 2,
        }}
      >
        <span className="ltr-val">SL {slOffset}</span>
        <span>{t(lang, "oc_est_risk")} <span className="ltr-val">~${estRiskUsd.toFixed(2)}</span></span>
        {spreadLabel !== null && <span>{t(lang, "watch_spread")} <span className="ltr-val">{spreadLabel}</span></span>}
      </div>
    </div>
  );
}
