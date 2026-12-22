import { useEffect, useState } from "react";
import type { AlertCondition, AnchorPoint, DrawingObject, DrawingStyle, LineStyleName } from "../chart/drawing/types";
import { BellIcon, CopyIcon, EyeIcon, EyeOffIcon, LockIcon, TrashIcon, UnlockIcon } from "../components/Icons";
import { t, type AppLanguage } from "../i18n";
import { getSymbolDigits } from "../utils/symbolFormat";
import { BottomSheet } from "./BottomSheet";

const PRO_COLORS = [
  "#3b82f6",
  "#10b981",
  "#f43f5e",
  "#f59e0b",
  "#a855f7",
  "#06b6d4",
  "#ec4899",
  "#84cc16",
  "#e6edf3",
  "#94a3b8",
];

const FIB_PRESETS: { id: string; fa: string; en: string; levels: number[] }[] = [
  { id: "std", fa: "استاندارد", en: "Standard", levels: [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1] },
  { id: "ote", fa: "ICT / OTE", en: "ICT / OTE", levels: [0, 0.5, 0.618, 0.705, 0.786, 1] },
  { id: "ext", fa: "اکستنشن", en: "Extension", levels: [0, 0.618, 1, 1.272, 1.618, 2.0, 2.618] },
];

type PropTab = "STYLE" | "COORDS" | "TEXT";

