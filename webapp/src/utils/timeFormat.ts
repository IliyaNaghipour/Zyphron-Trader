import type { AppLanguage } from "../i18n";

function toMs(ts: number): number {
  return ts > 1e12 ? ts : ts * 1000;
}

export function formatLocalTime(tsSecOrMs: number | null | undefined, lang: AppLanguage = "fa", withDate = true): string {
  if (!tsSecOrMs || !Number.isFinite(tsSecOrMs) || tsSecOrMs <= 0) return "—";
  const d = new Date(toMs(tsSecOrMs));
  if (Number.isNaN(d.getTime())) return "—";
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  if (!withDate) return `${hh}:${mm}`;
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  if (sameDay) return `${hh}:${mm}`;
  const mo = String(d.getMonth() + 1).padStart(2, "0");
  const da = String(d.getDate()).padStart(2, "0");
  return lang === "fa" ? `${mo}/${da} ${hh}:${mm}` : `${mo}/${da} ${hh}:${mm}`;
}

export function formatRelativeTime(
  tsSecOrMs: number | null | undefined,
  lang: AppLanguage = "fa",
  nowMs: number = Date.now(),
): string {
  if (!tsSecOrMs || !Number.isFinite(tsSecOrMs) || tsSecOrMs <= 0) return "";
  const diffSec = Math.max(0, Math.floor((nowMs - toMs(tsSecOrMs)) / 1000));
  if (diffSec < 60) {
    return lang === "fa" ? `${diffSec} ثانیه پیش` : `${diffSec}s ago`;
  }
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) {
    return lang === "fa" ? `${mins} دقیقه پیش` : `${mins}m ago`;
  }
  const hrs = Math.floor(mins / 60);
  const remMins = mins % 60;
  if (hrs < 24) {
    return lang === "fa"
      ? remMins > 0
        ? `${hrs}س ${remMins}د پیش`
        : `${hrs} ساعت پیش`
      : remMins > 0
        ? `${hrs}h ${remMins}m ago`
        : `${hrs}h ago`;
  }
  const days = Math.floor(hrs / 24);
  return lang === "fa" ? `${days} روز پیش` : `${days}d ago`;
}

