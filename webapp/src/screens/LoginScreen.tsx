import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient, openExternalUrl, persistRefreshToken, setAuthToken } from "../api/client";
import { BrandLogo } from "../components/BrandLogo";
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
      const label = isNativeAndroid() ? "ZyphronTrade Android" : "Web Terminal";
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
        const label = isNativeAndroid() ? "ZyphronTrade Android" : "Web Terminal";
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
      <div className="zt-login-card zt-fade-in">
        <div className="zt-login-topbar">
          <span className="zt-status-pill" aria-label="Protocol status">
            <span className="zt-live-dot" aria-hidden="true" />
            <bdi dir="ltr" className="ltr-val">Zyphron 3.5 · Shadow 2027</bdi>
          </span>
          {onChangeLang && (
            <div className="lang-toggle" role="group" aria-label={isFa ? "انتخاب زبان" : "Language"}>
              <button type="button" className={isFa ? "active" : ""} onClick={() => onChangeLang("fa")}>
                فا
              </button>
              <button type="button" className={!isFa ? "active" : ""} onClick={() => onChangeLang("en")}>
                EN
              </button>
            </div>
          )}
        </div>

        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 10, paddingTop: 4 }}>
          <BrandLogo variant="full" size={62} subtitle="TRADING BOT" />
          <div style={{ fontSize: 12.5, color: "var(--text-2)", lineHeight: 1.6, maxWidth: 340 }}>
            {isFa
              ? "ترمینال هوشمند معاملاتی متصل و همگام با حساب تلگرام شما — نسخه وب و اپلیکیشن اندروید همزمان فعال هستند."
              : "Institutional-grade trading terminal synced with your Telegram account across Web and Android."}
          </div>
        </div>

        <div className="zt-login-visual">
          <svg
            className="zt-login-chart-svg"
            viewBox="0 0 360 64"
            fill="none"
            aria-hidden="true"
            focusable="false"
          >
            <defs>
              <linearGradient id="ztSparkFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#22c55e" stopOpacity="0.28" />
                <stop offset="100%" stopColor="#22c55e" stopOpacity="0" />
              </linearGradient>
            </defs>
            <g stroke="rgba(148,163,184,0.09)" strokeWidth="1">
              <line x1="0" y1="16" x2="360" y2="16" />
              <line x1="0" y1="36" x2="360" y2="36" />
              <line x1="0" y1="56" x2="360" y2="56" />
            </g>
            {/* Decorative ambient market structure */}
            <path d="M12 46 L52 40 L84 44 L126 30 L166 36 L208 24 L250 28 L296 14 L348 10 L348 64 L12 64 Z" fill="url(#ztSparkFill)" />
            <g strokeLinecap="round">
              <line x1="48" y1="30" x2="48" y2="50" stroke="#f23645" strokeWidth="1.5" opacity="0.7" />
              <rect x="44" y="36" width="8" height="9" rx="1.5" fill="#f23645" opacity="0.82" />
              <line x1="88" y1="34" x2="88" y2="52" stroke="#10b981" strokeWidth="1.5" opacity="0.75" />
              <rect x="84" y="38" width="8" height="10" rx="1.5" fill="#10b981" opacity="0.85" />
              <line x1="128" y1="22" x2="128" y2="42" stroke="#22c55e" strokeWidth="1.5" opacity="0.8" />
              <rect x="124" y="26" width="8" height="11" rx="1.5" fill="#22c55e" opacity="0.9" />
              <line x1="168" y1="26" x2="168" y2="46" stroke="#f23645" strokeWidth="1.5" opacity="0.7" />
              <rect x="164" y="31" width="8" height="10" rx="1.5" fill="#f23645" opacity="0.82" />
              <line x1="208" y1="16" x2="208" y2="38" stroke="#22c55e" strokeWidth="1.5" opacity="0.85" />
              <rect x="204" y="21" width="8" height="12" rx="1.5" fill="#22c55e" opacity="0.92" />
              <line x1="248" y1="19" x2="248" y2="36" stroke="#10b981" strokeWidth="1.5" opacity="0.8" />
              <rect x="244" y="23" width="8" height="9" rx="1.5" fill="#10b981" opacity="0.88" />
              <line x1="296" y1="7" x2="296" y2="28" stroke="#22c55e" strokeWidth="1.5" opacity="0.9" />
              <rect x="292" y="11" width="8" height="11" rx="1.5" fill="#22c55e" opacity="0.95" />
            </g>
            <path d="M12 46 L52 40 L84 44 L126 30 L166 36 L208 24 L250 28 L296 14 L348 10" stroke="#34d399" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
            <circle cx="348" cy="10" r="3.5" fill="#f8fafc" stroke="#22c55e" strokeWidth="2" />
          </svg>
          <div className="zt-feature-pills">
            <div className="zt-feature-pill">
              <strong>{isFa ? "هسته ۶‌ماژوله" : "6-Module Core"}</strong>
              <span>{isFa ? "بدون تناقض" : "Zero Conflict"}</span>
            </div>
            <div className="zt-feature-pill">
              <strong>{isFa ? "هر سرمایه و اهرم" : "Any Equity × Lev"}</strong>
              <span>{isFa ? "حفاظت Stop-Out" : "Stop-Out Shield"}</span>
            </div>
            <div className="zt-feature-pill">
              <strong>{isFa ? "۲۲ پلتفرم" : "22 Venues"}</strong>
              <span>{isFa ? "بروکر و صرافی" : "Brokers & CEX"}</span>
            </div>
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
            className="zt-cta-telegram"
            disabled={busy}
            onClick={() => void handleStart()}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path d="M21.9 4.2a1 1 0 0 0-1.08-.17L2.6 11.12a1 1 0 0 0 .06 1.88l4.7 1.62 1.8 5.5a1 1 0 0 0 1.68.38l2.63-2.55 4.86 3.58a1 1 0 0 0 1.56-.59l3.15-15.4a1 1 0 0 0-.14-.84ZM8.7 14.1l9.5-5.8-7.6 7.05-.3 3.24-1.6-4.49Z" />
            </svg>
            <span>
              {busy ? (
                isFa ? "در حال آماده‌سازی..." : "Preparing..."
              ) : isFa ? (
                <>
                  ورود با تلگرام (<bdi dir="ltr" className="ltr-val">@ZyphronTraderBot</bdi>)
                </>
              ) : (
                <>
                  Sign in with Telegram (<bdi dir="ltr" className="ltr-val">@ZyphronTraderBot</bdi>)
                </>
              )}
            </span>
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
          <a href="/download" className="zt-apk-link">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 3v12" />
              <path d="m7 10 5 5 5-5" />
              <path d="M5 21h14" />
            </svg>
            <span>{isFa ? "دانلود اپلیکیشن اندروید (APK)" : "Download Android App (APK)"}</span>
          </a>
        )}

        <div className="zt-login-footer">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="3" y="11" width="18" height="11" rx="2" />
            <path d="M7 11V7a5 5 0 0 1 10 0v4" />
          </svg>
          <span>{isFa ? "نشست رمزنگاری‌شده · بدون ذخیره رمز عبور" : "Encrypted OTP session · Passwordless auth"}</span>
        </div>
      </div>
    </div>
  );
}