export function DrawingPropertiesSheet({
  lang = "fa",
  open,
  drawing,
  onUpdateStyle,
  onUpdatePoints,
  onUpdateLabel,
  onToggleAlert,
  onToggleLock,
  onToggleVisibility,
  onDuplicate,
  onDelete,
  onClose,
}: {
  lang?: AppLanguage;
  open: boolean;
  drawing: DrawingObject | null;
  onUpdateStyle: (id: string, patch: Partial<DrawingStyle>) => void;
  onUpdatePoints: (id: string, pts: AnchorPoint[]) => void;
  onUpdateLabel: (id: string, label: string) => void;
  onToggleAlert: (id: string, condition: AlertCondition) => void;
  onToggleLock: (id: string) => void;
  onToggleVisibility: (id: string) => void;
  onDuplicate: (id: string) => void;
  onDelete: (id: string) => void;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<PropTab>("STYLE");
  const [labelDraft, setLabelDraft] = useState("");
  const [priceDrafts, setPriceDrafts] = useState<string[]>([]);
  const [alertCond, setAlertCond] = useState<AlertCondition>("cross");
  const [customFib, setCustomFib] = useState("");

  useEffect(() => {
    if (!drawing) return;
    const digits = getSymbolDigits(drawing.symbol);
    setLabelDraft(drawing.label || "");
    setPriceDrafts(drawing.points.map((p) => p.price.toFixed(digits)));
    setAlertCond(drawing.alert_condition || "cross");
  }, [drawing?.id, open]);

  if (!drawing) return null;

  const isHline = drawing.tool_type === "hline" && drawing.style.variant !== "vline";
  const isVline = drawing.tool_type === "hline" && drawing.style.variant === "vline";
  const isTrend = drawing.tool_type === "trendline";
  const isRect = drawing.tool_type === "rectangle";
  const isFib = drawing.tool_type === "fib_retrace" || drawing.tool_type === "fib_ext";
  const isRR = drawing.tool_type === "rr_long" || drawing.tool_type === "rr_short";
  const isText = drawing.tool_type === "text";
  const fibLevels = drawing.style.fibLevels ?? [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
  const digits = getSymbolDigits(drawing.symbol);

  const pointLabel = (idx: number): string => {
    if (isRR) {
      if (idx === 0) return lang === "fa" ? "قیمت ورود (Entry)" : "Entry Price";
      if (idx === 1) return lang === "fa" ? "حد سود (TP)" : "Take Profit (TP)";
      if (idx === 2) return lang === "fa" ? "حد ضرر (SL)" : "Stop Loss (SL)";
    }
    if (isHline) return lang === "fa" ? "سطح قیمت" : "Price Level";
    return lang === "fa" ? `قیمت نقطه ${idx + 1}` : `Point ${idx + 1} Price`;
  };

  const applyPrices = () => {
    const next = drawing.points.map((p, idx) => {
      const val = Number(priceDrafts[idx]);
      return {
        time: Math.round(p.time),
        price: Number.isFinite(val) ? val : p.price,
      };
    });
    onUpdatePoints(drawing.id, next);
  };

  const riskAbs = isRR && drawing.points.length >= 3 ? Math.abs(drawing.points[0].price - drawing.points[2].price) : 0;
  const rewardAbs = isRR && drawing.points.length >= 3 ? Math.abs(drawing.points[1].price - drawing.points[0].price) : 0;
  const rrRatio = riskAbs > 1e-9 ? (rewardAbs / riskAbs).toFixed(2) : "—";

  return (
    <BottomSheet
      open={open}
      title={`${lang === "fa" ? "تنظیمات ترسیم" : "Drawing Properties"} · ${drawing.symbol}`}
      onClose={onClose}
    >
      {/* Tabs */}
      <div className="segmented" style={{ display: "flex", width: "100%", marginBottom: 12 }}>
        {(
          [
            { id: "STYLE", fa: "ظاهر", en: "Style" },
            { id: "COORDS", fa: "مختصات", en: "Coords" },
            { id: "TEXT", fa: "متن و هشدار", en: "Text / Alert" },
          ] as { id: PropTab; fa: string; en: string }[]
        ).map((tb) => (
          <button
            key={tb.id}
            type="button"
            className={`segmented-btn ${tab === tb.id ? "active-shadow" : ""}`}
            style={{ flex: 1, fontSize: 12 }}
            onClick={() => setTab(tb.id)}
          >
            {lang === "fa" ? tb.fa : tb.en}
          </button>
        ))}
      </div>

      {tab === "STYLE" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {/* Color swatches + custom color */}
          <div>
            <div className="section-label">{lang === "fa" ? "رنگ" : "Color"}</div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
              {PRO_COLORS.map((c) => (
                <button
                  key={c}
                  type="button"
                  onClick={() => onUpdateStyle(drawing.id, { color: c })}
                  style={{
                    width: 24,
                    height: 24,
                    borderRadius: "50%",
                    background: c,
                    border: drawing.style.color === c ? "2px solid #fff" : "1px solid rgba(255,255,255,0.2)",
                  }}
                />
              ))}
              <input
                type="color"
                value={drawing.style.color}
                onChange={(e) => onUpdateStyle(drawing.id, { color: e.target.value })}
                title={lang === "fa" ? "رنگ دلخواه" : "Custom color"}
                style={{ width: 28, height: 26, border: "none", background: "none", cursor: "pointer", padding: 0 }}
              />
            </div>
          </div>

          {/* Width + Line Style */}
          {!isText && (
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
              <div>
                <div className="section-label">{lang === "fa" ? "ضخامت خط" : "Width"}</div>
                <div style={{ display: "flex", gap: 4 }}>
                  {[1, 2, 3, 4].map((w) => (
                    <button
                      key={w}
                      type="button"
                      className={`btn ltr-val ${drawing.style.width === w ? "btn-primary" : ""}`}
                      style={{ flex: 1, minBlockSize: 32, padding: "4px", fontSize: 11 }}
                      onClick={() => onUpdateStyle(drawing.id, { width: w })}
                    >
                      {w}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <div className="section-label">{lang === "fa" ? "نوع خط" : "Line Style"}</div>
                <div style={{ display: "flex", gap: 4 }}>
                  {(
                    [
                      { id: "solid", glyph: "—" },
                      { id: "dashed", glyph: "- -" },
                      { id: "dotted", glyph: "···" },
                    ] as { id: LineStyleName; glyph: string }[]
                  ).map((st) => (
                    <button
                      key={st.id}
                      type="button"
                      className={`btn ltr-val ${drawing.style.lineStyle === st.id ? "btn-primary" : ""}`}
                      style={{ flex: 1, minBlockSize: 32, padding: "4px", fontSize: 11 }}
                      onClick={() => onUpdateStyle(drawing.id, { lineStyle: st.id })}
                    >
                      {st.glyph}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* Fill Opacity Slider */}
          {(isRect || isFib || isRR) && (
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
                <span className="section-label" style={{ marginBottom: 0 }}>
                  {lang === "fa" ? "شفافیت پس‌زمینه" : "Fill Opacity"}
                </span>
                <span className="ltr-val tabular-nums" style={{ fontSize: 11.5, color: "var(--text-2)" }}>
                  {Math.round((drawing.style.fillOpacity ?? 0.15) * 100)}%
                </span>
              </div>
              <input
                type="range"
                min={0}
                max={60}
                step={5}
                value={Math.round((drawing.style.fillOpacity ?? 0.15) * 100)}
                onChange={(e) => onUpdateStyle(drawing.id, { fillOpacity: Number(e.target.value) / 100 })}
                style={{ width: "100%", accentColor: "var(--accent)" }}
              />
            </div>
          )}

          {/* Font Size for text */}
          {isText && (
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
                <span className="section-label" style={{ marginBottom: 0 }}>
                  {lang === "fa" ? "اندازه فونت" : "Font Size"}
                </span>
                <span className="ltr-val">{drawing.style.fontSize ?? 12}px</span>
              </div>
              <input
                type="range"
                min={10}
                max={24}
                step={1}
                value={drawing.style.fontSize ?? 12}
                onChange={(e) => onUpdateStyle(drawing.id, { fontSize: Number(e.target.value) })}
                style={{ width: "100%", accentColor: "var(--accent)" }}
              />
            </div>
          )}

          {/* Feature Toggles */}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
            {(isTrend || isRect || isFib || isRR) && (
              <button
                type="button"
                className={`btn ${drawing.style.extendRight ? "btn-primary" : ""}`}
                style={{ fontSize: 11.5, minBlockSize: 34 }}
                onClick={() => onUpdateStyle(drawing.id, { extendRight: !drawing.style.extendRight })}
              >
                {lang === "fa" ? "امتداد به راست ←" : "Extend Right →"}
              </button>
            )}
            {(isTrend || isRect || isFib) && (
              <button
                type="button"
                className={`btn ${drawing.style.extendLeft ? "btn-primary" : ""}`}
                style={{ fontSize: 11.5, minBlockSize: 34 }}
                onClick={() => onUpdateStyle(drawing.id, { extendLeft: !drawing.style.extendLeft })}
              >
                {lang === "fa" ? "→ امتداد به چپ" : "← Extend Left"}
              </button>
            )}
            {isRect && (
              <button
                type="button"
                className={`btn ${drawing.style.showMidline ? "btn-primary" : ""}`}
                style={{ fontSize: 11.5, minBlockSize: 34 }}
                onClick={() => onUpdateStyle(drawing.id, { showMidline: !drawing.style.showMidline })}
              >
                {lang === "fa" ? "خط میانی ۵۰٪" : "50% Midline"}
              </button>
            )}
            {isFib && (
              <button
                type="button"
                className={`btn ${drawing.style.fibFill !== false ? "btn-primary" : ""}`}
                style={{ fontSize: 11.5, minBlockSize: 34 }}
                onClick={() => onUpdateStyle(drawing.id, { fibFill: drawing.style.fibFill === false })}
              >
                {lang === "fa" ? "هاشور فیبو" : "Fib Bands"}
              </button>
            )}
            {isText && (
              <button
                type="button"
                className={`btn ${drawing.style.textBg !== false ? "btn-primary" : ""}`}
                style={{ fontSize: 11.5, minBlockSize: 34 }}
                onClick={() => onUpdateStyle(drawing.id, { textBg: drawing.style.textBg === false })}
              >
                {lang === "fa" ? "کادر پس‌زمینه" : "Background Pill"}
              </button>
            )}
            {!isText && (
              <button
                type="button"
                className={`btn ${drawing.style.showLabel !== false ? "btn-primary" : ""}`}
                style={{ fontSize: 11.5, minBlockSize: 34 }}
                onClick={() => onUpdateStyle(drawing.id, { showLabel: drawing.style.showLabel === false })}
              >
                {lang === "fa" ? "نمایش برچسب" : "Show Label"}
              </button>
            )}
          </div>

          {/* Label alignment for horizontal lines */}
          {isHline && (
            <div style={{ display: "flex", gap: 6 }}>
              {(["left", "center", "right"] as const).map((al) => (
                <button
                  key={al}
                  type="button"
                  className={`btn ${(drawing.style.labelAlign ?? "left") === al ? "btn-primary" : ""}`}
                  style={{ flex: 1, fontSize: 11, minBlockSize: 32 }}
                  onClick={() => onUpdateStyle(drawing.id, { labelAlign: al })}
                >
                  {al === "left" ? (lang === "fa" ? "چپ" : "Left") : al === "center" ? (lang === "fa" ? "وسط" : "Center") : (lang === "fa" ? "راست" : "Right")}
                </button>
              ))}
            </div>
          )}

          {/* Fibonacci Presets & Custom Levels */}
          {isFib && (
            <div className="card" style={{ padding: 10 }}>
              <div className="section-label">{lang === "fa" ? "پریست و سطوح فیبوناچی" : "Fib Presets & Levels"}</div>
              <div style={{ display: "flex", gap: 5, marginBottom: 8 }}>
                {FIB_PRESETS.map((pr) => (
                  <button
                    key={pr.id}
                    type="button"
                    className="btn"
                    style={{ flex: 1, fontSize: 11, minBlockSize: 30, padding: "4px 6px" }}
                    onClick={() => onUpdateStyle(drawing.id, { fibLevels: [...pr.levels] })}
                  >
                    {lang === "fa" ? pr.fa : pr.en}
                  </button>
                ))}
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 5, marginBottom: 8 }}>
                {fibLevels.map((lv) => (
                  <button
                    key={lv}
                    type="button"
                    className="pill ltr-val"
                    style={{ cursor: "pointer" }}
                    onClick={() => onUpdateStyle(drawing.id, { fibLevels: fibLevels.filter((x) => x !== lv) })}
                  >
                    {lv} <span style={{ color: "var(--bear)" }}>×</span>
                  </button>
                ))}
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  type="number"
                  step="0.001"
                  className="search-input ltr-val"
                  style={{ marginBottom: 0, minBlockSize: 34, padding: "4px 8px", fontSize: 12 }}
                  placeholder="0.705 / 1.272"
                  value={customFib}
                  onChange={(e) => setCustomFib(e.target.value)}
                />
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ fontSize: 11.5, minBlockSize: 34 }}
                  onClick={() => {
                    const n = Number(customFib);
                    if (!Number.isFinite(n)) return;
                    const next = Array.from(new Set([...fibLevels, n])).sort((a, b) => a - b);
                    onUpdateStyle(drawing.id, { fibLevels: next });
                    setCustomFib("");
                  }}
                >
                  {t(lang, "add")}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {tab === "COORDS" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {isRR && (
            <div className="pill pill-accent" style={{ alignSelf: "flex-start", fontSize: 12 }}>
              <span className="ltr-val">R:R = 1:{rrRatio}</span>
            </div>
          )}
          {isVline ? (
            <div style={{ fontSize: 12, color: "var(--text-2)" }}>
              {lang === "fa" ? "زمان خط عمودی:" : "Vertical line time:"}{" "}
              <b className="ltr-val">{new Date(drawing.points[0].time * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC</b>
            </div>
          ) : (
            drawing.points.map((_, idx) => (
              <div key={idx}>
                <div style={{ fontSize: 11.5, color: "var(--text-2)", marginBottom: 4 }}>{pointLabel(idx)}</div>
                <input
                  type="number"
                  step={String(10 ** -digits)}
                  className="search-input ltr-val tabular-nums"
                  style={{ marginBottom: 0 }}
                  value={priceDrafts[idx] ?? ""}
                  onChange={(e) =>
                    setPriceDrafts((prev) => {
                      const next = [...prev];
                      next[idx] = e.target.value;
                      return next;
                    })
                  }
                />
              </div>
            ))
          )}
          {!isVline && (
            <button type="button" className="btn btn-primary" style={{ width: "100%" }} onClick={applyPrices}>
              {lang === "fa" ? "اعمال مختصات دقیق" : "Apply Exact Prices"}
            </button>
          )}
        </div>
      )}

      {tab === "TEXT" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div>
            <div className="section-label">{lang === "fa" ? "متن / برچسب ترسیم" : "Label / Note"}</div>
            <input
              type="text"
              className="search-input"
              style={{ marginBottom: 6 }}
              value={labelDraft}
              placeholder={lang === "fa" ? "مثلاً حمایت کلیدی روزانه، اردربلاک…" : "e.g. Daily support, Order Block…"}
              onChange={(e) => setLabelDraft(e.target.value)}
            />
            <button
              type="button"
              className="btn btn-primary"
              style={{ width: "100%" }}
              onClick={() => onUpdateLabel(drawing.id, labelDraft.trim())}
            >
              {lang === "fa" ? "ذخیره متن" : "Save Label"}
            </button>
          </div>

          {(isHline || isTrend) && (
            <div className="card" style={{ padding: 10 }}>
              <div className="section-label">🔔 {lang === "fa" ? "هشدار تلگرام هنگام برخورد قیمت" : "Telegram Price Alert"}</div>
              <select
                className="search-input"
                style={{ marginBottom: 8 }}
                value={alertCond}
                onChange={(e) => setAlertCond(e.target.value as AlertCondition)}
              >
                <option value="cross">{lang === "fa" ? "هرگونه عبور (Cross)" : "Cross (Any Direction)"}</option>
                <option value="cross_up">{lang === "fa" ? "عبور رو به بالا (Cross Up)" : "Cross Up"}</option>
                <option value="cross_down">{lang === "fa" ? "عبور رو به پایین (Cross Down)" : "Cross Down"}</option>
              </select>
              <button
                type="button"
                className={`btn ${drawing.alert_enabled ? "btn-bear" : "btn-bull"}`}
                style={{ width: "100%" }}
                onClick={() => onToggleAlert(drawing.id, alertCond)}
              >
                <BellIcon size={14} />
                <span>
                  {drawing.alert_enabled
                    ? lang === "fa" ? "غیرفعال کردن هشدار" : "Disable Alert"
                    : lang === "fa" ? "فعال کردن هشدار تلگرام" : "Enable Telegram Alert"}
                </span>
              </button>
            </div>
          )}
        </div>
      )}

      {/* Quick Actions Footer */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 6, marginTop: 14, paddingTop: 12, borderTop: "1px solid var(--border)" }}>
        <button type="button" className="btn" style={{ fontSize: 11, minBlockSize: 36 }} onClick={() => onToggleVisibility(drawing.id)}>
          {drawing.visible ? <EyeIcon size={14} /> : <EyeOffIcon size={14} />}
          <span>{drawing.visible ? (lang === "fa" ? "مخفی" : "Hide") : (lang === "fa" ? "نمایش" : "Show")}</span>
        </button>
        <button type="button" className="btn" style={{ fontSize: 11, minBlockSize: 36 }} onClick={() => onToggleLock(drawing.id)}>
          {drawing.locked ? <LockIcon size={14} /> : <UnlockIcon size={14} />}
          <span>{drawing.locked ? (lang === "fa" ? "آزاد" : "Unlock") : (lang === "fa" ? "قفل" : "Lock")}</span>
        </button>
        <button
          type="button"
          className="btn"
          style={{ fontSize: 11, minBlockSize: 36 }}
          onClick={() => {
            onDuplicate(drawing.id);
            onClose();
          }}
        >
          <CopyIcon size={14} />
          <span>{lang === "fa" ? "کپی" : "Copy"}</span>
        </button>
        <button
          type="button"
          className="btn btn-bear"
          style={{ fontSize: 11, minBlockSize: 36 }}
          onClick={() => {
            onDelete(drawing.id);
            onClose();
          }}
        >
          <TrashIcon size={14} />
          <span>{t(lang, "delete")}</span>
        </button>
      </div>
    </BottomSheet>
  );
}
