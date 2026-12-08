import type { CandlestickData, LineData, SeriesMarker, Time } from "lightweight-charts";
import { ChartManager } from "./chart/chartManager";
import type { ZoneItem } from "./chart/zonePrimitive";
import { mountDrawer, type JournalTrade, type MtfRow, type StatsPayload } from "./ui/drawer";

interface TgWebApp {
  initData?: string;
  ready?: () => void;
  expand?: () => void;
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TgWebApp };
  }
}

interface CandlesResponse {
  symbol: string;
  tf: string;
  last_price: number | null;
  regime: string;
  bars: Array<{ time: number; open: number; high: number; low: number; close: number }>;
  zones: Array<{
    id: string;
    label: string;
    startTime: number;
    endTime: number;
    top: number;
    bottom: number;
    fillColor: string;
    borderColor: string;
  }>;
  markers: Array<{
    time: number;
    position: "aboveBar" | "belowBar";
    color: string;
    shape: "arrowUp" | "arrowDown" | "circle";
    text: string;
  }>;
  equity_curve: Array<{ time: number; value: number }>;
  stats: StatsPayload;
}

async function apiJson<T>(url: string, token: string, method = "GET"): Promise<T> {
  const resp = await fetch(url, {
    method,
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  return (await resp.json()) as T;
}

async function bootstrap(): Promise<void> {
  const tg = window.Telegram?.WebApp;
  tg?.ready?.();
  tg?.expand?.();

  const chartRoot = document.getElementById("chart-root");
  const hudTitle = document.getElementById("hud-title");
  const hudMeta = document.getElementById("hud-meta");
  const menuBtn = document.getElementById("menu-btn");
  const banner = document.getElementById("status-banner");
  if (!chartRoot || !hudTitle || !hudMeta || !menuBtn || !banner) return;

  if (!tg?.initData) {
    banner.textContent = "Open this Mini App from @ZyphronTraderBot inside Telegram to authenticate.";
    hudMeta.textContent = "Auth required";
    return;
  }

  let jwtToken = "";
  try {
    const authResp = await fetch("/api/auth/tma", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ init_data: tg.initData }),
    });
    if (!authResp.ok) {
      throw new Error(`Auth failed (${authResp.status})`);
    }
    const authJson = (await authResp.json()) as { access_token: string };
    jwtToken = authJson.access_token;
  } catch (err) {
    banner.textContent = `Telegram authentication error: ${String(err)}`;
    hudMeta.textContent = "Auth error";
    return;
  }

  const manager = new ChartManager(chartRoot);
  let activeTf = "15m";

  const loadTf = async (tf: string): Promise<void> => {
    activeTf = tf;
    drawer.setActiveTf(tf);
    hudTitle.textContent = `XAUUSD · ${tf}`;
    const data = await apiJson<CandlesResponse>(`/api/candles?tf=${encodeURIComponent(tf)}&limit=500`, jwtToken);

    const bars: CandlestickData<Time>[] = data.bars.map((b) => ({
      time: b.time as Time,
      open: b.open,
      high: b.high,
      low: b.low,
      close: b.close,
    }));
    manager.setInitialBars(bars);

    const zones: ZoneItem[] = data.zones.map((z) => ({
      id: z.id,
      label: z.label,
      startTime: z.startTime as Time,
      endTime: z.endTime as Time,
      top: z.top,
      bottom: z.bottom,
      fillColor: z.fillColor,
      borderColor: z.borderColor,
    }));
    manager.setZones(zones);

    const markers: SeriesMarker<Time>[] = data.markers.map((m) => ({
      time: m.time as Time,
      position: m.position,
      color: m.color,
      shape: m.shape,
      text: m.text,
    }));
    manager.setMarkers(markers);

    const eq: LineData<Time>[] = data.equity_curve.map((p) => ({
      time: p.time as Time,
      value: p.value,
    }));
    manager.setEquityCurve(eq);

    const px = data.last_price !== null ? data.last_price.toFixed(2) : "—";
    hudMeta.textContent = `${px} · ${data.regime} · $${data.stats.net_profit}`;
    banner.classList.add("hidden");
  };

  const drawer = mountDrawer(
    menuBtn,
    (tf) => {
      void loadTf(tf);
    },
    () => {
      void apiJson<{ paused: boolean; shadow: boolean }>("/api/control/pause", jwtToken, "POST").then((c) => {
        drawer.setControls(c.paused, c.shadow);
      });
    },
    () => {
      void apiJson<{ paused: boolean; shadow: boolean }>("/api/control/shadow", jwtToken, "POST").then((c) => {
        drawer.setControls(c.paused, c.shadow);
      });
    },
  );

  try {
    const [, mtf, stats, journal, status] = await Promise.all([
      loadTf(activeTf),
      apiJson<{ regime: string; rows: MtfRow[] }>("/api/mtf", jwtToken),
      apiJson<StatsPayload>("/api/stats", jwtToken),
      apiJson<{ trades: JournalTrade[] }>("/api/journal?limit=20", jwtToken),
      apiJson<{ control: { paused: boolean; shadow: boolean } }>("/api/status", jwtToken),
    ]);
    drawer.setMtf(mtf.regime, mtf.rows);
    drawer.setStats(stats);
    drawer.setJournal(journal.trades);
    drawer.setControls(Boolean(status.control?.paused), Boolean(status.control?.shadow));
  } catch (err) {
    banner.textContent = `Data load error: ${String(err)}`;
  }

  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/live?token=${encodeURIComponent(jwtToken)}`);
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data as string);
    if (msg.type === "bar" && msg.bar) {
      manager.updateBar(msg.bar as CandlestickData<Time>);
    }
  };
}

void bootstrap();
