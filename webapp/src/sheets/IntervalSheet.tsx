import { normalizeChartTf } from "../chart/liveCandleSync";
import { StarIcon } from "../components/Icons";
import { t, type AppLanguage, type I18nKey } from "../i18n";
import { BottomSheet } from "./BottomSheet";

const GROUPS: { titleKey: I18nKey; items: string[] }[] = [
  { titleKey: "sheet_seconds", items: ["10s", "30s"] },
  { titleKey: "sheet_minutes", items: ["1m", "5m", "15m", "30m"] },
  { titleKey: "sheet_hours", items: ["1H", "4H"] },
  { titleKey: "sheet_days", items: ["1D", "1W", "1M"] },
];

export function IntervalSheet({
  lang = "fa",
  open,
  current,
  availableTfs = [],
  favorites,
  onSelect,
  onToggleFavorite,
  onClose,
}: {
  lang?: AppLanguage;
  open: boolean;
  current: string;
  availableTfs?: string[];
  favorites: string[];
  onSelect: (tf: string) => void;
  onToggleFavorite: (tf: string) => void;
  onClose: () => void;
}) {
  return (
    <BottomSheet open={open} title={t(lang, "sheet_interval_title")} onClose={onClose}>
      {GROUPS.map((g) => (
        <div key={g.titleKey} style={{ marginBottom: 14 }}>
          <div className="section-label">{t(lang, g.titleKey)}</div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 8 }}>
            {g.items.map((tf) => {
              const normTf = normalizeChartTf(tf);
              const isCur = normalizeChartTf(current) === normTf;
              const isFav = favorites.some((f) => normalizeChartTf(f) === normTf);
              const isAvail = availableTfs.length === 0 || availableTfs.some((a) => normalizeChartTf(a) === normTf);
              return (
                <div
                  key={tf}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    padding: "8px 10px",
                    borderRadius: 8,
                    border: isCur ? "1px solid var(--accent)" : "1px solid var(--border)",
                    background: isCur ? "var(--accent-bg)" : "var(--bg-3)",
                    opacity: isAvail ? 1 : 0.45,
                  }}
                >
                  <button
                    type="button"
                    style={{ flex: 1, textAlign: "left", fontSize: 12, fontWeight: 700 }}
                    onClick={() => {
                      onSelect(tf);
                      onClose();
                    }}
                  >
                    {tf}
                  </button>
                  <button
                    type="button"
                    onClick={() => onToggleFavorite(tf)}
                    style={{ color: isFav ? "var(--warn)" : "var(--text-3)", display: "flex" }}
                    title={t(lang, "sheet_fav")}
                  >
                    <StarIcon size={13} filled={isFav} />
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </BottomSheet>
  );
}
