import type { UiPreferences, WatchlistGroup } from "../api/client";
import { t, type AppLanguage, type I18nKey } from "../i18n";
import { BottomSheet } from "./BottomSheet";

const MODES: { mode: UiPreferences["layout_config"]["mode"]; panes: 1 | 2 | 4; labelKey: I18nKey; glyph: string }[] = [
  { mode: "single", panes: 1, labelKey: "sheet_layout_single", glyph: "□" },
  { mode: "2-vertical", panes: 2, labelKey: "sheet_layout_2v", glyph: "◫" },
  { mode: "2-horizontal", panes: 2, labelKey: "sheet_layout_2h", glyph: "⬓" },
  { mode: "4-grid", panes: 4, labelKey: "sheet_layout_4g", glyph: "⊞" },
];

export function LayoutSheet({
  lang = "fa",
  open,
  layout,
  watchlist = [],
  currentSymbol = "XAUUSD",
  currentTimeframe = "15m",
  onChange,
  onClose,
}: {
  lang?: AppLanguage;
  open: boolean;
  layout: UiPreferences["layout_config"];
  watchlist?: WatchlistGroup[];
  currentSymbol?: string;
  currentTimeframe?: string;
  onChange: (next: UiPreferences["layout_config"]) => void;
  onClose: () => void;
}) {
  const allSymbols = Array.from(
    new Set([currentSymbol, ...watchlist.flatMap((g) => g.items.map((it) => it.symbol)), "XAUUSD", "EURUSD", "GBPUSD", "USDJPY"]),
  );

  const ensureSlots = (panes: 1 | 2 | 4, existing?: { symbol: string; timeframe: string }[]) => {
    const out: { symbol: string; timeframe: string }[] = [];
    for (let i = 0; i < panes; i++) {
      if (existing && existing[i] && existing[i].symbol) {
        out.push({ symbol: existing[i].symbol, timeframe: existing[i].timeframe || currentTimeframe });
      } else {
        const pick = i === 0 ? currentSymbol : (allSymbols.find((s) => !out.some((o) => o.symbol === s)) ?? allSymbols[i % allSymbols.length]);
        out.push({ symbol: pick, timeframe: currentTimeframe });
      }
    }
    return out;
  };

  const syncKeys: { k: "symbol" | "interval" | "crosshair"; labelKey: I18nKey }[] = [
    { k: "symbol", labelKey: "sheet_sync_symbol" },
    { k: "interval", labelKey: "sheet_sync_interval" },
    { k: "crosshair", labelKey: "sheet_sync_crosshair" },
  ];

  const applyPreset = (mode: "2-horizontal" | "4-grid", symbols: string[], tf?: string) => {
    const panes: 2 | 4 = mode === "4-grid" ? 4 : 2;
    const slots = Array.from({ length: panes }, (_, i) => ({
      symbol: symbols[i] ?? allSymbols[i % allSymbols.length] ?? "XAUUSD",
      timeframe: tf ?? currentTimeframe,
    }));
    onChange({
      ...layout,
      mode,
      panes,
      sync: { ...layout.sync, symbol: false },
      slots,
    });
    onClose();
  };

  return (
    <BottomSheet open={open} title={t(lang, "sheet_layout_title")} onClose={onClose}>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 14 }}>
        {MODES.map((m) => {
          const active = layout.mode === m.mode;
          return (
            <button
              key={m.mode}
              type="button"
              onClick={() => onChange({ ...layout, mode: m.mode, panes: m.panes, slots: ensureSlots(m.panes, layout.slots) })}
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: 6,
                padding: "11px 10px",
                borderRadius: 8,
                border: active ? "1px solid var(--accent)" : "1px solid var(--border)",
                background: active ? "var(--accent-bg)" : "var(--bg-3)",
                fontSize: 12.5,
                fontWeight: 700,
              }}
            >
              <span style={{ fontSize: 16, lineHeight: 1 }}>{m.glyph}</span>
              <span>{t(lang, m.labelKey)}</span>
            </button>
          );
        })}
      </div>

      <div className="section-label">{lang === "fa" ? "چیدمان آماده فارکس و طلا" : "Quick Forex & Gold Presets"}</div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 14 }}>
        <button
          type="button"
          className="btn"
          style={{ fontSize: 11.5, padding: "9px 8px" }}
          onClick={() => applyPreset("2-horizontal", ["XAUUSD", "EURUSD"])}
        >
          XAU + EURUSD (2×)
        </button>
        <button
          type="button"
          className="btn"
          style={{ fontSize: 11.5, padding: "9px 8px" }}
          onClick={() => applyPreset("2-horizontal", ["EURUSD", "GBPUSD"])}
        >
          EUR + GBP (2×)
        </button>
        <button
          type="button"
          className="btn"
          style={{ fontSize: 11.5, padding: "9px 8px", gridColumn: "1 / -1" }}
          onClick={() => applyPreset("4-grid", ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY"])}
        >
          {lang === "fa" ? "۴ چارت همزمان: طلا + یورو + پوند + ین" : "4-Grid: XAU / EUR / GBP / JPY"}
        </button>
      </div>

      <div className="section-label">{t(lang, "sheet_sync_title")}</div>
      <div className="card" style={{ padding: "4px 12px" }}>
        {syncKeys.map(({ k, labelKey }) => (
          <label
            key={k}
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              padding: "10px 0",
              borderBottom: k !== "crosshair" ? "1px solid var(--border)" : "none",
              fontSize: 13,
              fontWeight: 600,
            }}
          >
            <span>{t(lang, labelKey)}</span>
            <input
              type="checkbox"
              checked={layout.sync[k]}
              onChange={(e) => onChange({ ...layout, sync: { ...layout.sync, [k]: e.target.checked } })}
              style={{ width: 17, height: 17, accentColor: "var(--accent)" }}
            />
          </label>
        ))}
      </div>
    </BottomSheet>
  );
}
