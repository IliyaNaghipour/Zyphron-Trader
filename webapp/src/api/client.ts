import type { DrawingObject } from "../chart/drawing/types";
import {
  openInExternalBrowser,
  secureGet,
  secureRemove,
  secureSet,
  shareNativeCsv,
} from "../platform/capacitorBridge";

export interface WatchlistItem {
  symbol: string;
  description: string;
  digits?: number;
  bid: number | null;
  ask: number | null;
  spread: number | null;
  last_close?: number | null;
  has_live_quote?: boolean;
  change_pct_24h: number | null;
  is_custom?: boolean;
  regime: string;
}

export interface WatchlistGroup {
  name: string;
  items: WatchlistItem[];
}

export interface UiPreferences {
  user_id: string;
  favorite_intervals: string[];
  favorite_objects: string[];
  chart_type: "candles" | "hollow_candles" | "bars" | "line" | "area" | "baseline" | "heikin_ashi";
  layout_config: {
    panes: 1 | 2 | 4;
    mode: "single" | "2-vertical" | "2-horizontal" | "4-grid";
    sync: { symbol: boolean; interval: boolean; crosshair: boolean };
    slots?: { symbol: string; timeframe: string }[];
  };
  one_click_enabled: boolean;
  magnet_enabled: boolean;
  language?: "fa" | "en";
}

export interface CandleIndicators {
  ema50: { time: number; value: number }[];
  ema200: { time: number; value: number }[];
  bb_upper: { time: number; value: number }[];
  bb_lower: { time: number; value: number }[];
  rsi14?: { time: number; value: number }[];
}

export interface PredictiveHeatmapCell {
  time_offset_bars: number;
  price_low: number;
  price_high: number;
  prob_density: number;
  direction_bias: number;
}

export interface PredictivePathWaypoint {
  time_offset_bars: number;
  price: number;
}

export interface PredictiveHeatmapResponse {
  symbol: string;
  timeframe: string;
  bar_ts_ms: number;
  last_close: number;
  atr14: number;
  horizons: number[];
  num_bins: number;
  status?: "READY" | "MODEL_NOT_READY";
  model_ready: boolean;
  model_source?: string;
  news_damped: boolean;
  mins_to_tier1: number | null;
  verdict?: "BULL" | "BEAR" | "NEUTRAL" | "UNAVAILABLE";
  verdict_fa?: string;
  verdict_en?: string;
  confidence_tier?: "HIGH" | "MODERATE" | "LOW" | "NONE";
  confidence_score?: number;
  bars_analyzed?: number;
  rr_estimate?: number | null;
  structure_alignment?: "ALIGNED" | "CONFLICT" | "NEUTRAL" | string;
  structure_context?: {
    state?: string;
    trendline_break_dir?: number;
    major_res?: number | null;
    major_sup?: number | null;
    next_supply_tp1?: number | null;
    next_demand_tp1?: number | null;
    blocking_wall?: number | null;
  } | null;
  drivers?: string[];
  target_zone?: { low: number; high: number } | null;
  cone?: { time_offset_bars: number; low: number; mid: number; high: number }[];
  probabilities: { bull: number | null; bear: number | null; neutral: number | null };
  metrics: {
    oos_brier: number;
    oos_ece: number;
    oos_accuracy?: number;
    inference_ms: number;
    total_samples?: number;
    date_from?: string | null;
    date_to?: string | null;
    bull_rate?: number | null;
    bear_rate?: number | null;
    bars_analyzed?: number;
    atr_vol_ratio?: number;
  };
  session_edge?: { session: string; engine: string; trades: number; win_rate_pct: number; profit_factor: number; net_r: number; expectancy_r: number } | null;
  peak_density_target: number | null;
  path_a: {
    direction: number;
    label: string;
    prob: number;
    t1: number;
    t2: number;
    waypoints: PredictivePathWaypoint[];
  } | null;
  path_b: {
    direction: number;
    label: string;
    prob: number;
    t1: number;
    waypoints: PredictivePathWaypoint[];
  } | null;
  invalidation_price: number | null;
  cells: PredictiveHeatmapCell[];
}

export interface PredictiveTrainStatus {
  running: boolean;
  stage: string;
  progress_pct: number;
  episode: number;
  episodes: number;
  elapsed_sec: number;
  message: string;
  last_error: string | null;
}

export interface PredictiveStatusResponse {
  symbol: string;
  enable_heatmap_autotrade: boolean;
  enable_dynamic_tp1: boolean;
  mode: "SHADOW" | "ACTIVE";
  model_ready: boolean;
  metadata?: {
    oos_brier: number;
    baseline_brier: number;
    oos_ece: number;
    oos_accuracy: number;
    oos_expectancy_r: number;
    episodes: number;
    usable_samples: number;
    accepted: boolean;
    reject_reason: string | null;
    peak_rss_mb: number;
    date_from?: string | null;
    date_to?: string | null;
    bull_base_rate?: number;
    bear_base_rate?: number;
    pred_bull_share?: number;
  } | null;
  shadow_summary?: {
    total_logged: number;
    resolved_trades: number;
    vetoed_count: number;
    boosted_count: number;
    overall_win_rate_pct: number;
    overall_pf: number;
    aligned_win_rate_pct: number;
    aligned_pf: number;
  };
}

export interface LearningStatus {
  running: boolean;
  stage: string;
  progress_pct: number;
  elapsed_sec: number;
  message: string;
  last_error: string | null;
}

export interface TradeProposalItem {
  proposal_id: string;
  symbol: string;
  timeframe: string;
  strategy_id: string;
  direction: number;
  entry_price: number;
  sl_price: number;
  tp1_price: number;
  tp2_price: number | null;
  tp3_price?: number | null;
  rr_ratio: number;
  confidence: number;
  macro_bias: number;
  news_guard_ok: number | boolean;
  reasons: string[];
  status: string;
  created_at_utc: number;
  expires_at_utc: number;
  age_sec?: number;
  remaining_sec?: number;
  live_price?: number | null;
  price_drift_pct?: number | null;
  price_drift_r?: number | null;
  price_drift_ok?: boolean;
  price_drift_reason?: string | null;
}

export interface LearningSummary {
  status: string;
  dataset: string;
  total_bars?: number;
  learning_rounds: number;
  validation_runs: number;
  capital_range: number[];
  rr_range: number[];
  promoted_strategies: string[];
  top_lessons: string[];
  strategies: {
    strategy_id: string;
    wfe: number;
    profit_factor: number;
    win_rate_pct: number;
    mc95_dd_pct: number;
    survival_rate_pct: number;
    rr_ratio: number;
    oos_trades: number;
    promoted: boolean;
    rules_learned: string[];
  }[];
}

