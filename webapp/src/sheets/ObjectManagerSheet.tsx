import { useState } from "react";
import type { DrawingObject, DrawingToolType } from "../chart/drawing/types";
import {
  BellIcon,
  EyeIcon,
  EyeOffIcon,
  FibIcon,
  HLineIcon,
  LockIcon,
  MagnetIcon,
  RectIcon,
  RulerIcon,
  SlidersIcon,
  TextIcon,
  TrashIcon,
  TrendlineIcon,
  UnlockIcon,
} from "../components/Icons";

function friendlyToolName(d: DrawingObject, lang: AppLanguage): string {
  const v = d.style.variant;
  if (v === "ray") return lang === "fa" ? "پرتو" : "Ray";
  if (v === "extended") return lang === "fa" ? "خط باز" : "Extended";
  if (v === "arrow") return lang === "fa" ? "فلش" : "Arrow";
  if (v === "measure") return lang === "fa" ? "خط‌کش" : "Measure";
  if (v === "vline") return lang === "fa" ? "خط عمودی" : "Vertical Line";
  const map: Record<DrawingToolType, [string, string]> = {
    trendline: ["خط روند", "Trendline"],
    hline: ["خط افقی", "H-Line"],
    rectangle: ["باکس / ناحیه", "Rectangle"],
    fib_retrace: ["فیبو اصلاحی", "Fib Retrace"],
    fib_ext: ["فیبو انبساطی", "Fib Ext"],
    text: ["متن", "Note"],
    rr_long: ["خرید R:R", "Long R:R"],
    rr_short: ["فروش R:R", "Short R:R"],
  };
  const pair = map[d.tool_type] ?? [d.tool_type, d.tool_type];
  return lang === "fa" ? pair[0] : pair[1];
}
import { t, type AppLanguage, type I18nKey } from "../i18n";
import { BottomSheet } from "./BottomSheet";

const FAVORITE_TOOLS: { type: DrawingToolType; labelKey: I18nKey; Icon: typeof TrendlineIcon }[] = [
  { type: "trendline", labelKey: "sheet_tool_trendline", Icon: TrendlineIcon },
  { type: "hline", labelKey: "sheet_tool_hline", Icon: HLineIcon },
  { type: "rectangle", labelKey: "sheet_tool_rect", Icon: RectIcon },
  { type: "fib_retrace", labelKey: "sheet_tool_fib_ret", Icon: FibIcon },
  { type: "fib_ext", labelKey: "sheet_tool_fib_ext", Icon: FibIcon },
  { type: "text", labelKey: "sheet_tool_text", Icon: TextIcon },
  { type: "rr_long", labelKey: "sheet_tool_rr_long", Icon: RulerIcon },
  { type: "rr_short", labelKey: "sheet_tool_rr_short", Icon: RulerIcon },
];

