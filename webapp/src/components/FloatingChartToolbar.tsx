import type { DrawingToolType } from "../chart/drawing/types";
import { LayoutIcon, MoreHorizontalIcon, PencilIcon, RedoIcon, TrashIcon, UndoIcon } from "./Icons";
import { t, type AppLanguage } from "../i18n";

interface FloatingChartToolbarProps {
  lang?: AppLanguage;
  activeTool: DrawingToolType | null;
  eraserMode?: boolean;
  drawStripOpen: boolean;
  drawingCount: number;
  showHeatmap?: boolean;
  multiChartActive?: boolean;
  canUndo: boolean;
  canRedo: boolean;
  onToggleDrawStrip: () => void;
  onToggleEraser?: () => void;
  onOpenObjects: () => void;
  onOpenLayout: () => void;
  onOpenOrderTicket?: () => void;
  onToggleHeatmap?: () => void;
  onOpenHub: () => void;
  onUndo: () => void;
  onRedo: () => void;
}

export function FloatingChartToolbar({
  lang = "fa",
  activeTool,
  eraserMode = false,
  drawStripOpen,
  drawingCount,
  showHeatmap = false,
  multiChartActive = false,
  canUndo,
  canRedo,
  onToggleDrawStrip,
  onToggleEraser,
  onOpenObjects,
  onOpenLayout,
  onOpenOrderTicket,
  onToggleHeatmap,
  onOpenHub,
  onUndo,
  onRedo,
}: FloatingChartToolbarProps) {
  return (
    <div className="floating-toolbar">
      <div className="toolbar-group">
        <button
          type="button"
          className={`toolbar-chip ${drawStripOpen || activeTool ? "active" : ""}`}
          onClick={onToggleDrawStrip}
          title={t(lang, "chart_draw")}
        >
          <PencilIcon size={12} />
          <span>{t(lang, "chart_draw")}</span>
        </button>
        {onToggleEraser && (drawingCount > 0 || eraserMode) && (
          <button
            type="button"
            className="toolbar-chip"
            onClick={onToggleEraser}
            title={lang === "fa" ? "پاک‌کن مستقیم روی چارت" : "Eraser"}
            style={{
              color: eraserMode ? "#fff" : "#fb7185",
              background: eraserMode ? "var(--bear)" : "var(--bear-bg)",
              borderColor: "var(--bear)",
            }}
          >
            <TrashIcon size={12} />
            <span>{lang === "fa" ? "پاک‌کن" : "Erase"}</span>
          </button>
        )}
        {onOpenOrderTicket && (
          <button
            type="button"
            className="toolbar-chip active"
            onClick={onOpenOrderTicket}
            title={t(lang, "tk_title")}
          >
            <span>{t(lang, "chart_order")}</span>
          </button>
        )}
        <button
          type="button"
          className={`toolbar-chip ${multiChartActive ? "active" : ""}`}
          onClick={onOpenLayout}
          title={t(lang, "sheet_layout_title")}
        >
          <LayoutIcon size={12} />
          <span>{lang === "fa" ? "چندچارت" : "Grid"}</span>
        </button>
        {onToggleHeatmap && (
          <button
            type="button"
            className={`toolbar-chip ${showHeatmap ? "active" : ""}`}
            onClick={onToggleHeatmap}
            title={t(lang, "sheet_hub_hm")}
            style={{ color: showHeatmap ? "#fff" : "#38bdf8", borderColor: showHeatmap ? "#38bdf8" : undefined }}
          >
            <span>{t(lang, "chart_heatmap_btn")}</span>
          </button>
        )}
        <button
          type="button"
          className="toolbar-chip"
          onClick={onOpenObjects}
          title={t(lang, "sheet_obj_title")}
        >
          <span>{lang === "fa" ? `اشیاء${drawingCount > 0 ? ` (${drawingCount})` : ""}` : `Obj${drawingCount > 0 ? ` (${drawingCount})` : ""}`}</span>
        </button>
        <button type="button" className="icon-btn" onClick={onOpenHub} title={t(lang, "chart_hub")}>
          <MoreHorizontalIcon size={14} />
        </button>
      </div>
      <div style={{ display: "flex", gap: 4, flexShrink: 0 }}>
        <button type="button" className="icon-btn" disabled={!canUndo} onClick={onUndo} title={t(lang, "chart_undo")}>
          <UndoIcon size={13} />
        </button>
        <button type="button" className="icon-btn" disabled={!canRedo} onClick={onRedo} title={t(lang, "chart_redo")}>
          <RedoIcon size={13} />
        </button>
      </div>
    </div>
  );
}