export interface StrategyInfo {
  id: string;
  name: string;
  family: string;
  mode: "OFF" | "SHADOW" | "LIVE";
  wfe: number;
  oos_trades: number;
  mc95_dd_pct: number;
  max_corr_live: number;
  drift_status: string;
  eligible_for_live: boolean;
  evaluated?: boolean;
  synthesized?: boolean;
  rules?: string[];
  profit_factor?: number;
  survival_rate_pct?: number;
  timeframes?: string[];
  regimes?: string[];
}

export interface UnifiedModuleVote {
  module: string;
  direction: number;
  weight: number;
  score: number;
  detail: string;
}

export interface UnifiedEvaluation {
  strategy_id: string;
  symbol: string;
  timeframe: string;
  ts_ms: number;
  direction: number;
  confluence_score: number;
  agreeing_modules: number;
  regime: string;
  session: string;
  is_killzone: boolean;
  htf_1h_trend: number;
  htf_4h_trend: number;
  htf_d1_trend?: number;
  htf_1h_fractal?: number;
  htf_4h_fractal?: number;
  htf_d1_fractal?: number;
  mtf_vote?: number;
  adr_usage_dir?: number;
  adr_range_pct?: number;
  mtf_mode?: string;
  min_confirmations?: number;
  macro_bias: number;
  news_guard_ok: boolean;
  entry_price: number;
  sl_price: number;
  tp1_price: number;
  tp2_price: number;
  rr_ratio: number;
  filter_reason: string | null;
  reasons: string[];
  modules: UnifiedModuleVote[];
}

export interface MtfSnapshotData {
  h1_ema_trend: number;
  h4_ema_trend: number;
  d1_ema_trend: number;
  h1_fractal_state: number;
  h4_fractal_state: number;
  d1_fractal_state: number;
  adr14: number;
  today_range: number;
  adr_usage_up: number;
  adr_usage_dn: number;
  adr_range_pct: number;
  vote_score: number;
  bias_label: string;
  d1_warm: boolean;
  h4_warm: boolean;
  h1_warm: boolean;
}

export interface UnifiedStatusResponse {
  strategy_id: string;
  symbol?: string;
  mode: "OFF" | "SHADOW" | "LIVE";
  auto_trade: boolean;
  anti_hedge_locked?: boolean;
  mtf_mode?: string;
  min_confirmations?: number;
  mtf_snapshot?: MtfSnapshotData | null;
  empirical_gating?: {
    updated_utc?: number;
    matrix?: { key: string; engine: string; session: string; regime: string; trades: number; win_rate_pct: number; profit_factor: number; net_r: number; expectancy_r: number; status: string }[];
    auto_shadow_keys?: Record<string, unknown>;
    session_hit_rates?: Record<string, { trades: number; win_rate_pct: number; profit_factor: number; net_r: number; expectancy_r: number }>;
  } | null;
  auto_be: boolean;
  paused: boolean;
  shadow: boolean;
  fixed_lot: number;
  max_concurrent_positions: number;
  open_positions_count: number;
  last_auto_trade_skip_reason?: string | null;
  last_scalp_skip_reason?: string | null;
  scalp_trade?: boolean;
  scalp_evaluation?: {
    direction?: number;
    setup_name?: string;
    confidence?: number;
    regime?: string;
    session?: string;
    filter_reason?: string | null;
  } | null;
  evaluation: UnifiedEvaluation | null;
  symbols_summary?: Record<string, { direction: number; confluence_score: number; regime: string; filter_reason: string | null }>;
  module_stats?: { module: string; trades: number; win_rate_pct: number; mean_r: number; multiplier: number }[];
  calibration?: {
    status: string;
    best_profile: string;
    best_threshold: number;
    wfe: number;
    profit_factor: number;
    win_rate_pct: number;
    oos_trades: number;
    mc95_dd_pct: number;
  } | null;
}

export interface ReadinessResponse {
  env: string;
  ready_for_micro_live: boolean;
  passed_count: number;
  total_gates: number;
  gates: { id: string; label: string; passed: boolean; detail: string }[];
}

export interface DeepHealthResponse {
  pid: number;
  env: string;
  rss_mb: number;
  open_fds: number;
  db_wal_mb: number;
  ws_clients: number;
  last_xau_tick_age_sec: number | null;
  broker_connected: boolean;
  reconciled: boolean;
  oauth_days_remaining: number | null;
  fred_active: boolean;
  orphan_count: number;
  duplicate_cids: number;
  ok: boolean;
}

export interface BrokerConnection {
  id: string;
  user_id: number;
  broker_type: "CTRADER" | "BINANCE" | "BYBIT";
  env: "DEMO" | "LIVE" | "TESTNET" | "MAINNET";
  label: string;
  account_mode: "HEDGING" | "NETTING" | "SPOT" | "FUTURES";
  market_type: "FOREX" | "SPOT" | "FUTURES";
  account_id: string;
  broker_title: string;
  masked_creds: Record<string, string>;
  has_tokens: boolean;
  oauth_expires_at_utc: number | null;
  oauth_days_remaining: number | null;
  status: "PENDING_AUTH" | "AUTHORIZED" | "CONNECTED" | "DISCONNECTED" | "ERROR";
  last_error: string | null;
  is_active: boolean;
  live_connected?: boolean;
  live_reconciled?: boolean;
  live_equity?: number | null;
  live_balance?: number | null;
  created_at_utc: number;
  updated_at_utc: number;
}

export interface ActiveBrokerSummary {
  connection_id?: string;
  broker_type: string;
  env: string;
  label: string;
  account_id?: string;
  market_type?: string;
}

export interface StatusResponse {
  env: string;
  mode: string;
  feed_source: string;
  ready: boolean;
  regime: string;
  last_price: number | null;
  control: {
    paused?: boolean;
    shadow?: boolean;
    auto_trade?: boolean;
    auto_be?: boolean;
    trailing_sl?: boolean;
    [key: string]: unknown;
  };
  broker_connected: boolean;
  reconciled: boolean;
  trading_enabled: boolean;
  open_positions_count: number;
  balance?: number | null;
  equity: number | null;
  unrealized_pnl?: number | null;
  free_margin?: number | null;
  used_margin?: number | null;
  oauth_days_remaining: number | null;
  user_id?: number;
  role?: string;
  active_broker?: ActiveBrokerSummary | null;
  market_status?: { is_open: boolean; status: string; label: string } | null;
  [key: string]: unknown;
}

export interface TradePreviewRequest {
  symbol: string;
  direction: "BUY" | "SELL";
  sizing_mode: "RISK_PCT" | "LOTS";
  risk_pct?: number;
  lots?: number;
  entry_price?: number;
  sl_price: number;
  tp_price?: number;
}

export interface TradePreviewResponse {
  valid: boolean;
  error: string | null;
  symbol: string;
  direction: number;
  entry_price: number;
  sl_price: number;
  tp_price: number | null;
  sl_pips: number;
  tp_pips: number | null;
  rr_ratio: number | null;
  recommended_lots: number;
  volume_cents: number;
  exact_risk_usd: number;
  risk_pct: number;
  pip_value_per_lot: number;
  fx_quote_to_acct: number;
  spread_pts: number;
  spread_pct_of_sl: number | null;
  portfolio_heat_after_pct: number;
  usd_exposure_after_pct: number;
  warnings: string[];
  news_blocked: boolean;
  news_reason: string | null;
  rollover_blocked: boolean;
  confirm_token?: string;
}

