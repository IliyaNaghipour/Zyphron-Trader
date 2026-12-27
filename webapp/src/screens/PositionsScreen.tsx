import { useEffect, useMemo, useState } from "react";
import { apiClient, type TradeProposalItem } from "../api/client";
import { type PositionSltpAmend } from "../chart/PositionOverlay";
import { t, type AppLanguage } from "../i18n";
import { computeJournalMetrics } from "../utils/journalAnalytics";
import { estimateUsdPnl, formatLots, formatPrice, getSymbolDigits } from "../utils/symbolFormat";

type PosTab = "OPEN" | "PROPOSALS" | "HISTORY";

export function PositionsScreen({
  lang = "fa",
  openPositions: propPositions,
  pendingOrders: propPendingOrders,
  equity: propEquity,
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
  equity?: number | null;
  brokerConnected?: boolean;
  liveTick?: { symbol: string; bid: number; ask: number; tsMs: number } | null;
  liveTicksBySymbol?: Record<string, { symbol: string; bid: number; ask: number; tsMs: number }>;
  onRefreshPositions?: () => void;
  onAmendPositionSltp?: (posId: number, opts: PositionSltpAmend) => void;
  onNotify: (msg: string) => void;
  onInspectTrade?: (tsSec: number) => void;
}) {
  const [tab, setTab] = useState<PosTab>("OPEN");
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
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const positions = propPositions ?? localPositions;
  const pendingOrders = propPendingOrders ?? localPendingOrders;
  const equity = propEquity !== undefined ? propEquity : localEquity;
  const brokerConnected = propBrokerConnected !== undefined ? propBrokerConnected : localBrokerConnected;

  const loadHistoryPage = (offset: number, append: boolean, closingOnly: boolean) => {
    if (append) setHistoryLoadingMore(true);
    void apiClient
      .getJournal({ limit: 100, offset, closingOnly })
      .then((r) => {
        setHistory((prev) => (append ? [...prev, ...r.trades] : r.trades));
        setHistoryTotal(typeof r.total === "number" ? r.total : (append ? history.length + r.trades.length : r.trades.length));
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
        setLocalEquity(res.equity);
        setLocalBrokerConnected(Boolean(res.broker_connected));
        setLocalPositions(res.positions);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setLoading(false));
    void apiClient.getPendingOrders().then((r) => setLocalPendingOrders(r.orders)).catch(() => {});
    void apiClient.getProposals("PENDING").then((r) => setProposals(r.proposals)).catch(() => {});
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
    const livePx =
      symTick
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

  const totalUnrealized = computedPositions.reduce((sum, p) => {
    const u = typeof p.unrealized_pnl === "number" ? p.unrealized_pnl : 0;
    return sum + u;
  }, 0);

  const journalMetrics = useMemo(() => computeJournalMetrics(history), [history]);

  return (
    <div className="screen-scroll">
      <div className="screen-header">
        <span className="screen-title">{t(lang, "pos_title")}</span>
        <button type="button" className="btn" style={{ padding: "4px 8px", fontSize: 11 }} onClick={load}>
          {t(lang, "refresh")}
        </button>
      </div>

      {error && (
        <div className="card" style={{ marginBottom: 10, borderColor: "var(--bear)", color: "var(--bear)", fontSize: 12 }}>
          {lang === "fa" ? `خطا در دریافت پوزیشن‌ها: ${error}` : `Failed to load positions: ${error}`}
        </div>
      )}

      {/* Account Summary Strip */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, marginBottom: 14 }}>
        <div className="card" style={{ padding: 12 }}>
          <div className="kpi-label">{t(lang, "pos_equity")}</div>
          <div className="tabular-nums ltr-val" style={{ fontSize: 15, fontWeight: 800, color: equity !== null ? "#34d399" : "var(--text-2)" }}>
            {equity !== null ? `$${equity.toFixed(2)}` : brokerConnected ? "$0.00" : t(lang, "offline")}
          </div>
        </div>
        <div className="card" style={{ padding: 12, marginTop: 0 }}>
          <div className="kpi-label">{t(lang, "pos_unrealized")}</div>
          <div className="tabular-nums ltr-val" style={{ fontSize: 15, fontWeight: 800, color: totalUnrealized >= 0 ? "#34d399" : "#fb7185" }}>
            {positions.length > 0 ? `${totalUnrealized >= 0 ? "+" : ""}$${totalUnrealized.toFixed(2)}` : "$0.00"}
          </div>
        </div>
        <div className="card" style={{ padding: 12, marginTop: 0 }}>
          <div className="kpi-label">{t(lang, "pos_proposals")}</div>
          <div className="tabular-nums ltr-val" style={{ fontSize: 15, fontWeight: 800, color: proposals.length > 0 ? "#fbbf24" : "var(--text-1)" }}>
            {proposals.length}
          </div>
        </div>
      </div>

      {/* 3 Clean Tabs */}
      <div className="segmented" style={{ display: "flex", width: "100%", marginBottom: 14 }}>
        {(
          [
            { id: "OPEN", label: `${t(lang, "pos_tab_open")} (${positions.length})` },
            { id: "PROPOSALS", label: `${t(lang, "pos_tab_proposals")} (${proposals.length})` },
            { id: "HISTORY", label: `${t(lang, "pos_tab_history")} (${historyTotal || history.length})` },
          ] as { id: PosTab; label: string }[]
        ).map((tb) => (
          <button
            key={tb.id}
            type="button"
            className={`segmented-btn ${tab === tb.id ? "active-shadow" : ""}`}
            style={{ flex: 1, padding: "8px 6px", fontSize: 12.5 }}
            onClick={() => setTab(tb.id)}
          >
            {tb.label}
          </button>
        ))}
      </div>

      {tab === "OPEN" && (
        <>
          {loading && positions.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 28, fontSize: 13.5 }}>
              {t(lang, "loading")}
            </div>
          ) : positions.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 28, fontSize: 13.5 }}>
              {t(lang, "pos_empty_open")}
            </div>
          ) : (
            computedPositions.map((p, i) => {
              const pid = Number(p.broker_position_id ?? i);
              const sym = String(p.symbol ?? "XAUUSD");
              const isLong = Number(p.direction ?? 1) === 1;
              const volCents = Number(p.volume_cents ?? 0);
              const lotsLabel = typeof p.lots === "number" ? `${p.lots.toFixed(2)} lot` : volCents > 0 ? formatLots(sym, volCents) : "";
              const entryPx = Number(p.entry_price ?? p.actual_entry ?? 0);
              const curPx = typeof p.current_price === "number" ? p.current_price : null;
              const pnl = typeof p.unrealized_pnl === "number" ? p.unrealized_pnl : null;
              const slPx = typeof p.stop_loss === "number" ? p.stop_loss : null;
              const tpPx = typeof p.take_profit === "number" ? p.take_profit : typeof p.tp1_price === "number" ? p.tp1_price : null;

              return (
                <div key={String(p.client_order_id ?? p.position_group_id ?? i)} className="card">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                      <strong style={{ fontSize: 14 }}>{sym}</strong>
                      <span className={`pill ${isLong ? "pill-bull" : "pill-bear"}`}>{isLong ? "LONG" : "SHORT"}</span>
                      {lotsLabel && <span className="pill tabular-nums">{lotsLabel}</span>}
                      {Boolean(p.is_risk_free) && (
                        <span className="pill pill-bull" style={{ fontSize: 10.5 }}>
                          🔒 {t(lang, "pos_rf_badge")}
                        </span>
                      )}
                      <span className="pill pill-accent" style={{ fontSize: 10.5 }}>
                        🛡️ {t(lang, "pos_dir_lock")}
                      </span>
                    </div>
                    {pnl !== null && (
                      <span className="tabular-nums ltr-val" style={{ fontSize: 14, fontWeight: 800, color: pnl >= 0 ? "var(--bull)" : "var(--bear)" }}>
                        {pnl >= 0 ? "+" : ""}${pnl.toFixed(2)}
                      </span>
                    )}
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 12, fontSize: 12.5, color: "var(--text-2)", marginBottom: 12 }} className="tabular-nums">
                    <span>{lang === "fa" ? "ورود:" : "Entry:"} <b className="ltr-val">{formatPrice(sym, entryPx)}</b></span>
                    {curPx !== null && <span>{lang === "fa" ? "فعلی:" : "Now:"} <b className="ltr-val">{formatPrice(sym, curPx)}</b></span>}
                    <span>SL: <b className="ltr-val">{formatPrice(sym, slPx)}</b></span>
                    <span>TP: <b className="ltr-val">{formatPrice(sym, tpPx)}</b></span>
                  </div>

                  {editingPosId === pid && (
                    <div
                      style={{
                        background: "var(--bg-2)",
                        border: "1px solid var(--border-strong)",
                        borderRadius: 10,
                        padding: 10,
                        marginBottom: 12,
                      }}
                    >
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 10 }}>
                        <div>
                          <div className="kpi-label" style={{ marginBottom: 4 }}>{lang === "fa" ? "حد ضرر جدید (SL)" : "NEW STOP LOSS"}</div>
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
                          <div className="kpi-label" style={{ marginBottom: 4 }}>{lang === "fa" ? "حد سود جدید (TP)" : "NEW TAKE PROFIT"}</div>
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
                            void apiClient
                              .amendPositionSltp(pid, { stop_loss: slVal, take_profit: tpVal })
                              .then(() => {
                                onNotify(lang === "fa" ? "SL/TP روی بروکر ذخیره شد" : "SL / TP updated on cTrader");
                                setEditingPosId(null);
                                load();
                              })
                              .catch((e) => onNotify(String(e)));
                          }}
                        >
                          {lang === "fa" ? "ذخیره SL/TP" : "Save SL/TP"}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          style={{ fontSize: 12, color: "#fb7185" }}
                          onClick={() => {
                            if (onAmendPositionSltp) {
                              onAmendPositionSltp(pid, { clearSl: true, tp: tpPx });
                              setEditSl("");
                              setEditingPosId(null);
                              return;
                            }
                            void apiClient.amendPositionSltp(pid, { clear_sl: true, take_profit: tpPx }).then(() => {
                              onNotify(lang === "fa" ? "SL حذف شد" : "SL removed");
                              setEditingPosId(null);
                              load();
                            });
                          }}
                        >
                          {lang === "fa" ? "حذف SL" : "Clear SL"}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          style={{ fontSize: 12, color: "#fbbf24" }}
                          onClick={() => {
                            if (onAmendPositionSltp) {
                              onAmendPositionSltp(pid, { sl: slPx, clearTp: true });
                              setEditTp("");
                              setEditingPosId(null);
                              return;
                            }
                            void apiClient.amendPositionSltp(pid, { stop_loss: slPx, clear_tp: true }).then(() => {
                              onNotify(lang === "fa" ? "TP حذف شد" : "TP removed");
                              setEditingPosId(null);
                              load();
                            });
                          }}
                        >
                          {lang === "fa" ? "حذف TP" : "Clear TP"}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          style={{ fontSize: 12 }}
                          onClick={() => setEditingPosId(null)}
                        >
                          {t(lang, "cancel")}
                        </button>
                      </div>
                    </div>
                  )}

                  {/* Roomy 2-row thumb-friendly action grid (instead of cramped 5-column strip) */}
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
                        void apiClient
                          .movePositionBe(pid)
                          .then(() => {
                            onNotify(lang === "fa" ? "پوزیشن ریسک‌فری شد ✓" : "Risk-Free! SL moved to Breakeven");
                            load();
                          })
                          .catch((e) => onNotify(String(e)))
                      }
                    >
                      {t(lang, "pos_be_btn")}
                    </button>
                    <button
                      type="button"
                      className="btn"
                      style={{ fontSize: 12, padding: "8px 6px" }}
                      onClick={() =>
                        void apiClient
                          .attachTpPlan(pid)
                          .then((res) => {
                            onNotify(`${lang === "fa" ? "اهداف TP1-3 تنظیم شد: " : "Auto TP1-3 attached: "}${res.tp3_price}`);
                            load();
                          })
                          .catch((e) => onNotify(String(e)))
                      }
                    >
                      TP1-3
                    </button>
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                    <button
                      type="button"
                      className="btn"
                      style={{ fontSize: 12.5, padding: "9px 8px" }}
                      onClick={() =>
                        void apiClient
                          .closeHalfPosition(pid)
                          .then(() => {
                            onNotify(lang === "fa" ? "۵۰٪ پوزیشن بسته شد" : "Closed 50%");
                            load();
                          })
                          .catch((e) => onNotify(String(e)))
                      }
                    >
                      {lang === "fa" ? "بستن ۵۰٪" : "Close 50%"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-bear"
                      style={{ fontSize: 12.5, padding: "9px 8px" }}
                      onClick={() =>
                        void apiClient
                          .closePositionFull(pid)
                          .then(() => {
                            onNotify(lang === "fa" ? "پوزیشن ۱۰۰٪ بسته شد" : "Position closed 100%");
                            load();
                          })
                          .catch((e) => onNotify(String(e)))
                      }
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
                return (
                  <div key={oid} className="card" style={{ padding: "10px 12px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        <strong>{sym}</strong>
                        <span className={`pill ${isBuy ? "pill-bull" : "pill-bear"}`}>
                          {String(po.order_type ?? "LIMIT")} {isBuy ? "BUY" : "SELL"}
                        </span>
                        <span className="tabular-nums" style={{ fontSize: 12 }}>
                          @ {formatPrice(sym, Number(po.target_price ?? 0))}
                        </span>
                      </div>
                      <button
                        type="button"
                        className="btn btn-bear"
                        style={{ padding: "6px 10px", fontSize: 12 }}
                        onClick={() =>
                          void apiClient
                            .cancelPendingOrder(oid)
                            .then(() => {
                              onNotify(lang === "fa" ? "سفارش معلق لغو شد" : "Pending order cancelled");
                              load();
                            })
                            .catch((e) => onNotify(String(e)))
                        }
                      >
                        {lang === "fa" ? "لغو" : "Cancel"}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      {tab === "PROPOSALS" && (
        <>
          {proposals.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 28, fontSize: 13.5 }}>
              {t(lang, "pos_empty_proposals")}
            </div>
          ) : (
            proposals.map((pr) => {
              const isBuy = pr.direction === 1;
              const lots = proposalLots[pr.proposal_id] ?? 0.01;
              return (
                <div key={pr.proposal_id} className="card">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <strong>{pr.symbol} {pr.timeframe}</strong>
                      <span className={`pill ${isBuy ? "pill-bull" : "pill-bear"}`}>{isBuy ? "BUY" : "SELL"}</span>
                      <span className="pill">{pr.strategy_id}</span>
                    </div>
                    <span className="pill pill-accent tabular-nums">
                      <span className="ltr-val">{Number(pr.confidence ?? 0).toFixed(0)}%</span> {lang === "fa" ? "اطمینان" : "Conf"}
                    </span>
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 10, fontSize: 12, color: "var(--text-2)", marginBottom: 8 }} className="tabular-nums">
                    <span>{lang === "fa" ? "ورود:" : "Entry:"} <span className="ltr-val">{formatPrice(pr.symbol, pr.entry_price)}</span></span>
                    <span>SL: <span className="ltr-val">{formatPrice(pr.symbol, pr.sl_price)}</span></span>
                    <span>TP1: <span className="ltr-val">{formatPrice(pr.symbol, pr.tp1_price)}</span></span>
                    {pr.tp2_price && <span>TP2: <span className="ltr-val">{formatPrice(pr.symbol, pr.tp2_price)}</span></span>}
                    {pr.tp3_price && <span>TP3: <span className="ltr-val">{formatPrice(pr.symbol, pr.tp3_price)}</span></span>}
                    <span>R:R <span className="ltr-val">1:{Number(pr.rr_ratio ?? 0).toFixed(2)}</span></span>
                  </div>
                  {pr.reasons && pr.reasons.length > 0 && (
                    <div style={{ fontSize: 11.5, color: "var(--text-3)", marginBottom: 10, lineHeight: 1.5 }}>
                      {pr.reasons.join(" · ")}
                    </div>
                  )}
                  <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                    <select
                      value={lots}
                      onChange={(e) => setProposalLots((prev) => ({ ...prev, [pr.proposal_id]: Number(e.target.value) }))}
                      style={{
                        background: "var(--bg-2)",
                        color: "var(--text-1)",
                        border: "1px solid var(--border)",
                        borderRadius: 6,
                        padding: "7px 8px",
                        fontSize: 12,
                        fontWeight: 700,
                      }}
                    >
                      {[0.01, 0.02, 0.05, 0.1, 0.25].map((v) => (
                        <option key={v} value={v}>
                          {v.toFixed(2)} lot
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className={`btn ${isBuy ? "btn-bull" : "btn-bear"}`}
                      style={{ flex: 1 }}
                      onClick={() =>
                        void apiClient
                          .executeProposal(pr.proposal_id, lots)
                          .then((res) => {
                            onNotify(lang === "fa" ? `اجرا شد: ${res.lots} لات` : `Executed ${res.lots} lot!`);
                            load();
                          })
                          .catch((e) => onNotify(`${lang === "fa" ? "مسدود شد: " : "Blocked: "}${e instanceof Error ? e.message : String(e)}`))
                      }
                    >
                      {lang === "fa" ? `اجرا (${lots.toFixed(2)})` : `Execute ${lots.toFixed(2)}`}
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() =>
                        void apiClient
                          .dismissProposal(pr.proposal_id)
                          .then(() => {
                            onNotify(lang === "fa" ? "پیشنهاد رد شد" : "Proposal dismissed");
                            load();
                          })
                          .catch((e) => onNotify(String(e)))
                      }
                    >
                      {lang === "fa" ? "رد" : "Dismiss"}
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
                return (
                  <div key={oid} className="card" style={{ padding: "10px 12px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        <strong>{sym}</strong>
                        <span className={`pill ${isBuy ? "pill-bull" : "pill-bear"}`}>
                          {String(po.order_type ?? "LIMIT")} {isBuy ? "BUY" : "SELL"}
                        </span>
                        <span className="tabular-nums" style={{ fontSize: 12 }}>
                          @ {formatPrice(sym, Number(po.target_price ?? 0))}
                        </span>
                      </div>
                      <button
                        type="button"
                        className="btn btn-bear"
                        style={{ padding: "6px 10px", fontSize: 12 }}
                        onClick={() =>
                          void apiClient
                            .cancelPendingOrder(oid)
                            .then(() => {
                              onNotify(lang === "fa" ? "سفارش معلق لغو شد" : "Pending order cancelled");
                              load();
                            })
                            .catch((e) => onNotify(String(e)))
                        }
                      >
                        {lang === "fa" ? "لغو" : "Cancel"}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      {tab === "HISTORY" && (
        <>
          {journalMetrics.count > 0 && (
            <div className="card" style={{ marginBottom: 10 }}>
              <div className="section-label">{lang === "fa" ? "تحلیل ژورنال (معاملات بسته‌شده)" : "Journal Analytics (Closed Deals)"}</div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 6, marginBottom: 8 }}>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "7px 6px", textAlign: "center" }}>
                  <div style={{ fontSize: 10, color: "var(--text-3)" }}>{lang === "fa" ? "نرخ برد" : "WIN RATE"}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 13, fontWeight: 800, color: journalMetrics.winRatePct >= 50 ? "#34d399" : "#fbbf24" }}>
                    {journalMetrics.winRatePct}%
                  </div>
                </div>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "7px 6px", textAlign: "center" }}>
                  <div style={{ fontSize: 10, color: "var(--text-3)" }}>PF</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 13, fontWeight: 800, color: (journalMetrics.profitFactor ?? 0) >= 1.1 ? "#34d399" : "var(--text-1)" }}>
                    {journalMetrics.profitFactor !== null ? journalMetrics.profitFactor : "—"}
                  </div>
                </div>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "7px 6px", textAlign: "center" }}>
                  <div style={{ fontSize: 10, color: "var(--text-3)" }}>{lang === "fa" ? "امید ریاضی" : "EXP / TRD"}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 13, fontWeight: 800, color: journalMetrics.expectancyUsd >= 0 ? "#34d399" : "#fb7185" }}>
                    {journalMetrics.expectancyUsd >= 0 ? "+" : ""}${journalMetrics.expectancyUsd}
                  </div>
                </div>
                <div style={{ background: "var(--bg-2)", borderRadius: 8, padding: "7px 6px", textAlign: "center" }}>
                  <div style={{ fontSize: 10, color: "var(--text-3)" }}>{lang === "fa" ? "افت سرمایه" : "MAX DD"}</div>
                  <div className="tabular-nums ltr-val" style={{ fontSize: 13, fontWeight: 800, color: "#fb7185" }}>
                    ${journalMetrics.maxDdUsd}
                  </div>
                </div>
              </div>
              <div style={{ display: "flex", alignItems: "flex-end", gap: 6, height: 34, padding: "0 4px" }} aria-label={lang === "fa" ? "توزیع سود و زیان" : "PnL distribution"}>
                {[
                  { key: "ll", val: journalMetrics.bins.largeLoss, label: "≤-1.2R", color: "#e11d48" },
                  { key: "sl", val: journalMetrics.bins.smallLoss, label: "-R", color: "#fb7185" },
                  { key: "fl", val: journalMetrics.bins.flat, label: "BE", color: "#64748b" },
                  { key: "sw", val: journalMetrics.bins.smallWin, label: "+R", color: "#34d399" },
                  { key: "lw", val: journalMetrics.bins.largeWin, label: "≥1.5R", color: "#10b981" },
                ].map((b) => {
                  const maxBin = Math.max(
                    1,
                    journalMetrics.bins.largeLoss,
                    journalMetrics.bins.smallLoss,
                    journalMetrics.bins.flat,
                    journalMetrics.bins.smallWin,
                    journalMetrics.bins.largeWin,
                  );
                  const h = Math.max(4, Math.round((b.val / maxBin) * 24));
                  return (
                    <div key={b.key} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center", gap: 2 }}>
                      <div style={{ width: "100%", height: h, borderRadius: 3, background: b.val > 0 ? b.color : "var(--bg-3)" }} title={`${b.label}: ${b.val}`} />
                      <span className="ltr-val" style={{ fontSize: 9.5, color: "var(--text-3)" }}>{b.label} ({b.val})</span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, marginBottom: 8 }}>
            <span style={{ fontSize: 11.5, color: "var(--text-2)" }} className="tabular-nums">
              {lang === "fa"
                ? `نمایش ${history.length} از ${historyTotal || history.length} معامله`
                : `Showing ${history.length} of ${historyTotal || history.length} deals`}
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
                {lang === "fa" ? "همه" : "All"}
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
                {lang === "fa" ? "فقط بسته‌شده" : "Closed"}
              </button>
            </div>
          </div>

          {history.length === 0 ? (
            <div className="card" style={{ textAlign: "center", color: "var(--text-2)", padding: 24 }}>
              {t(lang, "pos_empty_history")}
            </div>
          ) : (
            <>
              {history.map((tr, idx) => {
                const tsSec = typeof tr.exec_ts_ms === "number" && tr.exec_ts_ms > 0 ? Math.floor(tr.exec_ts_ms / 1000) : null;
                const tsStr = tsSec ? new Date(tsSec * 1000).toISOString().slice(0, 16).replace("T", " ") : "";
                const symLabel = tr.symbol ? String(tr.symbol) : "";
                const netVal = Number(tr.net_pl ?? tr.net_profit ?? 0);
                return (
                  <div
                    key={`${String(tr.client_order_id ?? idx)}-${idx}`}
                    className="card"
                    style={{ padding: "10px 12px", marginBottom: 6, cursor: tsSec && onInspectTrade ? "pointer" : "default" }}
                    onClick={() => {
                      if (tsSec && onInspectTrade) onInspectTrade(tsSec);
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }} className="tabular-nums">
                      <span style={{ fontSize: 12.5 }}>
                        {symLabel && <b style={{ marginInlineEnd: 5 }}>{symLabel}</b>}
                        <span className={`pill ${String(tr.direction) === "LONG" ? "pill-bull" : "pill-bear"}`} style={{ fontSize: 10.5, padding: "2px 6px", marginInlineEnd: 5 }}>
                          {String(tr.direction)}
                        </span>
                        <span>{String(tr.setup)}</span>
                        {typeof tr.exec_price === "number" && tr.exec_price > 0 ? <> @ <span className="ltr-val">{tr.exec_price}</span></> : ""}
                      </span>
                      <span className="ltr-val" style={{ fontSize: 13.5, fontWeight: 700, color: netVal >= 0 ? "var(--bull)" : "var(--bear)" }}>
                        {netVal >= 0 ? "+" : ""}${netVal.toFixed(2)}
                      </span>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-3)", marginTop: 4 }}>
                      <span className="ltr-val">{tsStr ? `${tsStr} UTC` : String(tr.client_order_id ?? "")}</span>
                      {tsSec && onInspectTrade && (
                        <span style={{ color: "#60a5fa" }}>{t(lang, "pos_inspect_chart")}</span>
                      )}
                    </div>
                  </div>
                );
              })}

              {historyHasMore && (
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ width: "100%", padding: "10px", marginTop: 6, fontSize: 12 }}
                  disabled={historyLoadingMore}
                  onClick={() => loadHistoryPage(history.length, true, historyClosingOnly)}
                >
                  {historyLoadingMore
                    ? t(lang, "loading")
                    : lang === "fa"
                      ? `نمایش ۱۰۰ معامله بیشتر (${historyTotal - history.length} باقی‌مانده)`
                      : `Load 100 more (${historyTotal - history.length} remaining)`}
                </button>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
