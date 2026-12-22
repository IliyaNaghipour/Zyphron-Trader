import { useState } from "react";
import type { AppLanguage } from "../i18n";

export function BiometricLockOverlay({
  lang = "fa",
  onUnlock,
  onLogout,
}: {
  lang?: AppLanguage;
  onUnlock: () => Promise<boolean>;
  onLogout: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const isFa = lang !== "en";

  const handleUnlock = async () => {
    setBusy(true);
    setFailed(false);
    const ok = await onUnlock();
    setBusy(false);
    if (!ok) setFailed(true);
  };

  return (
    <div
      dir={isFa ? "rtl" : "ltr"}
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 9999,
        background: "rgba(7, 10, 15, 0.98)",
        backdropFilter: "blur(14px)",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
        textAlign: "center",
        gap: 14,
      }}
    >
      <div
        style={{
          width: 60,
          height: 60,
          borderRadius: 16,
          background: "var(--bg-2)",
          border: "1px solid var(--border-strong)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          fontSize: 26,
        }}
      >
        🔒
      </div>
      <div style={{ fontSize: 17, fontWeight: 800, color: "var(--text-1)" }}>
        {isFa ? "Zyphron Trader قفل است" : "Zyphron Trader is locked"}
      </div>
      <div style={{ fontSize: 12.5, color: "var(--text-2)", maxWidth: 280, lineHeight: 1.55 }}>
        {isFa
          ? "برای محافظت از حساب معاملاتی شما، هویت خود را با اثر انگشت یا رمز گوشی تایید کنید."
          : "Confirm your identity with biometrics or device passcode to access your trading terminal."}
      </div>
      {failed && (
        <div style={{ fontSize: 12, color: "#fb7185" }}>
          {isFa ? "تایید هویت انجام نشد. دوباره تلاش کنید." : "Authentication failed. Please try again."}
        </div>
      )}
      <button
        type="button"
        className="btn btn-primary btn-lg"
        style={{ minWidth: 220, minBlockSize: 46, fontSize: 13.5, fontWeight: 700 }}
        disabled={busy}
        onClick={() => void handleUnlock()}
      >
        {busy ? (isFa ? "در حال بررسی..." : "Checking...") : isFa ? "باز کردن قفل" : "Unlock"}
      </button>
      <button
        type="button"
        style={{ fontSize: 12, color: "var(--text-3)", marginTop: 6 }}
        onClick={onLogout}
      >
        {isFa ? "خروج از حساب کاربری" : "Sign out"}
      </button>
    </div>
  );
}
