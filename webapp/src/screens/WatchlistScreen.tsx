import { useEffect, useState } from "react";
import { apiClient, type WatchlistGroup } from "../api/client";
import { ChevronDownIcon, ChevronRightIcon, TrashIcon } from "../components/Icons";
import { t, tCategory, tRegime, type AppLanguage } from "../i18n";
import { BottomSheet } from "../sheets/BottomSheet";

const QUICK_CHIPS = ["USCRUDE", "UKBRENT", "XNGUSD", "YM", "NQ", "SPX", "FDAX", "USDCAD", "AUDUSD", "EURJPY", "GBPJPY"];

export function WatchlistScreen({
  lang = "fa",
  groups,
  activeSymbol,
  onRefresh,
  onSelectSymbol,
  onNotify,
}: {
  lang?: AppLanguage;
  groups: WatchlistGroup[];
  activeSymbol: string;
  onRefresh?: () => void;
  onSelectSymbol: (symbol: string) => void;
  onNotify?: (msg: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [activeCat, setActiveCat] = useState<string>("ALL");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [pickerOpen, setPickerOpen] = useState(false);
  const [symQuery, setSymQuery] = useState("");
  const [symResults, setSymResults] = useState<{ symbol: string; description: string; category: string; added: boolean; is_base: boolean }[]>([]);
  const [catalogSize, setCatalogSize] = useState(0);
  const [brokerConnected, setBrokerConnected] = useState(false);
  const [busySym, setBusySym] = useState<string | null>(null);
  const q = query.trim().toUpperCase();

  const runSearch = (term: string) => {
    void apiClient
      .searchBrokerSymbols(term, 50)
      .then((res) => {
        setBrokerConnected(res.broker_connected);
        setCatalogSize(res.catalog_size);
        setSymResults(res.symbols);
      })
      .catch(() => {
        setSymResults([]);
      });
  };

  useEffect(() => {
    if (pickerOpen) {
      runSearch(symQuery);
    }
  }, [pickerOpen, symQuery]);

  const handleAdd = async (sym: string) => {
    setBusySym(sym);
    try {
      await apiClient.addWatchlistSymbol(sym);
      onNotify?.(lang === "fa" ? `${sym} به واچ‌لیست اضافه شد` : `${sym} added to watchlist`);
      onRefresh?.();
      runSearch(symQuery);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : String(err));
    } finally {
      setBusySym(null);
    }
  };

  const handleRemove = async (sym: string) => {
    setBusySym(sym);
    try {
      await apiClient.removeWatchlistSymbol(sym);
      onNotify?.(lang === "fa" ? `${sym} از واچ‌لیست حذف شد` : `${sym} removed from watchlist`);
      onRefresh?.();
      if (pickerOpen) runSearch(symQuery);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : String(err));
    } finally {
      setBusySym(null);
    }
  };

  return (
    <div className="screen-scroll">
      <div className="screen-header">
        <span className="screen-title">{t(lang, "watch_title")}</span>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <button
            type="button"
            className="btn btn-primary"
            style={{ padding: "6px 11px", fontSize: 12, fontWeight: 700 }}
            onClick={() => setPickerOpen(true)}
          >
            {t(lang, "watch_add_sym")}
          </button>
          {onRefresh && (
            <button type="button" className="btn" style={{ padding: "6px 10px", fontSize: 12 }} onClick={onRefresh}>
              {t(lang, "refresh")}
            </button>
          )}
        </div>
      </div>

      <input
        type="search"
        className="search-input"
        placeholder={t(lang, "watch_search_ph")}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />

      <div className="filter-chip-row">
        <button
          type="button"
          className={`filter-chip ${activeCat === "ALL" ? "active" : ""}`}
          onClick={() => setActiveCat("ALL")}
        >
          {lang === "fa" ? "همه" : "All"}
        </button>
        {groups.map((grp) => (
          <button
            key={grp.name}
            type="button"
            className={`filter-chip ${activeCat === grp.name ? "active" : ""}`}
            onClick={() => setActiveCat(grp.name)}
          >
            {tCategory(lang, grp.name)} ({grp.items.length})
          </button>
        ))}
      </div>

      {groups
        .filter((grp) => activeCat === "ALL" || grp.name === activeCat)
        .map((grp) => {
        const items = Array.isArray(grp?.items) ? grp.items : [];
        const filtered = items.filter((it) => !q || String(it.symbol ?? "").includes(q) || String(it.description ?? "").toUpperCase().includes(q));
        if (filtered.length === 0) return null;
        const isClosed = Boolean(collapsed[grp.name]) && !q;

        return (
          <div key={grp.name} style={{ marginBottom: 14 }}>
            <button
              type="button"
              onClick={() => setCollapsed((p) => ({ ...p, [grp.name]: !p[grp.name] }))}
              style={{
                width: "100%",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                padding: "8px 2px",
                marginBottom: 6,
                color: "var(--text-2)",
                fontSize: 11.5,
                fontWeight: 700,
                letterSpacing: "0.03em",
              }}
            >
              <span>{tCategory(lang, grp.name)} ({filtered.length})</span>
              {isClosed ? <ChevronRightIcon size={14} /> : <ChevronDownIcon size={14} />}
            </button>

            {!isClosed && (
              <div className="card" style={{ padding: "2px 12px" }}>
                {filtered.map((it, idx) => {
                  const digits = it.digits ?? (it.symbol.startsWith("XAU") ? 2 : it.symbol.includes("JPY") || it.symbol.startsWith("XAG") ? 3 : 5);
                  const isSel = it.symbol === activeSymbol;
                  const hasLive = Boolean(it.has_live_quote && it.bid !== null && it.ask !== null);
                  const chg = it.change_pct_24h;
                  const isUp = (chg ?? 0) >= 0;

                  return (
                    <div
                      key={it.symbol}
                      onClick={() => onSelectSymbol(it.symbol)}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        padding: "11px 0",
                        borderBottom: idx < filtered.length - 1 ? "1px solid var(--border)" : "none",
                        cursor: "pointer",
                      }}
                    >
                      <div style={{ minWidth: 0 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <span style={{ fontWeight: 700, fontSize: 14, color: isSel ? "#60a5fa" : "var(--text-1)" }}>
                            {it.symbol}
                          </span>
                          {it.regime !== "UNKNOWN" && (
                            <span className={`pill ${it.regime === "TRENDING" ? "pill-bull" : "pill-warn"}`}>
                              {tRegime(lang, it.regime)}
                            </span>
                          )}
                          {it.is_custom && (
                            <button
                              type="button"
                              title={lang === "fa" ? "حذف نماد" : "Remove symbol"}
                              onClick={(e) => {
                                e.stopPropagation();
                                void handleRemove(it.symbol);
                              }}
                              style={{ minWidth: 32, minHeight: 32, display: "inline-flex", alignItems: "center", justifyContent: "center", opacity: busySym === it.symbol ? 0.4 : 0.9 }}
                            >
                              <TrashIcon size={14} color="var(--bear)" />
                            </button>
                          )}
                        </div>
                        <div style={{ fontSize: 11.5, color: "var(--text-2)", marginTop: 2 }}>{it.description}</div>
                      </div>

                      <div style={{ textAlign: "end", flexShrink: 0 }} className="tabular-nums">
                        {hasLive ? (
                          <>
                            <div className="ltr-val" style={{ fontSize: 13.5, fontWeight: 700 }}>
                              <span style={{ color: "var(--bear)" }}>{it.bid!.toFixed(digits)}</span>
                              <span style={{ color: "var(--text-3)", margin: "0 4px" }}>/</span>
                              <span style={{ color: "var(--bull)" }}>{it.ask!.toFixed(digits)}</span>
                            </div>
                            <div style={{ display: "flex", justifyContent: "flex-end", gap: 6, marginTop: 4, alignItems: "center" }}>
                              <span style={{ fontSize: 11, color: "var(--text-3)" }}>
                                {t(lang, "watch_spread")} <span className="ltr-val">{it.spread !== null ? it.spread.toFixed(digits) : "—"}</span>
                              </span>
                              {chg !== null && (
                                <span className={`pill ltr-val ${isUp ? "pill-bull" : "pill-bear"}`}>
                                  {isUp ? "+" : ""}
                                  {chg.toFixed(2)}%
                                </span>
                              )}
                            </div>
                          </>
                        ) : (
                          <div>
                            {typeof it.last_close === "number" && (
                              <div className="ltr-val" style={{ fontSize: 13, fontWeight: 600, color: "var(--text-2)" }}>
                                {it.last_close.toFixed(digits)}
                              </div>
                            )}
                            <span className="pill" style={{ fontSize: 10.5 }}>
                              {lang === "fa" ? "در انتظار فید زنده" : "Awaiting feed"}
                            </span>
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })}

      <BottomSheet
        open={pickerOpen}
        title={lang === "fa" ? `افزودن نماد از بروکر (${catalogSize})` : `Add Broker Symbol (${catalogSize})`}
        onClose={() => setPickerOpen(false)}
      >
        <input
          type="search"
          className="search-input"
          placeholder={lang === "fa" ? "نام نماد (مثلاً OIL, US30, NAS100, DAX, CAD)…" : "Search (OIL, US30, NAS100, DAX, CAD)..."}
          value={symQuery}
          onChange={(e) => setSymQuery(e.target.value)}
        />

        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 12 }}>
          {QUICK_CHIPS.map((c) => (
            <button
              key={c}
              type="button"
              className="pill"
              style={{ cursor: "pointer", fontSize: 11.5, padding: "5px 9px" }}
              onClick={() => setSymQuery(c)}
            >
              {c}
            </button>
          ))}
        </div>

        {!brokerConnected ? (
          <div style={{ fontSize: 12, color: "var(--warn)", padding: 12, textAlign: "center" }}>
            {lang === "fa"
              ? "برای مشاهده کاتالوگ واقعی نمادها، ابتدا بروکر cTrader را از تب بروکر متصل کنید."
              : "Connect your cTrader broker first to browse the live symbol catalog."}
          </div>
        ) : symResults.length === 0 ? (
          <div style={{ fontSize: 12, color: "var(--text-2)", padding: 12, textAlign: "center" }}>
            {lang === "fa" ? "نمادی یافت نشد." : "No matching symbols found."}
          </div>
        ) : (
          <div style={{ maxHeight: 300, overflowY: "auto" }}>
            {symResults.map((s) => (
              <div
                key={s.symbol}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "8px 4px",
                  borderBottom: "1px solid var(--border)",
                }}
              >
                <div>
                  <div style={{ fontWeight: 700, fontSize: 13.5, display: "flex", alignItems: "center", gap: 6 }}>
                    <span>{s.symbol}</span> <span className="pill" style={{ fontSize: 10.5 }}>{tCategory(lang, s.category)}</span>
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-3)", marginTop: 2 }}>{s.description}</div>
                </div>
                {s.is_base ? (
                  <span className="pill pill-accent" style={{ fontSize: 11 }}>
                    {lang === "fa" ? "پایه" : "Default"}
                  </span>
                ) : s.added ? (
                  <button
                    type="button"
                    className="btn btn-bear"
                    style={{ padding: "6px 12px", fontSize: 12 }}
                    disabled={busySym === s.symbol}
                    onClick={() => void handleRemove(s.symbol)}
                  >
                    {lang === "fa" ? "حذف" : "Remove"}
                  </button>
                ) : (
                  <button
                    type="button"
                    className="btn btn-primary"
                    style={{ padding: "6px 12px", fontSize: 12 }}
                    disabled={busySym === s.symbol}
                    onClick={() => void handleAdd(s.symbol)}
                  >
                    {busySym === s.symbol ? "…" : lang === "fa" ? "+ افزودن" : "+ Add"}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </BottomSheet>
    </div>
  );
}
