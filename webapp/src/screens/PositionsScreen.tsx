import { useEffect, useMemo, useState } from "react";
import { apiClient, type TradeProposalItem } from "../api/client";
import { type PositionSltpAmend } from "../chart/PositionOverlay";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { t, type AppLanguage } from "../i18n";
import { computeJournalMetrics } from "../utils/journalAnalytics";
import { estimateUsdPnl, formatLots, formatPrice, getSymbolDigits } from "../utils/symbolFormat";
import { formatCountdown, formatDuration, formatLocalTime, formatRelativeTime } from "../utils/timeFormat";

type PosTab = "OPEN" | "PROPOSALS" | "HISTORY";
type PropFilter = "PENDING" | "EXECUTED" | "ALL";

export function PositionsScreen({
  lang = "fa",
  openPositions: propPositions,
  pendingOrders: propPendingOrders,
  balance: propBalance,
  equity: propEquity,
  unrealizedPnl: propUnrealized,
  freeMargin: propFreeMargin,
  brokerConnected: propBrokerConnected,
  liveTick,
  liveTicksBySymbol,
  onRefreshPositions,
  onAmendPositionSltp,
  onNotify,
  onInspectTrade,
}: {
  lang?: AppLanguage;
  openPositions?: Record<string, unknown>[];
  pendingOrders?: Record<string, unknown>[];
  balance?: number | null;
  equity?: number | null;
  unrealizedPnl?: number;
  freeMargin?: number | null;
  brokerConnected?: boolean;
  liveTick?: { symbol: string; bid: number; ask: number; tsMs: number } | null;
  liveTicksBySymbol?: Record<string, { symbol: string; bid: number; ask: number; tsMs: number }>;
  onRefreshPositions?: () => void;
  onAmendPositionSltp?: (posId: number, opts: PositionSltpAmend) => void;
  onNotify: (msg: string) => void;
  onInspectTrade?: (tsSec: number, symbol?: string) => void;
}) {
  const [tab, setTab] = useState<PosTab>("OPEN");
  const [propFilter, setPropFilter] = useState<PropFilter>("PENDING");
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [localBalance, setLocalBalance] = useState<number | null>(null);
  const [localEquity, setLocalEquity] = useState<number | null>(null);
  const [localBrokerConnected, setLocalBrokerConnected] = useState(false);
  const [localPositions, setLocalPositions] = useState<Record<string, unknown>[]>([]);
  const [localPendingOrders, setLocalPendingOrders] = useState<Record<string, unknown>[]>([]);
  const [proposals, setProposals] = useState<TradeProposalItem[]>([]);
  const [history, setHistory] = useState<Record<string, unknown>[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyHasMore, setHistoryHasMore] = useState(false);
  const [historyClosingOnly, setHistoryClosingOnly] = useState(false);
  const [historyLoadingMore, setHistoryLoadingMore] = useState(false);
  const [proposalLots, setProposalLots] = useState<Record<string, number>>({});
  const [editingPosId, setEditingPosId] = useState<number | null>(null);
  const [editSl, setEditSl] = useState("");
  const [editTp, setEditTp] = useState("");
  const [confirmCloseTarget, setConfirmCloseTarget] = useState<{ pid: number; sym: string } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const isFa = lang === "fa";
  const positions = propPositions ?? localPositions;
  const pendingOrders = propPendingOrders ?? localPendingOrders;
  const equity = propEquity !== undefined ? propEquity : localEquity;
  const balance = propBalance !== undefined ? propBalance : localBalance;
  const brokerConnected = propBrokerConnected !== undefined ? propBrokerConnected : localBrokerConnected;

  // Live 1s clock for proposal expiry countdowns and open-position hold duration
  useEffect(() => {
    const id = window.setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => window.clearInterval(id);
  }, []);

  const loadProposals = (filter: PropFilter) => {
    const st = filter === "ALL" ? "" : filter;
    void apiClient
      .getProposals(st)
      .then((r) => setProposals(r.proposals))
      .catch(() => {});
  };

  const loadHistoryPage = (offset: number, append: boolean, closingOnly: boolean) => {
    if (append) setHistoryLoadingMore(true);
    void apiClient
      .getJournal({ limit: 100, offset, closingOnly })
      .then((r) => {
        setHistory((prev) => (append ? [...prev, ...r.trades] : r.trades));
        setHistoryTotal(typeof r.total === "number" ? r.total : append ? history.length + r.trades.length : r.trades.length);
        setHistoryHasMore(Boolean(r.has_more));
      })
      .catch(() => {})
      .finally(() => setHistoryLoadingMore(false));
  };

  const load = () => {
    setLoading(true);
    setError(null);
    onRefreshPositions?.();
    void apiClient
      .getPositions()
      .then((res) => {
        if (typeof res.balance === "number") setLocalBalance(res.balance);
        setLocalEquity(res.equity);
        setLocalBrokerConnected(Boolean(res.broker_connected));
        setLocalPositions(res.positions);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setLoading(false));
    void apiClient.getPendingOrders().then((r) => setLocalPendingOrders(r.orders)).catch(() => {});
    loadProposals(propFilter);
    loadHistoryPage(0, false, historyClosingOnly);
  };

  useEffect(() => {
    load();
  }, []);

  const computedPositions: Record<string, unknown>[] = positions.map((p): Record<string, unknown> => {
    const sym = String(p.symbol ?? "XAUUSD").toUpperCase();
    const dir = Number(p.direction ?? 1);
    const entry = Number(p.entry_price ?? p.actual_entry ?? 0);
    const lots = typeof p.lots === "number" ? p.lots : 0.01;
    const symTick =
      liveTicksBySymbol?.[sym] ?? (liveTick && liveTick.symbol.toUpperCase() === sym ? liveTick : null);
    const livePx = symTick
      ? dir === 1
        ? symTick.bid
        : symTick.ask
      : typeof p.current_price === "number"
        ? p.current_price
        : null;
    const pnl =
      livePx !== null && livePx > 0 && entry > 0
        ? Number(estimateUsdPnl(sym, dir, lots, entry, livePx).toFixed(2))
        : typeof p.unrealized_pnl === "number"
          ? p.unrealized_pnl
          : null;
    return { ...p, current_price: livePx, unrealized_pnl: pnl };
  });

  const totalUnrealized =
    propUnrealized !== undefined
      ? propUnrealized
      : computedPositions.reduce((sum, p) => sum + (typeof p.unrealized_pnl === "number" ? p.unrealized_pnl : 0), 0);

  const journalMetrics = useMemo(() => computeJournalMetrics(history), [history]);
  const pendingProposalCount = proposals.filter((p) => p.status === "PENDING" && (!p.expires_at_utc || p.expires_at_utc >= nowSec)).length;

  return (
    <div className="screen-scroll">
      <div className="screen-header">
        <span className="screen-title">{t(lang, "pos_title")}</span>
        <button type="button" className="btn" style={{ padding: "6px 12px", fontSize: 12 }} onClick={load}>
          {t(lang, "refresh")}
        </button>
      </div>

      {error && (
        <div className="card" style={{ marginBottom: 10, borderColor: "var(--bear)", color: "#fb7185", fontSize: 12 }}>
          {isFa ? `خطا در دریافت پوزیشن‌ها: ${error}` : `Failed to load positions: ${error}`}
        </div>
      )}

      {/* Synced Account Summary Strip (Single Source of Truth matching Hub & Brokers) */}
      <div className="hero-portfolio-card" style={{ padding: 14 }}>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 8 }} className="tabular-nums">
          <div style={{ minWidth: 0 }}>
            <div className="hero-sub-label">{isFa ? "اکوئیتی" : "Equity"}</div>
            <div className="ltr-val" style={{ fontSize: 13.5, fontWeight: 900, color: equity !== null ? "#34d399" : "var(--text-2)" }}>
              {equity !== null ? `$${equity.toFixed(2)}` : brokerConnected ? "$0.00" : "—"}
            </div>
          </div>
          <div style={{ minWidth: 0 }}>
            <div className="hero-sub-label">{isFa ? "بالانس" : "Balance"}</div>
            <div className="ltr-val" style={{ fontSize: 13.5, fontWeight: 800 }}>
              {balance !== null ? `$${balance.toFixed(2)}` : "—"}
            </div>
          </div>
          <div style={{ minWidth: 0 }}>
            <div className="hero-sub-label">{isFa ? "شناور" : "Floating"}</div>
            <div className="ltr-val" style={{ fontSize: 13.5, fontWeight: 800, color: totalUnrealized > 0 ? "#34d399" : totalUnrealized < 0 ? "#fb7185" : "var(--text-1)" }}>
              {positions.length > 0 ? `${totalUnrealized >= 0 ? "+" : ""}$${totalUnrealized.toFixed(2)}` : "$0.00"}
            </div>
          </div>
          <div style={{ minWidth: 0 }}>
            <div className="hero-sub-label">{isFa ? "آزاد" : "Free"}</div>
            <div className="ltr-val" style={{ fontSize: 13.5, fontWeight: 800 }}>
              {propFreeMargin !== undefined && propFreeMargin !== null ? `$${propFreeMargin.toFixed(0)}` : "—"}
            </div>
          </div>
        </div>
      </div>

      {/* 3 Tabs */}
      <div className="segmented" style={{ display: "flex", width: "100%", marginBottom: 12 }}>
        {(
          [
            { id: "OPEN", label: `${t(lang, "pos_tab_open")} (${positions.length})` },
            { id: "PROPOSALS", label: `${t(lang, "pos_tab_proposals")} (${pendingProposalCount})` },
            { id: "HISTORY", label: `${t(lang, "pos_tab_history")} (${historyTotal || history.length})` },
          ] as { id: PosTab; label: string }[]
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

      {/* TAB 1: OPEN POSITIONS */}
      {tab === "OPEN" && (
        <>
          {loading && positions.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 28 }}>{t(lang, "loading")}</div>
          ) : positions.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 28 }}>{t(lang, "pos_empty_open")}</div>
          ) : (
            computedPositions.map((p, i) => {
              const pid = Number(p.broker_position_id ?? i);
              const sym = String(p.symbol ?? "XAUUSD");
              const dir = Number(p.direction ?? 1);
              const isLong = dir === 1;
              const volCents = Number(p.volume_cents ?? 0);
              const lots = typeof p.lots === "number" ? p.lots : 0.01;
              const lotsLabel = typeof p.lots === "number" ? `${p.lots.toFixed(2)} lot` : volCents > 0 ? formatLots(sym, volCents) : "";
              const entryPx = Number(p.entry_price ?? p.actual_entry ?? 0);
              const curPx = typeof p.current_price === "number" ? p.current_price : null;
              const pnl = typeof p.unrealized_pnl === "number" ? p.unrealized_pnl : null;
              const slPx = typeof p.stop_loss === "number" && p.stop_loss > 0 ? p.stop_loss : null;
              const tpPx = typeof p.take_profit === "number" && p.take_profit > 0 ? p.take_profit : null;
              const openTsMs = typeof p.open_ts_ms === "number" && p.open_ts_ms > 0 ? p.open_ts_ms : null;

              const rDist = slPx !== null && entryPx > 0 ? Math.abs(entryPx - slPx) : 0;
              const rNow = rDist > 0 && curPx !== null && curPx > 0 ? ((curPx - entryPx) * dir) / rDist : null;

              // Visual SL <-> Entry <-> TP progress calculation
              let barEntryPct = 35;
              let barCurPct: number | null = null;
              if (slPx !== null && tpPx !== null && curPx !== null && Math.abs(tpPx - slPx) > 1e-9) {
                if (isLong) {
                  barEntryPct = Math.max(5, Math.min(95, ((entryPx - slPx) / (tpPx - slPx)) * 100));
                  barCurPct = Math.max(2, Math.min(98, ((curPx - slPx) / (tpPx - slPx)) * 100));
                } else {
                  barEntryPct = Math.max(5, Math.min(95, ((slPx - entryPx) / (slPx - tpPx)) * 100));
                  barCurPct = Math.max(2, Math.min(98, ((slPx - curPx) / (slPx - tpPx)) * 100));
                }
              }

              return (
                <div key={String(p.client_order_id ?? p.position_group_id ?? i)} className="card perf-region">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8, marginBottom: 6 }}>
                    <div>
                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <strong style={{ fontSize: 15 }}>{sym}</strong>
                        <span className={`pill ${isLong ? "pill-bull" : "pill-bear"}`}>{isLong ? "BUY" : "SELL"}</span>
                        {lotsLabel && <span className="pill tabular-nums ltr-val">{lotsLabel}</span>}
                        {Boolean(p.is_risk_free) && (
                          <span className="pill pill-bull" style={{ fontSize: 10 }}>🔒 {t(lang, "pos_rf_badge")}</span>
                        )}
                      </div>
                      <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 3 }}>
                        {openTsMs ? (
                          <>
                            🕒 <span className="ltr-val">{formatLocalTime(openTsMs, lang)}</span>{" "}
                            <span>({formatDuration(openTsMs, lang, nowSec * 1000)})</span>
                          </>
                        ) : (
                          <span>#{pid}</span>
                        )}
                      </div>
                    </div>
                    <div style={{ textAlign: "end" }} className="tabular-nums">
                      {pnl !== null && (
                        <div className="ltr-val" style={{ fontSize: 16, fontWeight: 900, color: pnl >= 0 ? "#34d399" : "#fb7185" }}>
                          {pnl >= 0 ? "+" : ""}${pnl.toFixed(2)}
                        </div>
                      )}
                      {rNow !== null && (
                        <div className="ltr-val" style={{ fontSize: 10.5, fontWeight: 700, color: rNow >= 0 ? "#6ee7b7" : "#fda4af" }}>
                          {rNow >= 0 ? "+" : ""}{rNow.toFixed(2)}R
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Visual SL <-> Entry <-> TP Track */}
                  {slPx !== null && tpPx !== null && barCurPct !== null ? (
                    <div className="sl-tp-wrap">
                      <div className="sl-tp-labels tabular-nums ltr-val">
                        <span style={{ color: "#fb7185" }}>SL {formatPrice(sym, slPx)}</span>
                        <span style={{ color: "#93c5fd" }}>E {formatPrice(sym, entryPx)}</span>
                        <span style={{ color: "#34d399" }}>TP {formatPrice(sym, tpPx)}</span>
                      </div>
                      <div className="sl-tp-track">
                        <div className="sl-tp-entry-tick" style={{ left: `${barEntryPct}%` }} />
                        <div className="sl-tp-marker" style={{ left: `${barCurPct}%` }} />
                      </div>
                    </div>
                  ) : (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 12, fontSize: 12, color: "var(--text-2)", margin: "8px 0 10px" }} className="tabular-nums">
                      <span>{isFa ? "ورود:" : "Entry:"} <b className="ltr-val">{formatPrice(sym, entryPx)}</b></span>
                      {curPx !== null && <span>{isFa ? "فعلی:" : "Now:"} <b className="ltr-val">{formatPrice(sym, curPx)}</b></span>}
                      <span style={{ color: slPx ? "var(--text-2)" : "#fbbf24" }}>SL: <b className="ltr-val">{formatPrice(sym, slPx)}</b></span>
                      <span style={{ color: tpPx ? "var(--text-2)" : "#fbbf24" }}>TP: <b className="ltr-val">{formatPrice(sym, tpPx)}</b></span>
                    </div>
                  )}

                  {editingPosId === pid && (
                    <div style={{ background: "var(--bg-2)", border: "1px solid var(--border-strong)", borderRadius: 10, padding: 10, marginBottom: 10 }}>
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 8 }}>
                        <div>
                          <div className="kpi-label" style={{ marginBottom: 4 }}>{isFa ? "حد ضرر (SL)" : "STOP LOSS"}</div>
                          <input
                            type="number"
                            step={10 ** -getSymbolDigits(sym)}
                            value={editSl}
                            onChange={(e) => setEditSl(e.target.value)}
                            className="search-input tabular-nums ltr-val"
                            style={{ marginBottom: 0, padding: "8px 10px", fontSize: 13 }}
                          />
                        </div>
                        <div>
                          <div className="kpi-label" style={{ marginBottom: 4 }}>{isFa ? "حد سود (TP)" : "TAKE PROFIT"}</div>
                          <input
                            type="number"
                            step={10 ** -getSymbolDigits(sym)}
                            value={editTp}
                            onChange={(e) => setEditTp(e.target.value)}
                            className="search-input tabular-nums ltr-val"
                            style={{ marginBottom: 0, padding: "8px 10px", fontSize: 13 }}
                          />
                        </div>
                      </div>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="btn btn-primary"
                          style={{ flex: 1, fontSize: 12 }}
                          onClick={() => {
                            const slVal = editSl ? Number(editSl) : null;
                            const tpVal = editTp ? Number(editTp) : null;
                            if (onAmendPositionSltp) {
                              onAmendPositionSltp(pid, { sl: slVal, tp: tpVal });
                              setEditingPosId(null);
                              return;
                            }
                            void apiClient.amendPositionSltp(pid, { stop_loss: slVal, take_profit: tpVal }).then(() => {
                              onNotify(isFa ? "SL/TP روی بروکر ذخیره شد" : "SL/TP updated");
                              setEditingPosId(null);
                              load();
                            }).catch((e) => onNotify(String(e)));
                          }}
                        >
                          {isFa ? "ذخیره" : "Save"}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          style={{ fontSize: 12, color: "#fb7185" }}
                          onClick={() => {
                            if (onAmendPositionSltp) {
                              onAmendPositionSltp(pid, { clearSl: true, tp: tpPx });
                              setEditingPosId(null);
                              return;
                            }
                            void apiClient.amendPositionSltp(pid, { clear_sl: true, take_profit: tpPx }).then(() => {
                              onNotify(isFa ? "SL حذف شد" : "SL removed");
                              setEditingPosId(null);
                              load();
                            });
                          }}
                        >
                          {isFa ? "حذف SL" : "Clear SL"}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          style={{ fontSize: 12, color: "#fbbf24" }}
                          onClick={() => {
                            if (onAmendPositionSltp) {
                              onAmendPositionSltp(pid, { sl: slPx, clearTp: true });
                              setEditingPosId(null);
                              return;
                            }
                            void apiClient.amendPositionSltp(pid, { stop_loss: slPx, clear_tp: true }).then(() => {
                              onNotify(isFa ? "TP حذف شد" : "TP removed");
                              setEditingPosId(null);
                              load();
                            });
                          }}
                        >
                          {isFa ? "حذف TP" : "Clear TP"}
                        </button>
                        <button type="button" className="btn" style={{ fontSize: 12 }} onClick={() => setEditingPosId(null)}>
                          {t(lang, "cancel")}
                        </button>
                      </div>
                    </div>
                  )}

                  <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6, marginBottom: 6 }}>
                    <button
                      type="button"
                      className="btn"
                      style={{ fontSize: 12, padding: "8px 6px" }}
                      onClick={() => {
                        setEditingPosId(editingPosId === pid ? null : pid);
                        setEditSl(slPx ? String(slPx) : "");
                        setEditTp(tpPx ? String(tpPx) : "");
                      }}
                    >
                      {t(lang, "pos_edit_sltp")}
                    </button>
                    <button
                      type="button"
                      className="btn btn-primary"
                      style={{ fontSize: 12, padding: "8px 6px" }}
                      onClick={() =>
                        void apiClient.movePositionBe(pid).then(() => {
                          onNotify(isFa ? "پوزیشن ریسک‌فری شد ✓" : "Risk-Free!");
                          load();
                        }).catch((e) => onNotify(String(e)))
                      }
                    >
                      {t(lang, "pos_be_btn")}
                    </button>
                    <button
                      type="button"
                      className="btn"
                      style={{ fontSize: 12, padding: "8px 6px" }}
                      onClick={() =>
                        void apiClient.attachTpPlan(pid).then((res) => {
                          onNotify(`${isFa ? "TP1-3 تنظیم شد: " : "TP1-3 attached: "}${res.tp3_price}`);
                          load();
                        }).catch((e) => onNotify(String(e)))
                      }
                    >
                      TP1-3
                    </button>
                  </div>

                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                    <button
                      type="button"
                      className="btn"
                      style={{ fontSize: 12, padding: "9px 8px" }}
                      disabled={lots < 0.02}
                      onClick={() =>
                        void apiClient.closeHalfPosition(pid).then(() => {
                          onNotify(isFa ? "۵۰٪ پوزیشن بسته شد" : "Closed 50%");
                          load();
                        }).catch((e) => onNotify(String(e)))
                      }
                    >
                      {isFa ? "بستن ۵۰٪" : "Close 50%"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-bear"
                      style={{ fontSize: 12, padding: "9px 8px" }}
                      onClick={() => setConfirmCloseTarget({ pid, sym })}
                    >
                      {t(lang, "pos_close_btn")}
                    </button>
                  </div>
                </div>
              );
            })
          )}

          {pendingOrders.length > 0 && (
            <div style={{ marginTop: 14 }}>
              <div className="section-label">{t(lang, "pos_pending")} ({pendingOrders.length})</div>
              {pendingOrders.map((po, idx) => {
                const oid = Number(po.order_id ?? idx);
                const sym = String(po.symbol ?? "XAUUSD");
                const isBuy = Number(po.direction ?? 1) === 1;
                const tgt = Number(po.target_price ?? 0);
                return (
                  <div key={oid} className="card" style={{ padding: "11px 12px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <strong>{sym}</strong>
                        <span className={`pill ${isBuy ? "pill-bull" : "pill-bear"}`}>
                          {String(po.order_type ?? "LIMIT")} {isBuy ? "BUY" : "SELL"}
                        </span>
                        <span className="tabular-nums ltr-val" style={{ fontSize: 12 }}>@ {formatPrice(sym, tgt)}</span>
                      </div>
                      <button
                        type="button"
                        className="btn btn-bear"
                        style={{ padding: "6px 10px", fontSize: 12 }}
                        onClick={() =>
                          void apiClient.cancelPendingOrder(oid).then(() => {
                            onNotify(isFa ? "سفارش معلق لغو شد" : "Pending order cancelled");
                            load();
                          }).catch((e) => onNotify(String(e)))
                        }
                      >
                        {isFa ? "لغو" : "Cancel"}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      {/* TAB 2: PROPOSALS */}
      {tab === "PROPOSALS" && (
        <>
          <div className="filter-chip-row">
            {(
              [
                { id: "PENDING", label: isFa ? "در انتظار" : "Pending" },
                { id: "EXECUTED", label: isFa ? "اجراشده" : "Executed" },
                { id: "ALL", label: isFa ? "همه" : "All" },
              ] as { id: PropFilter; label: string }[]
            ).map((f) => (
              <button
                key={f.id}
                type="button"
                className={`filter-chip ${propFilter === f.id ? "active" : ""}`}
                onClick={() => {
                  setPropFilter(f.id);
                  loadProposals(f.id);
                }}
              >
                {f.label}
              </button>
            ))}
          </div>

          {proposals.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 28 }}>
              {t(lang, "pos_empty_proposals")}
            </div>
          ) : (
            proposals.map((pr) => {
              const isBuy = pr.direction === 1;
              const lots = proposalLots[pr.proposal_id] ?? 0.01;
              const remSec = pr.expires_at_utc > 0 ? Math.max(0, pr.expires_at_utc - nowSec) : 0;
              const isExpired = pr.status === "EXPIRED" || (pr.status === "PENDING" && pr.expires_at_utc > 0 && remSec <= 0);
              const estRiskUsd = Math.abs(estimateUsdPnl(pr.symbol, pr.direction, lots, pr.entry_price, pr.sl_price));
              const driftHigh = pr.price_drift_ok === false;

              return (
                <div
                  key={pr.proposal_id}
                  className="card perf-region"
                  style={{ borderColor: isExpired ? "var(--border)" : driftHigh ? "rgba(245,158,11,0.5)" : isBuy ? "rgba(16,185,129,0.35)" : "rgba(244,63,94,0.35)" }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8, marginBottom: 6 }}>
                    <div>
                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <strong style={{ fontSize: 14.5 }}>{pr.symbol} {pr.timeframe}</strong>
                        <span className={`pill ${isBuy ? "pill-bull" : "pill-bear"}`}>{isBuy ? "BUY" : "SELL"}</span>
                        <span className="pill">{pr.strategy_id}</span>
                      </div>
                      <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 4, display: "flex", gap: 8, flexWrap: "wrap" }}>
                        <span>
                          🕒 <span className="ltr-val">{formatLocalTime(pr.created_at_utc, lang)}</span>{" "}
                          ({formatRelativeTime(pr.created_at_utc, lang, nowSec * 1000)})
                        </span>
                        {pr.status === "PENDING" && pr.expires_at_utc > 0 && (
                          <span className={`ltr-val`} style={{ color: isExpired ? "#fb7185" : remSec < 300 ? "#fbbf24" : "#93c5fd", fontWeight: 700 }}>
                            ⏳ {formatCountdown(remSec, lang)}
                          </span>
                        )}
                      </div>
                    </div>
                    <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4 }}>
                      <span className="pill pill-accent tabular-nums ltr-val">{Number(pr.confidence ?? 0).toFixed(0)}%</span>
                      <span className={`pill ${pr.status === "EXECUTED" ? "pill-bull" : pr.status === "EXPIRED" || pr.status === "DISMISSED" ? "pill-bear" : "pill-warn"}`} style={{ fontSize: 9.5 }}>
                        {pr.status}
                      </span>
                    </div>
                  </div>

                  <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6, background: "var(--bg-2)", borderRadius: 10, padding: "8px 10px", marginBottom: 8, fontSize: 11.5 }} className="tabular-nums">
                    <div>
                      <div style={{ fontSize: 10, color: "var(--text-3)" }}>{isFa ? "ورود" : "ENTRY"}</div>
                      <div className="ltr-val" style={{ fontWeight: 700 }}>{formatPrice(pr.symbol, pr.entry_price)}</div>
                    </div>
                    <div>
                      <div style={{ fontSize: 10, color: "var(--text-3)" }}>SL</div>
                      <div className="ltr-val" style={{ fontWeight: 700, color: "#fb7185" }}>{formatPrice(pr.symbol, pr.sl_price)}</div>
                    </div>
                    <div>
                      <div style={{ fontSize: 10, color: "var(--text-3)" }}>TP1 / R:R</div>
                      <div className="ltr-val" style={{ fontWeight: 700, color: "#34d399" }}>
                        {formatPrice(pr.symbol, pr.tp1_price)} · 1:{Number(pr.rr_ratio ?? 0).toFixed(1)}
                      </div>
                    </div>
                  </div>

                  {driftHigh && pr.status === "PENDING" && !isExpired && (
                    <div className="diagnostic-banner" style={{ marginBottom: 8, padding: "7px 10px", fontSize: 11 }}>
                      ⚠️ {isFa ? `قیمت از نقطه پیشنهاد فاصله گرفته (${pr.price_drift_r ?? ""}R)` : `Price drifted (${pr.price_drift_r ?? ""}R from entry)`}
                    </div>
                  )}

                  {pr.reasons && pr.reasons.length > 0 && (
                    <div style={{ fontSize: 11.5, color: "var(--text-3)", marginBottom: 9, lineHeight: 1.5 }}>
                      {pr.reasons.join(" · ")}
                    </div>
                  )}

                  {pr.status === "PENDING" && !isExpired && (
                    <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                      <select
                        value={lots}
                        onChange={(e) => setProposalLots((prev) => ({ ...prev, [pr.proposal_id]: Number(e.target.value) }))}
                        style={{ background: "var(--bg-2)", color: "var(--text-1)", border: "1px solid var(--border)", borderRadius: 8, padding: "8px", fontSize: 12, fontWeight: 700 }}
                      >
                        {[0.01, 0.02, 0.05, 0.1, 0.25].map((v) => (
                          <option key={v} value={v}>{v.toFixed(2)} lot</option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className={`btn ${isBuy ? "btn-bull" : "btn-bear"}`}
                        style={{ flex: 1, fontSize: 12 }}
                        onClick={() =>
                          void apiClient
                            .executeProposal(pr.proposal_id, lots)
                            .then((res) => {
                              onNotify(isFa ? `اجرا شد: ${res.lots} لات ✓` : `Executed ${res.lots} lot!`);
                              load();
                            })
                            .catch((e) => onNotify(`${isFa ? "رد شد: " : "Blocked: "}${e instanceof Error ? e.message : String(e)}`))
                        }
                      >
                        {isFa ? `اجرا (${lots.toFixed(2)} · ریسک $${estRiskUsd.toFixed(2)})` : `Exec ${lots.toFixed(2)} ($${estRiskUsd.toFixed(2)})`}
                      </button>
                      <button
                        type="button"
                        className="btn"
                        onClick={() =>
                          void apiClient.dismissProposal(pr.proposal_id).then(() => {
                            onNotify(isFa ? "پیشنهاد رد شد" : "Proposal dismissed");
                            load();
                          }).catch((e) => onNotify(String(e)))
                        }
                      >
                        {isFa ? "رد" : "Dismiss"}
                      </button>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </>
      )}

      {/* TAB 3: HISTORY & JOURNAL */}
      {tab === "HISTORY" && (
        <>
          {journalMetrics.count > 0 && (
            <div className="card" style={{ marginBottom: 10 }}>
              <div className="section-label">{isFa ? "تحلیل ژورنال (معاملات بسته‌شده)" : "Journal Analytics (Closed Deals)"}</div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 6, marginBottom: 8 }}>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "7px 6px", textAlign: "center" }}>
                  <div style={{ fontSize: 10, color: "var(--text-3)" }}>{isFa ? "نرخ برد" : "WIN RATE"}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 13, fontWeight: 800, color: journalMetrics.winRatePct >= 50 ? "#34d399" : "#fbbf24" }}>
                    {journalMetrics.winRatePct}%
                  </div>
                </div>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "7px 6px", textAlign: "center" }}>
                  <div style={{ fontSize: 10, color: "var(--text-3)" }}>PF</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 13, fontWeight: 800 }}>
                    {journalMetrics.profitFactor !== null ? journalMetrics.profitFactor : "—"}
                  </div>
                </div>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "7px 6px", textAlign: "center" }}>
                  <div style={{ fontSize: 10, color: "var(--text-3)" }}>{isFa ? "امید ریاضی" : "EXP"}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 13, fontWeight: 800, color: journalMetrics.expectancyUsd >= 0 ? "#34d399" : "#fb7185" }}>
                    {journalMetrics.expectancyUsd >= 0 ? "+" : ""}${journalMetrics.expectancyUsd}
                  </div>
                </div>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "7px 6px", textAlign: "center" }}>
                  <div style={{ fontSize: 10, color: "var(--text-3)" }}>DD</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 13, fontWeight: 800, color: "#fb7185" }}>
                    ${journalMetrics.maxDdUsd}
                  </div>
                </div>
              </div>
              <div style={{ display: "flex", alignItems: "flex-end", gap: 6, height: 34 }}>
                {[
                  { key: "ll", val: journalMetrics.bins.largeLoss, label: "≤-1.2R", color: "#e11d48" },
                  { key: "sl", val: journalMetrics.bins.smallLoss, label: "-R", color: "#fb7185" },
                  { key: "fl", val: journalMetrics.bins.flat, label: "BE", color: "#64748b" },
                  { key: "sw", val: journalMetrics.bins.smallWin, label: "+R", color: "#34d399" },
                  { key: "lw", val: journalMetrics.bins.largeWin, label: "≥1.5R", color: "#10b981" },
                ].map((b) => {
                  const maxBin = Math.max(1, journalMetrics.bins.largeLoss, journalMetrics.bins.smallLoss, journalMetrics.bins.flat, journalMetrics.bins.smallWin, journalMetrics.bins.largeWin);
                  const h = Math.max(4, Math.round((b.val / maxBin) * 24));
                  return (
                    <div key={b.key} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center", gap: 2 }}>
                      <div style={{ width: "100%", height: h, borderRadius: 3, background: b.val > 0 ? b.color : "var(--bg-3)" }} />
                      <span className="ltr-val" style={{ fontSize: 9.5, color: "var(--text-3)" }}>{b.label} ({b.val})</span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, marginBottom: 8 }}>
            <span style={{ fontSize: 11.5, color: "var(--text-2)" }} className="tabular-nums">
              {isFa ? `نمایش ${history.length} از ${historyTotal || history.length}` : `Showing ${history.length} of ${historyTotal || history.length}`}
            </span>
            <div style={{ display: "flex", gap: 4 }}>
              <button
                type="button"
                className={`pill ${!historyClosingOnly ? "pill-accent" : ""}`}
                style={{ cursor: "pointer" }}
                onClick={() => {
                  setHistoryClosingOnly(false);
                  loadHistoryPage(0, false, false);
                }}
              >
                {isFa ? "همه" : "All"}
              </button>
              <button
                type="button"
                className={`pill ${historyClosingOnly ? "pill-accent" : ""}`}
                style={{ cursor: "pointer" }}
                onClick={() => {
                  setHistoryClosingOnly(true);
                  loadHistoryPage(0, false, true);
                }}
              >
                {isFa ? "بسته‌شده" : "Closed"}
              </button>
            </div>
          </div>

          {history.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 24 }}>{t(lang, "pos_empty_history")}</div>
          ) : (
            <>
              {history.map((tr, idx) => {
                const tsMs = typeof tr.exec_ts_ms === "number" && tr.exec_ts_ms > 0 ? tr.exec_ts_ms : null;
                const tsSec = tsMs ? Math.floor(tsMs / 1000) : null;
                const symLabel = tr.symbol ? String(tr.symbol) : "XAUUSD";
                const netVal = Number(tr.net_pl ?? tr.net_profit ?? 0);
                return (
                  <div
                    key={`${String(tr.client_order_id ?? idx)}-${idx}`}
                    className="card perf-region"
                    style={{ padding: "10px 12px", marginBottom: 6, cursor: tsSec && onInspectTrade ? "pointer" : "default" }}
                    onClick={() => {
                      if (tsSec && onInspectTrade) onInspectTrade(tsSec, symLabel);
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }} className="tabular-nums">
                      <span style={{ fontSize: 12.5 }}>
                        <b style={{ marginInlineEnd: 5 }}>{symLabel}</b>
                        <span className={`pill ${String(tr.direction) === "LONG" ? "pill-bull" : "pill-bear"}`} style={{ fontSize: 10, padding: "2px 6px", marginInlineEnd: 5 }}>
                          {String(tr.direction)}
                        </span>
                        <span>{String(tr.setup)}</span>
                        {typeof tr.exec_price === "number" && tr.exec_price > 0 ? <> @ <span className="ltr-val">{tr.exec_price}</span></> : ""}
                      </span>
                      <span className="ltr-val" style={{ fontSize: 13.5, fontWeight: 800, color: netVal >= 0 ? "#34d399" : "#fb7185" }}>
                        {netVal >= 0 ? "+" : ""}${netVal.toFixed(2)}
                      </span>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-3)", marginTop: 4 }}>
                      <span>
                        🕒 <span className="ltr-val">{tsMs ? formatLocalTime(tsMs, lang) : String(tr.client_order_id ?? "")}</span>
                      </span>
                      {tsSec && onInspectTrade && <span style={{ color: "#60a5fa" }}>{t(lang, "pos_inspect_chart")}</span>}
                    </div>
                  </div>
                );
              })}

              {historyHasMore && (
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ width: "100%", padding: 10, marginTop: 6, fontSize: 12 }}
                  disabled={historyLoadingMore}
                  onClick={() => loadHistoryPage(history.length, true, historyClosingOnly)}
                >
                  {historyLoadingMore ? t(lang, "loading") : isFa ? `نمایش ۱۰۰ معامله بیشتر (${historyTotal - history.length})` : `Load 100 more (${historyTotal - history.length})`}
                </button>
              )}
            </>
          )}
        </>
      )}

      <ConfirmDialog
        open={confirmCloseTarget !== null}
        lang={lang}
        variant="danger"
        title={isFa ? `بستن کامل پوزیشن ${confirmCloseTarget?.sym ?? ""}؟` : `Close ${confirmCloseTarget?.sym ?? ""} 100%?`}
        description={isFa ? "این پوزیشن با قیمت فعلی بازار بسته خواهد شد." : "This position will be closed immediately at market price."}
        confirmLabel={isFa ? "بستن ۱۰۰٪" : "Close 100%"}
        onClose={() => setConfirmCloseTarget(null)}
        onConfirm={() => {
          const target = confirmCloseTarget;
          setConfirmCloseTarget(null);
          if (!target) return;
          void apiClient.closePositionFull(target.pid).then(() => {
            onNotify(isFa ? "پوزیشن ۱۰۰٪ بسته شد" : "Position closed 100%");
            load();
          }).catch((e) => onNotify(String(e)));
        }}
      />
    </div>
  );
}