export interface MarketGuardrailsResponse {
  symbol: string;
  is_crypto: boolean;
  session: string;
  is_killzone: boolean;
  market_open: boolean;
  market_status?: string;
  market_label?: string;
  last_tick_ts_ms?: number | null;
  rollover_blocked: boolean;
  weekend_stage: number;
  news_blocked: boolean;
  mins_to_tier1: number | null;
  news_reason: string | null;
  bid: number | null;
  ask: number | null;
  spread: number | null;
  spread_ok: boolean;
  spread_reason: string | null;
}

export interface BrokerProbeResponse {
  ok: boolean;
  connection_id: string;
  broker_type: string;
  env: string;
  latency_ms: number;
  account_count?: number;
  balance?: number;
  equity?: number;
  connected?: boolean;
  reconciled?: boolean;
  oauth_days_remaining?: number | null;
  detail: string;
}

export interface CTraderAccountOption {
  ctid_trader_account_id: string;
  trader_login: string;
  is_live: boolean;
  broker_title: string;
  deposit_currency: string;
}

export interface MacroSnapshotResponse {
  snapshot: {
    symbol: string;
    macro_score: number;
    shock_tone: number | null;
    fed_tone?: number | null;
    dxy_proxy?: number | null;
    dxy_intraday_pct?: number;
    dfii10_chg_5d?: number;
    dgs2_chg_5d?: number;
    fred_active?: boolean;
    calendar_upcoming_count?: number;
    mins_to_tier1: number | null;
    news_blocked: boolean | number;
    reason: string | null;
    fed_headlines: string[];
    ts_utc: number;
  };
  upcoming_events: Record<string, unknown>[];
}

const REFRESH_TOKEN_KEY = "pip_refresh_token";
let cachedToken: string | null = null;
let refreshInFlight: Promise<string | null> | null = null;

export function setAuthToken(tok: string): void {
  cachedToken = tok;
}

export function clearAuthToken(): void {
  cachedToken = null;
}

export function getAuthToken(): string | null {
  return cachedToken;
}

export async function persistRefreshToken(tok: string): Promise<void> {
  await secureSet(REFRESH_TOKEN_KEY, tok);
}

export async function getStoredRefreshToken(): Promise<string | null> {
  return secureGet(REFRESH_TOKEN_KEY);
}

export async function clearStoredRefreshToken(): Promise<void> {
  await secureRemove(REFRESH_TOKEN_KEY);
}

async function fetchWithTimeout(url: string, init: RequestInit = {}, timeoutMs = 20_000): Promise<Response> {
  if (typeof AbortController === "undefined") {
    return fetch(url, init);
  }
  const controller = new AbortController();
  const timer = globalThis.setTimeout(() => controller.abort(), timeoutMs);
  const callerSignal = init.signal;
  const onCallerAbort = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort();
    } else {
      callerSignal.addEventListener("abort", onCallerAbort, { once: true });
    }
  }
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      throw new Error("اتصال به سرور بیش از حد طول کشید (Timeout). اینترنت خود را بررسی و دوباره تلاش کنید.");
    }
    throw err;
  } finally {
    globalThis.clearTimeout(timer);
    if (callerSignal) {
      callerSignal.removeEventListener("abort", onCallerAbort);
    }
  }
}

function isNetworkError(err: unknown): boolean {
  if (err instanceof TypeError) return true;
  if (err instanceof Error) {
    const m = err.message.toLowerCase();
    return (
      m.includes("failed to fetch") ||
      m.includes("load failed") ||
      m.includes("networkerror") ||
      m.includes("network request failed") ||
      m.includes("timeout")
    );
  }
  return false;
}

function isTransientStatus(status: number): boolean {
  return status === 502 || status === 503 || status === 504;
}

function delayMs(ms: number): Promise<void> {
  return new Promise((resolve) => globalThis.setTimeout(resolve, ms));
}

function extractTgInitDataFromUrl(): string {
  try {
    const hash = window.location.hash.startsWith("#") ? window.location.hash.slice(1) : window.location.hash;
    if (hash) {
      const hp = new URLSearchParams(hash);
      const fromHash = hp.get("tgWebAppData");
      if (fromHash) return fromHash;
    }
    const sp = new URLSearchParams(window.location.search);
    const fromSearch = sp.get("tgWebAppData");
    if (fromSearch) return fromSearch;
  } catch {
    // ignore malformed URL
  }
  return "";
}

async function resolveTelegramInitData(): Promise<string> {
  const readBridge = (): {
    initData?: string;
    ready?: () => void;
    expand?: () => void;
  } | undefined =>
    (
      window as unknown as {
        Telegram?: {
          WebApp?: { initData?: string; ready?: () => void; expand?: () => void; openLink?: (u: string) => void };
        };
      }
    ).Telegram?.WebApp;

  const tryRead = (): string => {
    const bridge = readBridge();
    try {
      bridge?.ready?.();
      bridge?.expand?.();
    } catch {
      // ignore Telegram WebApp bridge glitches
    }
    if (bridge?.initData) return bridge.initData;
    return extractTgInitDataFromUrl();
  };

  const immediate = tryRead();
  if (immediate) return immediate;

  const hasTgScript = Boolean(document.querySelector('script[src*="telegram-web-app.js"]'));
  if (!hasTgScript) return "";

  const maxWaitMs = 2500;
  const stepMs = 100;
  let elapsed = 0;
  while (elapsed < maxWaitMs) {
    await delayMs(stepMs);
    elapsed += stepMs;
    const found = tryRead();
    if (found) return found;
  }
  return "";
}

async function rotateStoredSession(): Promise<string | null> {
  const stored = await getStoredRefreshToken();
  if (!stored) return null;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const res = await fetchWithTimeout(
        "/api/auth/session/refresh",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: stored }),
        },
        12_000,
      );
      if (!res.ok) {
        if (res.status === 401 || res.status === 403) {
          await clearStoredRefreshToken();
          return null;
        }
        if (attempt === 0 && isTransientStatus(res.status)) {
          await delayMs(1200);
          continue;
        }
        return null;
      }
      const data = (await res.json()) as { access_token?: string; refresh_token?: string };
      if (data.access_token && data.refresh_token) {
        cachedToken = data.access_token;
        await persistRefreshToken(data.refresh_token);
        return cachedToken;
      }
      return null;
    } catch {
      if (attempt === 0) {
        await delayMs(1200);
        continue;
      }
      // keep stored token on transient network error
    }
  }
  return null;
}

