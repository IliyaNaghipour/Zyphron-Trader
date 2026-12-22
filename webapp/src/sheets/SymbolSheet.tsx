import { useMemo, useState } from "react";
import type { WatchlistGroup } from "../api/client";
import { t, tCategory, type AppLanguage } from "../i18n";
import { BottomSheet } from "./BottomSheet";

export function SymbolSheet({
  lang = "fa",
  open,
  title,
  currentSymbol,
  groups,
  onSelect,
  onClose,
}: {
  lang?: AppLanguage;
  open: boolean;
  title?: string;
  currentSymbol: string;
  groups: WatchlistGroup[];
  onSelect: (symbol: string) => void;
  onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const q = query.trim().toUpperCase();

  const filteredGroups = useMemo(() => {
    return groups
      .map((g) => ({
        name: g.name,
        items: g.items.filter(
          (it) => !q || it.symbol.toUpperCase().includes(q) || it.description.toUpperCase().includes(q),
        ),
      }))
      .filter((g) => g.items.length > 0);
  }, [groups, q]);

  return (
    <BottomSheet
      open={open}
      title={title ?? (lang === "fa" ? "انتخاب نماد" : "Select Symbol")}
      onClose={onClose}
    >
      <input
        type="search"
        className="search-input"
        placeholder={lang === "fa" ? "جستجو (XAUUSD, EURUSD, GBPUSD, UKBRENT)…" : "Search (XAUUSD, EURUSD, GBPUSD, UKBRENT)…"}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />

      {filteredGroups.length === 0 ? (
        <div style={{ textAlign: "center", color: "var(--text-2)", padding: 16, fontSize: 12.5 }}>
          {t(lang, "watch_no_match")}
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {filteredGroups.map((g) => (
            <div key={g.name}>
              <div className="section-label" style={{ marginBottom: 6 }}>
                {tCategory(lang, g.name)} ({g.items.length})
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                {g.items.map((it) => {
                  const active = it.symbol.toUpperCase() === currentSymbol.toUpperCase();
                  const digits =
                    it.digits ??
                    (it.symbol.startsWith("XAU") ? 2 : it.symbol.includes("JPY") || it.symbol.startsWith("XAG") ? 3 : 5);
                  const px = it.bid !== null && it.ask !== null ? (it.bid + it.ask) / 2 : it.last_close ?? null;
                  return (
                    <button
                      key={it.symbol}
                      type="button"
                      onClick={() => {
                        onSelect(it.symbol);
                        onClose();
                      }}
                      style={{
                        display: "flex",
                        flexDirection: "column",
                        alignItems: "flex-start",
                        gap: 2,
                        padding: "9px 10px",
                        borderRadius: 8,
                        border: active ? "1px solid var(--accent)" : "1px solid var(--border)",
                        background: active ? "var(--accent-bg)" : "var(--bg-3)",
                        textAlign: "start",
                      }}
                    >
                      <span style={{ fontWeight: 800, fontSize: 13, color: active ? "#60a5fa" : "var(--text-1)" }}>
                        {it.symbol}
                      </span>
                      <span className="tabular-nums ltr-val" style={{ fontSize: 11, color: "var(--text-2)" }}>
                        {px !== null ? px.toFixed(digits) : "—"}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </BottomSheet>
  );
}