export function formatDuration(tsSecOrMs: number | null | undefined, lang: AppLanguage = "fa", nowMs: number = Date.now()): string {
  if (!tsSecOrMs || !Number.isFinite(tsSecOrMs) || tsSecOrMs <= 0) return "";
  const diffSec = Math.max(0, Math.floor((nowMs - toMs(tsSecOrMs)) / 1000));
  if (diffSec < 60) return lang === "fa" ? `${diffSec}ث` : `${diffSec}s`;
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return lang === "fa" ? `${mins}د` : `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const remM = mins % 60;
  if (hrs < 24) return lang === "fa" ? `${hrs}س ${remM}د` : `${hrs}h ${remM}m`;
  const days = Math.floor(hrs / 24);
  const remH = hrs % 24;
  return lang === "fa" ? `${days}ر ${remH}س` : `${days}d ${remH}h`;
}

export function formatCountdown(remainingSec: number, lang: AppLanguage = "fa"): string {
  if (!Number.isFinite(remainingSec) || remainingSec <= 0) {
    return lang === "fa" ? "منقضی" : "Expired";
  }
  const s = Math.floor(remainingSec);
  const mins = Math.floor(s / 60);
  const secs = s % 60;
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60);
    const remM = mins % 60;
    return `${hrs}:${String(remM).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function translateSkipReason(raw: string | null | undefined, lang: AppLanguage = "fa"): string {
  if (!raw) return lang === "fa" ? "آماده بررسی سیگنال بعدی" : "Ready for next signal";
  const r = raw.trim();
  const isFa = lang === "fa";

  const exact: Record<string, [string, string]> = {
    AUTO_TRADE_OFF: ["معامله خودکار خاموش است", "Auto-trade is OFF"],
    SCALP_TRADE_OFF: ["اسکلپ M5 خاموش است", "M5 Scalp engine is OFF"],
    PAUSED: ["ورود جدید موقتاً متوقف شده است", "New entries are paused"],
    SHADOW_MODE: ["حالت سایه (فقط تحلیل بدون ارسال سفارش)", "Shadow mode (paper analysis only)"],
    DUPLICATE_BAR: ["روی این کندل قبلاً سفارش بررسی/ثبت شده", "Already evaluated/executed on this bar"],
    SCALP_COOLDOWN: ["فاصله خنک‌سازی بین معاملات اسکلپ", "Scalp cooldown active"],
    NEWS_BLOCKED: ["بلک‌اوت خبری مهم (Tier-1)", "Tier-1 news blackout active"],
    NO_BROKER_ADAPTER: ["بروکری متصل نیست", "No broker connected"],
    NOT_RECONCILED: ["در انتظار تکمیل Reconciliation بروکر", "Waiting for broker reconciliation"],
    STALE_QUOTE: ["مظنه قیمت قدیمی است (بیش از ۲ دقیقه)", "Quote is stale (>2m)"],
    WIDE_SPREAD: ["اسپرد بازار بیش از حد مجاز باز شده", "Spread is too wide"],
    NO_HEDGE_OPPOSITE_OPEN: ["قفل ضد-هج: پوزیشن خلاف جهت باز است", "Anti-hedge: opposite position open"],
    NO_HEDGE_OPPOSITE_PENDING: ["قفل ضد-هج: سفارش معلق خلاف جهت فعال است", "Anti-hedge: opposite pending order active"],
    PYRAMID_WAIT_RISK_FREE: ["برای افزایش حجم، پوزیشن فعلی باید ریسک‌فری شود", "Wait for existing trade to reach Risk-Free"],
  };
  if (exact[r]) return isFa ? exact[r][0] : exact[r][1];

  if (r.startsWith("SYMBOL_EXCLUDED:")) {
    const s = r.split(":")[1] || "";
    return isFa ? `نماد ${s} در لیست مجاز معامله خودکار نیست` : `${s} is excluded from auto-trade`;
  }
  if (r.startsWith("PROP_GUARD_LOCKED")) {
    return isFa ? `قفل Prop-Guard فعال است (${r.split(":")[1] || "DD"})` : `Prop-Guard locked (${r.split(":")[1] || "DD"})`;
  }
  if (r.startsWith("GRADUATION_GATE_LOCKED")) {
    return isFa ? "گیت ایمنی لایو قفل است (نیاز به گذراندن ۸ گیت)" : "Live Graduation Gate locked";
  }
  if (r.startsWith("MAX_CONCURRENT_POSITIONS")) {
    return isFa ? `سقف پوزیشن‌های همزمان پر است (${r.split(":")[1] || ""})` : `Max concurrent positions reached (${r.split(":")[1] || ""})`;
  }
  if (r.startsWith("MAX_SCALP_POSITIONS")) {
    return isFa ? `سقف پوزیشن‌های اسکلپ پر است (${r.split(":")[1] || ""})` : `Max scalp positions reached (${r.split(":")[1] || ""})`;
  }
  if (r.startsWith("SAME_DIR_CAP")) {
    return isFa ? `سقف پوزیشن هم‌جهت پر است (${r.split(":")[1] || ""})` : `Same-direction cap reached (${r.split(":")[1] || ""})`;
  }
  if (r.startsWith("INSUFFICIENT_FREE_MARGIN")) {
    return isFa ? `حاشیه آزاد ناکافی (${r.split(":")[1] || ""})` : `Insufficient free margin (${r.split(":")[1] || ""})`;
  }
  if (r.startsWith("SINGLE_TRADE_RISK_HIGH")) {
    return isFa ? `ریسک این معامله از سقف مجاز بیشتر است (${r.split(":")[1] || ""})` : `Single-trade risk too high (${r.split(":")[1] || ""})`;
  }
  if (r.startsWith("EMPIRICAL_SHADOW:")) {
    return isFa ? "در این سشن/رژیم به‌صورت خودکار در حالت سایه است" : "Auto-shadowed in this session/regime";
  }
  if (r.startsWith("STRATEGY_")) {
    const mode = r.replace("STRATEGY_", "");
    return isFa ? `استراتژی در حالت ${mode} قرار دارد` : `Strategy is in ${mode} mode`;
  }
  if (r.startsWith("BROKER_REJECTED:")) {
    return isFa ? `رد شده توسط بروکر: ${r.slice("BROKER_REJECTED:".length)}` : r;
  }
  if (r.startsWith("RISK_REJECTED:")) {
    return translateSkipReason(r.slice("RISK_REJECTED:".length), lang);
  }
  if (r.startsWith("LOW_CONFLUENCE_MODULES:")) {
    const ratio = r.slice("LOW_CONFLUENCE_MODULES:".length);
    return isFa ? `تعداد تاییدها کافی نیست (${ratio})` : `Insufficient confirmations (${ratio})`;
  }
  if (r === "NO_TECHNICAL_TRIGGER") {
    return isFa ? "هنوز تریگر تکنیکال معتبری فعال نشده" : "No valid technical trigger yet";
  }
  if (r.startsWith("MID_RANGE_BLOCKED")) {
    const detail = r.includes("(") ? r.slice(r.indexOf("(")) : "";
    return isFa ? `قیمت در میانه رنج است — ورود مسدود ${detail}` : `Blocked in mid-range ${detail}`;
  }
  if (r.startsWith("MTF_D1_4H_MISALIGNED")) {
    const detail = r.includes("(") ? r.slice(r.indexOf("(")) : "";
    return isFa ? `عدم همسویی تایم‌فریم‌های D1/4H ${detail}` : `Higher-timeframe D1/4H misaligned ${detail}`;
  }
  if (r.startsWith("OPPOSING_LIQUIDITY_TARGET")) {
    return isFa ? "نقدینگی خلاف جهت در مسیر هدف قرار دارد" : `Opposing liquidity target ahead (${r})`;
  }
  if (r.startsWith("SCORE_BELOW_THRESHOLD:")) {
    const detail = r.slice("SCORE_BELOW_THRESHOLD:".length);
    return isFa ? `امتیاز همگرایی کمتر از حد نصاب است (${detail})` : `Confluence score below threshold (${detail})`;
  }
  if (r.startsWith("BLOCKED_UTC_HOUR:")) {
    const hr = r.slice("BLOCKED_UTC_HOUR:".length);
    return isFa ? `ساعت ${hr}:00 UTC در فیلتر مسدود شده` : `Blocked UTC hour (${hr}:00)`;
  }
  if (r.startsWith("SESSION_BLOCKED:")) {
    const sess = r.slice("SESSION_BLOCKED:".length);
    return isFa ? `ورود در سشن ${sess} غیرفعال است` : `Session ${sess} is blocked`;
  }
  if (r.startsWith("OFF_SESSION")) {
    return isFa ? "خارج از ساعات سشن فعال معاملاتی" : "Outside active trading session";
  }
  if (r.startsWith("META_VETO_BLOCKED")) {
    const p = r.includes(":") ? r.slice(r.indexOf(":") + 1) : "";
    return isFa ? `فیلتر هوش مصنوعی (Meta-Veto) ورود را رد کرد ${p ? `(${p})` : ""}` : `Meta-Veto filter blocked entry ${p ? `(${p})` : ""}`;
  }
  return r;
}