export async function authenticateTma(): Promise<string | null> {
  if (cachedToken) return cachedToken;

  const params = new URLSearchParams(window.location.search);
  const urlToken = params.get("token");
  if (urlToken) {
    cachedToken = urlToken;
    return cachedToken;
  }

  // Priority 2: Telegram Mini App (handles async script load + tgWebAppData hash fallback)
  const initData = await resolveTelegramInitData();
  if (initData) {
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        const res = await fetchWithTimeout(
          "/api/auth/tma",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ init_data: initData }),
          },
          12_000,
        );
        if (!res.ok) {
          if (attempt === 0 && isTransientStatus(res.status)) {
            await delayMs(1000);
            continue;
          }
          return null;
        }
        const data = (await res.json()) as { access_token?: string };
        if (data.access_token) {
          cachedToken = data.access_token;
          return cachedToken;
        }
        return null;
      } catch (err) {
        if (attempt === 0) {
          await delayMs(1000);
          continue;
        }
        throw err;
      }
    }
    return null;
  }

  // Priority 3: Standalone Android / Web rotating 30-day session stored in Keystore
  return rotateStoredSession();
}

export async function refreshAuthToken(): Promise<string | null> {
  if (refreshInFlight) return refreshInFlight;
  refreshInFlight = (async () => {
    const tg = (window as unknown as { Telegram?: { WebApp?: { initData?: string } } }).Telegram?.WebApp;
    const isTma = Boolean(tg?.initData);
    if (!isTma) {
      const rotated = await rotateStoredSession();
      if (rotated) return rotated;
    }
    if (cachedToken) {
      try {
        const res = await fetchWithTimeout(
          "/api/auth/refresh",
          {
            method: "POST",
            headers: { Authorization: `Bearer ${cachedToken}` },
          },
          10_000,
        );
        if (res.ok) {
          const data = (await res.json()) as { access_token?: string };
          if (data.access_token) {
            cachedToken = data.access_token;
            return cachedToken;
          }
        }
      } catch {
        // fall back to Telegram initData auth
      }
    }
    cachedToken = null;
    return isTma ? authenticateTma() : null;
  })().finally(() => {
    refreshInFlight = null;
  });
  return refreshInFlight;
}

