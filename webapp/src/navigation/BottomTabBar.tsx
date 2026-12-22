import { BriefcaseIcon, CandlesIcon, LayersIcon, LinkIcon, ListIcon, SlidersIcon } from "../components/Icons";
import { t, type AppLanguage, type I18nKey } from "../i18n";

export type NavTab = "watchlist" | "chart" | "positions" | "strategies" | "brokers" | "hub";

const TABS: { id: NavTab; labelKey: I18nKey; Icon: typeof ListIcon }[] = [
  { id: "watchlist", labelKey: "nav_watch", Icon: ListIcon },
  { id: "chart", labelKey: "nav_chart", Icon: CandlesIcon },
  { id: "positions", labelKey: "nav_orders", Icon: BriefcaseIcon },
  { id: "strategies", labelKey: "nav_quant", Icon: LayersIcon },
  { id: "brokers", labelKey: "nav_brokers", Icon: LinkIcon },
  { id: "hub", labelKey: "nav_hub", Icon: SlidersIcon },
];

export function BottomTabBar({
  active,
  lang = "fa",
  compact = false,
  onChange,
}: {
  active: NavTab;
  lang?: AppLanguage;
  compact?: boolean;
  onChange: (t: NavTab) => void;
}) {
  return (
    <nav className={`bottom-nav${compact ? " bottom-nav-compact" : ""}`}>
      {TABS.map(({ id, labelKey, Icon }) => {
        const isAct = active === id;
        return (
          <button
            key={id}
            type="button"
            className={`bottom-nav-btn ${isAct ? "active" : ""}`}
            onClick={() => onChange(id)}
          >
            <Icon size={compact ? 16 : 18} />
            <span>{t(lang, labelKey)}</span>
          </button>
        );
      })}
    </nav>
  );
}
