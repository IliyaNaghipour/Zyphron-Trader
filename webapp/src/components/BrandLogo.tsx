interface BrandLogoProps {
  variant?: "full" | "compact" | "icon";
  size?: number;
  subtitle?: string;
}

export function BrandLogo({ variant = "compact", size, subtitle = "TRADING BOT" }: BrandLogoProps) {
  const iconSize = size ?? (variant === "full" ? 56 : variant === "icon" ? 32 : 30);

  const mark = (
    <svg
      width={iconSize}
      height={iconSize}
      viewBox="0 0 128 128"
      fill="none"
      aria-hidden="true"
      style={{ flexShrink: 0, display: "block" }}
    >
      <defs>
        <linearGradient id="blBg" x1="16" y1="10" x2="112" y2="118" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#1e2738" />
          <stop offset="100%" stopColor="#0e131b" />
        </linearGradient>
        <linearGradient id="blRim" x1="0" y1="0" x2="128" y2="128" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#22c55e" stopOpacity="0.6" />
          <stop offset="55%" stopColor="#2962ff" stopOpacity="0.22" />
          <stop offset="100%" stopColor="#334155" stopOpacity="0.5" />
        </linearGradient>
      </defs>
      <rect x="4" y="4" width="120" height="120" rx="28" fill="url(#blBg)" stroke="url(#blRim)" strokeWidth="2.5" />
      <line x1="34" y1="64" x2="34" y2="105" stroke="#f23645" strokeWidth="4.5" strokeLinecap="round" />
      <rect x="25.5" y="72" width="17" height="23" rx="4.5" fill="#f23645" />
      <line x1="64" y1="53" x2="64" y2="92" stroke="#10b981" strokeWidth="4.5" strokeLinecap="round" />
      <rect x="55.5" y="61" width="17" height="23" rx="4.5" fill="#10b981" />
      <line x1="94" y1="40" x2="94" y2="79" stroke="#22c55e" strokeWidth="4.5" strokeLinecap="round" />
      <rect x="85.5" y="48" width="17" height="22" rx="4.5" fill="#22c55e" />
      <path d="M24 58 L54 43 L68 50 L100 25" stroke="#f8fafc" strokeWidth="6.5" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M84 24 L102 23.5 L99.5 41.5" stroke="#f8fafc" strokeWidth="6.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );

  if (variant === "icon") {
    return mark;
  }

  const isFull = variant === "full";
  return (
    <div className="zt-brand" dir="ltr" aria-label="ZyphronTrade">
      {mark}
      <div className="zt-brand-text">
        <span className={isFull ? "zt-brand-wordmark zt-brand-wordmark-lg" : "zt-brand-wordmark"}>
          <span style={{ color: "#f8fafc" }}>Zyphron</span>
          <span style={{ color: "#22c55e" }}>Trade</span>
        </span>
        {isFull && <span className="zt-brand-sub">{subtitle}</span>}
      </div>
    </div>
  );
}