export function ObjectManagerSheet({
  lang = "fa",
  open,
  drawings,
  magnetEnabled,
  fibLevels,
  selectedDrawing,
  onSelectTool,
  onToggleMagnet,
  onUpdateFibLevels,
  onToggleVisibility,
  onToggleLock,
  onToggleAlert,
  onEditDrawing,
  onDelete,
  onDeleteAll,
  onClose,
}: {
  lang?: AppLanguage;
  open: boolean;
  drawings: readonly DrawingObject[];
  magnetEnabled: boolean;
  fibLevels: readonly number[];
  selectedDrawing?: DrawingObject | null;
  onSelectTool: (t: DrawingToolType) => void;
  onToggleMagnet: () => void;
  onUpdateFibLevels: (levels: number[]) => void;
  onToggleVisibility: (id: string) => void;
  onToggleLock: (id: string) => void;
  onToggleAlert: (id: string) => void;
  onEditDrawing?: (id: string) => void;
  onDelete: (id: string) => void;
  onDeleteAll: () => void;
  onClose: () => void;
}) {
  const [confirmClear, setConfirmClear] = useState(false);
  const [newFibInput, setNewFibInput] = useState("");
  const activeFibLevels = selectedDrawing && (selectedDrawing.tool_type === "fib_retrace" || selectedDrawing.tool_type === "fib_ext")
    ? (selectedDrawing.style.fibLevels ?? fibLevels)
    : fibLevels;

  const grouped = drawings.reduce<Record<string, DrawingObject[]>>((acc, d) => {
    (acc[d.symbol] ||= []).push(d);
    return acc;
  }, {});

  return (
    <BottomSheet open={open} title={t(lang, "sheet_obj_title")} onClose={onClose}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
        <span className="section-label" style={{ marginBottom: 0 }}>
          {t(lang, "sheet_obj_fav")}
        </span>
        <div style={{ display: "flex", gap: 6 }}>
          <button
            type="button"
            className={`btn ${magnetEnabled ? "btn-primary" : ""}`}
            style={{ padding: "5px 10px", fontSize: 11 }}
            onClick={onToggleMagnet}
          >
            <MagnetIcon size={13} />
            <span>{t(lang, "sheet_obj_magnet")} {magnetEnabled ? t(lang, "on") : t(lang, "off")}</span>
          </button>
          {drawings.length > 0 && (
            <button
              type="button"
              className={`btn ${confirmClear ? "btn-bear" : ""}`}
              style={{ padding: "5px 10px", fontSize: 11 }}
              onClick={() => {
                if (!confirmClear) {
                  setConfirmClear(true);
                  return;
                }
                setConfirmClear(false);
                onDeleteAll();
              }}
            >
              <TrashIcon size={13} />
              <span>{confirmClear ? t(lang, "sheet_obj_confirm") : t(lang, "sheet_obj_clear_all")}</span>
            </button>
          )}
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 6, marginBottom: 16 }}>
        {FAVORITE_TOOLS.map(({ type, labelKey, Icon }) => (
          <button
            key={type}
            type="button"
            onClick={() => {
              onSelectTool(type);
              onClose();
            }}
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 5,
              padding: "10px 4px",
              borderRadius: 8,
              border: "1px solid var(--border)",
              background: "var(--bg-3)",
              fontSize: 11,
              fontWeight: 600,
            }}
          >
            <Icon size={16} />
            <span>{t(lang, labelKey)}</span>
          </button>
        ))}
      </div>

      <div className="section-label">{t(lang, "sheet_obj_fib_title")}</div>
      <div className="card" style={{ marginBottom: 14 }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
          {activeFibLevels.map((lvl) => (
            <button
              key={lvl}
              type="button"
              className="pill"
              style={{ cursor: "pointer" }}
              title="Remove level"
              onClick={() => onUpdateFibLevels(activeFibLevels.filter((x) => x !== lvl))}
            >
              <span>{lvl}</span>
              <span style={{ color: "var(--bear)", marginLeft: 3 }}>×</span>
            </button>
          ))}
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          <input
            type="number"
            step="0.001"
            placeholder="e.g. 0.705 or 1.618"
            value={newFibInput}
            onChange={(e) => setNewFibInput(e.target.value)}
            className="search-input"
            style={{ marginBottom: 0, padding: "6px 10px", fontSize: 12 }}
          />
          <button
            type="button"
            className="btn btn-primary"
            style={{ padding: "6px 12px", fontSize: 11, flexShrink: 0 }}
            onClick={() => {
              const val = Number(newFibInput);
              if (!Number.isFinite(val)) return;
              onUpdateFibLevels([...activeFibLevels, val]);
              setNewFibInput("");
            }}
          >
            {t(lang, "sheet_obj_add_lvl")}
          </button>
        </div>
      </div>

      <div className="section-label">{t(lang, "sheet_obj_active")} ({drawings.length})</div>
      {Object.keys(grouped).length === 0 && (
        <div className="card" style={{ color: "var(--text-2)", fontSize: 12, textAlign: "center" }}>
          {t(lang, "sheet_obj_empty")}
        </div>
      )}

      {Object.entries(grouped).map(([sym, items]) => (
        <div key={sym} style={{ marginBottom: 10 }}>
          <div style={{ fontSize: 11, color: "var(--text-2)", fontWeight: 700, marginBottom: 6 }}>{sym}</div>
          <div className="card" style={{ padding: "2px 10px" }}>
            {items.map((d, idx) => (
              <div
                key={d.id}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "8px 0",
                  borderBottom: idx < items.length - 1 ? "1px solid var(--border)" : "none",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span style={{ width: 8, height: 8, borderRadius: "50%", background: d.style.color, flexShrink: 0 }} />
                  <div>
                    <div style={{ fontSize: 12, fontWeight: 600 }}>{d.label && !/^[\dMHDW]+ (trendline|rectangle|hline|fib_retrace|fib_ext|rr_long|rr_short)$/i.test(d.label) ? d.label : friendlyToolName(d, lang)}</div>
                    <div style={{ fontSize: 10.5, color: "var(--text-3)" }}>
                      {d.timeframe} · {friendlyToolName(d, lang)}
                    </div>
                  </div>
                </div>
                <div style={{ display: "flex", gap: 4 }}>
                  {onEditDrawing && (
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={() => onEditDrawing(d.id)}
                      title={lang === "fa" ? "تنظیمات" : "Properties"}
                    >
                      <SlidersIcon size={13} color="#60a5fa" />
                    </button>
                  )}
                  <button
                    type="button"
                    className={`icon-btn ${!d.visible ? "active" : ""}`}
                    onClick={() => onToggleVisibility(d.id)}
                    title="Show/Hide"
                  >
                    {d.visible ? <EyeIcon size={14} /> : <EyeOffIcon size={14} />}
                  </button>
                  <button
                    type="button"
                    className={`icon-btn ${d.locked ? "active" : ""}`}
                    onClick={() => onToggleLock(d.id)}
                    title="Lock/Unlock"
                  >
                    {d.locked ? <LockIcon size={14} /> : <UnlockIcon size={14} />}
                  </button>
                  {(d.tool_type === "hline" || d.tool_type === "trendline") && (
                    <button
                      type="button"
                      className={`icon-btn ${d.alert_enabled ? "active" : ""}`}
                      onClick={() => onToggleAlert(d.id)}
                      title="Alert on Cross"
                    >
                      <BellIcon size={14} />
                    </button>
                  )}
                  <button type="button" className="icon-btn danger" onClick={() => onDelete(d.id)} title="Delete">
                    <TrashIcon size={14} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}
    </BottomSheet>
  );
}
