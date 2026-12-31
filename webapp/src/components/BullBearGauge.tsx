import React from "react";

export interface BullBearIndexData {
  available: boolean;
  score: number;
  label: string;
  fa_label: string;
  symbol?: string;
  components?: {
    mtf: number;
    structure: number;
    momentum: number;
    macro_oil: number;
  };
}

interface BullBearGaugeProps {
  data: BullBearIndexData | null | undefined;
  lang?: "fa" | "en";
}

const SEGMENTS = [
  { start: 0, end: 20, color: "#ef4444", en: "Strong Bear", fa: "نزولی شدید" },
  { start: 20, end: 40, color: "#f97316", en: "Bear", fa: "نزولی" },
  { start: 40, end: 60, color: "#f59e0b", en: "Mild Bear", fa: "متعادل" },
  { start: 60, end: 80, color: "#3b82f6", en: "Mild Bull", fa: "صعودی ملایم" },
  { start: 80, end: 100, color: "#6366f1", en: "Bull", fa: "صعودی قوی" },
];

function polarToCartesian(cx: number, cy: number, r: number, angleDeg: number) {
  const rad = (angleDeg * Math.PI) / 180;
  return {
    x: cx + r * Math.cos(rad),
    y: cy - r * Math.sin(rad),
  };
}

function describeArc(cx: number, cy: number, r: number, startAngle: number, endAngle: number): string {
  const start = polarToCartesian(cx, cy, r, startAngle);
  const end = polarToCartesian(cx, cy, r, endAngle);
  const largeArc = Math.abs(startAngle - endAngle) > 180 ? 1 : 0;
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

function segmentColor(score: number): string {
  if (score < 20) return "#ef4444";
  if (score < 40) return "#f97316";
  if (score < 60) return "#f59e0b";
  if (score < 80) return "#3b82f6";
  return "#6366f1";
}

export const BullBearGauge: React.FC<BullBearGaugeProps> = ({ data, lang = "fa" }) => {
  const isFa = lang === "fa";
  if (!data || !data.available) {
    return (
      <div
        style={{
          padding: "10px 12px",
          borderRadius: 10,
          background: "var(--bg-2)",
          fontSize: 11.5,
          color: "var(--text-3)",
          textAlign: "center",
          marginBottom: 10,
        }}
      >
        {isFa
          ? "شاخص گاوی/خرسی واقعی در انتظار دریافت کندل‌های زنده XAUUSD..."
          : "Live Bull/Bear Index waiting for real XAUUSD candles..."}
      </div>
    );
  }

  const score = Math.max(0, Math.min(100, Number(data.score) || 0));
  const cx = 160;
  const cy = 148;
  const rOuter = 112;
  const rTickOut = 101;
  const rTickMajorIn = 91;
  const rTickMinorIn = 95;
  const activeColor = segmentColor(score);

  // Score 0 -> 180 deg (left), Score 100 -> 0 deg (right)
  const pointerAngle = 180 - (score / 100) * 180;
  const tip = polarToCartesian(cx, cy, 84, pointerAngle);
  const baseL = polarToCartesian(cx, cy, 62, pointerAngle + 7);
  const baseR = polarToCartesian(cx, cy, 62, pointerAngle - 7);

  const ticks: React.ReactNode[] = [];
  for (let v = 0; v <= 100; v += 4) {
    const isMajor = v % 20 === 0;
    const isMid = v % 10 === 0;
    const ang = 180 - (v / 100) * 180;
    const p1 = polarToCartesian(cx, cy, rTickOut, ang);
    const p2 = polarToCartesian(cx, cy, isMajor ? rTickMajorIn : isMid ? 93 : rTickMinorIn, ang);
    ticks.push(
      <line
        key={v}
        x1={p1.x}
        y1={p1.y}
        x2={p2.x}
        y2={p2.y}
        stroke={segmentColor(v === 100 ? 99 : v)}
        strokeWidth={isMajor ? 2.6 : 1.2}
        strokeLinecap="round"
        opacity={isMajor ? 0.95 : 0.7}
      />,
    );
  }

  const displayLabel = isFa ? data.fa_label : data.label;
  const comp = data.components;

  return (
    <div
      style={{
        background: "var(--bg-2)",
        borderRadius: 12,
        padding: "10px 8px 8px",
        marginBottom: 10,
        border: "1px solid var(--border)",
      }}
    >
      <svg viewBox="0 0 320 172" style={{ width: "100%", maxWidth: 340, display: "block", margin: "0 auto" }}>
        {SEGMENTS.map((seg) => {
          const a1 = 180 - (seg.start / 100) * 180;
          const a2 = 180 - (seg.end / 100) * 180;
          const midAng = (a1 + a2) / 2;
          const lblPos = polarToCartesian(cx, cy, 128, midAng);
          const rot = 90 - midAng;
          return (
            <g key={seg.en}>
              <path
                d={describeArc(cx, cy, rOuter, a1, a2)}
                fill="none"
                stroke={seg.color}
                strokeWidth={9}
                strokeLinecap="butt"
              />
              <text
                x={lblPos.x}
                y={lblPos.y}
                textAnchor="middle"
                dominantBaseline="middle"
                fill="var(--text-2)"
                fontSize="8.8"
                fontWeight="500"
                transform={`rotate(${rot.toFixed(1)}, ${lblPos.x.toFixed(1)}, ${lblPos.y.toFixed(1)})`}
              >
                {seg.en}
              </text>
            </g>
          );
        })}

        {ticks}

        <polygon
          points={`${tip.x.toFixed(1)},${tip.y.toFixed(1)} ${baseL.x.toFixed(1)},${baseL.y.toFixed(1)} ${baseR.x.toFixed(1)},${baseR.y.toFixed(1)}`}
          fill={activeColor}
          style={{ transition: "all 0.35s ease" }}
        />

        <text
          x={cx}
          y={cy - 30}
          textAnchor="middle"
          fill={activeColor}
          fontSize="36"
          fontWeight="700"
          className="ltr-val"
        >
          {Math.round(score)}
        </text>
        <text
          x={cx}
          y={cy - 2}
          textAnchor="middle"
          fill="var(--text-1)"
          fontSize="13.5"
          fontWeight="600"
        >
          {displayLabel}
        </text>
        <text
          x={cx}
          y={cy + 14}
          textAnchor="middle"
          fill="var(--text-3)"
          fontSize="9.5"
        >
          {isFa ? `شاخص گاوی/خرسی واقعی · ${data.symbol ?? "XAUUSD"}` : `Bull/Bear Market · ${data.symbol ?? "XAUUSD"}`}
        </text>
      </svg>

      {comp && (
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "center",
            gap: 5,
            marginTop: 2,
            fontSize: 10,
          }}
          className="ltr-val"
        >
          <span className="pill">MTF: {Math.round(comp.mtf)}</span>
          <span className="pill">Struct: {Math.round(comp.structure)}</span>
          <span className="pill">RSI: {Math.round(comp.momentum)}</span>
          <span className="pill">Macro/Oil: {Math.round(comp.macro_oil)}</span>
        </div>
      )}
    </div>
  );
};
