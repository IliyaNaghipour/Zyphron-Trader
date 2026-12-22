import { CandlesIcon, LayersIcon, LayoutIcon, PencilIcon, SlidersIcon } from "../components/Icons";
import { t, type AppLanguage } from "../i18n";
import { BottomSheet } from "./BottomSheet";

export function AnalysisHubSheet({
  lang = "fa",
  open,
  oneClickEnabled,
  showHeatmap = false,
  brokerConnected,
  strategyCount = 0,
  envName,
  onToggleOneClick,
  onToggleHeatmap,
  onOpenLayout,
  onOpenChartType,
  onOpenObjects,
  onOpenStrategies,
  onClose,
}: {
  lang?: AppLanguage;
  open: boolean;
  oneClickEnabled: boolean;
  showHeatmap?: boolean;
  brokerConnected: boolean;
  strategyCount?: number;
  envName: string;
  onToggleOneClick: () => void;
  onToggleHeatmap?: () => void;
  onOpenLayout: () => void;
  onOpenChartType: () => void;
  onOpenObjects: () => void;
  onOpenStrategies: () => void;
  onClose: () => void;
}) {
  const tileStyle: React.CSSProperties = {
    display: "flex",
    alignItems: "center",
    gap: 10,
    padding: "12px",
    borderRadius: 10,
    border: "1px solid var(--border)",
    background: "var(--bg-3)",
    fontSize: 12,
    fontWeight: 600,
    textAlign: "left",
  };

  return (
    <BottomSheet open={open} title={t(lang, "sheet_hub_title")} onClose={onClose}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 12 }}>
        <span style={{ fontSize: 12, color: "var(--text-2)" }}>{t(lang, "sheet_hub_feed")}</span>
        <span className={`pill ${brokerConnected ? "pill-bull" : "pill-warn"}`}>
          {envName} · {brokerConnected ? t(lang, "sheet_hub_connected") : t(lang, "sheet_hub_shadow")}
        </span>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
        <button type="button" style={tileStyle} onClick={() => { onClose(); onOpenLayout(); }}>
          <LayoutIcon size={16} />
          <span>{t(lang, "sheet_hub_layout")}</span>
        </button>
        <button type="button" style={tileStyle} onClick={() => { onClose(); onOpenChartType(); }}>
          <CandlesIcon size={16} />
          <span>{t(lang, "sheet_hub_ctype")}</span>
        </button>
        <button type="button" style={tileStyle} onClick={() => { onClose(); onOpenStrategies(); }}>
          <LayersIcon size={16} />
          <span>{strategyCount > 0 ? `${t(lang, "sheet_hub_strats")} (${strategyCount})` : t(lang, "sheet_hub_strats")}</span>
        </button>
        <button type="button" style={tileStyle} onClick={() => { onClose(); onOpenObjects(); }}>
          <PencilIcon size={16} />
          <span>{t(lang, "sheet_hub_objects")}</span>
        </button>
        {onToggleHeatmap && (
          <button
            type="button"
            style={{
              ...tileStyle,
              gridColumn: "1 / -1",
              justifyContent: "space-between",
              borderColor: showHeatmap ? "#38bdf8" : "var(--border)",
              background: showHeatmap ? "rgba(56,189,248,0.12)" : "var(--bg-3)",
            }}
            onClick={() => { onToggleHeatmap(); onClose(); }}
          >
            <span style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <LayersIcon size={16} />
              <span>{t(lang, "sheet_hub_hm")}</span>
            </span>
            <span className={`pill ${showHeatmap ? "pill-accent" : ""}`}>{showHeatmap ? t(lang, "on") : t(lang, "off")}</span>
          </button>
        )}
        <button
          type="button"
          style={{
            ...tileStyle,
            gridColumn: "1 / -1",
            justifyContent: "space-between",
            borderColor: oneClickEnabled ? "var(--accent)" : "var(--border)",
            background: oneClickEnabled ? "var(--accent-bg)" : "var(--bg-3)",
          }}
          onClick={onToggleOneClick}
        >
          <span style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <SlidersIcon size={16} />
            <span>{t(lang, "sheet_hub_oneclick")}</span>
          </span>
          <span className={`pill ${oneClickEnabled ? "pill-accent" : ""}`}>{oneClickEnabled ? t(lang, "on") : t(lang, "off")}</span>
        </button>
      </div>
    </BottomSheet>
  );
}
