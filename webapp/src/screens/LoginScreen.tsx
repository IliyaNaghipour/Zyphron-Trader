import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient, openExternalUrl, persistRefreshToken, setAuthToken } from "../api/client";
import { isNativeAndroid, triggerHaptic } from "../platform/capacitorBridge";
import type { AppLanguage } from "../i18n";

export interface PendingOtpChallenge {
  challenge_id: string;
  poll_secret: string;
  bot_url: string;
  bot_username: string;
  expires_at_ms: number;
}

const PENDING_STORAGE_KEY = "pip_pending_otp_v1";

function loadPendingChallenge(): PendingOtpChallenge | null {
  try {
    const raw = window.localStorage.getItem(PENDING_STORAGE_KEY) || window.sessionStorage.getItem(PENDING_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PendingOtpChallenge;
    if (!parsed.challenge_id || !parsed.poll_secret || !Number.isFinite(parsed.expires_at_ms) || parsed.expires_at_ms <= Date.now()) {
      window.localStorage.removeItem(PENDING_STORAGE_KEY);
      window.sessionStorage.removeItem(PENDING_STORAGE_KEY);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function savePendingChallenge(c: PendingOtpChallenge | null): void {
  try {
    if (!c) {
      window.localStorage.removeItem(PENDING_STORAGE_KEY);
      window.sessionStorage.removeItem(PENDING_STORAGE_KEY);
    } else {
      window.localStorage.setItem(PENDING_STORAGE_KEY, JSON.stringify(c));
    }
  } catch {
    // ignore storage errors
  }
}

export function LoginScreen({
  lang = "fa",
  onChangeLang,
  initialError = null,
  deepLinkAuth = null,
  onClearDeepLink,
  onRetryAuth,
  onAuthenticated,
}: {
  lang?: AppLanguage;
  onChangeLang?: (next: AppLanguage) => void;
  initialError?: string | null;
  deepLinkAuth?: { challenge: string; code: string } | null;
  onClearDeepLink?: () => void;
  onRetryAuth?: () => void;
  onAuthenticated: (token: string, user?: { id: number; role: string; first_name?: string; username?: string }) => void;
}) {
  const [challenge, setChallenge] = useState<PendingOtpChallenge | null>(() => loadPendingChallenge());
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(initialError);
  const [remainingSec, setRemainingSec] = useState<number>(0);
  const autoVerifiedRef = useRef<string | null>(null);
  const isFa = lang !== "en";

  useEffect(() => {
    if (!challenge) {
      setRemainingSec(0);
      return;
    }
    const tick = () => {
      const left = Math.max(0, Math.floor((challenge.expires_at_ms - Date.now()) / 1000));
      setRemainingSec(left);
      if (left <= 0) {
        savePendingChallenge(null);
        setChallenge(null);
        setCode("");
        setError(isFa ? "اعتبار کد ورود به پایان رسید. دوباره تلاش کنید." : "Login code expired. Please try again.");
      }
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [challenge, isFa]);

  const handleStart = async () => {
    setError(null);
    setBusy(true);
    triggerHaptic("light");
    try {
      const label = isNativeAndroid() ? "Zyphron Trader Android" : "Web Terminal";
      const res = await apiClient.startTgOtp(label);
      const next: PendingOtpChallenge = {
        challenge_id: res.challenge_id,
        poll_secret: res.poll_secret,
        bot_url: res.bot_url,
        bot_username: res.bot_username || "ZyphronTraderBot",
        expires_at_ms: Date.now() + res.expires_in * 1000,
      };
      savePendingChallenge(next);
      setChallenge(next);
      setCode("");
      openExternalUrl(res.bot_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const mapOtpError = useCallback(
    (msg: string): string => {
      if (msg.includes("OTP_PENDING_BOT")) {
        return isFa
          ? "هنوز در بات تلگرام دکمه Start را نزده‌اید. ابتدا بات را باز و کد را دریافت کنید."
          : "Tap Start in the Telegram bot first to generate your 6-digit code.";
      }
      if (msg.includes("OTP_INVALID_CODE")) {
        return isFa ? "کد واردشده اشتباه است." : "Incorrect 6-digit code.";
      }
      if (msg.includes("OTP_EXPIRED") || msg.includes("OTP_CONSUMED")) {
        return isFa ? "این کد منقضی یا قبلاً استفاده شده است." : "This code has expired or was already used.";
      }
      if (msg.includes("OTP_TOO_MANY_ATTEMPTS")) {
        return isFa ? "تعداد تلاش‌های اشتباه بیش از حد بود. درخواست جدید بسازید." : "Too many failed attempts. Request a new code.";
      }
      if (msg.includes("OTP_INVALID_SECRET")) {
        return isFa
          ? "این لینک ورود متعلق به نشست دیگری است. لطفاً درخواست جدید از همین دستگاه بسازید."
          : "This login code belongs to a different session. Please start a new login on this device.";
      }
      return msg;
    },
    [isFa],
  );

  const handleVerify = useCallback(
    async (overrideCode?: string, activeChallenge?: PendingOtpChallenge | null) => {
      const target = activeChallenge ?? challenge;
      const cleanCode = (overrideCode ?? code).replace(/\D/g, "").slice(0, 6);
      if (!target) {
        setError(isFa ? "ابتدا روی «ورود با تلگرام» بزنید." : "Tap Sign in with Telegram first.");
        return;
      }
      if (cleanCode.length !== 6) {
        setError(isFa ? "کد تایید باید ۶ رقم باشد." : "Enter the 6-digit code.");
        return;
      }
      setError(null);
      setBusy(true);
      try {
        const label = isNativeAndroid() ? "Zyphron Trader Android" : "Web Terminal";
        const res = await apiClient.verifyTgOtp({
          challenge_id: target.challenge_id,
          poll_secret: target.poll_secret,
          code: cleanCode,
          device_label: label,
        });
        setAuthToken(res.access_token);
        await persistRefreshToken(res.refresh_token);
        savePendingChallenge(null);
        triggerHaptic("medium");
        onClearDeepLink?.();
        onAuthenticated(res.access_token, res.user);
      } catch (err) {
        const raw = err instanceof Error ? err.message : String(err);
        setError(mapOtpError(raw));
        if (raw.includes("OTP_EXPIRED") || raw.includes("OTP_CONSUMED") || raw.includes("OTP_TOO_MANY_ATTEMPTS")) {
          savePendingChallenge(null);
          setChallenge(null);
        }
      } finally {
        setBusy(false);
      }
    },
    [challenge, code, isFa, mapOtpError, onAuthenticated, onClearDeepLink],
  );

  useEffect(() => {
    if (!deepLinkAuth || !challenge) return;
    if (deepLinkAuth.challenge !== challenge.challenge_id) {
      setError(
        isFa
          ? "لینک ورود دریافتی متعلق به این دستگاه/درخواست نیست."
          : "Incoming login link does not match this device challenge.",
      );
      onClearDeepLink?.();
      return;
    }
    const key = `${deepLinkAuth.challenge}:${deepLinkAuth.code}`;
    if (autoVerifiedRef.current === key) return;
    autoVerifiedRef.current = key;
    setCode(deepLinkAuth.code);
    void handleVerify(deepLinkAuth.code, challenge);
  }, [deepLinkAuth, challenge, handleVerify, isFa, onClearDeepLink]);

  const mins = Math.floor(remainingSec / 60);
  const secs = remainingSec % 60;

  return (
    <div
      className="app-shell login-hero-bg"
      dir={isFa ? "rtl" : "ltr"}
      style={{ alignItems: "center", justifyContent: "center", padding: 20, overflowY: "auto" }}
    >
      <div
        className="card"
        style={{
          width: "100%",
          maxWidth: 380,
          padding: 24,
          display: "flex",
          flexDirection: "column",
          gap: 14,
          textAlign: "center",
          borderColor: "var(--border-strong)",
          position: "relative",
        }}
      >
        {onChangeLang && (
          <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: -8 }}>
            <div className="lang-toggle" role="group" aria-label={isFa ? "انتخاب زبان" : "Language"}>
              <button type="button" className={isFa ? "active" : ""} onClick={() => onChangeLang("fa")}>
                فا
              </button>
              <button type="button" className={!isFa ? "active" : ""} onClick={() => onChangeLang("en")}>
                EN
              </button>
            </div>
          </div>
        )}
        <div>
          <div
            style={{
              width: 52,
              height: 52,
              margin: "0 auto 12px",
              borderRadius: 14,
              background: "linear-gradient(135deg, #2962ff, #10b981)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 22,
              fontWeight: 800,
              color: "#fff",
              boxShadow: "0 8px 24px rgba(41,98,255,0.35)",
            }}
          >
            Z
          </div>
          <div style={{ fontSize: 18, fontWeight: 800, color: "var(--text-1)" }}>Zyphron Trader</div>
          <div style={{ fontSize: 12.5, color: "var(--text-2)", marginTop: 4, lineHeight: 1.5 }}>
            {isFa
              ? "ورود امن و همگام با حساب تلگرام شما — مینی‌اپ و اپلیکیشن اندروید همزمان فعال هستند."
              : "Secure login synced with your Telegram account — Mini App and Android stay in sync."}
          </div>
        </div>

        {error && (
          <div
            style={{
              padding: "9px 12px",
              borderRadius: 10,
              background: "var(--bear-bg)",
              border: "1px solid var(--bear)",
              color: "#fda4af",
              fontSize: 12,
              lineHeight: 1.5,
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            <div>{error}</div>
            {onRetryAuth && (
              <button
                type="button"
                className="btn"
                style={{
                  width: "100%",
                  minBlockSize: 36,
                  fontSize: 12,
                  fontWeight: 700,
                  border: "1px solid rgba(253,164,175,0.45)",
                  color: "#fff",
                  background: "rgba(244,63,94,0.22)",
                }}
                onClick={() => {
                  setError(null);
                  onRetryAuth();
                }}
              >
                {isFa ? "تلاش مجدد اتصال" : "Retry Connection"}
              </button>
            )}
          </div>
        )}

        {!challenge ? (
          <button
            type="button"
            className="btn btn-primary btn-lg"
            style={{ width: "100%", minBlockSize: 48, fontSize: 14, fontWeight: 700 }}
            disabled={busy}
            onClick={() => void handleStart()}
          >
            {busy
              ? isFa
                ? "در حال آماده‌سازی..."
                : "Preparing..."
              : isFa
                ? "ورود با تلگرام (@ZyphronTraderBot)"
                : "Sign in with Telegram"}
          </button>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ fontSize: 12, color: "var(--text-2)", lineHeight: 1.55 }}>
              {isFa
                ? "در تلگرام دکمه Start را بزنید و کد ۶ رقمی دریافت‌شده را اینجا وارد کنید (یا دکمه بازگشت خودکار در بات را لمس نمایید)."
                : "Tap Start in the Telegram bot and enter the 6-digit code below (or tap the return button in the bot)."}
            </div>

            <input
              type="text"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              placeholder="000000"
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
              dir="ltr"
              className="search-input tabular-nums"
              style={{
                textAlign: "center",
                fontSize: 24,
                fontWeight: 800,
                letterSpacing: "0.35em",
                padding: "12px 10px",
              }}
            />

            <button
              type="button"
              className="btn btn-bull btn-lg"
              style={{ width: "100%", minBlockSize: 46, fontSize: 14, fontWeight: 700 }}
              disabled={busy || code.length !== 6}
              onClick={() => void handleVerify()}
            >
              {busy ? (isFa ? "در حال بررسی..." : "Verifying...") : isFa ? "تایید و ورود" : "Verify & Sign In"}
            </button>

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11.5, color: "var(--text-3)" }}>
              <span className="tabular-nums ltr-val">
                {mins}:{secs.toString().padStart(2, "0")}
              </span>
              <button
                type="button"
                style={{ color: "var(--accent)", fontWeight: 600 }}
                onClick={() => openExternalUrl(challenge.bot_url)}
              >
                {isFa ? "باز کردن مجدد بات" : "Re-open bot"}
              </button>
              <button
                type="button"
                style={{ color: "var(--text-2)" }}
                onClick={() => {
                  savePendingChallenge(null);
                  setChallenge(null);
                  setCode("");
                  setError(null);
                }}
              >
                {isFa ? "کد جدید" : "New code"}
              </button>
            </div>
          </div>
        )}

        {!isNativeAndroid() && (
          <a
            href="/download"
            style={{
              marginTop: 4,
              fontSize: 12,
              color: "var(--accent)",
              textDecoration: "none",
              fontWeight: 600,
            }}
          >
            {isFa ? "دانلود اپلیکیشن اندروید (APK)" : "Download Android App (APK)"}
          </a>
        )}
      </div>
    </div>
  );
}
