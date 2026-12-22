import type { UiPreferences } from "../api/client";
import { t, type AppLanguage, type I18nKey } from "../i18n";
import { BottomSheet } from "./BottomSheet";

const TYPES: { id: UiPreferences["chart_type"]; labelKey: I18nKey; descKey: I18nKey }[] = [
  { id: "candles", labelKey: "sheet_ct_candles", descKey: "sheet_ct_candles_d" },
  { id: "hollow_candles", labelKey: "sheet_ct_hollow", descKey: "sheet_ct_hollow_d" },
  { id: "bars", labelKey: "sheet_ct_bars", descKey: "sheet_ct_bars_d" },
  { id: "heikin_ashi", labelKey: "sheet_ct_ha", descKey: "sheet_ct_ha_d" },
  { id: "line", labelKey: "sheet_ct_line", descKey: "sheet_ct_line_d" },
  { id: "area", labelKey: "sheet_ct_area", descKey: "sheet_ct_area_d" },
  { id: "baseline", labelKey: "sheet_ct_baseline", descKey: "sheet_ct_baseline_d" },
];

export function ChartTypeSheet({
  lang = "fa",
  open,
  current,
  onSelect,
  onClose,
}: {
  lang?: AppLanguage;
  open: boolean;
  current: UiPreferences["chart_type"];
  onSelect: (t: UiPreferences["chart_type"]) => void;
  onClose: () => void;
}) {
  return (
    <BottomSheet open={open} title={t(lang, "sheet_chart_type")} onClose={onClose}>
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        {TYPES.map((ct) => {
          const active = current === ct.id;
          return (
            <button
              key={ct.id}
              type="button"
              onClick={() => {
                onSelect(ct.id);
                onClose();
              }}
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                textAlign: lang === "fa" ? "right" : "left",
                padding: "10px 12px",
                borderRadius: 8,
                border: active ? "1px solid var(--accent)" : "1px solid var(--border)",
                background: active ? "var(--accent-bg)" : "var(--bg-3)",
              }}
            >
              <div>
                <div style={{ fontSize: 13, fontWeight: 700, color: "var(--text-1)" }}>{t(lang, ct.labelKey)}</div>
                <div style={{ fontSize: 11, color: "var(--text-2)" }}>{t(lang, ct.descKey)}</div>
              </div>
              {active && <span className="pill pill-accent">{t(lang, "active")}</span>}
            </button>
          );
        })}
      </div>
    </BottomSheet>
  );
}