async function apiFetch<T>(url: string, init: RequestInit = {}, retried = false, netRetried = false): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (cachedToken) {
    headers["Authorization"] = `Bearer ${cachedToken}`;
  }
  const method = (init.method || "GET").toUpperCase();
  const canRetryTransient = method === "GET" || url === "/api/auth/tg-otp/start";
  let res: Response;
  try {
    res = await fetchWithTimeout(url, { ...init, headers }, 20_000);
  } catch (err) {
    if (!netRetried && canRetryTransient && isNetworkError(err)) {
      await delayMs(800);
      return apiFetch<T>(url, init, retried, true);
    }
    if (isNetworkError(err)) {
      throw new Error("خطا در اتصال به سرور. اینترنت خود را بررسی کرده و دوباره تلاش کنید. / Connection error. Please check your network and retry.");
    }
    throw err;
  }
  if (!netRetried && canRetryTransient && isTransientStatus(res.status)) {
    await delayMs(800);
    return apiFetch<T>(url, init, retried, true);
  }
  if (res.status === 401 && !retried && !url.startsWith("/api/auth/")) {
    const nextTok = await refreshAuthToken();
    if (nextTok) {
      return apiFetch<T>(url, init, true, netRetried);
    }
  }
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const errBody = await res.json();
      msg = typeof errBody.detail === "string" ? errBody.detail : JSON.stringify(errBody.detail ?? errBody);
    } catch {
      // ignore json parse failure
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export function openExternalUrl(url: string): void {
  const tg = (window as unknown as { Telegram?: { WebApp?: { openLink?: (u: string) => void } } }).Telegram?.WebApp;
  if (tg?.openLink) {
    tg.openLink(url);
    return;
  }
  void openInExternalBrowser(url).then((opened) => {
    if (!opened) {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  });
}

export interface AutoTrendlineItem {
  kind: "DOWN_RES" | "UP_SUP" | string;
  t1: number;
  p1: number;
  t2: number;
  p2: number;
  t_now: number;
  p_now: number;
  slope: number;
  broken: boolean;
  break_time: number | null;
  break_price: number | null;
  touches: number;
}

export interface AutoStructureBreakItem {
  t_start: number;
  t_end: number;
  price: number;
  kind: string;
}

export interface AutoArmedSetupItem {
  setup_id: string;
  symbol: string;
  timeframe: string;
  direction: number;
  created_time: number;
  ttl_bars: number;
  retest_zone: number;
  breakout_level: number;
  invalidation_price: number;
  tp1_structural: number;
  tp2_structural: number;
  confluence_score: number;
  status: string;
}

export interface AutoFvgZoneItem {
  kind: "BULL_FVG" | "BEAR_FVG" | string;
  low: number;
  high: number;
  mid: number;
  t_start: number;
  mitigated?: boolean;
}

export interface AutoOrderBlockItem {
  kind: "BULL_OB" | "BEAR_OB" | string;
  low: number;
  high: number;
  t_start: number;
}

export interface AutoFibOteItem {
  direction: number;
  swing_high: number;
  swing_low: number;
  fib_50: number;
  ote_618: number;
  ote_786: number;
}

export interface AutoAnalysisResponse {
  symbol: string;
  timeframe: string;
  available: boolean;
  bars_analyzed?: number;
  reason?: string;
  as_of_ts?: number;
  legs_1234: { time: number; price: number; is_high: boolean; leg_num: number; label: string }[];
  flags: {
    direction: number;
    label: string;
    t_start: number;
    t_end: number;
    top_start: number;
    top_end: number;
    bot_start: number;
    bot_end: number;
    pole_strength: number;
    retracement_pct: number;
  }[];
  sr_zones: { price: number; low: number; high: number; touches: number; kind: string; t_start: number }[];
  fvg_zones?: AutoFvgZoneItem[];
  order_blocks?: AutoOrderBlockItem[];
  fib_ote?: AutoFibOteItem | null;
  dealing_range: { high: number; low: number; eq_50: number; range_pos: number; zone: string; is_mid_range: boolean } | null;
  liquidity_targets: { kind: string; label: string; price: number; time: number }[];
  sweeps: { time: number; direction: number; price: number; label: string }[];
  trendlines?: AutoTrendlineItem[];
  structure_breaks?: AutoStructureBreakItem[];
  armed_setup?: AutoArmedSetupItem | null;
  summary: {
    bias: string;
    range_zone: string;
    is_mid_range: boolean;
    range_pos: number;
    struct_leg_num: number;
    magnetic_target_price: number;
    magnetic_target_kind: string;
    room_to_target_atr: number;
    safe_sl_long: number;
    safe_sl_short: number;
    structure_state?: string;
    trendline_break_dir?: number;
    choch_dir?: number;
    immediate_res?: number;
    immediate_sup?: number;
    fvg_count?: number;
    ob_count?: number;
  } | null;
}

export const apiClient = {
  startTgOtp: (device_label = "") =>
    apiFetch<{ challenge_id: string; poll_secret: string; bot_url: string; bot_username: string; expires_in: number }>(
      "/api/auth/tg-otp/start",
      { method: "POST", body: JSON.stringify({ device_label }) },
    ),
  verifyTgOtp: (payload: { challenge_id: string; poll_secret: string; code: string; device_label?: string }) =>
    apiFetch<{
      access_token: string;
      refresh_token: string;
      expires_in: number;
      refresh_expires_in: number;
      user: { id: number; role: string; first_name?: string; username?: string };
    }>("/api/auth/tg-otp/verify", { method: "POST", body: JSON.stringify(payload) }),
  logoutSession: (refresh_token: string) =>
    apiFetch<{ ok: boolean; revoked: boolean }>("/api/auth/logout", {
      method: "POST",
      body: JSON.stringify({ refresh_token }),
    }),
  getSessions: () =>
    apiFetch<{
      sessions: {
        id: string;
        family_id: string;
        device_label: string;
        client_type: string;
        last_used_utc: number;
        expires_at_utc: number;
        created_at_utc: number;
      }[];
    }>("/api/auth/sessions"),
  revokeSession: (sessionId: string) =>
    apiFetch<{ ok: boolean; revoked_id: string }>(`/api/auth/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
    }),
  revokeAllSessions: () =>
    apiFetch<{ ok: boolean; revoked_count: number }>("/api/auth/sessions/revoke-all", {
      method: "POST",
    }),
  checkLatestApk: async (): Promise<{
    version_name: string;
    version_code: number;
    size_bytes?: number;
    filename?: string;
    sha256?: string;
    built_at_utc?: string;
  } | null> => {
    try {
      const res = await fetchWithTimeout("/downloads/latest.json", { cache: "no-store" }, 8_000);
      if (!res.ok) return null;
      const data = await res.json();
      if (typeof data?.version_code === "number" && typeof data?.version_name === "string") {
        return data;
      }
      return null;
    } catch {
      return null;
    }
  },
  getWatchlist: () => apiFetch<{ groups: WatchlistGroup[] }>("/api/v2/watchlist"),
  getCandles: (tf: string, limit = 500, symbol = "XAUUSD", before?: number) =>
    apiFetch<{
      symbol: string;
      tf: string;
      available_tfs?: string[];
      has_more?: boolean;
      total_bars?: number;
      last_price: number | null;
      regime: string;
      bars: { time: number; open: number; high: number; low: number; close: number }[];
      forming_bar?: { time: number; open: number; high: number; low: number; close: number } | null;
      indicators?: CandleIndicators;
      zones: { id: string; label: string; startTime: number; endTime: number; top: number; bottom: number; fillColor: string; borderColor: string }[];
      structure?: {
        pdh: number | null;
        pdl: number | null;
        session_ranges: { id: string; label: string; startTime: number; endTime: number; top: number; bottom: number }[];
        zones: { id: string; label: string; startTime: number; endTime: number; top: number; bottom: number; fillColor: string; borderColor: string }[];
      };
      markers: { time: number; position: string; color: string; shape: string; text: string }[];
      equity_curve: { time: number; value: number }[];
      stats: Record<string, unknown>;
    }>(
      `/api/candles?tf=${encodeURIComponent(tf)}&limit=${limit}&symbol=${encodeURIComponent(symbol)}${
        before !== undefined ? `&before=${before}` : ""
      }`,
    ),
  getDrawings: (symbol: string) =>
    apiFetch<{ drawings: DrawingObject[] }>(`/api/v2/drawings?symbol=${encodeURIComponent(symbol)}&include_hidden=true`),
  upsertDrawing: (drawing: Partial<DrawingObject>) =>
    apiFetch<{ drawing: DrawingObject }>("/api/v2/drawings", { method: "POST", body: JSON.stringify(drawing) }),
  patchDrawing: (id: string, patch: Partial<DrawingObject>) =>
    apiFetch<{ drawing: DrawingObject }>(`/api/v2/drawings/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteDrawing: (id: string) =>
    apiFetch<{ deleted: boolean }>(`/api/v2/drawings/${encodeURIComponent(id)}`, { method: "DELETE" }),
  deleteDrawingsBySymbol: (symbol: string) =>
    apiFetch<{ deleted_count: number }>(`/api/v2/drawings?symbol=${encodeURIComponent(symbol)}`, { method: "DELETE" }),
  getPreferences: () => apiFetch<UiPreferences>("/api/v2/preferences"),
  savePreferences: (prefs: UiPreferences) =>
    apiFetch<UiPreferences>("/api/v2/preferences", { method: "PUT", body: JSON.stringify(prefs) }),
  getStrategies: () =>
    apiFetch<{ active_live_count: number; max_live_allowed: number; strategies: StrategyInfo[] }>("/api/v2/strategies"),
  setStrategyMode: (id: string, mode: "OFF" | "SHADOW" | "LIVE", forceOverride = false) =>
    apiFetch<{ id: string; mode: string }>(`/api/v2/strategies/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({ mode, force_override: forceOverride }),
    }),
  getLearningSummary: () => apiFetch<LearningSummary>("/api/v2/learning/summary"),
  getLearningStatus: () => apiFetch<LearningStatus>("/api/v2/learning/status"),
  triggerLearningRun: () => apiFetch<{ status: string }>("/api/v2/learning/run", { method: "POST" }),
  getPredictiveHeatmap: (symbol = "XAUUSD", tf = "15m") =>
    apiFetch<PredictiveHeatmapResponse>(
      `/api/v1/predictive/heatmap?symbol=${encodeURIComponent(symbol)}&tf=${encodeURIComponent(tf)}`,
    ),
  getPredictiveStatus: (symbol = "XAUUSD") =>
    apiFetch<PredictiveStatusResponse>(`/api/v1/predictive/status?symbol=${encodeURIComponent(symbol)}`),
  triggerPredictiveTrain: (symbol = "XAUUSD", episodes = 100) =>
    apiFetch<{ status: string }>(
      `/api/v1/predictive/train?symbol=${encodeURIComponent(symbol)}&episodes=${episodes}`,
      { method: "POST" },
    ),
  getPredictiveTrainStatus: () => apiFetch<PredictiveTrainStatus>("/api/v1/predictive/train/status"),
  quickOrder: (payload: {
    symbol: string;
    direction: "BUY" | "SELL";
    sizing_mode: "RISK_PCT" | "LOTS";
    risk_pct?: number;
    lots?: number;
    sl_price: number;
    tp1_price?: number;
    tp2_price?: number;
    confirm_token: string;
  }) => apiFetch<{ status: string; positions?: Record<string, unknown>[]; equity?: number | null }>("/api/v2/quick-order", { method: "POST", body: JSON.stringify(payload) }),
  getPositions: () =>
    apiFetch<{
      balance?: number | null;
      equity: number | null;
      unrealized_pnl?: number | null;
      free_margin?: number | null;
      used_margin?: number | null;
      broker_connected?: boolean;
      reconciled?: boolean;
      positions: Record<string, unknown>[];
    }>("/api/v2/positions"),
  closeHalfPosition: (id: number) => apiFetch<{ ok: boolean }>(`/api/v2/positions/${id}/close-half`, { method: "POST" }),
  closePositionFull: (id: number) => apiFetch<{ ok: boolean }>(`/api/v2/positions/${id}/close`, { method: "POST" }),
  movePositionBe: (id: number) => apiFetch<{ ok: boolean }>(`/api/v2/positions/${id}/move-be`, { method: "POST" }),
  attachTpPlan: (id: number) => apiFetch<{ ok: boolean; sl_price: number; tp1_price: number; tp2_price: number; tp3_price: number }>(`/api/v2/positions/${id}/attach-tp-plan`, { method: "POST" }),
  amendPositionSltp: (
    id: number,
    opts: { stop_loss?: number | null; take_profit?: number | null; clear_sl?: boolean; clear_tp?: boolean },
  ) =>
    apiFetch<{ ok: boolean; stop_loss: number | null; take_profit: number | null; positions?: Record<string, unknown>[] }>(
      `/api/v2/positions/${id}/sltp`,
      { method: "PATCH", body: JSON.stringify(opts) },
    ),
  submitPendingOrder: (payload: {
    symbol: string;
    direction: "BUY" | "SELL";
    order_type: "LIMIT" | "STOP";
    lots: number;
    target_price: number;
    sl_price?: number;
    tp_price?: number;
  }) => apiFetch<{ ok: boolean; status: string; client_order_id: string }>("/api/v2/orders/pending", { method: "POST", body: JSON.stringify(payload) }),
  getProposals: (status = "PENDING") =>
    apiFetch<{ proposals: TradeProposalItem[]; server_ts_utc?: number }>(
      status ? `/api/v2/proposals?status=${encodeURIComponent(status)}` : "/api/v2/proposals",
    ),
  executeProposal: (id: string, lots = 0.01) =>
    apiFetch<{ ok: boolean; status: string; lots: number; positions?: Record<string, unknown>[]; equity?: number | null; balance?: number | null }>(
      `/api/v2/proposals/${encodeURIComponent(id)}/execute`,
      {
        method: "POST",
        body: JSON.stringify({ lots }),
      },
    ),
  dismissProposal: (id: string) =>
    apiFetch<{ ok: boolean; status: string }>(`/api/v2/proposals/${encodeURIComponent(id)}/dismiss`, {
      method: "POST",
    }),
  flattenAll: () =>
    apiFetch<{ ok: boolean; closed: number }>("/api/v2/flatten", {
      method: "POST",
      body: JSON.stringify({ confirm_token: "CONFIRM_FLATTEN" }),
    }),
  getStatus: () => apiFetch<StatusResponse>("/api/status"),
  previewTrade: (req: TradePreviewRequest) =>
    apiFetch<TradePreviewResponse>("/api/v2/trade-preview", {
      method: "POST",
      body: JSON.stringify(req),
    }),
  getMarketGuardrails: (symbol: string) =>
    apiFetch<MarketGuardrailsResponse>(`/api/v2/market/guardrails?symbol=${encodeURIComponent(symbol)}`),
  getUnifiedStatus: (symbol = "XAUUSD") =>
    apiFetch<UnifiedStatusResponse>(`/api/v2/unified/status?symbol=${encodeURIComponent(symbol)}`),
  triggerUnifiedCalibration: () =>
    apiFetch<{ status: string }>("/api/v2/unified/calibrate", { method: "POST" }),
  getDeepHealth: () => apiFetch<DeepHealthResponse>("/api/v2/system/health-deep"),
  getReadiness: () => apiFetch<ReadinessResponse>("/api/v2/readiness"),
  getMacro: () => apiFetch<MacroSnapshotResponse>("/api/v2/macro"),
  getCtraderAuthUrl: () =>
    apiFetch<{ configured: boolean; authorize_url: string | null; redirect_uri: string; oauth_days_remaining: number | null }>("/api/ctrader/auth-url"),
  getMtf: () => apiFetch<{ symbol: string; regime: string; rows: { tf: string; status: string; trend: number; ema_dist_pct: number | null; atr: number | null }[] }>("/api/mtf"),
  getStats: () => apiFetch<Record<string, unknown>>("/api/stats"),
  getJournal: (opts?: { limit?: number; offset?: number; closingOnly?: boolean }) => {
    const qs = new URLSearchParams();
    qs.set("limit", String(opts?.limit ?? 100));
    qs.set("offset", String(opts?.offset ?? 0));
    if (opts?.closingOnly) qs.set("closing_only", "true");
    return apiFetch<{
      source?: string;
      total?: number;
      limit?: number;
      offset?: number;
      has_more?: boolean;
      trades: Record<string, unknown>[];
    }>(`/api/journal?${qs.toString()}`);
  },
  searchBrokerSymbols: (q = "", limit = 40) =>
    apiFetch<{
      broker_connected: boolean;
      catalog_size: number;
      symbols: { symbol: string; description: string; category: string; added: boolean; is_base: boolean }[];
    }>(`/api/v2/symbols/search?q=${encodeURIComponent(q)}&limit=${limit}`),
  addWatchlistSymbol: (symbol: string) =>
    apiFetch<{ ok: boolean; symbol: string; category: string; custom_symbols: string[] }>("/api/v2/watchlist/symbols", {
      method: "POST",
      body: JSON.stringify({ symbol }),
    }),
  removeWatchlistSymbol: (symbol: string) =>
    apiFetch<{ ok: boolean; removed: string; custom_symbols: string[] }>(
      `/api/v2/watchlist/symbols/${encodeURIComponent(symbol)}`,
      { method: "DELETE" },
    ),
  getCalendar: () => apiFetch<{ events: Record<string, unknown>[] }>("/api/calendar"),
  togglePause: () => apiFetch<{ paused: boolean; shadow: boolean }>("/api/control/pause", { method: "POST" }),
  toggleShadow: () => apiFetch<{ paused: boolean; shadow: boolean }>("/api/control/shadow", { method: "POST" }),
  toggleAutoTrade: () => apiFetch<Record<string, boolean>>("/api/control/auto-trade", { method: "POST" }),
  toggleScalpTrade: () => apiFetch<Record<string, boolean>>("/api/control/scalp-trade", { method: "POST" }),
  toggleAutoBe: () => apiFetch<Record<string, boolean>>("/api/control/auto-be", { method: "POST" }),
  toggleTrailing: () => apiFetch<Record<string, boolean>>("/api/control/trailing", { method: "POST" }),
  getHouseMoney: () =>
    apiFetch<{
      enabled: boolean;
      lots: number;
      mode: string;
      principal_floor_usd: number;
      free_cushion_usd: number;
      peak_cushion_usd: number;
      realized_net_usd: number;
      locked_profit_usd: number;
      step_profit_usd: number;
      brake_active: boolean;
      reason: string;
      consecutive_wins: number;
      consecutive_losses: number;
      margin?: { equity: number; used_margin: number; free_margin: number; leverage: number };
    }>("/api/v2/house-money"),
  getRealBacktestReport: () =>
    apiFetch<{
      running: boolean;
      report: {
        status: string;
        data_source: string;
        date_from: string;
        date_to: string;
        trading_weekdays: number;
        spread_commission_usd: number;
        start_equity: number;
        end_equity: number;
        net_profit_usd: number;
        return_pct: number;
        max_dd_pct: number;
        max_dd_usd: number;
        real_be_buffer?: number;
        anti_hedge_audit?: {
          hedge_blocks: number;
          pyramid_blocks: number;
          cancelled_pending: number;
          opposite_overlaps_after: number;
          opposite_overlaps_before: number;
          before_pf: number;
          before_net_r: number;
          before_max_dd_pct: number;
          after_pf: number;
          after_net_r: number;
          after_max_dd_pct: number;
        };
        yearly_breakdown?: { year: number; trades: number; win_rate_pct: number; profit_factor: number; net_r: number; expectancy_r: number }[];
        empirical_gating?: {
          auto_shadow_keys?: Record<string, unknown>;
          matrix?: { key: string; engine: string; session: string; regime: string; trades: number; win_rate_pct: number; profit_factor: number; net_r: number; status: string }[];
        };
        combined: { trades: number; trades_per_day: number; win_rate_pct: number; profit_factor: number; net_r: number; h1_pf: number; h2_pf: number };
        normal_engine: { trades: number; trades_per_day: number; win_rate_pct: number; profit_factor: number; net_r: number; h1_pf: number; h2_pf: number };
        scalp_engine: { trades: number; trades_per_day: number; win_rate_pct: number; profit_factor: number; net_r: number; h1_pf: number; h2_pf: number };
        equity_curve: { ts: number; equity: number }[];
        recent_trades: { time_utc: string; engine: string; setup: string; side: string; entry: number; lots: number; r: number; pnl_usd: number; exit: string }[];
      } | null;
    }>("/api/v2/backtest/real-report"),
  runRealBacktest: () => apiFetch<{ status: string }>("/api/v2/backtest/real-run", { method: "POST" }),
  getEquityCurve: () =>
    apiFetch<{ env: string; snapshots: { ts_utc: number; balance: number; equity: number; open_pnl: number }[] }>("/api/v2/analytics/equity-curve"),
  getAttribution: () =>
    apiFetch<{ attribution: { tag: string; trades: number; wins: number; net_profit: number; commission: number }[] }>("/api/v2/analytics/attribution"),
  getPropGuard: () =>
    apiFetch<{
      env: string;
      account_id: string;
      day_utc: string;
      start_equity: number;
      peak_equity: number;
      current_equity: number;
      daily_loss_pct: number;
      max_daily_loss_pct: number;
      trailing_dd_pct: number;
      max_dd_pct: number;
      effective_daily_limit_usd?: number;
      effective_dd_limit_usd?: number;
      locked: boolean;
      lock_reason: string | null;
      daily_profit_usd?: number;
      daily_profit_pct?: number;
      daily_profit_target_usd?: number;
      daily_profit_target_mode?: "HARD_STOP" | "TRAIL_LOCK";
      daily_profit_peak_usd?: number;
      daily_target_reached?: boolean;
      daily_trail_floor_usd?: number;
      daily_trail_lock_pct?: number;
      profit_target_realism_warning?: string | null;
      risk_scale_multiplier?: number;
    }>("/api/v2/prop-guard"),
  unlockPropGuard: (reason = "Manual admin review", forcePeakReset = false) =>
    apiFetch<{ ok: boolean; locked: boolean; start_equity: number }>("/api/v2/prop-guard/unlock", {
      method: "POST",
      body: JSON.stringify({ reason, force_peak_reset: forcePeakReset }),
    }),
  getPendingOrders: () => apiFetch<{ orders: Record<string, unknown>[] }>("/api/v2/orders/pending"),
  cancelPendingOrder: (orderId: number) =>
    apiFetch<{ ok: boolean; cancelled_order_id: number }>(`/api/v2/orders/pending/${orderId}`, { method: "DELETE" }),
  getSessionAnalytics: () =>
    apiFetch<{
      sessions: { session: string; trades: number }[];
      weekdays?: { day: string; trades: number }[];
      avg_mae_r: number;
      avg_mfe_r: number;
      avg_slippage_pts: number;
      total_telemetry: number;
      module_stats?: { module: string; trades: number; win_rate_pct: number; mean_r: number; multiplier: number }[];
      unified_calibration?: {
        status: string;
        best_profile: string;
        best_threshold: number;
        wfe: number;
        profit_factor: number;
        win_rate_pct: number;
        oos_trades: number;
        mc95_dd_pct: number;
      } | null;
    }>("/api/v2/analytics/sessions"),
  getReconciliationAudit: () =>
    apiFetch<{
      orphan_count: number;
      duplicate_client_order_ids: number;
      total_executions: number;
      open_positions_count: number;
      pending_orders_count: number;
      reconciled: boolean;
      ok: boolean;
    }>("/api/v2/audit/reconciliation"),
  getAccountProfile: () =>
    apiFetch<{
      env: string;
      account_id: string;
      account_mode: string;
      closed_trades_count: number;
      micro_live_cap_active: boolean;
      micro_live_max_lots: number;
      reconciled: boolean;
      trading_enabled: boolean;
    }>("/api/v2/account/profile"),
  downloadJournalCsv: async () => {
    const hdrs: Record<string, string> = {};
    if (cachedToken) hdrs["Authorization"] = `Bearer ${cachedToken}`;
    const res = await fetch("/api/v2/journal/export.csv", { headers: hdrs });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const csvText = await res.text();
    if (shareNativeCsv("pip_core_journal.csv", csvText)) {
      return;
    }
    const blob = new Blob([csvText], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "pip_core_journal.csv";
    a.click();
    URL.revokeObjectURL(url);
  },
  getBrokers: () =>
    apiFetch<{
      connections: BrokerConnection[];
      active_connection_id: string | null;
      redirect_uri: string;
      max_sessions: number;
      active_sessions_count: number;
    }>("/api/v2/brokers"),
  createCtraderBroker: (payload: {
    connection_id?: string;
    label: string;
    env: "DEMO" | "LIVE";
    client_id: string;
    client_secret: string;
    account_mode: "HEDGING" | "NETTING";
  }) =>
    apiFetch<{ connection: BrokerConnection; authorize_url: string; redirect_uri: string }>("/api/v2/brokers/ctrader", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  refreshCtraderAuthUrl: (connId: string) =>
    apiFetch<{ authorize_url: string; redirect_uri: string }>(`/api/v2/brokers/ctrader/${encodeURIComponent(connId)}/auth-url`),
  getCtraderAccounts: (connId: string) =>
    apiFetch<{ accounts: CTraderAccountOption[] }>(`/api/v2/brokers/ctrader/${encodeURIComponent(connId)}/accounts`),
  selectCtraderAccount: (
    connId: string,
    payload: {
      account_id: string;
      broker_title?: string;
      account_mode: "HEDGING" | "NETTING";
      env?: "DEMO" | "LIVE";
      activate?: boolean;
    },
  ) =>
    apiFetch<{ connection: BrokerConnection; activated: boolean }>(
      `/api/v2/brokers/ctrader/${encodeURIComponent(connId)}/select-account`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  probeBroker: (connId: string) =>
    apiFetch<BrokerProbeResponse>(`/api/v2/brokers/${encodeURIComponent(connId)}/probe`, { method: "POST" }),
  createCryptoBroker: (payload: {
    exchange: "BINANCE" | "BYBIT";
    env: "TESTNET" | "MAINNET";
    market_type: "SPOT" | "FUTURES";
    label?: string;
    api_key: string;
    api_secret: string;
    activate?: boolean;
  }) =>
    apiFetch<{ connection: BrokerConnection; verification: Record<string, unknown>; activated: boolean }>(
      "/api/v2/brokers/crypto",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  activateBroker: (connId: string) =>
    apiFetch<{ ok: boolean; connection: BrokerConnection; broker_type: string; env: string }>(
      `/api/v2/brokers/${encodeURIComponent(connId)}/activate`,
      { method: "POST" },
    ),
  disconnectBroker: (connId: string) =>
    apiFetch<{ ok: boolean }>(`/api/v2/brokers/${encodeURIComponent(connId)}/disconnect`, { method: "POST" }),
  deleteBroker: (connId: string) =>
    apiFetch<{ ok: boolean; deleted_id: string }>(`/api/v2/brokers/${encodeURIComponent(connId)}`, { method: "DELETE" }),
  getChartAutoAnalysis: (symbol: string, tf: string) =>
    apiFetch<AutoAnalysisResponse>(`/api/v2/chart/auto-analysis?symbol=${encodeURIComponent(symbol)}&tf=${encodeURIComponent(tf)}`),
  getRiskControls: () =>
    apiFetch<{
      daily_profit_target_usd: number;
      daily_profit_target_mode: "HARD_STOP" | "TRAIL_LOCK";
      daily_profit_trail_lock_pct: number;
      max_single_trade_risk_pct: number;
      small_account_strict_skip: boolean;
      max_consecutive_losses_session: number;
      auto_be_min_r: number;
      current_equity: number;
      daily_profit_usd: number;
      daily_profit_pct: number;
      daily_target_reached: boolean;
      daily_trail_floor_usd: number;
      profit_target_realism_warning: string | null;
      locked: boolean;
      lock_reason: string | null;
      env: string;
    }>("/api/v2/risk/controls"),
  updateRiskControls: (payload: {
    daily_profit_target_usd?: number;
    daily_profit_target_mode?: "HARD_STOP" | "TRAIL_LOCK";
    daily_profit_trail_lock_pct?: number;
    max_single_trade_risk_pct?: number;
    small_account_strict_skip?: boolean;
    max_consecutive_losses_session?: number;
    auto_be_min_r?: number;
  }) =>
    apiFetch<{
      ok: boolean;
      daily_profit_usd: number;
      daily_target_reached: boolean;
      profit_target_realism_warning: string | null;
      locked: boolean;
      lock_reason: string | null;
    }>("/api/v2/risk/controls", { method: "POST", body: JSON.stringify(payload) }),
  getBrainInsights: () =>
    apiFetch<{
      mistake_memory: {
        total_fingerprints: number;
        total_excursion_samples: number;
        blocked_patterns: { key: string; trades: number; mean_r: number }[];
        throttled_patterns: { key: string; trades: number; mean_r: number }[];
        lessons: string[];
      };
      oil_gold_macro: {
        available: boolean;
        source: string;
        gold_oil_ratio?: number;
        gold_oil_ratio_z?: number;
        oil_chg_5d_pct?: number;
        oil_intraday_pct?: number;
        oil_gold_corr_20?: number;
        regime?: string;
        oil_macro_bias?: number;
      };
      bull_bear_index?: {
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
      };
      training_report_2020: Record<string, unknown> | null;
      reward_engine?: {
        score: number;
        xp: number;
        mode: string;
        win_streak: number;
        loss_streak: number;
        total_wins: number;
        total_losses: number;
        total_be: number;
        active_adjustments: {
          risk_multiplier: number;
          confluence_offset: number;
          be_r_offset: number;
          max_cost_r_offset: number;
          quarantined_hours: number[];
        };
        quarantined_hours: number[];
        recent_events?: {
          ts_utc: number;
          strategy_id: string;
          r_multiple: number;
          delta: number;
          score_after: number;
          mode_after: string;
          diagnosis: string;
          correction: string;
        }[];
      } | null;
      entry_gate_diagnostics?: {
        auto_trade: boolean;
        scalp_trade: boolean;
        shadow: boolean;
        paused: boolean;
        uni_mode: string;
        trading_enabled: boolean;
        prop_guard_locked: boolean;
        prop_guard_reason: string | null;
        last_auto_trade_skip_reason: string | null;
        last_scalp_skip_reason: string | null;
        active_timeframes: string[];
        htf_warm_status: {
          h4_warm: boolean;
          d1_warm: boolean;
        };
      } | null;
      zyphron3_governance?: {
        order_lifecycle_tracker_enabled: boolean;
        tracked_orders_count: number;
        model_governance_gate_enabled: boolean;
        experiment_registry_enabled: boolean;
        recent_experiments_count: number;
      } | null;
      unified_orchestrator_6m?: {
        enabled: boolean;
        cycles_run: number;
        last_cycle_id: string | null;
        last_cycle_ts_ms: number;
        quarantined_strategies: string[];
        modules: Record<string, string>;
        updated_utc: number;
      } | null;
    }>("/api/v2/brain/insights"),
  resetRewardEngine: () =>
    apiFetch<{ ok: boolean; reward_engine?: Record<string, unknown> }>("/api/v2/brain/reward/reset", {
      method: "POST",
    }),
  resetBrainMistakes: (key?: string) =>
    apiFetch<{ ok: boolean; cleared: number }>("/api/v2/brain/mistakes/reset", {
      method: "POST",
      body: JSON.stringify(key ? { key } : {}),
    }),
  updateUnifiedSettings: (payload: { min_confirmations: number }) =>
    apiFetch<{ ok: boolean; min_confirmations: number }>("/api/v2/unified/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
