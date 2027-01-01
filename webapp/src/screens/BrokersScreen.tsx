import { useCallback, useEffect, useRef, useState } from "react";
import {
  apiClient,
  openExternalUrl,
  type BrokerConnection,
  type BrokerProbeResponse,
  type CTraderAccountOption,
} from "../api/client";
import { CopyIcon, LinkIcon, TrashIcon } from "../components/Icons";
import { t, type AppLanguage } from "../i18n";

type BrokerTab = "CTRADER" | "BINANCE" | "BYBIT";
type DirCategory = "ALL" | "FOREX_GOLD" | "CRYPTO" | "PROP";

interface DirectoryVenue {
  id: string;
  name: string;
  category: Exclude<DirCategory, "ALL">;
  status: "DIRECT_LIVE" | "BRIDGE_API";
  nativeTab?: BrokerTab;
  defaultLabel?: string;
  defaultEnv?: "DEMO" | "LIVE";
  noteFa: string;
  noteEn: string;
}

const UNIVERSAL_VENUES: DirectoryVenue[] = [
  { id: "icmarkets", name: "IC Markets", category: "FOREX_GOLD", status: "DIRECT_LIVE", nativeTab: "CTRADER", defaultLabel: "IC Markets (cTrader)", noteFa: "اسپرد خام طلا · لوریج تا 1:500", noteEn: "Raw Gold spread · Up to 1:500" },
  { id: "pepperstone", name: "Pepperstone", category: "FOREX_GOLD", status: "DIRECT_LIVE", nativeTab: "CTRADER", defaultLabel: "Pepperstone (cTrader)", noteFa: "اجرای سریع cTrader · FX و طلا", noteEn: "Fast cTrader · FX & Gold" },
  { id: "ftmo", name: "FTMO", category: "PROP", status: "DIRECT_LIVE", nativeTab: "CTRADER", defaultLabel: "FTMO Challenge (cTrader)", defaultEnv: "DEMO", noteFa: "پراپ فرم · پشتیبانی مستقیم cTrader", noteEn: "Prop Firm · Native cTrader" },
  { id: "fundingpips", name: "Funding Pips", category: "PROP", status: "DIRECT_LIVE", nativeTab: "CTRADER", defaultLabel: "Funding Pips (cTrader)", defaultEnv: "DEMO", noteFa: "پراپ فرم · کنترل ریسک روزانه", noteEn: "Prop Firm · Daily risk guard" },
  { id: "fxpro", name: "FxPro", category: "FOREX_GOLD", status: "DIRECT_LIVE", nativeTab: "CTRADER", defaultLabel: "FxPro (cTrader)", noteFa: "بروکر بین‌المللی · FX و فلزات", noteEn: "Global broker · FX & Metals" },
  { id: "topfx", name: "TopFX", category: "FOREX_GOLD", status: "DIRECT_LIVE", nativeTab: "CTRADER", defaultLabel: "TopFX (cTrader)", noteFa: "نقدینگی خام · لوریج منعطف", noteEn: "Raw liquidity · Flexible lev" },
  { id: "ctrader_custom", name: "Custom cTrader", category: "FOREX_GOLD", status: "DIRECT_LIVE", nativeTab: "CTRADER", defaultLabel: "My cTrader Account", noteFa: "هر بروکر دارای cTrader Open API", noteEn: "Any cTrader Open API broker" },
  { id: "binance", name: "Binance", category: "CRYPTO", status: "DIRECT_LIVE", nativeTab: "BINANCE", noteFa: "اتصال مستقیم Spot / Futures", noteEn: "Direct Spot / Futures API" },
  { id: "bybit", name: "Bybit", category: "CRYPTO", status: "DIRECT_LIVE", nativeTab: "BYBIT", noteFa: "اتصال مستقیم Unified / Testnet", noteEn: "Direct Unified / Testnet API" },
  { id: "okx", name: "OKX", category: "CRYPTO", status: "BRIDGE_API", noteFa: "کریپتو · آداپتور API آماده توسعه", noteEn: "Crypto · API adapter bridge" },
  { id: "kucoin", name: "KuCoin", category: "CRYPTO", status: "BRIDGE_API", noteFa: "کریپتو · اتصال از طریق API Bridge", noteEn: "Crypto · Connect via bridge" },
  { id: "bitget", name: "Bitget", category: "CRYPTO", status: "BRIDGE_API", noteFa: "کریپتو و فیوچرز · Bridge", noteEn: "Crypto Futures · Bridge" },
  { id: "gateio", name: "Gate.io", category: "CRYPTO", status: "BRIDGE_API", noteFa: "اسپات و پرپ · Bridge", noteEn: "Spot & Perps · Bridge" },
  { id: "mexc", name: "MEXC", category: "CRYPTO", status: "BRIDGE_API", noteFa: "کارمزد پایین · Bridge", noteEn: "Low-fee perps · Bridge" },
  { id: "bingx", name: "BingX", category: "CRYPTO", status: "BRIDGE_API", noteFa: "کریپتو و طلا · Bridge", noteEn: "Crypto & Gold · Bridge" },
  { id: "coinbase", name: "Coinbase", category: "CRYPTO", status: "BRIDGE_API", noteFa: "اسپات سازمانی · Bridge", noteEn: "Institutional spot · Bridge" },
  { id: "kraken", name: "Kraken", category: "CRYPTO", status: "BRIDGE_API", noteFa: "اسپات و فیوچرز · Bridge", noteEn: "Spot & Futures · Bridge" },
  { id: "mt5", name: "MetaTrader 5", category: "FOREX_GOLD", status: "BRIDGE_API", noteFa: "مناسب حساب Cent (XAUUSDc)", noteEn: "Best for Cent (XAUUSDc)" },
  { id: "mt4", name: "MetaTrader 4", category: "FOREX_GOLD", status: "BRIDGE_API", noteFa: "مناسب حساب Cent و Micro", noteEn: "Cent & Micro Gold accounts" },
  { id: "tradelocker", name: "TradeLocker", category: "PROP", status: "BRIDGE_API", noteFa: "پراپ‌های مدرن · Webhook Bridge", noteEn: "Modern prop · Webhook bridge" },
  { id: "matchtrader", name: "Match-Trader", category: "PROP", status: "BRIDGE_API", noteFa: "پراپ فرم · REST Bridge", noteEn: "Prop Firm · REST Bridge" },
  { id: "ibkr", name: "Interactive Brokers", category: "FOREX_GOLD", status: "BRIDGE_API", noteFa: "حساب‌های بزرگ ($10k+) · TWS", noteEn: "Institutional ($10k+) · TWS" },
];

