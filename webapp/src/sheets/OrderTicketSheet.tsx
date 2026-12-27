import { useEffect, useState } from "react";
import { apiClient, type TradePreviewResponse } from "../api/client";
import {
  estimateUsdRisk,
  getContractMultiplier,
  getDefaultSlOffset,
  getPipSize,
  getSymbolDigits,
} from "../utils/symbolFormat";
import { t, type AppLanguage } from "../i18n";
import { BottomSheet } from "./BottomSheet";

export function OrderTicketSheet({
  lang = "fa",
  open,
  symbol,
  lastPrice,
  equity = null,
  onOrderSubmitted,
  onNotify,
  onClose,
}: {
  lang?: AppLanguage;
  open: boolean;
  symbol: string;
  lastPrice: number;
  equity?: number | null;
  onOrderSubmitted?: (positions?: Record<string, unknown>[], equity?: number | null) => void;
  onNotify: (msg: string) => void;
  onClose: () => void;
}) {
  const digits = getSymbolDigits(symbol);
  const slOff = getDefaultSlOffset(symbol);
  const pipSize = getPipSize(symbol);
  const [orderType, setOrderType] = useState<"MARKET" | "LIMIT" | "STOP">("MARKET");
  const [direction, setDirection] = useState<"BUY" | "SELL">("BUY");
  const [sizingMode, setSizingMode] = useState<"RISK_PCT" | "LOTS">("RISK_PCT");
  const [lots, setLots] = useState(0.01);
  const [riskPct, setRiskPct] = useState(0.5);
  const [targetPx, setTargetPx] = useState("");
  const [slPx, setSlPx] = useState("");
  const [tpPx, setTpPx] = useState("");
  const [preview, setPreview] = useState<TradePreviewResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  useEffect(() => {
    if (!open || lastPrice <= 0) return;
    const sign = direction === "BUY" ? 1 : -1;
    setTargetPx(lastPrice.toFixed(digits));
    setSlPx((lastPrice - sign * slOff).toFixed(digits));
    setTpPx((lastPrice + sign * slOff * 2).toFixed(digits));
  }, [open, symbol, direction, lastPrice, digits, slOff]);

  const entryNum = orderType === "MARKET" ? lastPrice : Number(targetPx) || lastPrice;
  const slNum = Number(slPx) || 0;
  const tpNum = Number(tpPx) || 0;
  const slDist = slNum > 0 && entryNum > 0 ? Math.abs(entryNum - slNum) : 0;
  const tpDist = tpNum > 0 && entryNum > 0 ? Math.abs(tpNum - entryNum) : 0;
  const localRr = slDist > 0 && tpDist > 0 ? tpDist / slDist : 0;

  // Local fallback math via symbolFormat.ts when API preview is loading or unavailable
  const effEquity = equity && equity > 0 ? equity : 10_000;
  const localSlPips = pipSize > 0 ? slDist / pipSize : 0;
  const localMult = getContractMultiplier(symbol);
  const symU = symbol.toUpperCase();
  const fxQuote = symU.endsWith("JPY") && entryNum > 0 ? 1 / entryNum : 1;
  const localRecLots =
    sizingMode === "LOTS"
      ? lots
      : slDist > 0
        ? Math.max(0.01, Math.floor(((effEquity * (riskPct / 100)) / (slDist * localMult * fxQuote)) * 100) / 100)
        : 0.01;
  const localRiskUsd =
    sizingMode === "LOTS"
      ? estimateUsdRisk(symbol, lots, entryNum, slNum)
      : estimateUsdRisk(symbol, localRecLots, entryNum, slNum);

  useEffect(() => {
    if (!open || slNum <= 0 || entryNum <= 0) {
      setPreview(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setPreviewLoading(true);
      void apiClient
        .previewTrade({
          symbol,
          direction,
          sizing_mode: sizingMode,
          risk_pct: sizingMode === "RISK_PCT" ? riskPct : undefined,
          lots: sizingMode === "LOTS" ? lots : undefined,
          entry_price: orderType === "MARKET" ? undefined : entryNum,
          sl_price: slNum,
          tp_price: tpNum > 0 ? tpNum : undefined,
        })
        .then((res) => {
          if (!cancelled) setPreview(res);
        })
        .catch(() => {
          if (!cancelled) setPreview(null);
        })
        .finally(() => {
          if (!cancelled) setPreviewLoading(false);
        });
    }, 220);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [open, symbol, direction, orderType, sizingMode, lots, riskPct, entryNum, slNum, tpNum]);

  const dispSlPips = preview ? preview.sl_pips : localSlPips;
  const dispLots = preview ? preview.recommended_lots : localRecLots;
  const dispRiskUsd = preview ? preview.exact_risk_usd : localRiskUsd;
  const dispRr = preview?.rr_ratio ?? (localRr > 0 ? localRr : null);
  const dispSpreadPct = preview?.spread_pct_of_sl ?? null;

  const warnings: string[] = [];
  if (preview?.error) warnings.push(preview.error);
  if (preview?.news_blocked && preview.news_reason) {
    warnings.push(lang === "fa" ? `محافظ خبر: ${preview.news_reason}` : `News Guard: ${preview.news_reason}`);
  }
  if (preview?.rollover_blocked) {
    warnings.push(lang === "fa" ? "بازه خاموشی رول‌اوور فعال است" : "FX Rollover Blackout active");
  }
  if (preview?.warnings?.length) {
    for (const w of preview.warnings) {
      if (!warnings.includes(w)) warnings.push(w);
    }
  }

  const submit = async () => {
    if (slNum <= 0) {
      onNotify(t(lang, "tk_sl_required"));
      return;
    }
    try {
      if (orderType === "MARKET") {
        let tok = preview?.confirm_token;
        if (!tok) {
          const freshPrev = await apiClient.previewTrade({
            symbol,
            direction,
            sizing_mode: sizingMode,
            lots: sizingMode === "LOTS" ? lots : undefined,
            risk_pct: sizingMode === "RISK_PCT" ? riskPct : undefined,
            sl_price: slNum,
            tp_price: tpNum > 0 ? tpNum : undefined,
          });
          tok = freshPrev.confirm_token;
        }
        if (!tok) {
          throw new Error(lang === "fa" ? "توکن تأیید سرور دریافت نشد" : "Missing server confirm token");
        }
        const res = await apiClient.quickOrder({
          symbol,
          direction,
          sizing_mode: sizingMode,
          lots: sizingMode === "LOTS" ? lots : undefined,
          risk_pct: sizingMode === "RISK_PCT" ? riskPct : undefined,
          sl_price: slNum,
          tp1_price: tpNum > 0 ? tpNum : undefined,
          confirm_token: tok,
        });
        const sideLbl = lang === "fa" ? (direction === "BUY" ? "خرید" : "فروش") : direction;
        onNotify(
          lang === "fa"
            ? `${sideLbl} ${sizingMode === "LOTS" ? `${lots.toFixed(2)} لات` : `${riskPct}%`} ${symbol}: ${res.status}`
            : `${direction} ${sizingMode === "LOTS" ? `${lots.toFixed(2)} lot` : `${riskPct}%`} ${symbol}: ${res.status}`,
        );
        onOrderSubmitted?.(res.positions, res.equity);
      } else {
        const pendingLots = Math.max(0.01, Number(dispLots.toFixed(2)));
        const res = await apiClient.submitPendingOrder({
          symbol,
          direction,
          order_type: orderType,
          lots: pendingLots,
          target_price: entryNum,
          sl_price: slNum,
          tp_price: tpNum > 0 ? tpNum : undefined,
        });
        const sideLbl = lang === "fa" ? (direction === "BUY" ? "خرید" : "فروش") : direction;
        onNotify(
          lang === "fa"
            ? `سفارش ${orderType} ${sideLbl} ${pendingLots.toFixed(2)} ${symbol}: ${res.status}`
            : `${orderType} ${direction} ${pendingLots.toFixed(2)} ${symbol}: ${res.status}`,
        );
        onOrderSubmitted?.();
      }
      onClose();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      onNotify(lang === "fa" ? `خطای ثبت سفارش: ${msg}` : `Order error: ${msg}`);
    }
  };

  return (
    <BottomSheet open={open} title={`${t(lang, "tk_title")} · ${symbol}`} onClose={onClose}>
      <div className="segmented" style={{ display: "flex", width: "100%", marginBottom: 10 }}>
        {(["MARKET", "LIMIT", "STOP"] as const).map((ot) => (
          <button
            key={ot}
            type="button"
            className={`segmented-btn ${orderType === ot ? "active-shadow" : ""}`}
            style={{ flex: 1, padding: "7px 4px", fontSize: 11 }}
            onClick={() => setOrderType(ot)}
          >
            {ot === "MARKET" ? t(lang, "tk_market") : ot === "LIMIT" ? t(lang, "tk_limit") : t(lang, "tk_stop")}
          </button>
        ))}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 10 }}>
        <button
          type="button"
          className={`btn ${direction === "BUY" ? "btn-bull" : ""}`}
          onClick={() => setDirection("BUY")}
        >
          {t(lang, "tk_buy")}
        </button>
        <button
          type="button"
          className={`btn ${direction === "SELL" ? "btn-bear" : ""}`}
          onClick={() => setDirection("SELL")}
        >
          {t(lang, "tk_sell")}
        </button>
      </div>

      {/* Sizing Mode Toggle: LOTS vs RISK % */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 8, gap: 8 }}>
        <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "tk_sizing")}</span>
        <div className="segmented" style={{ padding: 2 }}>
          <button
            type="button"
            className={`segmented-btn ${sizingMode === "RISK_PCT" ? "active-shadow" : ""}`}
            style={{ padding: "4px 10px", fontSize: 10 }}
            onClick={() => setSizingMode("RISK_PCT")}
          >
            {t(lang, "oc_risk_pct")}
          </button>
          <button
            type="button"
            className={`segmented-btn ${sizingMode === "LOTS" ? "active-shadow" : ""}`}
            style={{ padding: "4px 10px", fontSize: 10 }}
            onClick={() => setSizingMode("LOTS")}
          >
            {t(lang, "oc_lots")}
          </button>
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 10 }}>
        <div>
          {sizingMode === "LOTS" ? (
            <>
              <div className="section-label" style={{ marginBottom: 4 }}>{t(lang, "tk_vol_lots")}</div>
              <input
                type="number"
                step="0.01"
                min="0.01"
                value={lots}
                onChange={(e) => setLots(Math.max(0.01, Number(e.target.value) || 0.01))}
                className="search-input tabular-nums"
                style={{ marginBottom: 0 }}
              />
            </>
          ) : (
            <>
              <div className="section-label" style={{ marginBottom: 4 }}>{t(lang, "tk_risk_auto")}</div>
              <input
                type="number"
                step="0.1"
                min="0.05"
                max="5"
                value={riskPct}
                onChange={(e) => setRiskPct(Math.max(0.05, Math.min(5, Number(e.target.value) || 0.5)))}
                className="search-input tabular-nums"
                style={{ marginBottom: 0 }}
              />
            </>
          )}
        </div>
        <div>
          <div className="section-label" style={{ marginBottom: 4 }}>
            {orderType === "MARKET" ? t(lang, "tk_mkt_price") : t(lang, "tk_target_price")}
          </div>
          <input
            type="number"
            step={10 ** -digits}
            disabled={orderType === "MARKET"}
            value={orderType === "MARKET" ? lastPrice.toFixed(digits) : targetPx}
            onChange={(e) => setTargetPx(e.target.value)}
            className="search-input tabular-nums"
            style={{ marginBottom: 0, opacity: orderType === "MARKET" ? 0.6 : 1 }}
          />
        </div>
        <div>
          <div className="section-label" style={{ marginBottom: 4 }}>{t(lang, "tk_sl")}</div>
          <input
            type="number"
            step={10 ** -digits}
            value={slPx}
            onChange={(e) => setSlPx(e.target.value)}
            className="search-input tabular-nums"
            style={{ marginBottom: 0 }}
          />
        </div>
        <div>
          <div className="section-label" style={{ marginBottom: 4 }}>{t(lang, "tk_tp")}</div>
          <input
            type="number"
            step={10 ** -digits}
            value={tpPx}
            onChange={(e) => setTpPx(e.target.value)}
            className="search-input tabular-nums"
            style={{ marginBottom: 0 }}
          />
        </div>
      </div>

      {/* Live Pre-Trade Preview Card */}
      <div
        className="card tabular-nums"
        style={{
          marginBottom: 12,
          padding: "9px 11px",
          borderColor: preview && !preview.valid ? "var(--bear)" : undefined,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
          <span className="section-label" style={{ marginBottom: 0 }}>
            {t(lang, "tk_preview")} {previewLoading ? "…" : preview ? "· LIVE" : "· EST"}
          </span>
          {preview && (
            <span className={`pill ${preview.valid ? "pill-bull" : "pill-bear"}`}>
              {preview.valid ? t(lang, "tk_valid") : t(lang, "tk_invalid")}
            </span>
          )}
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6, fontSize: 11 }}>
          <div>
            <div style={{ fontSize: 9, color: "var(--text-3)" }}>{t(lang, "tk_sl_dist")}</div>
            <div style={{ fontWeight: 700 }}>{dispSlPips.toFixed(1)} pips</div>
          </div>
          <div>
            <div style={{ fontSize: 9, color: "var(--text-3)" }}>{t(lang, "tk_rec_lots")}</div>
            <div style={{ fontWeight: 700, color: "#60a5fa" }}>{dispLots.toFixed(2)} lot</div>
          </div>
          <div>
            <div style={{ fontSize: 9, color: "var(--text-3)" }}>{t(lang, "tk_exact_risk")}</div>
            <div style={{ fontWeight: 700, color: "var(--warn)" }}>
              ${dispRiskUsd.toFixed(2)}
              {preview ? ` (${preview.risk_pct.toFixed(2)}%)` : ""}
            </div>
          </div>
          <div>
            <div style={{ fontSize: 9, color: "var(--text-3)" }}>{t(lang, "tk_rr")}</div>
            <div style={{ fontWeight: 700 }}>{dispRr && dispRr > 0 ? `1:${dispRr.toFixed(2)}` : "—"}</div>
          </div>
          <div>
            <div style={{ fontSize: 9, color: "var(--text-3)" }}>{t(lang, "tk_spread_sl")}</div>
            <div
              style={{
                fontWeight: 700,
                color: dispSpreadPct !== null && dispSpreadPct > 12 ? "var(--bear)" : "var(--text-1)",
              }}
            >
              {dispSpreadPct !== null ? `${dispSpreadPct.toFixed(1)}%` : "—"}
            </div>
          </div>
          <div>
            <div style={{ fontSize: 9, color: "var(--text-3)" }}>{t(lang, "tk_heat_after")}</div>
            <div style={{ fontWeight: 700 }}>
              {preview ? `${preview.portfolio_heat_after_pct.toFixed(2)}%` : "—"}
            </div>
          </div>
        </div>
        {warnings.length > 0 && (
          <div style={{ marginTop: 7, paddingTop: 6, borderTop: "1px solid var(--border)", display: "flex", flexDirection: "column", gap: 3 }}>
            {warnings.map((w, idx) => (
              <div key={idx} style={{ fontSize: 10, color: "var(--bear)", fontWeight: 600 }}>
                ⚠ {w}
              </div>
            ))}
          </div>
        )}
      </div>

      <button
        type="button"
        disabled={preview !== null && !preview.valid}
        className={`btn ${direction === "BUY" ? "btn-bull" : "btn-bear"}`}
        style={{ width: "100%", padding: "11px", fontWeight: 700 }}
        onClick={() => void submit()}
      >
        {t(lang, "tk_submit")} {orderType === "MARKET" ? t(lang, "tk_market") : orderType === "LIMIT" ? t(lang, "tk_limit") : t(lang, "tk_stop")} {direction === "BUY" ? t(lang, "tk_buy") : t(lang, "tk_sell")} {dispLots.toFixed(2)} {symbol}
      </button>
    </BottomSheet>
  );
}
