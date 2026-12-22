// Exact TypeScript Contract for Lightweight Charts v5 Interactive Drawing Engine
// Target path: webapp/src/chart/drawing/types.ts

export type DrawingToolType =
  | "trendline"
  | "hline"
  | "rectangle"
  | "fib_retrace"
  | "fib_ext"
  | "text"
  | "rr_long"
  | "rr_short";

export type LineStyleName = "solid" | "dashed" | "dotted";
export type AlertCondition = "cross" | "cross_up" | "cross_down";

export interface AnchorPoint {
  /** Unix timestamp in seconds (UTC), matching LWC UTCTimestamp */
  time: number;
  price: number;
}

export type DrawingVariant = "ray" | "extended" | "arrow" | "measure" | "vline";

export type DrawingToolPreset =
  | DrawingToolType
  | "ray"
  | "extended"
  | "arrow"
  | "measure"
  | "vline";

export interface DrawingStyle {
  color: string;
  width: number;
  lineStyle: LineStyleName;
  fillOpacity: number;
  fontSize?: number;
  fibLevels?: number[]; // default: [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1]
  variant?: DrawingVariant;
  extendLeft?: boolean;
  extendRight?: boolean;
  showMidline?: boolean;
  showLabel?: boolean;
  fibFill?: boolean;
  textBg?: boolean;
  labelAlign?: "left" | "center" | "right";
}

export interface DrawingObject {
  id: string;
  symbol: string;
  timeframe: string;
  tool_type: DrawingToolType;
  label: string;
  points: AnchorPoint[];
  style: DrawingStyle;
  visible: boolean;
  locked: boolean;
  alert_enabled: boolean;
  alert_condition: AlertCondition;
  alert_triggered: boolean;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface HitTestResult {
  drawingId: string;
  /** null means the body/segment was hit; number means specific anchor index */
  anchorIndex: number | null;
  distancePx: number;
}

export interface DrawingCommand {
  type: "CREATE" | "UPDATE" | "DELETE";
  before: DrawingObject | null;
  after: DrawingObject | null;
}

export interface IDrawingManager {
  readonly activeTool: DrawingToolType | null;
  readonly selectedId: string | null;
  readonly magnetEnabled: boolean;
  readonly canUndo: boolean;
  readonly canRedo: boolean;

  setActiveTool(tool: DrawingToolType | null): void;
  setMagnet(enabled: boolean): void;
  loadDrawings(symbol: string, items: DrawingObject[]): void;
  applyRemoteUpsert(item: DrawingObject): void;
  applyRemoteDelete(id: string): void;
  toggleVisibility(id: string): Promise<void>;
  toggleLock(id: string): Promise<void>;
  toggleAlert(id: string, condition?: AlertCondition): Promise<void>;
  deleteDrawing(id: string): Promise<void>;
  undo(): Promise<void>;
  redo(): Promise<void>;
}

/**
 * Touch UX Constants (Mandatory for Mobile Telegram Mini App)
 */
export const TOUCH_HIT_RADIUS_PX = 24;
export const MOUSE_HIT_RADIUS_PX = 10;
export const MAX_UNDO_STACK = 30;
export const DRAG_SYNC_DEBOUNCE_MS = 250;