export function BrokersScreen({
  lang = "fa",
  equity: propEquity,
  balance: propBalance,
  onNotify,
  onBrokerChanged,
}: {
  lang?: AppLanguage;
  equity?: number | null;
  balance?: number | null;
  onNotify: (msg: string) => void;
  onBrokerChanged?: () => void;
}) {
  const [connections, setConnections] = useState<BrokerConnection[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [redirectUri, setRedirectUri] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [busy, setBusy] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const [addTab, setAddTab] = useState<BrokerTab>("CTRADER");
  const [dirCat, setDirCat] = useState<DirCategory>("ALL");
  const [dirSearch, setDirSearch] = useState<string>("");
  const [selectedVenueId, setSelectedVenueId] = useState<string>("icmarkets");
  const [bridgeNotice, setBridgeNotice] = useState<string | null>(null);
  const connectCardRef = useRef<HTMLDivElement | null>(null);

  // cTrader form state
  const [ctLabel, setCtLabel] = useState("My cTrader Account");
  const [ctEnv, setCtEnv] = useState<"DEMO" | "LIVE">("DEMO");
  const [ctMode, setCtMode] = useState<"HEDGING" | "NETTING">("HEDGING");
  const [ctClientId, setCtClientId] = useState("");
  const [ctClientSecret, setCtClientSecret] = useState("");

  // cTrader OAuth & Account Selection state
  const [pendingConnId, setPendingConnId] = useState<string | null>(null);
  const [pendingAuthUrl, setPendingAuthUrl] = useState<string | null>(null);
  const [awaitingOAuth, setAwaitingOAuth] = useState<boolean>(false);
  const [accountOptions, setAccountOptions] = useState<CTraderAccountOption[] | null>(null);
  const [accountsLoading, setAccountsLoading] = useState<boolean>(false);

  // Crypto form state
  const [crEnv, setCrEnv] = useState<"TESTNET" | "MAINNET">("TESTNET");
  const [crMarket, setCrMarket] = useState<"FUTURES" | "SPOT">("FUTURES");
  const [crLabel, setCrLabel] = useState("");
  const [crApiKey, setCrApiKey] = useState("");
  const [crApiSecret, setCrApiSecret] = useState("");

  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [probingId, setProbingId] = useState<string | null>(null);
  const [probeResults, setProbeResults] = useState<Record<string, BrokerProbeResponse>>({});

  const loadBrokers = useCallback(async () => {
    try {
      const res = await apiClient.getBrokers();
      setConnections(res.connections);
      setActiveId(res.active_connection_id);
      setRedirectUri(res.redirect_uri);
      setError(null);
      return res.connections;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return [];
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBrokers();
  }, [loadBrokers]);

  const handleLoadCtraderAccounts = useCallback(async (connId: string) => {
    setAccountsLoading(true);
    setError(null);
    setPendingConnId(connId);
    try {
      const res = await apiClient.getCtraderAccounts(connId);
      setAccountOptions(res.accounts);
      if (res.accounts.length === 0) {
        onNotify(
          lang === "fa"
            ? "هیچ حساب معاملاتی برای این پروفایل cTrader برگردانده نشد."
            : "No trading accounts returned for this cTrader profile.",
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setAccountsLoading(false);
    }
  }, [onNotify, lang]);

  const onNotifyRef = useRef(onNotify);
  onNotifyRef.current = onNotify;
  const langRef = useRef<AppLanguage>(lang);
  langRef.current = lang;
  const loadAccountsRef = useRef(handleLoadCtraderAccounts);
  loadAccountsRef.current = handleLoadCtraderAccounts;

  // Poll for OAuth completion while waiting for user to finish cTrader login
  useEffect(() => {
    if (!awaitingOAuth || !pendingConnId) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void apiClient
        .getBrokers()
        .then((res) => {
          if (cancelled) return;
          setConnections(res.connections);
          const target = res.connections.find((c) => c.id === pendingConnId);
          if (target?.has_tokens) {
            setAwaitingOAuth(false);
            onNotifyRef.current(
              langRef.current === "fa"
                ? "احراز هویت cTrader انجام شد! حساب خود را پایین انتخاب کنید."
                : "cTrader OAuth authorized! Select your account below.",
            );
            void loadAccountsRef.current(pendingConnId);
          }
        })
        .catch(() => {});
    }, 2500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [awaitingOAuth, pendingConnId]);

  const handleCopyRedirect = async () => {
    if (!redirectUri) return;
    try {
      await navigator.clipboard.writeText(redirectUri);
      onNotify(lang === "fa" ? "آدرس Redirect URI کپی شد" : "Redirect URI copied to clipboard");
    } catch {
      onNotify(redirectUri);
    }
  };

  const handleStartCtraderOAuth = async () => {
    if (!ctClientId.trim() || !ctClientSecret.trim()) {
      setError(
        lang === "fa"
          ? "لطفاً هم Client ID و هم Client Secret خود در cTrader را وارد کنید."
          : "Please enter both your cTrader Client ID and Client Secret.",
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await apiClient.createCtraderBroker({
        label: ctLabel.trim() || "My cTrader",
        env: ctEnv,
        client_id: ctClientId.trim(),
        client_secret: ctClientSecret.trim(),
        account_mode: ctMode,
      });
      setPendingConnId(res.connection.id);
      setPendingAuthUrl(res.authorize_url);
      setAccountOptions(null);
      setAwaitingOAuth(true);
      await loadBrokers();
      openExternalUrl(res.authorize_url);
      onNotify(
        lang === "fa"
          ? "ورود cTrader را در صفحه بازشده تکمیل کنید و سپس اینجا برگردید."
          : "Complete cTrader login in the opened page, then return here.",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleSelectCtraderAccount = async (connId: string, acct: CTraderAccountOption) => {
    setBusy(true);
    setError(null);
    const targetConn = connections.find((c) => c.id === connId);
    const targetMode: "HEDGING" | "NETTING" =
      targetConn?.account_mode === "NETTING" ? "NETTING" : "HEDGING";
    const targetEnv: "DEMO" | "LIVE" = acct.is_live ? "LIVE" : "DEMO";
    try {
      const res = await apiClient.selectCtraderAccount(connId, {
        account_id: acct.ctid_trader_account_id,
        broker_title: acct.broker_title || (acct.is_live ? "cTrader Live" : "cTrader Demo"),
        account_mode: targetMode,
        activate: true,
      });
      setAccountOptions(null);
      setPendingConnId(null);
      setAwaitingOAuth(false);
      await loadBrokers();
      onBrokerChanged?.();
      onNotify(
        res.activated
          ? lang === "fa"
            ? `اتصال به cTrader #${acct.trader_login || acct.ctid_trader_account_id} (${targetEnv}) برقرار شد`
            : `Connected to cTrader #${acct.trader_login || acct.ctid_trader_account_id} (${targetEnv})`
          : lang === "fa"
            ? "حساب ذخیره شد"
            : "Account saved",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleProbe = async (conn: BrokerConnection) => {
    setProbingId(conn.id);
    setError(null);
    try {
      const res = await apiClient.probeBroker(conn.id);
      setProbeResults((prev) => ({ ...prev, [conn.id]: res }));
      onNotify(
        res.ok
          ? lang === "fa"
            ? `تست موفق (${res.broker_type} ${res.env}) · ${res.latency_ms}ms`
            : `Probe OK (${res.broker_type} ${res.env}) · ${res.latency_ms}ms`
          : lang === "fa"
            ? `تست ناموفق: ${res.detail}`
            : `Probe failed: ${res.detail}`,
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setProbeResults((prev) => ({
        ...prev,
        [conn.id]: {
          ok: false,
          connection_id: conn.id,
          broker_type: conn.broker_type,
          env: conn.env,
          latency_ms: 0,
          detail: msg,
        },
      }));
      onNotify(lang === "fa" ? `تست ناموفق: ${msg}` : `Probe failed: ${msg}`);
    } finally {
      setProbingId((cur) => (cur === conn.id ? null : cur));
    }
  };

  const handleReauthorize = async (connId: string) => {
    setBusy(true);
    setError(null);
    try {
      const res = await apiClient.refreshCtraderAuthUrl(connId);
      setPendingConnId(connId);
      setPendingAuthUrl(res.authorize_url);
      setAwaitingOAuth(true);
      openExternalUrl(res.authorize_url);
      onNotify(lang === "fa" ? "صفحه احراز هویت cTrader باز شد" : "Opened cTrader OAuth authorization");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleConnectCrypto = async () => {
    if (addTab === "CTRADER") return;
    if (!crApiKey.trim() || !crApiSecret.trim()) {
      setError(
        lang === "fa"
          ? "لطفاً هم API Key و هم API Secret را وارد کنید."
          : "Please enter both API Key and API Secret.",
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await apiClient.createCryptoBroker({
        exchange: addTab,
        env: crEnv,
        market_type: crMarket,
        label: crLabel.trim() || `${addTab} ${crMarket} (${crEnv})`,
        api_key: crApiKey.trim(),
        api_secret: crApiSecret.trim(),
        activate: true,
      });
      setCrApiKey("");
      setCrApiSecret("");
      setCrLabel("");
      await loadBrokers();
      onBrokerChanged?.();
      const bal = Number((res.verification as { balance?: number }).balance ?? 0);
      onNotify(
        lang === "fa"
          ? `${addTab} (${crEnv}) متصل شد · موجودی: $${bal.toFixed(2)}`
          : `Connected ${addTab} (${crEnv}) · Balance: $${bal.toFixed(2)}`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleActivate = async (connId: string) => {
    setBusy(true);
    setError(null);
    try {
      const res = await apiClient.activateBroker(connId);
      await loadBrokers();
      onBrokerChanged?.();
      onNotify(
        lang === "fa"
          ? `${res.broker_type} (${res.env}) فعال شد`
          : `Activated ${res.broker_type} (${res.env})`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDisconnect = async (connId: string) => {
    setBusy(true);
    try {
      await apiClient.disconnectBroker(connId);
      await loadBrokers();
      onBrokerChanged?.();
      onNotify(lang === "fa" ? "اتصال بروکر قطع شد" : "Broker disconnected");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (connId: string) => {
    if (confirmDeleteId !== connId) {
      setConfirmDeleteId(connId);
      window.setTimeout(() => setConfirmDeleteId((cur) => (cur === connId ? null : cur)), 4000);
      return;
    }
    setConfirmDeleteId(null);
    setBusy(true);
    try {
      await apiClient.deleteBroker(connId);
      await loadBrokers();
      onBrokerChanged?.();
      onNotify(lang === "fa" ? "پروفایل بروکر حذف شد" : "Broker profile deleted");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const activeConn = connections.find((c) => c.id === activeId || c.is_active) ?? null;

  return (
    <div className="screen-scroll zt-fade-in">
      <div className="screen-header">
        <span className="screen-title">{t(lang, "brk_title")}</span>
        <button type="button" className="btn" style={{ padding: "4px 8px", fontSize: 11 }} onClick={() => void loadBrokers()}>
          {t(lang, "refresh")}
        </button>
      </div>

      {error && (
        <div className="card" style={{ marginBottom: 10, borderColor: "var(--bear)", color: "var(--bear)", fontSize: 12 }}>
          {error}
        </div>
      )}

      {/* Active Broker Summary (Synced Hero Equity & Balance) */}
      <div className="hero-portfolio-card" style={{ marginBottom: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
          <span className="section-label" style={{ marginBottom: 0 }}>{t(lang, "brk_active_title")}</span>
          <span className={`pill ${activeConn?.live_connected ? "pill-bull" : activeConn ? "pill-warn" : ""}`}>
            <span className={`pulse-dot ${activeConn?.live_connected ? "live" : ""}`} />
            {activeConn
              ? activeConn.live_connected
                ? `${activeConn.broker_type} · ${t(lang, "brk_connected")}`
                : `${activeConn.broker_type} · ${t(lang, "brk_standby")}`
              : t(lang, "brk_not_connected")}
          </span>
        </div>

        {activeConn ? (
          <div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8, gap: 8 }}>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 800, fontSize: 15 }}>{activeConn.label}</div>
                <div style={{ fontSize: 11, color: "var(--text-2)" }}>
                  {activeConn.broker_title || activeConn.broker_type} · {activeConn.env} ·{" "}
                  {activeConn.account_id ? `#${activeConn.account_id}` : activeConn.account_mode}
                </div>
              </div>
              <div style={{ textAlign: "end" }} className="tabular-nums">
                <div style={{ fontSize: 10.5, color: "var(--text-3)" }}>{t(lang, "brk_equity")}</div>
                <div className="ltr-val" style={{ fontSize: 19, fontWeight: 900, color: "#34d399" }}>
                  ${Number((propEquity !== undefined && propEquity !== null ? propEquity : activeConn.live_equity) ?? 0).toFixed(2)}
                </div>
                {(propBalance !== undefined && propBalance !== null) || typeof activeConn.live_balance === "number" ? (
                  <div className="ltr-val" style={{ fontSize: 11, color: "var(--text-3)" }}>
                    Bal ${Number((propBalance !== undefined && propBalance !== null ? propBalance : activeConn.live_balance) ?? 0).toFixed(2)}
                  </div>
                ) : null}
              </div>
            </div>
            {activeConn.broker_type === "CTRADER" && activeConn.oauth_days_remaining !== null && (
              <div style={{ marginBottom: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10.5, color: "var(--text-3)", marginBottom: 4 }}>
                  <span>{lang === "fa" ? "اعتبار توکن OAuth" : "OAuth Token Validity"}</span>
                  <span className="ltr-val">{activeConn.oauth_days_remaining}d / 30d</span>
                </div>
                <div className="gauge-bar">
                  <div
                    className="gauge-fill"
                    style={{
                      width: `${Math.min(100, Math.max(4, (Number(activeConn.oauth_days_remaining) / 30) * 100))}%`,
                      background: Number(activeConn.oauth_days_remaining) < 5 ? "var(--bear)" : "var(--bull)",
                    }}
                  />
                </div>
              </div>
            )}
            <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
              <span className={`pill ${activeConn.env === "LIVE" || activeConn.env === "MAINNET" ? "pill-bear" : "pill-bull"}`}>
                {activeConn.env}
              </span>
              {activeConn.broker_type === "CTRADER" && activeConn.oauth_days_remaining !== null && (
                <span className="pill ltr-val">OAuth: {activeConn.oauth_days_remaining}d</span>
              )}
              <span className="pill">{activeConn.live_reconciled ? t(lang, "brk_reconciled") : t(lang, "brk_syncing")}</span>
              <div style={{ marginInlineStart: "auto", display: "flex", gap: 6 }}>
                <button
                  type="button"
                  className="btn"
                  style={{ padding: "7px 12px", fontSize: 12 }}
                  disabled={busy || probingId === activeConn.id}
                  onClick={() => void handleProbe(activeConn)}
                >
                  {probingId === activeConn.id ? t(lang, "brk_probing") : t(lang, "brk_probe")}
                </button>
                <button
                  type="button"
                  className="btn btn-bear"
                  style={{ padding: "7px 12px", fontSize: 12 }}
                  disabled={busy}
                  onClick={() => void handleDisconnect(activeConn.id)}
                >
                  {t(lang, "brk_disconnect")}
                </button>
              </div>
            </div>
            {probeResults[activeConn.id] && (() => {
              const pr = probeResults[activeConn.id];
              return (
                <div
                  className="tabular-nums"
                  style={{
                    marginTop: 8,
                    padding: "6px 8px",
                    borderRadius: 6,
                    background: "var(--bg-2)",
                    border: `1px solid ${pr.ok ? "var(--bull)" : "var(--bear)"}`,
                    fontSize: 11,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 700, color: pr.ok ? "var(--bull)" : "var(--bear)" }}>
                    <span>{pr.ok ? "PROBE OK" : "PROBE FAILED"} · {pr.latency_ms}ms</span>
                    {typeof pr.equity === "number" && (
                      <span>
                        Eq ${pr.equity.toFixed(2)}
                        {typeof pr.balance === "number" ? ` / Bal $${pr.balance.toFixed(2)}` : ""}
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-2)", marginTop: 3 }}>{pr.detail}</div>
                </div>
              );
            })()}
          </div>
        ) : (
          <div style={{ fontSize: 12, color: "var(--text-2)", lineHeight: 1.5 }}>
            {t(lang, "brk_no_active_desc")}
          </div>
        )}
      </div>

      {/* cTrader Account Picker (shown after OAuth succeeds or when clicking Select Account) */}
      {accountOptions !== null && pendingConnId && (
        <div className="card" style={{ marginBottom: 10, borderColor: "var(--accent)" }}>
          <div className="section-label" style={{ color: "#60a5fa" }}>{t(lang, "brk_pick_account")}</div>
          {accountsLoading ? (
            <div style={{ fontSize: 12, color: "var(--text-2)" }}>{t(lang, "brk_loading_accts")}</div>
          ) : accountOptions.length === 0 ? (
            <div style={{ fontSize: 12, color: "var(--text-2)" }}>{t(lang, "brk_no_accts")}</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {accountOptions.map((a) => (
                <div
                  key={a.ctid_trader_account_id}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "8px 10px",
                    borderRadius: 8,
                    background: "var(--bg-2)",
                    border: "1px solid var(--border)",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 13 }}>
                      #{a.trader_login || a.ctid_trader_account_id}{" "}
                      <span className={`pill ${a.is_live ? "pill-bear" : "pill-bull"}`}>
                        {a.is_live ? "LIVE" : "DEMO"}
                      </span>
                    </div>
                    <div style={{ fontSize: 11, color: "var(--text-2)" }}>
                      {a.broker_title || "cTrader"} · {a.deposit_currency} (ID: {a.ctid_trader_account_id})
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-primary"
                    style={{ padding: "7px 12px", fontSize: 12 }}
                    disabled={busy}
                    onClick={() => void handleSelectCtraderAccount(pendingConnId, a)}
                  >
                    {lang === "fa" ? "اتصال" : "Connect"}
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Saved Connections List */}
      {!loading && connections.length > 0 && (
        <div className="card" style={{ marginBottom: 10 }}>
          <div className="section-label">{t(lang, "brk_saved_list")} ({connections.length})</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {connections.map((c) => (
              <div
                key={c.id}
                style={{
                  padding: "10px",
                  borderRadius: 8,
                  background: "var(--bg-2)",
                  border: `1px solid ${c.id === activeId ? "var(--bull)" : "var(--border)"}`,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <LinkIcon size={14} />
                    <span style={{ fontWeight: 700, fontSize: 13 }}>{c.label}</span>
                  </div>
                  <span
                    className={`pill ${
                      c.live_connected
                        ? "pill-bull"
                        : c.status === "ERROR"
                          ? "pill-bear"
                          : c.has_tokens || c.broker_type !== "CTRADER"
                            ? "pill-accent"
                            : "pill-warn"
                    }`}
                  >
                    {c.live_connected ? "ACTIVE" : c.status}
                  </span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11, color: "var(--text-2)", marginBottom: 8 }}>
                  <span>
                    {c.broker_type} · {c.account_mode}
                    {c.account_id ? ` · #${c.account_id}` : ""}
                    {c.masked_creds?.client_id ? ` · App ${c.masked_creds.client_id}` : ""}
                    {c.masked_creds?.api_key ? ` · Key ${c.masked_creds.api_key}` : ""}
                  </span>
                  <span className={`pill ${c.env === "LIVE" || c.env === "MAINNET" ? "pill-bear" : "pill-bull"}`}>
                    {c.env}
                  </span>
                </div>
                {c.last_error && (
                  <div style={{ fontSize: 11, color: "var(--bear)", marginBottom: 6 }}>{c.last_error}</div>
                )}
                {probeResults[c.id] && (() => {
                  const pr = probeResults[c.id];
                  return (
                    <div
                      className="tabular-nums"
                      style={{
                        marginBottom: 8,
                        padding: "6px 8px",
                        borderRadius: 6,
                        background: "var(--bg-1)",
                        border: `1px solid ${pr.ok ? "var(--bull)" : "var(--bear)"}`,
                        fontSize: 11,
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 700, color: pr.ok ? "var(--bull)" : "var(--bear)" }}>
                        <span>{pr.ok ? "PROBE OK" : "PROBE FAILED"} · {pr.latency_ms}ms</span>
                        {typeof pr.equity === "number" && (
                          <span>
                            Eq ${pr.equity.toFixed(2)}
                            {typeof pr.balance === "number" ? ` / Bal $${pr.balance.toFixed(2)}` : ""}
                          </span>
                        )}
                      </div>
                      <div style={{ fontSize: 11, color: "var(--text-2)", marginTop: 3 }}>{pr.detail}</div>
                    </div>
                  );
                })()}
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {c.id !== activeId && (c.broker_type !== "CTRADER" || (c.has_tokens && c.account_id)) && (
                    <button
                      type="button"
                      className="btn btn-bull"
                      style={{ padding: "7px 12px", fontSize: 12 }}
                      disabled={busy}
                      onClick={() => void handleActivate(c.id)}
                    >
                      {t(lang, "brk_activate")}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn"
                    style={{ padding: "7px 12px", fontSize: 12 }}
                    disabled={busy || probingId === c.id}
                    onClick={() => void handleProbe(c)}
                  >
                    {probingId === c.id ? t(lang, "brk_probing") : t(lang, "brk_probe")}
                  </button>
                  {c.broker_type === "CTRADER" && c.has_tokens && (
                    <button
                      type="button"
                      className="btn"
                      style={{ padding: "7px 12px", fontSize: 12 }}
                      disabled={busy || accountsLoading}
                      onClick={() => void handleLoadCtraderAccounts(c.id)}
                    >
                      {c.account_id ? t(lang, "brk_switch_acct") : t(lang, "brk_select_acct")}
                    </button>
                  )}
                  {c.broker_type === "CTRADER" && (
                    <button
                      type="button"
                      className="btn"
                      style={{ padding: "7px 12px", fontSize: 12 }}
                      disabled={busy}
                      onClick={() => void handleReauthorize(c.id)}
                    >
                      {c.has_tokens ? t(lang, "brk_reauth") : t(lang, "brk_auth_oauth")}
                    </button>
                  )}
                  <button
                    type="button"
                    className={`btn ${confirmDeleteId === c.id ? "btn-bear" : ""}`}
                    style={{ marginInlineStart: "auto", padding: "7px 10px", fontSize: 12 }}
                    disabled={busy}
                    onClick={() => void handleDelete(c.id)}
                  >
                    <TrashIcon size={13} />
                    <span>{confirmDeleteId === c.id ? t(lang, "confirm") : ""}</span>
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Universal Global Broker & Exchange Directory */}
      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
          <span className="section-label" style={{ marginBottom: 0 }}>
            {lang === "fa" ? "🌐 دایرکتوری جهانی بروکرها و صرافی‌ها" : "🌐 Global Brokers & Exchanges Hub"}
          </span>
          <span className="pill pill-bull ltr-val" style={{ fontSize: 10 }}>
            {UNIVERSAL_VENUES.filter((v) => v.status === "DIRECT_LIVE").length} LIVE · {UNIVERSAL_VENUES.length} TOTAL
          </span>
        </div>

        <input
          type="search"
          className="zt-search-input"
          value={dirSearch}
          onChange={(e) => setDirSearch(e.target.value)}
          placeholder={lang === "fa" ? "جستجوی بروکر یا صرافی (مثلاً FTMO, Binance, IC Markets, MT5)..." : "Search broker or exchange (e.g. FTMO, Binance, MT5)..."}
          style={{ marginBottom: 8 }}
        />

        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          {([
            ["ALL", lang === "fa" ? "همه" : "All"],
            ["FOREX_GOLD", lang === "fa" ? "فارکس و طلا" : "FX & Gold"],
            ["CRYPTO", lang === "fa" ? "کریپتو" : "Crypto"],
            ["PROP", lang === "fa" ? "پراپ فرم" : "Prop Firms"],
          ] as [DirCategory, string][]).map(([id, lbl]) => (
            <button
              key={id}
              type="button"
              className={`pill ${dirCat === id ? "pill-accent" : ""}`}
              style={{ cursor: "pointer", padding: "5px 10px", fontSize: 11 }}
              onClick={() => setDirCat(id)}
            >
              {lbl}
            </button>
          ))}
        </div>

        <div className="zt-broker-grid">
          {UNIVERSAL_VENUES.filter((v) => {
            if (dirCat !== "ALL" && v.category !== dirCat) return false;
            const q = dirSearch.trim().toLowerCase();
            if (!q) return true;
            return v.name.toLowerCase().includes(q) || v.noteEn.toLowerCase().includes(q) || v.noteFa.toLowerCase().includes(q);
          }).map((v) => {
            const isDirect = v.status === "DIRECT_LIVE";
            const isSel = selectedVenueId === v.id;
            return (
              <button
                key={v.id}
                type="button"
                className={`zt-broker-card ${isDirect ? "direct" : ""} ${isSel ? "selected" : ""}`}
                onClick={() => {
                  setSelectedVenueId(v.id);
                  if (isDirect && v.nativeTab) {
                    setBridgeNotice(null);
                    setAddTab(v.nativeTab);
                    if (v.nativeTab === "CTRADER" && v.defaultLabel) setCtLabel(v.defaultLabel);
                    if (v.nativeTab === "CTRADER" && v.defaultEnv) setCtEnv(v.defaultEnv);
                    connectCardRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
                  } else {
                    setBridgeNotice(
                      lang === "fa"
                        ? `${v.name}: آداپتور مستقیم این پلتفرم در حالت BRIDGE / API است و برای جلوگیری از خطا، دکمه اتصال جعلی ندارد. هم‌اکنون می‌توانید از اتصال مستقیم cTrader (شامل IC Markets، Pepperstone، FTMO، Funding Pips) یا Binance/Bybit استفاده کنید. برای حساب‌های $10–$299 روی طلا، حساب Cent (XAUUSDc) بهترین گزینه است.`
                        : `${v.name}: Native adapter is BRIDGE / API (no fake connect flow). Use live native cTrader (IC Markets, Pepperstone, FTMO, Funding Pips) or Binance/Bybit right now. For $10–$299 Gold accounts, Cent CFD (XAUUSDc) is recommended.`,
                    );
                  }
                }}
              >
                <div style={{ width: "100%", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 4 }}>
                  <strong style={{ fontSize: 12, color: "var(--text-1)" }}>{v.name}</strong>
                  <span
                    className={`pill ltr-val ${isDirect ? "pill-bull" : ""}`}
                    style={{ fontSize: 8.5, padding: "1px 5px" }}
                  >
                    {isDirect ? "LIVE" : "BRIDGE"}
                  </span>
                </div>
                <span style={{ fontSize: 10, color: "var(--text-3)", lineHeight: 1.35 }}>
                  {lang === "fa" ? v.noteFa : v.noteEn}
                </span>
              </button>
            );
          })}
        </div>

        {bridgeNotice && (
          <div
            style={{
              marginTop: 10,
              padding: "9px 11px",
              borderRadius: 10,
              background: "var(--accent-bg)",
              border: "1px solid rgba(41, 98, 255, 0.35)",
              fontSize: 11.5,
              color: "var(--text-1)",
              lineHeight: 1.55,
            }}
          >
            {bridgeNotice}
          </div>
        )}
      </div>

      {/* Connect New Broker Card */}
      <div className="card" ref={connectCardRef}>
        <div className="section-label">{t(lang, "brk_new_title")}</div>

        {/* Broker Selector Tabs */}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6, marginBottom: 12 }}>
          {(["CTRADER", "BINANCE", "BYBIT"] as BrokerTab[]).map((t) => (
            <button
              key={t}
              type="button"
              className={`btn ${addTab === t ? "btn-primary" : ""}`}
              style={{ padding: "8px 6px", fontSize: 12, fontWeight: 700 }}
              onClick={() => {
                setAddTab(t);
                setError(null);
              }}
            >
              {t === "CTRADER" ? "cTrader" : t === "BINANCE" ? "Binance" : "Bybit"}
            </button>
          ))}
        </div>

        {addTab === "CTRADER" ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ background: "var(--bg-2)", border: "1px solid var(--border)", borderRadius: 8, padding: 10 }}>
              <div style={{ fontSize: 11, fontWeight: 700, marginBottom: 4 }}>
                {t(lang, "brk_step1_uri")}
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <code
                  style={{
                    flex: 1,
                    fontSize: 11,
                    color: "#60a5fa",
                    background: "var(--bg-0)",
                    padding: "6px 8px",
                    borderRadius: 6,
                    overflowX: "auto",
                    whiteSpace: "nowrap",
                  }}
                >
                  {redirectUri || "https://zafroon.zyphron.ir/ctrader/callback"}
                </code>
                <button type="button" className="btn" style={{ padding: "6px 8px" }} onClick={() => void handleCopyRedirect()}>
                  <CopyIcon size={14} />
                </button>
              </div>
            </div>

            <div>
              <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{t(lang, "brk_profile_label")}</div>
              <input
                type="text"
                className="search-input"
                style={{ marginBottom: 0 }}
                value={ctLabel}
                onChange={(e) => setCtLabel(e.target.value)}
                placeholder="e.g. My IC Markets Demo"
              />
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <div>
                <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{t(lang, "brk_env")}</div>
                <select
                  className="search-input"
                  style={{ marginBottom: 0 }}
                  value={ctEnv}
                  onChange={(e) => setCtEnv(e.target.value as "DEMO" | "LIVE")}
                >
                  <option value="DEMO">DEMO</option>
                  <option value="LIVE">LIVE</option>
                </select>
              </div>
              <div>
                <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{t(lang, "brk_mode")}</div>
                <select
                  className="search-input"
                  style={{ marginBottom: 0 }}
                  value={ctMode}
                  onChange={(e) => setCtMode(e.target.value as "HEDGING" | "NETTING")}
                >
                  <option value="HEDGING">HEDGING</option>
                  <option value="NETTING">NETTING</option>
                </select>
              </div>
            </div>

            <div>
              <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{t(lang, "brk_client_id")}</div>
              <input
                type="text"
                className="search-input"
                style={{ marginBottom: 0 }}
                value={ctClientId}
                onChange={(e) => setCtClientId(e.target.value)}
                placeholder="Client ID"
              />
            </div>

            <div>
              <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{t(lang, "brk_client_secret")}</div>
              <input
                type="password"
                className="search-input"
                style={{ marginBottom: 0 }}
                value={ctClientSecret}
                onChange={(e) => setCtClientSecret(e.target.value)}
                placeholder="Client Secret"
              />
            </div>

            <button
              type="button"
              className="btn btn-primary"
              style={{ width: "100%", padding: "10px", fontWeight: 700 }}
              disabled={busy}
              onClick={() => void handleStartCtraderOAuth()}
            >
              {busy ? t(lang, "brk_preparing_oauth") : t(lang, "brk_save_auth")}
            </button>

            {awaitingOAuth && pendingConnId && (
              <div style={{ background: "var(--accent-bg)", border: "1px solid var(--accent)", borderRadius: 8, padding: 10 }}>
                <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>
                  {t(lang, "brk_waiting_oauth")}
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  {pendingAuthUrl && (
                    <button
                      type="button"
                      className="btn"
                      style={{ flex: 1, fontSize: 11 }}
                      onClick={() => openExternalUrl(pendingAuthUrl)}
                    >
                      {t(lang, "brk_reopen_login")}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-bull"
                    style={{ flex: 1, fontSize: 11 }}
                    onClick={() => void handleLoadCtraderAccounts(pendingConnId)}
                  >
                    {t(lang, "brk_i_authorized")}
                  </button>
                </div>
              </div>
            )}
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ fontSize: 11, color: "var(--text-2)", background: "var(--bg-2)", padding: 10, borderRadius: 8, border: "1px solid var(--border)" }}>
              {t(lang, "brk_crypto_tip")}
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <div>
                <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{t(lang, "brk_env")}</div>
                <select
                  className="search-input"
                  style={{ marginBottom: 0 }}
                  value={crEnv}
                  onChange={(e) => setCrEnv(e.target.value as "TESTNET" | "MAINNET")}
                >
                  <option value="TESTNET">TESTNET (Demo)</option>
                  <option value="MAINNET">MAINNET (Live)</option>
                </select>
              </div>
              <div>
                <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{t(lang, "brk_market_type")}</div>
                <select
                  className="search-input"
                  style={{ marginBottom: 0 }}
                  value={crMarket}
                  onChange={(e) => setCrMarket(e.target.value as "FUTURES" | "SPOT")}
                >
                  <option value="FUTURES">USDT-M Futures</option>
                  <option value="SPOT">Spot</option>
                </select>
              </div>
            </div>

            <div>
              <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{t(lang, "brk_profile_label")}</div>
              <input
                type="text"
                className="search-input"
                style={{ marginBottom: 0 }}
                value={crLabel}
                onChange={(e) => setCrLabel(e.target.value)}
                placeholder={`${addTab} ${crMarket}`}
              />
            </div>

            <div>
              <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{addTab} {t(lang, "brk_api_key")}</div>
              <input
                type="text"
                className="search-input"
                style={{ marginBottom: 0 }}
                value={crApiKey}
                onChange={(e) => setCrApiKey(e.target.value)}
                placeholder="API Key"
              />
            </div>

            <div>
              <div style={{ fontSize: 11, color: "var(--text-2)", marginBottom: 4 }}>{addTab} {t(lang, "brk_api_secret")}</div>
              <input
                type="password"
                className="search-input"
                style={{ marginBottom: 0 }}
                value={crApiSecret}
                onChange={(e) => setCrApiSecret(e.target.value)}
                placeholder="API Secret"
              />
            </div>

            <button
              type="button"
              className="btn btn-primary"
              style={{ width: "100%", padding: "10px", fontWeight: 700 }}
              disabled={busy}
              onClick={() => void handleConnectCrypto()}
            >
              {busy ? t(lang, "brk_verifying") : `${t(lang, "brk_verify_connect")} ${addTab}`}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
